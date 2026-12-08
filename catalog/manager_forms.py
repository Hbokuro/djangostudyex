from uuid import uuid4

from django import forms
from django.core.exceptions import ValidationError
from django.forms import BaseFormSet, BaseInlineFormSet, formset_factory, inlineformset_factory

from .models import (
    AvailabilityRule, Category, Offer, OfferOption, OfferPhoto, Place, PriceListEntry,
    VisitVariant, WorkWindow,
)


def max_length(model, field):
    return model._meta.get_field(field).max_length


class DraftForm(forms.Form):
    title = forms.CharField(label="Название мероприятия", max_length=max_length(Offer, "title"))


class BasicForm(forms.ModelForm):
    category = forms.ModelChoiceField(
        label="Категория", queryset=Category.objects.order_by("name"), required=False,
        empty_label="Не выбрана",
    )
    new_category = forms.CharField(label="Или создать категорию", required=False,
                                   max_length=max_length(Category, "name"))
    min_age = forms.IntegerField(label="Минимальный возраст, лет", min_value=0, max_value=32767, required=False)
    min_group = forms.IntegerField(label="Минимум участников", min_value=1, max_value=2147483647, required=False)
    max_group = forms.IntegerField(label="Максимум участников", min_value=1, max_value=2147483647, required=False)

    class Meta:
        model = Offer
        fields = ("title", "category", "new_category", "summary", "description", "min_age",
                  "child_terms", "min_group", "max_group")
        labels = {"description": "Описание"}
        widgets = {
            "summary": forms.Textarea(attrs={"rows": 2}),
            "description": forms.Textarea(attrs={"rows": 4}),
            "child_terms": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, offer, data=None):
        super().__init__(data=data, instance=offer, prefix="basic")

    def clean(self):
        data = super().clean()
        lo, hi = data.get("min_group"), data.get("max_group")
        if lo is not None and hi is not None and lo > hi:
            self.add_error("max_group", "Максимум должен быть не меньше минимума.")
        return data

    def save(self):
        offer = super().save(commit=False)
        name = self.cleaned_data["new_category"]
        if name:
            offer.category, _ = Category.objects.get_or_create(name=name)
        offer.save()


class RowForm(forms.Form):
    id = forms.IntegerField(required=False, min_value=1, widget=forms.HiddenInput)


class PhotoForm(RowForm):
    image = forms.ImageField(label="Фотография", required=False,
                             widget=forms.FileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}))
    alt = forms.CharField(label="Что на снимке", required=False, max_length=max_length(OfferPhoto, "alt"))
    position = forms.IntegerField(label="Порядок", min_value=0, max_value=2147483647, initial=1)
    is_cover = forms.BooleanField(label="Обложка", required=False)

    def clean_image(self):
        image = self.cleaned_data["image"]
        if image:
            if image.size > 8 * 1024**2:
                raise ValidationError("Размер фотографии — не более 8 МБ.")
            if image.image.format not in ("JPEG", "PNG", "WEBP"):
                raise ValidationError("Выберите изображение JPEG, PNG или WebP.")
        elif not self.initial.get("id"):
            raise ValidationError("Выберите файл фотографии.")
        return image


def money_field(label):
    model_field = PriceListEntry._meta.get_field("adult_price")
    return forms.DecimalField(label=label, required=False, min_value=0,
                              max_digits=model_field.max_digits, decimal_places=model_field.decimal_places)


class PricedRow(RowForm):
    basis = forms.ChoiceField(label="Как считать", required=False, choices=[
        ("", "Цена не задана"), ("group", "За группу"), ("person", "За участника"),
    ])
    group_price = money_field("За группу, ₽")
    adult_price = money_field("За взрослого, ₽")
    child_price = money_field("За ребёнка, ₽")

    def clean(self):
        data = super().clean()
        basis = data.get("basis")
        if basis == "group":
            required = ["group_price"]
        elif basis == "person":
            if not self.child_terms and data.get("child_price") is None:
                data["child_price"] = data.get("adult_price")
            required = ["adult_price", "child_price"]
        else:
            required = []
        for field in required:
            if field not in self.errors and data.get(field) is None:
                self.add_error(field, "Введите сумму. Для бесплатного посещения укажите 0.")
        return data

    def save_price(self, owner, fk):
        data = self.cleaned_data
        lookup = {fk: owner}
        if not data["basis"]:
            PriceListEntry.objects.filter(**lookup).delete()
            return
        group = data["basis"] == "group"
        PriceListEntry.objects.update_or_create(**lookup, defaults={
            "basis": data["basis"], "group_price": data["group_price"] if group else None,
            "adult_price": None if group else data["adult_price"],
            "child_price": None if group else data["child_price"],
        })


