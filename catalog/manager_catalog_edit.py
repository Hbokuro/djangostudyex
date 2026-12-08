from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpResponseBadRequest, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django.views.decorators.vary import vary_on_headers

from .manager_forms import BasicForm, DraftForm, FORMSETS, RuleForms, WindowForms
from .models import Category, Offer, OfferPhoto
from .publication import publication_errors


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


def schedule_forms(offer, data):
    rules = RuleForms(data, instance=offer, prefix="schedule")
    for form in rules.forms:
        form.empty_permitted = False
        form.windows = WindowForms(data, instance=form.instance, prefix=f"{form.prefix}-windows")
        for window_form in form.windows.forms:
            window_form.empty_permitted = False
    return rules


def schedule_is_valid(rules):
    valid = rules.is_valid()
    for form in rules.forms:
        if not form.cleaned_data.get("DELETE") and not form.windows.is_valid():
            valid = False
    return valid


def save_schedule(rules):
    rules.save()
    for form in rules.forms:
        if not form.cleaned_data.get("DELETE") and form.instance.pk:
            form.windows.save()


def editor_sections(offer, request, selected=(), only=None):
    child_terms = request.POST.get("basic-child_terms", "") if "basic" in selected else offer.child_terms
    sections = {}
    for key in SECTIONS:
        if only and key != only:
            continue
        data = request.POST if key in selected else None
        if key == "basic":
            section = BasicForm(offer, data)
        elif key == "schedule":
            section = schedule_forms(offer, data)
        else:
            files = request.FILES if key in selected else None
            section = FORMSETS[key](offer, key, data, files, child_terms=child_terms.strip())
        sections[key] = section
    return sections


def section_context(key, section):
    return {"key": key, "heading": SECTIONS[key], "section": section}


def editor_response(request, offer, sections, action=None, errors=(), saved=False):
    fragment = request.headers.get("HX-Request") == "true" and action
    if fragment and not saved and action in ("photos", "all"):
        # При ошибке HTMX оставит исходный input с выбранным файлом.
        for form in sections["photos"].forms:
            form.fields["image"].widget.attrs["hx-preserve"] = "true"
    context = {
        "offer": offer, "save_errors": errors, "saved": saved, "action": action,
        "sections": [section_context(k, s) for k, s in sections.items()],
        "update_title": fragment and saved and action in ("basic", "all"),
    }
    if fragment and action in SECTIONS:
        context.update(section_context(action, sections[action]))
        return render(request, "catalog/partials/manager_section.html", context)
    return render(request, "catalog/partials/manager_form.html" if fragment else "catalog/manager_edit.html", context)


def discard_unreferenced(files):
    for storage, name in files:
        if name and not OfferPhoto.objects.filter(image=name).exists():
            storage.delete(name)


def save_sections(offer, sections, selected, new_files, old_files):
    checks = [schedule_is_valid(sections[key]) if key == "schedule" else sections[key].is_valid()
              for key in selected]
    if not all(checks):
        raise ValidationError([])

    for key in selected:
        section = sections[key]
        if key in FORMSETS:
            section.save(new_files, old_files)
        elif key == "schedule":
            save_schedule(section)
        else:
            section.save()
    if "basic" not in selected:
        offer.save(update_fields=["updated_at"])

    if offer.status == "published":
        errors = publication_errors(offer, selected)
        if errors:
            raise ValidationError(errors)
    transaction.on_commit(lambda: discard_unreferenced(old_files), robust=True)


@require_http_methods(["GET", "POST"])
@vary_on_headers("HX-Request")
def manager_edit(request, pk):
    if request.method == "GET":
        offer = get_object_or_404(Offer, pk=pk)
        return editor_response(request, offer, editor_sections(offer, request))
    action = request.POST.get("action")
    if action not in (*SECTIONS, "all"):
        return HttpResponseBadRequest("Неизвестное действие.")
    selected = list(SECTIONS) if action == "all" else [action]
    fragment = request.headers.get("HX-Request") == "true"
    only = action if fragment and action != "all" else None
    new_files, old_files = [], []
    try:
        with transaction.atomic():
            offer = get_object_or_404(Offer.objects.select_for_update(), pk=pk)
            sections = editor_sections(offer, request, selected, only)
            save_sections(offer, sections, selected, new_files, old_files)
    except ValidationError as exc:
        discard_unreferenced(new_files)
        offer.refresh_from_db()
        return editor_response(request, offer, sections, action, exc.messages)
    except Exception:
        discard_unreferenced(new_files)
        raise
    if not fragment:
        messages.success(request, "Все разделы сохранены." if action == "all" else "Раздел сохранён.")
        anchor = "" if action == "all" else f"#section-{action}"
        return redirect(reverse("manager_edit", args=[pk]) + anchor)
    return editor_response(request, offer, editor_sections(offer, request, only=only), action, saved=True)


