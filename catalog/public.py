"""Read-only catalog, including the manager's view of a saved draft."""
from datetime import date

from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_safe
from django.views.decorators.vary import vary_on_headers

from .availability import for_date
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
    option_ids = set(params.getlist("options"))
    selected = [item for item in options if str(item.pk) in option_ids]
    errors = []
    context = {
        "variants": variants, "variant": variant, "options": options,
        "selected_ids": {item.pk for item in selected}, "inputs": params, "input_errors": errors,
    }
    if variant_ids and not variant:
        errors.append("Выбранный вариант недоступен для этого мероприятия.")
    if len(selected) != len(option_ids):
        errors.append("Среди выбранных дополнений есть недоступное для этого мероприятия.")
    if errors or not variant:
        return context

    result = context["result"] = quote(offer, variant, selected, params)
    if not params.get("date"):
        return context
    try:
        day = date.fromisoformat(params["date"])
    except ValueError:
        errors.append("Укажите корректную дату посещения.")
        return context

    schedule = context["schedule"] = for_date(offer, day, result.duration)
    # Fixed starts and free windows can coexist. Each input accepts only its own starts.
    if schedule.slots and (not schedule.ranges or params.get("start_kind") == "slot"):
        kind = "slot"
    else:
        kind = "free"
    context["start_kind"] = kind
    start = params.get("slot_start" if kind == "slot" else "free_start", "")
    if start:
        if schedule.allows(start, kind):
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
        return render(request, "catalog/public_fitting.html", context)
    photos = list(offer.photos.order_by("position", "pk"))
    context.update(photos=photos, cover=next((photo for photo in photos if photo.is_cover),
                                             next(iter(photos), None)))
    if preview:
        context["publication_errors"] = publication_errors(offer)
    return render(request, "catalog/public_detail.html", context)
