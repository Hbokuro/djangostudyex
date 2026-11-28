"""Редактор дерева «правило → окно → сеанс» внутри общей формы карточки."""

import hashlib
import json
import re
from collections import defaultdict
from datetime import date, time

from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.views.decorators.http import require_POST

from .availability import generate_slots
from .models import AvailabilityRule, OpeningWindow, VisitSlot


CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]\Z")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")


@require_POST
def schedule_generate(request):
    """Предпросмотр нарезки; на этом запросе ничего не пишется в БД."""
    start, end = request.POST.get("start", ""), request.POST.get("end", "")
    minutes = request.POST.get("minutes", "")
    if not CLOCK.fullmatch(start) or not CLOCK.fullmatch(end):
        return JsonResponse({"error": "Укажите начало и окончание окна."}, status=400)
    if not re.fullmatch(r"[0-9]{1,4}", minutes) or not 0 < int(minutes) < 1440:
        return JsonResponse({"error": "Укажите целую длительность от 1 до 1439 минут."}, status=400)
    try:
        pairs = generate_slots(time.fromisoformat(start), time.fromisoformat(end), int(minutes))
    except ValidationError as exc:
        return JsonResponse({"error": " ".join(exc.messages)}, status=400)
    return JsonResponse({"slots": [[a.strftime("%H:%M"), b.strftime("%H:%M")] for a, b in pairs]})


