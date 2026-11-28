from uuid import uuid4

from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q


def full_week():
    return list(range(7))


def photo_path(instance, filename):
    # Never expose the user-supplied file name as a local media URL.
    ext = filename.rsplit('.', 1)[-1].lower()
    ext = ext if ext in {'jpg', 'jpeg', 'png', 'webp'} else 'jpg'
    return f'catalog/{instance.offer_id}/{uuid4().hex}.{ext}'


class Category(models.Model):
    name = models.CharField('Категория', max_length=120, unique=True)

    def __str__(self):
        return self.name


class Offer(models.Model):
    category = models.ForeignKey(Category, verbose_name='Категория', on_delete=models.PROTECT,
                                 null=True, blank=True, related_name='offers')
    title = models.CharField('Название', max_length=200, blank=True)
    summary = models.TextField('Анонс', blank=True)
    description = models.TextField('Полное описание', blank=True)
    status = models.CharField('Статус', max_length=10, default='draft', db_index=True,
                              choices=[('draft', 'Черновик'), ('published', 'Опубликовано')])
    min_age = models.PositiveSmallIntegerField('Минимальный возраст', blank=True, null=True)
    child_terms = models.TextField('Условия участия детей', blank=True)
    min_group = models.PositiveIntegerField('Минимум участников', blank=True, null=True)
    max_group = models.PositiveIntegerField('Максимум участников', blank=True, null=True)
    updated_at = models.DateTimeField('Последнее изменение', auto_now=True)
    demo_key = models.SlugField(unique=True, null=True, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(min_group__lte=F('max_group')), name='offer_group_bounds'),
            models.CheckConstraint(condition=Q(status__in=['draft', 'published']), name='offer_known_status'),
        ]

    def __str__(self):
        return self.title or f'Черновик №{self.pk}'


class OfferPhoto(models.Model):
    offer = models.ForeignKey(Offer, on_delete=models.CASCADE, related_name='photos')
    image = models.ImageField('Фотография', upload_to=photo_path)
    alt = models.CharField('Описание фотографии', max_length=300, blank=True)
    position = models.PositiveIntegerField('Порядок', default=0)
    is_cover = models.BooleanField('Обложка', default=False)

    class Meta:
        ordering = ['position', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['offer'], condition=Q(is_cover=True), name='offer_single_cover'),
            models.UniqueConstraint(fields=['offer', 'position'], name='offer_photo_position'),
        ]


