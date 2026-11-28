"""Validate the complete saved (or transaction-local) card before it becomes public."""
from .availability import has_start


def publication_errors(offer):
    errors = []
    if not offer.category_id:
        errors.append('Основное: выберите категорию.')
    if not all(v.strip() for v in [offer.title, offer.summary, offer.description]):
        errors.append('Основное: заполните название, анонс и полное описание.')
    photos = list(offer.photos.all())
    if len(photos) < 2 or sum(p.is_cover for p in photos) != 1 or not all(p.alt.strip() and p.image for p in photos):
        errors.append('Галерея: нужны минимум две фотографии с описаниями и ровно одна обложка.')
    variants = list(offer.variants.filter(active=True).select_related('price', 'start_place', 'end_place'))
    defaults = [v for v in variants if v.is_default]
    if len(defaults) != 1:
        errors.append('Варианты: назначьте ровно один действующий вариант по умолчанию.')
    for v in variants:
        if v.at_group and (v.start_place_id or v.end_place_id):
            errors.append(f'Варианты: у «{v.name}» на месте группы не должно быть фиксированных точек.')
        elif not v.at_group and not all(p and p.address.strip() for p in [v.start_place, v.end_place]):
            errors.append(f'Варианты: выберите адреса начала и окончания для «{v.name}».')
    for name, items in [('Варианты', variants), ('Опции', offer.options.filter(active=True).select_related('price'))]:
        for item in items:
            p = getattr(item, 'price', None)
            if not p:
                errors.append(f'{name}: у «{item.name}» не настроена цена.')
            elif p.basis == 'person' and p.adult_price != p.child_price and not offer.child_terms.strip():
                errors.append(f'{name} / «{item.name}»: Укажите условия участия детей или установите единую цену.')
    rules = list(offer.rules.prefetch_related('windows__slots'))
    can_start = False
    for rule in rules:
        week = rule.weekdays
        if (not isinstance(week, list) or not week
                or any(type(d) is not int or d not in range(7) for d in week) or len(set(week)) != len(week)):
            errors.append('График: выберите дни недели для каждого правила.')
            continue
        windows = list(rule.windows.all())
        if (rule.mode == 'day') == bool(windows):
            errors.append('График: способ назначения времени не соответствует списку окон.')
        previous_end = None
        for window in windows:
            if window.active:
                if previous_end and window.start < previous_end:
                    errors.append('График: действующие окна внутри правила не должны пересекаться.')
                previous_end = window.end
            previous_slot = None
            for slot in window.slots.all():
                if rule.mode != 'slots' or slot.start < window.start or slot.end > window.end:
                    errors.append('График: сеанс должен целиком лежать в сеансовом окне.')
                if slot.active:
                    if previous_slot and slot.start < previous_slot:
                        errors.append('График: действующие сеансы не должны пересекаться.')
                    previous_slot = slot.end
        if defaults and has_start(rule, defaults[0].duration_minutes):
            can_start = True
    if not can_start:
        errors.append('График: нет допустимого старта для варианта по умолчанию сегодня или в будущем.')
    return list(dict.fromkeys(errors))