class VariantForm(PricedRow):
    name = forms.CharField(label="Название варианта", max_length=max_length(VisitVariant, "name"))
    description = forms.CharField(label="Описание варианта", required=False, widget=forms.Textarea(attrs={"rows": 2}))
    duration_minutes = forms.IntegerField(label="Длительность, мин", min_value=1, max_value=2147483647)
    at_group = forms.BooleanField(label="На текущем месте группы", required=False)
    is_default = forms.BooleanField(label="Вариант по умолчанию", required=False)
    active = forms.BooleanField(label="Действует", required=False, initial=True)
    start_text = forms.CharField(label="Адрес начала", required=False, max_length=500)
    start_label = forms.CharField(label="Ориентир начала", required=False, max_length=200)
    end_text = forms.CharField(label="Адрес окончания", required=False, max_length=500)
    end_label = forms.CharField(label="Ориентир окончания", required=False, max_length=200)

    def save_places(self, variant):
        for side in ("start", "end"):
            field = f"{side}_place"
            address = self.cleaned_data[f"{side}_text"]
            label = self.cleaned_data[f"{side}_label"]
            old_place = getattr(variant, field)
            if self.cleaned_data["at_group"] or not address:
                place = None
            elif old_place and (address, label) == (old_place.address, old_place.label):
                place = old_place
            else:
                places = Place.objects.filter(address=address, label=label, source="manual")
                place = places.first() or Place.objects.create(address=address, label=label, source="manual")
            setattr(variant, field, place)


class OptionForm(PricedRow):
    name = forms.CharField(label="Название опции", max_length=max_length(OfferOption, "name"))
    extra_minutes = forms.IntegerField(label="Дополнительное время, мин", min_value=0, max_value=2147483647, initial=0)
    active = forms.BooleanField(label="Действует", required=False, initial=True)


MODELS = {"photos": OfferPhoto, "variants": VisitVariant, "options": OfferOption}
ROW_FORMS = {"photos": PhotoForm, "variants": VariantForm, "options": OptionForm}
MODEL_FIELDS = {
    "photos": ("alt", "position", "is_cover"),
    "variants": ("name", "description", "duration_minutes", "at_group", "is_default", "active"),
    "options": ("name", "extra_minutes", "active"),
}


class OwnedRows(BaseFormSet):
    def __init__(self, offer, key, data=None, files=None, child_terms=""):
        self.key, self.offer, self.child_terms = key, offer, child_terms
        rows = getattr(offer, key).all()
        if key != "photos":
            rows = rows.select_related("price")
        if key == "variants":
            rows = rows.select_related("start_place", "end_place")
        self.by_id = {r.pk: r for r in rows}
        initial = [self.row_initial(row) for row in self.by_id.values()]
        super().__init__(initial=initial, data=data, files=files, prefix=key)

    def row_initial(self, row):
        result = {f: getattr(row, f) for f in MODEL_FIELDS[self.key]}
        result["id"] = row.pk
        if self.key != "photos" and (price := getattr(row, "price", None)):
            result.update({k: getattr(price, k) for k in ("basis", "group_price", "adult_price", "child_price")})
        if self.key == "variants":
            for side in ("start", "end"):
                place = getattr(row, f"{side}_place")
                result[f"{side}_text"] = place.address if place else ""
                result[f"{side}_label"] = place.label if place else ""
        return result

    def _construct_form(self, i, **kwargs):
        # A submitted row identifies itself by PK, never by its index in the UI.
        if self.is_bound:
            raw = self.data.get(f"{self.prefix}-{i}-id", "")
            row = self.by_id.get(int(raw)) if raw.isascii() and raw.isdecimal() and len(raw) < 20 else None
            kwargs["initial"] = self.row_initial(row) if row else {}
        form = super()._construct_form(i, **kwargs)
        form.empty_permitted = False
        form.child_terms = self.child_terms
        form.existing = self.by_id.get(form.initial.get("id"))
        if self.key == "photos" and form.existing:
            form.previous_image_url = form.existing.image.url if form.existing.image else ""
        return form

    def clean(self):
        super().clean()
        # Deletion must pass the same ownership check. Also reject stale tabs
        # rather than quietly dropping rows created since the editor was opened.
        ids = [f["id"].value() for f in self.forms if f["id"].value() not in (None, "")]
        if sorted(map(str, ids)) != sorted(map(str, self.by_id)):
            raise ValidationError("Состав строк изменился. Проверьте позицию и обновите страницу.")
        if any(self.errors):
            return
        unique_field = "position" if self.key == "photos" else "name"
        seen = set()
        for form in self.forms:
            if form.cleaned_data.get("DELETE"):
                continue
            value = form.cleaned_data[unique_field]
            if value in seen:
                form.add_error(unique_field, "Такой номер уже занят." if self.key == "photos" else "Название повторяется.")
                raise ValidationError("Укажите разные номера фотографий." if self.key == "photos" else "Названия строк должны различаться.")
            seen.add(value)
        flag = {"photos": "is_cover", "variants": "is_default"}.get(self.key)
        if flag and sum(bool(f.cleaned_data.get(flag)) for f in self.forms if not f.cleaned_data.get("DELETE")) > 1:
            raise ValidationError("Выберите одну обложку." if self.key == "photos" else "Выберите один вариант по умолчанию.")

    def save(self, new_files, old_files):
        # Free occupied unique keys first: swapping A/B must preserve the PKs
        # and work even when the database checks uniqueness after each UPDATE.
        unique = "position" if self.key == "photos" else "name"
        occupied = {getattr(row, unique) for row in self.by_id.values()}
        occupied.update(f.cleaned_data[unique] for f in self.forms if not f.cleaned_data.get("DELETE"))
        next_position = 0
        for form in self.forms:
            row = form.existing
            if not row or (not form.cleaned_data.get("DELETE") and getattr(row, unique) == form.cleaned_data[unique]):
                continue
            if unique == "position":
                while next_position in occupied:
                    next_position += 1
                temp = next_position
            else:
                temp = uuid4().hex
                while temp in occupied:
                    temp = uuid4().hex
            occupied.add(temp)
            MODELS[self.key].objects.filter(pk=row.pk).update(**{unique: temp})
        if self.key in ("photos", "variants"):
            flag = "is_cover" if self.key == "photos" else "is_default"
            getattr(self.offer, self.key).filter(**{flag: True}).update(**{flag: False})
        for form in self.forms:
            data = form.cleaned_data
            row = form.existing
            if data.get("DELETE"):
                if row:
                    if self.key == "photos":
                        old_files.append((row.image.storage, row.image.name))
                    MODELS[self.key].objects.filter(pk=row.pk).delete()
                continue
            row = row or MODELS[self.key](offer=self.offer)
            for field in MODEL_FIELDS[self.key]:
                setattr(row, field, data[field])
            if self.key == "photos" and data.get("image"):
                if row.pk and row.image:
                    old_files.append((row.image.storage, row.image.name))
                upload = data["image"]
                ext = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}[upload.image.format]
                row.image.save(f"photo.{ext}", upload, save=False)
                new_files.append((row.image.storage, row.image.name))
            if self.key == "variants":
                form.save_places(row)
            row.save()
            if self.key != "photos":
                form.save_price(row, "variant" if self.key == "variants" else "option")