def _dump(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _times(row):
    return {"id": row.pk, "active": row.active, "start": row.start.strftime("%H:%M"),
            "end": row.end.strftime("%H:%M")}


class ScheduleSection:
    template_name = "catalog/schedule_editor.html"

    def __init__(self, offer, data=None, prefix="schedule"):
        self.offer, self.data, self.prefix = offer, data, prefix
        self.errors = []
        self._paths = []
        self._checked = False
        self._objects = {"rule": {}, "window": {}, "slot": {}}
        tree = []
        rules = offer.rules.prefetch_related("windows__slots").order_by("pk") if offer.pk else ()
        for rule in rules:
            self._objects["rule"][rule.pk] = rule
            windows = []
            for w in sorted(rule.windows.all(), key=lambda x: (x.start, x.pk)):
                self._objects["window"][w.pk] = w
                slots = sorted(w.slots.all(), key=lambda x: (x.start, x.pk))
                self._objects["slot"].update((s.pk, s) for s in slots)
                windows.append({**_times(w), "scheduled": rule.mode == "slots",
                                "slots": [_times(s) for s in slots]})
            tree.append({"id": rule.pk, "active": rule.active, "weekdays": rule.weekdays,
                         "start_date": rule.start_date.isoformat() if rule.start_date else "",
                         "end_date": rule.end_date.isoformat() if rule.end_date else "",
                         "windows": windows})
        self.payload = _dump(tree)
        self._version = hashlib.sha256(f"{offer.pk}:{self.payload}".encode()).hexdigest()
        self.version = self._version
        if data is not None:
            self.version = data.get(f"{prefix}-version", "")
            self.payload = data.get(f"{prefix}-tree", "")

    @property
    def paths_json(self):
        return _dump(self._paths)

    def _error(self, path, message):
        parts = path.split(".")
        labels = [f"{name} {int(i) + 1}" for name, i in
                  zip(("Правило", "окно", "сеанс"), (p for p in parts if p.isdecimal()))]
        self._paths.append(path)
        self.errors.append((" → ".join(labels) + ": " if labels else "") + message)

    def _node(self, obj, path, kind, parent_id, seen):
        fields = {
            "rule": {"start_date", "end_date", "weekdays", "windows"},
            "window": {"start", "end", "scheduled", "slots"},
            "slot": {"start", "end"},
        }[kind] | {"id", "active"}
        if not isinstance(obj, dict) or set(obj) != fields:
            self._error(path, "Неполная или неизвестная структура строки.")
            return False
        pk = obj["id"]
        if pk is not None:
            stored = self._objects[kind].get(pk) if type(pk) is int else None
            parent_attr = {"rule": "offer_id", "window": "rule_id", "slot": "window_id"}[kind]
            if stored is None or getattr(stored, parent_attr) != parent_id or pk in seen[kind]:
                self._error(path, "Строка повторяется или не принадлежит этому родителю.")
                return False
            seen[kind].add(pk)
        if type(obj["active"]) is not bool:
            self._error(path + ".active", "Проверьте признак активности.")
        return True

    def _rows(self, value, path, limit):
        if not isinstance(value, list) or len(value) > limit:
            self._error(path, f"Нужен список, не более {limit} строк.")
            return []
        return value

    def _interval(self, row, path):
        for field in ("start", "end"):
            raw = row[field]
            if not isinstance(raw, str) or not CLOCK.fullmatch(raw):
                self._error(path + "." + field, "Укажите время в формате ЧЧ:ММ.")
                return False
            row[field] = time.fromisoformat(raw)
        if row["start"] >= row["end"]:
            self._error(path + ".end", "Окончание должно быть позже начала в тот же день.")
            return False
        return True

    def _check_disjoint(self, intervals):
        latest = None
        for start, end, path in sorted(intervals):
            if latest is not None and start < latest:
                self._error(path + ".start", "Интервал пересекается с другим интервалом.")
            latest = end if latest is None else max(latest, end)

    def _rule(self, rule, rp, seen):
        if not self._node(rule, rp, "rule", self.offer.pk, seen):
            return
        for name in ("start_date", "end_date"):
            raw = rule[name]
            try:
                if raw == "":
                    rule[name] = None
                elif isinstance(raw, str) and DATE.fullmatch(raw):
                    rule[name] = date.fromisoformat(raw)
                else:
                    raise ValueError
            except ValueError:
                self._error(rp + "." + name, "Укажите корректную календарную дату.")
                rule[name] = None
        if rule["start_date"] and rule["end_date"] and rule["end_date"] < rule["start_date"]:
            self._error(rp + ".end_date", "Конец периода не может быть раньше его начала.")
        days = rule["weekdays"]
        if (not isinstance(days, list) or not 1 <= len(days) <= 7
                or not all(type(d) is int and 0 <= d <= 6 for d in days)
                or len(set(days)) != len(days)):
            self._error(rp + ".weekdays", "Выберите от одного до семи разных дней недели.")
        window_intervals = []
        for j, w in enumerate(self._rows(rule["windows"], rp, 128)):
            wp = f"{rp}.{j}"
            if not self._node(w, wp, "window", rule["id"], seen):
                continue
            window_ok = self._interval(w, wp)
            if window_ok:
                window_intervals.append((w["start"], w["end"], wp))
            if type(w["scheduled"]) is not bool:
                self._error(wp + ".scheduled", "Проверьте флажок «Сеансы».")
            if not w["scheduled"] and w["slots"]:
                self._error(wp + ".scheduled", "В свободном окне не должно быть сеансов.")
            slot_intervals = []
            for k, slot in enumerate(self._rows(w["slots"], wp, 1440)):
                sp = f"{wp}.{k}"
                if self._node(slot, sp, "slot", w["id"], seen) and self._interval(slot, sp):
                    slot_intervals.append((slot["start"], slot["end"], sp))
                    if window_ok and not w["start"] <= slot["start"] < slot["end"] <= w["end"]:
                        self._error(sp + ".start", "Сеанс должен целиком помещаться в окно.")
            self._check_disjoint(slot_intervals)
        self._check_disjoint(window_intervals)

    def is_valid(self):
        if self.data is None:
            return False
        if self._checked:
            return not self.errors
        self._checked = True
        if self.version != self._version:
            self._error("", "Версия графика не совпадает. Откройте актуальную карточку в новой вкладке.")
        try:
            self._tree = json.loads(self.payload)
        except (TypeError, ValueError, RecursionError):
            self._error("", "Не удалось прочитать график. Обновите страницу редактора.")
            return False
        seen = defaultdict(set)
        for i, rule in enumerate(self._rows(self._tree, "", 128)):
            self._rule(rule, str(i), seen)
        return not self.errors

    def save(self):
        """Вызывается менеджером внутри общей transaction.atomic() после валидации."""
        if not self.is_valid():
            raise ValueError("Нельзя сохранить непроверенный график.")
        # При обмене стартами SQLite проверяет partial UNIQUE уже на первом
        # UPDATE. Освобождаем активные ключи до записи итогового дерева.
        for model, kind in ((OpeningWindow, "window"), (VisitSlot, "slot")):
            if self._objects[kind]:
                model.objects.filter(pk__in=self._objects[kind], active=True).update(active=False)
        kept_rules, kept_windows, kept_slots = set(), set(), set()
        for row in self._tree:
            groups = defaultdict(list)
            for w in row["windows"]:
                groups["slots" if w["scheduled"] else "windows"].append(w)
            if not groups:
                groups["day"] = []
            original = self._objects["rule"].get(row["id"])
            # При разделении окон сохраняем PK исходного правила за его прежним режимом.
            keep_mode = original.mode if original and original.mode in groups else next(iter(groups))
            for mode, windows in groups.items():
                rule = original if original and mode == keep_mode else AvailabilityRule(offer=self.offer)
                rule.start_date, rule.end_date = row["start_date"], row["end_date"]
                rule.weekdays, rule.active, rule.mode = sorted(row["weekdays"]), row["active"], mode
                rule.save()
                kept_rules.add(rule.pk)
                for w in windows:
                    window = self._objects["window"].get(w["id"]) or OpeningWindow()
                    window.rule, window.start, window.end, window.active = rule, w["start"], w["end"], w["active"]
                    window.save()
                    kept_windows.add(window.pk)
                    for s in w["slots"]:
                        slot = self._objects["slot"].get(s["id"]) or VisitSlot()
                        slot.window, slot.start, slot.end, slot.active = window, s["start"], s["end"], s["active"]
                        slot.save()
                        kept_slots.add(slot.pk)
        # Перенесённые в новое правило окна уже перепривязаны — каскад их не удалит.
        for model, kind, kept in ((VisitSlot, "slot", kept_slots), (OpeningWindow, "window", kept_windows),
                                  (AvailabilityRule, "rule", kept_rules)):
            removed = self._objects[kind].keys() - kept
            if removed:
                model.objects.filter(pk__in=removed).delete()
