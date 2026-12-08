"""Расчёт доступного начала в пределах местного дня."""
import re
from dataclasses import dataclass
from datetime import date, time, timedelta

from django.utils import timezone


def minutes(value):
    return value.hour * 60 + value.minute


def hhmm(value):
    return time(value // 60, value % 60).strftime('%H:%M')


def date_bounds(rule):
    if rule.endless:
        return date.min, date.max
    return rule.start_date or date.min, rule.end_date or date.max


def matching_rules(offer, day):
    result = []
    for rule in offer.rules.prefetch_related('windows'):
        first, last = date_bounds(rule)
        if first <= day <= last and str(day.weekday()) in rule.weekdays:
            result.append(rule)
    return result


def slot_starts(window, variant_duration):
    first, last = minutes(window.start), minutes(window.end)
    return range(first, last - variant_duration + 1, variant_duration)


def starts(rule, variant_duration, duration):
    ranges, slots = [], []
    windows = list(rule.windows.all())
    if not windows and duration <= 1440:
        ranges.append((0, 1440 - duration))
    for window in windows:
        if window.slots:
            slots.extend(slot_starts(window, variant_duration))
        else:
            first, last = minutes(window.start), minutes(window.end)
            if first + duration <= last:
                ranges.append((first, last - duration))
    return ranges, slots


@dataclass
class Times:
    ranges: list
    slots: list
    reason: str
    windows: list

    def allows_free_start(self, start):
        return bool(re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', start)) and any(
            first <= start <= last for first, last in self.ranges
        )


def for_date(rules, variant_duration, duration):
    ranges, slots, windows = [], set(), set()
    for rule in rules:
        free, fixed = starts(rule, variant_duration, duration)
        ranges.extend(free)
        slots.update(fixed)
        windows.update((hhmm(minutes(w.start)), hhmm(minutes(w.end))) for w in rule.windows.all())

    merged = []
    for lo, hi in sorted(ranges):
        if merged and lo <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    reason = ''
    if not rules:
        reason = 'На выбранную дату мероприятие не проводится: проверьте период и день недели.'
    elif not slots and not merged:
        reason = f'Нет интервала, в который помещается посещение на {duration} мин.'
    return Times(
        ranges=[(hhmm(a), hhmm(b)) for a, b in merged],
        slots=[hhmm(start) for start in sorted(slots)],
        reason=reason,
        windows=sorted(windows),
    )


def has_start(rule, duration):
    first, last = date_bounds(rule)
    first = max(timezone.localdate(), first)
    # У еженедельного правила достаточно проверить не более семи дней.
    for offset in range(min(7, (last - first).days + 1)):
        if str((first + timedelta(days=offset)).weekday()) in rule.weekdays:
            return any(starts(rule, duration, duration))
    return False