def row_index(request, prefix, limit):
    raw = request.GET.get(f"{prefix}-TOTAL_FORMS", "")
    if raw.isascii() and raw.isdecimal() and len(raw) <= 3 and int(raw) < limit:
        return int(raw)
    return None


@require_GET
def manager_row(request, pk, key):
    if key not in (*FORMSETS, "schedule"):
        return HttpResponseBadRequest("Неизвестный раздел.")
    offer = get_object_or_404(Offer, pk=pk)
    fs = RuleForms(instance=offer, prefix=key) if key == "schedule" else FORMSETS[key](offer, key)
    index = row_index(request, key, fs.max_num)
    if index is None:
        return HttpResponseBadRequest("Нельзя добавить строку.")
    form = fs.empty_form
    form.prefix = f"{key}-{index}"
    template = "catalog/partials/manager_row.html"
    if key == "schedule":
        form.initial["weekdays"] = list("0123456")
        form.windows = WindowForms(instance=form.instance, prefix=f"{form.prefix}-windows")
        template = "catalog/partials/schedule_rule.html"
    elif key == "photos":
        last = max((row.position for row in fs.by_id.values()), default=0)
        form.initial["position"] = last + index - fs.initial_form_count() + 1
    return render(request, template, {
        "key": key, "form": form, "offer": offer, "index": index,
        "next_count": index + 1, "prefix": key,
    })


@require_GET
def manager_window_row(request, pk, rule_index):
    offer = get_object_or_404(Offer, pk=pk)
    if rule_index >= RuleForms.max_num:
        return HttpResponseBadRequest("Неизвестное правило.")
    prefix = f"schedule-{rule_index}-windows"
    fs = WindowForms(prefix=prefix)
    index = row_index(request, prefix, fs.max_num)
    if index is None:
        return HttpResponseBadRequest("Нельзя добавить окно.")
    form = fs.empty_form
    form.prefix = f"{prefix}-{index}"
    return render(request, "catalog/partials/schedule_window.html", {
        "form": form, "offer": offer, "next_count": index + 1, "prefix": prefix,
    })


@require_POST
@vary_on_headers("HX-Request")
def manager_status(request, pk, operation):
    if operation not in ("publish", "unpublish"):
        return HttpResponseBadRequest("Неизвестное действие.")
    with transaction.atomic():
        offer = get_object_or_404(Offer.objects.select_for_update(), pk=pk)
        errors = publication_errors(offer) if operation == "publish" else []
        text = ""
        if not errors:
            offer.status = "published" if operation == "publish" else "draft"
            offer.save(update_fields=["status", "updated_at"])
            text = "Карточка опубликована." if operation == "publish" else "Карточка снята с публикации."
    if request.headers.get("HX-Request") == "true" and request.POST.get("origin") == "edit":
        return render(request, "catalog/partials/manager_publication.html", {
            "offer": offer, "status_text": text, "status_errors": errors, "status_fragment": True,
        })
    if text:
        messages.success(request, text)
    for error in errors:
        messages.error(request, error)
    if request.POST.get("origin") == "list" and not errors:
        return redirect("manager_list")
    return redirect(reverse("manager_edit", args=[pk]) + "#publication")


@require_POST
def manager_delete(request, pk):
    with transaction.atomic():
        offer = get_object_or_404(Offer.objects.select_for_update(), pk=pk)
        if offer.status != "draft":
            return HttpResponseForbidden("Удалять можно только черновики.")
        offer.delete()
    messages.success(request, "Черновик удалён.")
    return redirect("manager_list")