class Place(models.Model):
    label = models.CharField('Подпись-ориентир', max_length=200, blank=True)
    settlement = models.CharField('Населённый пункт', max_length=250)
    address = models.CharField('Проверенный адрес', max_length=500)
    source = models.CharField('Источник адреса', max_length=32, blank=True)
    gar_id = models.CharField('Идентификатор ГАР', max_length=64, blank=True)
    latitude = models.DecimalField('Широта', max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField('Долгота', max_digits=9, decimal_places=6, null=True, blank=True)

    def __str__(self):
        return f'{self.address} · {self.label}' if self.label else self.address


class VisitVariant(models.Model):
    offer = models.ForeignKey(Offer, on_delete=models.CASCADE, related_name='variants')
    name = models.CharField('Название варианта', max_length=160)
    description = models.TextField('Описание варианта', blank=True)
    duration_minutes = models.PositiveIntegerField('Длительность, мин', validators=[MinValueValidator(1)])
    at_group = models.BooleanField('На текущем месте группы', default=False)
    start_place = models.ForeignKey(Place, verbose_name='Начало', null=True, blank=True,
                                    on_delete=models.PROTECT, related_name='departures')
    end_place = models.ForeignKey(Place, verbose_name='Окончание', null=True, blank=True,
                                  on_delete=models.PROTECT, related_name='arrivals')
    is_default = models.BooleanField('По умолчанию', default=False)
    active = models.BooleanField('Действует', default=True)

    class Meta:
        ordering = ['pk']
        constraints = [
            models.CheckConstraint(condition=Q(duration_minutes__gt=0), name='variant_positive_duration'),
            models.UniqueConstraint(fields=['offer', 'name'], name='variant_name_per_offer'),
            models.UniqueConstraint(fields=['offer'], condition=Q(is_default=True, active=True),
                                    name='offer_one_active_default'),
        ]

    def __str__(self):
        return self.name


class OfferOption(models.Model):
    offer = models.ForeignKey(Offer, on_delete=models.CASCADE, related_name='options')
    name = models.CharField('Название опции', max_length=160)
    extra_minutes = models.PositiveIntegerField('Дополнительное время, мин', default=0)
    active = models.BooleanField('Действует', default=True)

    class Meta:
        ordering = ['pk']
        constraints = [models.UniqueConstraint(fields=['offer', 'name'], name='option_name_per_offer')]

    def __str__(self):
        return self.name


def amount(label):
    return models.DecimalField(label, max_digits=10, decimal_places=2, null=True, blank=True,
                               validators=[MinValueValidator(0)])


class PriceListEntry(models.Model):
    variant = models.OneToOneField(VisitVariant, null=True, blank=True, on_delete=models.CASCADE,
                                   related_name='price')
    option = models.OneToOneField(OfferOption, null=True, blank=True, on_delete=models.CASCADE,
                                  related_name='price')
    basis = models.CharField('Основание расчёта', max_length=8,
                             choices=[('group', 'За группу'), ('person', 'За участника')])
    group_price = amount('За группу, ₽')
    adult_price = amount('За взрослого, ₽')
    child_price = amount('За ребёнка, ₽')

    class Meta:
        constraints = [
            models.CheckConstraint(condition=(Q(variant__isnull=False, option__isnull=True) |
                                              Q(variant__isnull=True, option__isnull=False)),
                                   name='price_exactly_one_owner'),
            models.CheckConstraint(condition=(
                Q(basis='group', group_price__isnull=False, group_price__gte=0,
                  adult_price__isnull=True, child_price__isnull=True) |
                Q(basis='person', group_price__isnull=True, adult_price__isnull=False,
                  child_price__isnull=False, adult_price__gte=0, child_price__gte=0)),
                name='price_matching_amounts'),
        ]


class AvailabilityRule(models.Model):
    offer = models.ForeignKey(Offer, on_delete=models.CASCADE, related_name='rules')
    start_date = models.DateField('С', blank=True, null=True)
    end_date = models.DateField('По', blank=True, null=True)
    weekdays = models.JSONField('Дни недели', default=full_week)
    mode = models.CharField('Способ назначения времени', max_length=10, default='day',
                            choices=[('day', 'Без часов'), ('windows', 'Свободные окна'), ('slots', 'Сеансы')])
    active = models.BooleanField('Действует', default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(start_date__lte=F('end_date')), name='rule_date_order'),
            models.CheckConstraint(condition=Q(mode__in=['day', 'windows', 'slots']), name='rule_known_mode'),
        ]


class OpeningWindow(models.Model):
    rule = models.ForeignKey(AvailabilityRule, on_delete=models.CASCADE, related_name='windows')
    start = models.TimeField('Начало окна')
    end = models.TimeField('Конец окна')
    active = models.BooleanField('Действует', default=True)

    class Meta:
        ordering = ['start', 'pk']
        constraints = [
            models.CheckConstraint(condition=Q(end__gt=F('start')), name='window_time_order'),
            models.UniqueConstraint(fields=['rule', 'start'], condition=Q(active=True), name='window_unique_start'),
        ]


class VisitSlot(models.Model):
    window = models.ForeignKey(OpeningWindow, on_delete=models.CASCADE, related_name='slots')
    start = models.TimeField('Начало сеанса')
    end = models.TimeField('Конец сеанса')
    active = models.BooleanField('Действует', default=True)

    class Meta:
        ordering = ['start', 'pk']
        constraints = [
            models.CheckConstraint(condition=Q(end__gt=F('start')), name='slot_time_order'),
            models.UniqueConstraint(fields=['window', 'start'], condition=Q(active=True), name='slot_unique_start'),
        ]
