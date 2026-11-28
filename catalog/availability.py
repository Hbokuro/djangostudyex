"""Work in minutes of the local civil day; an interval may end exactly at its boundary."""
from dataclasses import dataclass
from datetime import time, timedelta, date
import re

from django.core.exceptions import ValidationError
from django.utils import timezone


def minutes(value):
    return value.hour * 60 + value.minute


def clock(value):
    return time(value // 60, value % 60)


def generate_slots(start, end, minutes_per_slot):
    if type(minutes_per_slot) is not int or minutes_per_slot <= 0:
        raise ValidationError('Длительность сеанса должна быть целым положительным числом.')
    first, limit = minutes(start), minutes(end)
    if limit <= first:
        raise ValidationError('Окончание окна должно быть позже начала.')
    # Only full intervals fit; leave the final short remainder unused.
    starts = range(first, limit - minutes_per_slot + 1, minutes_per_slot)
    if not starts:
        raise ValidationError('Ни один полный сеанс не помещается в это окно.')
    return [(clock(i), clock(i + minutes_per_slot)) for i in starts]


@dataclass
class Times:
    ranges: list
    slots: list
    reason: str
    windows: list

    def allows(self, start, kind=None):
        if not isinstance(start, str) or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', start):
            return False
        if kind != 'free' and start in self.slots:
            return True
        return kind != 'slot' and any(first <= start <= last for first, last in self.ranges)


def _starts(rule, duration):
    """Produce start ranges *after* fitting the entire visit in a single window."""
    ranges, slots = [], []
    if duration <= 0:
        return ranges, slots
    if rule.mode == 'day':
        if duration <= 1440:
            ranges.append((0, 1440 - duration))
    else:
        for window in rule.windows.all():
            if not window.active:
                continue
            a, b = minutes(window.start), minutes(window.end)
            if rule.mode == 'windows' and a + duration <= b:
                ranges.append((a, b - duration))
            elif rule.mode == 'slots':
                for slot in window.slots.all():
                    s, e = minutes(slot.start), minutes(slot.end)
                    if slot.active and a <= s and s + duration <= e <= b:
                        slots.append(s)
    return ranges, slots


def for_date(offer, day, duration):
    rules = offer.rules.filter(active=True).prefetch_related('windows__slots')
    ranges, slots, windows, matched = [], set(), set(), False
    for rule in rules:
        if ((rule.start_date and day < rule.start_date) or (rule.end_date and day > rule.end_date)
                or day.weekday() not in rule.weekdays):
            continue
        matched = True
        if rule.mode == 'windows':
            windows.update((w.start.strftime('%H:%M'), w.end.strftime('%H:%M'))
                           for w in rule.windows.all() if w.active)
        free, fixed = _starts(rule, duration)
        ranges.extend(free)
        slots.update(fixed)
    merged = []
    for lo, hi in sorted(ranges):
        if merged and lo <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    free_starts = [(clock(a).strftime('%H:%M'), clock(b).strftime('%H:%M')) for a, b in merged]
    # If a fixed start is already selectable as a free start, don't show it twice.
    fixed_starts = [
        clock(s).strftime('%H:%M') for s in sorted(slots)
        if not any(a <= s <= b for a, b in merged)
    ]
    reason = ''
    if not slots and not merged:
        reason = (f'Нет действующего интервала, в который помещается посещение на {duration} мин.'
                  if matched else 'На выбранную дату мероприятие не проводится: проверьте период и день недели.')
    return Times(ranges=free_starts, slots=fixed_starts, reason=reason, windows=sorted(windows))


def has_start(rule, duration):
    """No calendar scan: for a weekly recurrence at most seven candidate dates suffice."""
    first = max(timezone.localdate(), rule.start_date or date.min)
    last = rule.end_date or date.max
    if first > last or not rule.active:
        return False
    if not any((first + timedelta(days=i)).weekday() in rule.weekdays
               for i in range(min(6, (last - first).days) + 1)):
        return False
    return any(_starts(rule, duration))
