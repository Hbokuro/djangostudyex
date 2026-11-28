from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .manager_forms import BasicForm, DraftForm, FORMSETS
from .models import Category, Offer, OfferPhoto
from .publication import publication_errors
from .schedule_editor import ScheduleSection


SECTIONS = {
    "basic": "Основное", "photos": "Галерея", "variants": "Варианты и цены",
    "options": "Опции и доплаты", "schedule": "График",
}


@require_GET
def manager_list(request):
    items = Offer.objects.select_related("category").order_by("-updated_at", "-pk")
    query = request.GET.get("q", "").strip()
    category = request.GET.get("category", "")
    status = request.GET.get("status", "")
    if query:
        # SQLite's LIKE does not fold Cyrillic case. The local catalogue is small;
        # casefold the titles for a consistent Russian-language search.
        matches = [pk for pk, title in items.values_list("pk", "title") if query.casefold() in title.casefold()]
        items = items.filter(pk__in=matches)
    if category.isascii() and category.isdecimal() and len(category) < 19:
        items = items.filter(category_id=int(category))
    if status in ("draft", "published"):
        items = items.filter(status=status)
    return render(request, "catalog/manager_list.html", {
        "items": items, "categories": Category.objects.order_by("name"), "q": query,
        "category": category, "status": status,
    })


@require_http_methods(["GET", "POST"])
def manager_new(request):
    form = DraftForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        offer = Offer.objects.create(title=form.cleaned_data["title"], status="draft")
        return redirect("manager_edit", pk=offer.pk)
    return render(request, "catalog/manager_new.html", {"form": form})


def editor_sections(offer, request, selected=()):
    # Ordinary POST may also carry unsaved fields from the other sections.
    posted = set(selected)
    if request.method == "POST" and selected:
        posted.update(name.split("-", 1)[0] for name in request.POST)
    child_terms = (request.POST.get("basic-child_terms", "") if "basic" in selected else offer.child_terms).strip()
    sections = {}
    for key in SECTIONS:
        data = request.POST if key in posted else None
        if key == "basic":
            section = BasicForm(offer, data)
        elif key == "schedule":
            section = ScheduleSection(offer, data)
        else:
            files = request.FILES if key in posted else None
            section = FORMSETS[key](offer, key, data, files, child_terms=child_terms)
        sections[key] = section
    return sections


def section_context(key, section):
    return {"key": key, "heading": SECTIONS[key], "section": section}


def editor_response(request, offer, sections, action=None, errors=(), saved=False):
    context = {
        "offer": offer, "save_errors": errors, "saved": saved, "action": action,
        "sections": [section_context(k, s) for k, s in sections.items()],
    }
    fragment = request.headers.get("HX-Request") == "true" and action
    if fragment and action in SECTIONS:
        context.update(section_context(action, sections[action]))
        return render(request, "catalog/manager_section.html", context)
    return render(request, "catalog/manager_form.html" if fragment else "catalog/manager_edit.html", context)


def discard_unreferenced(files):
    for storage, name in files:
        if name and not OfferPhoto.objects.filter(image=name).exists():
            storage.delete(name)


def save_sections(offer, sections, selected, new_files, old_files):
    # Validate every submitted section so the page can show all errors at once.
    checks = [sections[key].is_valid() for key in selected]
    if not all(checks):
        raise ValidationError([])

    if "variants" in selected:
        forms = [form for form in sections["variants"].forms if not form.cleaned_data.get("DELETE")]
        for form in forms:
            form.places = form.resolve_places()
        if any(form.errors for form in forms):
            raise ValidationError([])

    for key in selected:
        section = sections[key]
        if key in FORMSETS:
            section.save(new_files, old_files)
        else:
            section.save()
    if "basic" not in selected:
        offer.save(update_fields=["updated_at"])

    # Check the whole card before committing; rollback leaves the public version intact.
    if offer.status == "published":
        errors = publication_errors(offer)
        if errors:
            raise ValidationError(errors)
    transaction.on_commit(lambda: discard_unreferenced(old_files), robust=True)


@require_http_methods(["GET", "POST"])
def manager_edit(request, pk):
    if request.method == "GET":
        offer = get_object_or_404(Offer, pk=pk)
        return editor_response(request, offer, editor_sections(offer, request))
    action = request.POST.get("action")
    if action not in (*SECTIONS, "all"):
        return HttpResponseBadRequest("Неизвестное действие.")
    selected = list(SECTIONS) if action == "all" else [action]
    new_files, old_files = [], []
    try:
        with transaction.atomic():
            offer = get_object_or_404(Offer.objects.select_for_update(), pk=pk)
            sections = editor_sections(offer, request, selected)
            save_sections(offer, sections, selected, new_files, old_files)
    except ValidationError as exc:
        discard_unreferenced(new_files)
        offer.refresh_from_db()
        return editor_response(request, offer, sections, action, exc.messages)
    except Exception:
        discard_unreferenced(new_files)
        raise
    if action == "all" and request.headers.get("HX-Request") != "true":
        messages.success(request, "Все разделы сохранены.")
        return redirect("manager_edit", pk=pk)
    fresh_sections = editor_sections(offer, request)
    sections.update({key: fresh_sections[key] for key in selected})
    return editor_response(request, offer, sections, action, saved=True)


@require_GET
def manager_row(request, pk, key):
    if key not in FORMSETS:
        return HttpResponseBadRequest("Неизвестный раздел.")
    offer = get_object_or_404(Offer, pk=pk)
    raw = request.GET.get(f"{key}-TOTAL_FORMS", "0")
    if not (raw.isascii() and raw.isdecimal() and len(raw) <= 3 and int(raw) < 200):
        return HttpResponseBadRequest("В разделе может быть не более 200 строк.")
    fs = FORMSETS[key](offer, key)
    form = fs.empty_form
    form.prefix = f"{key}-{int(raw)}"
    return render(request, "catalog/manager_row.html", {
        "key": key, "form": form, "offer": offer, "next_count": int(raw) + 1,
    })


@require_POST
def manager_status(request, pk, operation):
    if operation not in ("publish", "unpublish"):
        return HttpResponseBadRequest("Неизвестное действие.")
    with transaction.atomic():
        offer = get_object_or_404(Offer.objects.select_for_update(), pk=pk)
        errors = publication_errors(offer) if operation == "publish" else []
        if not errors:
            offer.status = "published" if operation == "publish" else "draft"
            offer.save(update_fields=["status", "updated_at"])
            messages.success(request, "Карточка опубликована." if operation == "publish" else "Карточка снята с публикации.")
        else:
            for error in errors:
                messages.error(request, error)
    if request.POST.get("origin") == "list" and not errors:
        return redirect("manager_list")
    return redirect(reverse("manager_edit", args=[pk]) + "#publication")
