"""Read-only catalog, including the manager's view of a saved draft."""
from datetime import date

from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_safe
from django.views.decorators.vary import vary_on_headers

from .availability import for_date, matching_rules
from .models import Offer, OfferPhoto, VisitVariant, Category
from .pricing import quote, tile_price
from .publication import publication_errors


def _alphabetical(value):
    # SQLite's built-in NOCASE does not sort Russian upper/lowercase together.
    return value.casefold().replace("е", "е0").replace("ё", "е1")


@require_safe
@vary_on_headers("HX-Request")
def catalog(request):
    offers = Offer.objects.filter(status="published").select_related("category").prefetch_related(
        Prefetch("photos", queryset=OfferPhoto.objects.filter(is_cover=True).order_by("pk"),
                 to_attr="covers"),
        Prefetch("variants", queryset=VisitVariant.objects.filter(
            is_default=True, active=True).select_related("price").order_by("pk"), to_attr="defaults"),
    )
    categories = Category.objects.all().order_by("name")
    category_id = request.GET.get("category", "")
    selected_category = None
    for category in categories:
        if str(category.pk) == category_id:
            selected_category = category
            break
    if request.headers.get("HX-Request") != "true":
        tiles = []
        for offer in offers:
            variant = next(iter(offer.defaults), None)
            tiles.append({
                "offer": offer, "cover": next(iter(offer.covers), None),
                "duration": variant.duration_minutes if variant else None,
                "price": tile_price(variant) if variant else "",
            })
        return render(request, "catalog/public_catalog.html", {"tiles": tiles, "categories": categories})
    else:
        if selected_category:
            offers = offers.filter(category=selected_category)
        tiles = []
        for offer in offers:
            variant = next(iter(offer.defaults), None)
            tiles.append({
                "offer": offer, "cover": next(iter(offer.covers), None),
                "duration": variant.duration_minutes if variant else None,
                "price": tile_price(variant) if variant else "",
            })
        return render(request, "catalog/partials/offers_table.html",
                      {"tiles": tiles, "categories": categories})



def _fitting(offer, params):
    variants = list(offer.variants.filter(active=True).select_related(
        "start_place", "end_place", "price").order_by("-is_default", "pk"))
    options = list(offer.options.filter(active=True).select_related("price").order_by("pk"))
    variant_ids = params.getlist("variant")
    variant = None
    if not variant_ids:
        variant = variants[0] if variants else None
    elif len(variant_ids) == 1:
        variant = next((item for item in variants if str(item.pk) == variant_ids[0]), None)

    errors = []
    day = None
    if params.get("date"):
        try:
            day = date.fromisoformat(params["date"])
        except ValueError:
            errors.append("Укажите корректную дату посещения.")
    rules = matching_rules(offer, day) if day else []
    if rules:
        slot_mode = any(window.slots for rule in rules for window in rule.windows.all())
    else:
        slot_mode = offer.rules.filter(windows__slots=True).exists()

    option_ids = set(params.getlist("options"))
    if option_ids - {str(item.pk) for item in options}:
        errors.append("Среди выбранных дополнений есть недоступное для этого мероприятия.")
    if slot_mode:
        # При смене даты браузер может прислать ранее выбранную опцию.
        options = [item for item in options if not item.extra_minutes]
    selected = [item for item in options if str(item.pk) in option_ids]
    context = {
        "variants": variants, "variant": variant, "options": options,
        "selected_ids": {item.pk for item in selected}, "inputs": params, "input_errors": errors,
    }
    if variant_ids and not variant:
        errors.append("Выбранный вариант недоступен для этого мероприятия.")
    if errors or not variant:
        return context

    result = context["result"] = quote(offer, variant, selected, params)
    if not day:
        return context

    schedule = context["schedule"] = for_date(rules, variant.duration_minutes, result.duration)
    start = params.get("free_start", "")
    if start and not slot_mode:
        if schedule.allows_free_start(start):
            context["valid_start"] = start
        else:
            errors.append("Это начало недоступно. Выберите время с учётом длительности посещения.")
    return context


@require_safe
@vary_on_headers("HX-Request")
def detail(request, pk, preview=False):
    offers = Offer.objects.select_related("category")
    offer = get_object_or_404(offers if preview else offers.filter(status="published"), pk=pk)
    context = {"offer": offer, "preview": preview, **_fitting(offer, request.GET)}
    if request.headers.get("HX-Request") == "true":
        return render(request, "catalog/partials/public_fitting.html", context)
    photos = list(offer.photos.order_by("position", "pk"))
    context.update(photos=photos, cover=next((photo for photo in photos if photo.is_cover),
                                             next(iter(photos), None)))
    if preview:
        context["publication_errors"] = publication_errors(offer)
    return render(request, "catalog/public_detail.html", context)
