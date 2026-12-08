"""Проверки готовности сохранённой карточки к публикации."""
from .availability import has_start


def price_errors(label, items, child_terms, require_price):
    errors = []
    for item in items:
        price = getattr(item, 'price', None)
        if not price and require_price:
            errors.append(f'{label}: у «{item.name}» не настроена цена.')
        elif price and price.basis == 'person' and price.adult_price != price.child_price and not child_terms:
            errors.append(f'{label}: для «{item.name}» укажите условия участия детей или единую цену.')
    return errors


def publication_errors(offer, sections=None):
    if sections is None:
        sections = ('basic', 'photos', 'variants', 'options', 'schedule')
    errors = []
    child_terms = offer.child_terms.strip()
    if 'basic' in sections:
        if not offer.category_id:
            errors.append('Основное: выберите категорию.')
        if not all(value.strip() for value in (offer.title, offer.summary, offer.description)):
            errors.append('Основное: заполните название, анонс и полное описание.')

    if 'photos' in sections:
        photos = list(offer.photos.all())
        if len(photos) < 2 or sum(p.is_cover for p in photos) != 1 or not all(p.alt.strip() and p.image for p in photos):
            errors.append('Галерея: нужны минимум две фотографии с описаниями и ровно одна обложка.')

    variants = []
    if {'basic', 'variants', 'schedule'}.intersection(sections):
        variants = list(offer.variants.filter(active=True).select_related('price', 'start_place', 'end_place'))
    if 'variants' in sections:
        if not any(variant.is_default for variant in variants):
            errors.append('Варианты: назначьте действующий вариант по умолчанию.')
        for variant in variants:
            if not variant.at_group and not all(p and p.address.strip() for p in (variant.start_place, variant.end_place)):
                errors.append(f'Варианты: введите адреса начала и окончания для «{variant.name}».')

    if 'variants' in sections or 'basic' in sections:
        errors.extend(price_errors('Варианты', variants, child_terms, 'variants' in sections))
    if 'options' in sections or 'basic' in sections:
        options = offer.options.filter(active=True).select_related('price')
        errors.extend(price_errors('Опции', options, child_terms, 'options' in sections))

    if 'variants' in sections or 'schedule' in sections:
        default = next((variant for variant in variants if variant.is_default), None)
        rules = offer.rules.prefetch_related('windows')
        if not default or not any(has_start(rule, default.duration_minutes) for rule in rules):
            errors.append('График: нет допустимого старта для варианта по умолчанию сегодня или в будущем.')
    return errors
