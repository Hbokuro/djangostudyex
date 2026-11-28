"""Расчёт одного посещения. Ставки читаются только из каталога."""
from dataclasses import dataclass
from decimal import Decimal
import re


def money(value):
    text = f'{value:,.2f}'.replace(',', ' ').replace('.', ',')
    return (text[:-3] if text.endswith(',00') else text) + ' ₽'


def rate_text(price, *, tile=False):
    if price is None:
        return 'Цена не настроена'
    if price.basis == 'group':
        return 'Бесплатно' if price.group_price == 0 else f'{money(price.group_price)} за группу'
    if price.adult_price == price.child_price:
        return 'Бесплатно' if price.adult_price == 0 else f'{money(price.adult_price)} за человека'
    adult = f'{money(price.adult_price)} за взрослого'
    return adult if tile else f'{adult}, {money(price.child_price)} за ребёнка'


def tile_price(variant):
    return rate_text(getattr(variant, 'price', None), tile=True)


@dataclass
class Line:
    name: str
    rate: str
    amount: Decimal | None


@dataclass
class Quote:
    mode: str
    lines: list[Line]
    total: Decimal | None
    duration: int
    errors: list[str]


def quote(offer, variant, options, counts):
    options = list(options)
    components = [variant, *options]
    if (any(c.offer_id != offer.pk or not c.active for c in components)
            or len({o.pk for o in options}) != len(options)):
        raise ValueError('Выбран недоступный вариант или дополнение.')
    prices = [getattr(c, 'price', None) for c in components]
    # Only selected per-person prices require a headcount (including free ones).
    mode = 'group'
    if any(p and p.basis == 'person' for p in prices):
        mode = 'family' if offer.child_terms.strip() else 'people'
    errors = []
    adults = children = None
    if mode != 'group':
        keys = ['people'] if mode == 'people' else ['adults', 'children']
        values = [str(counts.get(k, '')).strip() for k in keys]
        if not all(re.fullmatch(r'[0-9]{1,10}', v) for v in values):
            errors.append('Укажите число участников целыми неотрицательными числами, включая известные нули.')
        else:
            adults = int(values[0])
            children = int(values[1]) if mode == 'family' else 0
            size = adults + children
            if size < 1:
                errors.append('Для посещения нужен хотя бы один участник.')
            if offer.min_group is not None and size < offer.min_group:
                errors.append(f'Минимальный размер группы: {offer.min_group}.')
            if offer.max_group is not None and size > offer.max_group:
                errors.append(f'Максимальный размер группы: {offer.max_group}.')
    lines = []
    for item, price in zip(components, prices):
        subtotal = None
        if price is None:
            errors.append(f'«{item.name}»: цена не настроена.')
        elif price.basis == 'group':
            subtotal = price.group_price
        elif mode == 'people' and price.adult_price != price.child_price:
            errors.append('Укажите условия участия детей или установите единую цену.')
        elif adults is not None and adults + children > 0:
            subtotal = price.adult_price * adults + price.child_price * children
        lines.append(Line(item.name, rate_text(price), subtotal))
    return Quote(mode, lines, None if errors else sum(line.amount for line in lines),
                 variant.duration_minutes + sum(o.extra_minutes for o in options), errors)
