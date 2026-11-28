"""Manager address suggestions. Only a choice issued by this adapter can create a place."""

import json
import re
from functools import cache
from http.client import HTTPException
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import UUID

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .models import Place

URL = "https://suggestions.dadata.ru/suggestions/api/4_1/rs/suggest/address"
LIMIT = 5
CHOICE_TTL = 60 * 60
SALT = "catalog.address-choice.v1"
PLACE_FIELDS = ("address", "settlement", "gar_id", "source")
RESELECT = "Выберите адрес из подсказок ещё раз."


@cache
def demo_addresses():
    path = Path(__file__).with_name("demo") / "addresses.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _token(data):
    return signing.dumps(data, salt=SALT, compress=True)


def _saved_data(place):
    return {**{field: getattr(place, field) for field in PLACE_FIELDS},
            "value": place.address, "pk": place.pk}


def place_token(place):
    """Token for a previously selected place when rendering an editor form."""
    return _token(_saved_data(place))


def resolve_choice(token, text, label):
    """Validate the visible text and persist/reuse the chosen address + landmark."""
    if not token or len(token) > 8192:
        raise ValidationError(RESELECT)
    try:
        data = signing.loads(token, salt=SALT, max_age=CHOICE_TTL)
    except signing.BadSignature as exc:
        raise ValidationError(RESELECT) from exc
    if text != data["value"]:
        raise ValidationError("Адрес изменён вручную. " + RESELECT)
    fields = {name: data[name] for name in PLACE_FIELDS}
    label = (label or "").strip()
    if len(label) > Place._meta.get_field("label").max_length:
        raise ValidationError("Сократите подпись-ориентир до 200 символов.")
    if "pk" in data:
        place = Place.objects.filter(pk=data["pk"], **fields).first()
        if not place:
            raise ValidationError(RESELECT)
        if place.label == label:
            return place

    # Same building may have multiple entrances; never edit a shared landmark in place.
    existing = Place.objects.filter(gar_id=data["gar_id"], label=label).order_by("pk").first()
    return existing or Place.objects.create(**fields, label=label)


def _live_addresses(query):
    region = settings.DADATA_REGION
    request = Request(URL, method="POST", headers={
        "Authorization": f"Token {settings.DADATA_API_KEY}",
        "Content-Type": "application/json", "Accept": "application/json",
    }, data=json.dumps({
        "query": query, "count": LIMIT, "locations": [{"region": region}],
    }, ensure_ascii=False).encode("utf-8"))
    with urlopen(request, timeout=3) as response:
        raw = json.load(response)
    if not isinstance(raw, dict) or not isinstance(raw.get("suggestions"), list):
        raise ValueError("Unexpected suggestions response")
    choices = []
    for item in raw["suggestions"][:LIMIT]:
        if not isinstance(item, dict) or not isinstance(item.get("data"), dict):
            raise ValueError("Unexpected suggestion")
        data = item["data"]
        settlement = data.get("settlement_with_type") or data.get("city_with_type")
        if not settlement or data.get("region") != region:
            continue
        # An inferred house number without a house-level GAR match is not a verified house.
        level = str(data.get("fias_level"))
        if data.get("room") or data.get("flat"):
            if level != "9":
                continue
            gar_id = data.get("room_fias_id") if data.get("room") else data.get("flat_fias_id")
        elif data.get("house") or data.get("block") or level == "8":
            if level != "8":
                continue
            gar_id = data.get("house_fias_id")
        elif level in {"4", "5", "6", "7", "65", "75"}:
            gar_id = data.get("fias_id")
        else:
            continue
        try:
            gar_id = str(UUID(str(gar_id)))
        except ValueError:
            continue
        row = {"value": item.get("value"), "address": item.get("unrestricted_value"),
               "gar_id": gar_id, "settlement": settlement, "source": "dadata"}
        if all(isinstance(row[name], str) and 0 < len(row[name]) <= max_len
               for name, max_len in (("value", 500), ("address", 500), ("settlement", 250))):
            choices.append(row)
    return choices


def _saved_matches(query):
    # SQLite's LIKE is ASCII-only; Django's SQLite REGEXP also folds Cyrillic.
    places = Place.objects.exclude(gar_id="").exclude(source="")
    for word in query.split():
        term = re.escape(word)
        places = places.filter(Q(address__iregex=term) | Q(label__iregex=term) | Q(settlement__iregex=term))
    return [(_saved_data(place), place.label) for place in places.order_by("pk")[:LIMIT]]


@require_GET
@never_cache
def suggest(request):
    query = request.GET.get("q", "").strip()
    mode = "live" if settings.DADATA_API_KEY else "demo"
    if not 3 <= len(query) <= 300:
        return JsonResponse({"mode": mode, "items": []})

    choices = _saved_matches(query)
    if len(choices) < LIMIT:
        if mode == "live":
            try:
                rows = _live_addresses(query)
            except (OSError, HTTPException, ValueError):
                mode, rows = "unavailable", []
        else:
            rows = [{**{k: row[k] for k in PLACE_FIELDS}, "value": row["address"]}
                    for row in demo_addresses()
                    if row["region"] == settings.DADATA_REGION and
                    all(word in row["address"].casefold() for word in query.casefold().split())]
        # Offer the bare address as well as saved named entrances, but not duplicates.
        seen = {(data["gar_id"], label) for data, label in choices}
        for row in rows:
            key = (row["gar_id"], "")
            if key not in seen:
                seen.add(key)
                choices.append((row, ""))
    return JsonResponse({"mode": mode, "items": [
        {"value": data["value"], "label": label, "saved": "pk" in data, "token": _token(data)}
        for data, label in choices[:LIMIT]
    ]})