FORMSETS = {key: formset_factory(form, formset=OwnedRows, extra=0, can_delete=True,
                                 max_num=200, validate_max=True, absolute_max=200)
            for key, form in ROW_FORMS.items()}


class AvailabilityRuleForm(forms.ModelForm):
    weekdays = forms.MultipleChoiceField(
        label="Дни недели",
        choices=list(zip("0123456", ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"))),
        widget=forms.CheckboxSelectMultiple,
    )

    class Meta:
        model = AvailabilityRule
        fields = ("start_date", "end_date", "endless", "weekdays")
        labels = {"start_date": "С даты", "end_date": "По дату включительно"}
        widgets = {
            "start_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "end_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial["weekdays"] = list(self.instance.weekdays)

    def clean_weekdays(self):
        return "".join(sorted(self.cleaned_data["weekdays"]))

    def clean(self):
        data = super().clean()
        if not data.get("endless") and data.get("end_date") and not data.get("start_date"):
            self.add_error("start_date", "Укажите дату начала.")
        return data


class WorkWindowForm(forms.ModelForm):
    class Meta:
        model = WorkWindow
        fields = ("start", "end", "slots")
        widgets = {
            "start": forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
            "end": forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
        }

    def clean(self):
        data = super().clean()
        if "start" in data and "end" in data and data["start"] >= data["end"]:
            self.add_error("end", "Окончание должно быть позже начала.")
        return data


class WorkWindowFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        rows = [form.cleaned_data for form in self.forms
                if form.cleaned_data and not form.cleaned_data.get("DELETE")]
        if len({row["slots"] for row in rows}) > 1:
            raise ValidationError("Все окна одного правила должны быть одного типа: свободные или слотовые.")
        last_end = None
        for row in sorted(rows, key=lambda row: row["start"]):
            if last_end and row["start"] < last_end:
                raise ValidationError("Окна одного правила не должны пересекаться.")
            last_end = row["end"]


RuleForms = inlineformset_factory(Offer, AvailabilityRule, form=AvailabilityRuleForm,
                                  extra=0, max_num=128, validate_max=True, absolute_max=128)
WindowForms = inlineformset_factory(AvailabilityRule, WorkWindow, form=WorkWindowForm,
                                    formset=WorkWindowFormSet, extra=0, max_num=128,
                                    validate_max=True, absolute_max=128)
