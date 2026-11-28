(() => {
  // HTMX может повторно выполнить тег script вместе с фрагментом раздела.
  if (window.catalogScheduleMounted) return;
  window.catalogScheduleMounted = true;

  const weekdays = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
  const plans = new WeakMap();
  const select = (el, key) => el.querySelector(`[data-${key}]`);
  const field = (el, name) => el.querySelector(`[data-field="${name}"]`);
  const rows = (el, name) => Array.from(select(el, name).children);
  const inputs = (el, name) => Array.from(el.querySelectorAll(`[data-${name}]`));
  const fresh = kind => ({id: null, active: true, ...(kind === "rule"
    ? {weekdays: [0, 1, 2, 3, 4, 5, 6], start_date: "", end_date: "", windows: []}
    : {start: "", end: "", ...(kind === "window" ? {scheduled: false, slots: []} : {})})});
  const piece = (root, kind) =>
    root.querySelector(`template[data-template="${kind}"]`).content.firstElementChild.cloneNode(true);

  function build(root, kind, row) {
    const el = piece(root, kind);
    if (row.id !== null) el.dataset.pk = row.id;
    field(el, "active").checked = row.active;
    if (kind === "rule") {
      for (const key of ["start_date", "end_date"]) field(el, key).value = row[key];
      weekdays.forEach((day, i) => {
        const label = document.createElement("label"), input = document.createElement("input");
        input.type = "checkbox";
        input.dataset.weekday = i;
        input.checked = row.weekdays.includes(i);
        label.append(input, day);
        field(el, "weekdays").append(label);
      });
      for (const w of row.windows) select(el, "windows").append(build(root, "window", w));
    } else {
      for (const key of ["start", "end"]) field(el, key).value = row[key];
      if (kind === "window") {
        field(el, "scheduled").checked = row.scheduled;
        select(el, "panel").hidden = !row.scheduled;
        for (const s of row.slots) select(el, "slots").append(build(root, "slot", s));
      }
    }
    return el;
  }

  function asRow(el) {
    const row = {id: el.dataset.pk ? Number(el.dataset.pk) : null, active: field(el, "active").checked};
    if (el.dataset.kind === "rule") {
      return {...row, start_date: field(el, "start_date").value, end_date: field(el, "end_date").value,
        weekdays: inputs(el, "weekday").filter(x => x.checked).map(x => Number(x.dataset.weekday)),
        windows: rows(el, "windows").map(asRow)};
    }
    row.start = field(el, "start").value;
    row.end = field(el, "end").value;
    if (el.dataset.kind === "window") {
      row.scheduled = field(el, "scheduled").checked;
      row.slots = rows(el, "slots").map(asRow);
    }
    return row;
  }

  function captions(root) {
    const rules = rows(root, "rules");
    select(root, "empty").hidden = rules.length > 0;
    rules.forEach((r, i) => {
      const windows = rows(r, "windows");
      const timed = windows.filter(w => field(w, "scheduled").checked).length;
      const title = !windows.length ? "без часов" : !timed ? "свободные окна" :
        timed === windows.length ? "сеансы" : "свободные окна и сеансы";
      select(r, "caption").textContent = `Правило ${i + 1}: ${title}`;
      windows.forEach((w, j) => {
        select(w, "caption").textContent = `Окно ${j + 1}`;
        const slots = rows(w, "slots");
        select(w, "no-slots").hidden = slots.length > 0;
        slots.forEach((s, k) => { select(s, "caption").textContent = `Сеанс ${k + 1}`; });
      });
    });
  }

  function sync(root, notify = false) {
    const hidden = select(root, "tree");
    hidden.value = JSON.stringify(rows(root, "rules").map(asRow));
    if (notify) hidden.dispatchEvent(new Event("change", {bubbles: true}));
  }

  function highlight(root) {
    const errors = select(root, "paths");
    if (!errors) return;
    JSON.parse(errors.dataset.paths).forEach((path, i) => {
      const parts = path.split(".");
      let el = root;
      for (const key of ["rules", "windows", "slots"]) {
        if (!/^\d+$/.test(parts[0])) break;
        el = rows(el, key)[Number(parts.shift())];
        if (!el) return;
      }
      if (parts[0]) el = field(el, parts[0]) || el;
      el.setAttribute("aria-invalid", "true");
      const previous = el.getAttribute("aria-describedby");
      el.setAttribute("aria-describedby", [previous, errors.children[i].id].filter(Boolean).join(" "));
    });
  }

  function mount() {
    document.querySelectorAll("[data-schedule-editor]:not([data-ready])").forEach(root => {
      root.dataset.ready = "true";
      try {
        const rules = JSON.parse(select(root, "tree").value);
        for (const r of rules) select(root, "rules").append(build(root, "rule", r));
        captions(root);
        highlight(root);
      } catch {
        select(root, "empty").hidden = false;
        select(root, "empty").textContent = "График не прочитан. Откройте редактор заново.";
        root.querySelectorAll("button, [data-field], [data-weekday]").forEach(el => { el.disabled = true; });
      }
    });
  }

  function clearPlan(w) {
    if (!w) return;
    plans.delete(w);
    select(w, "confirm")?.remove();
    select(w, "message").textContent = "";
  }

  const keyOf = row => `${row.start}–${row.end}`;
  const titleOf = row => `${row.start || "…"}–${row.end || "…"}${row.active ? "" : " (отключён)"}`;

  function replaceSlots(root, w, next) {
    clearPlan(w);
    select(w, "slots").replaceChildren(...next.map(s => build(root, "slot", s)));
    captions(root);
    sync(root, true);
    select(w, "message").textContent = `Сеансов в окне: ${next.length}.`;
  }

  async function generate(root, w, button) {
    clearPlan(w);
    const before = JSON.stringify(asRow(w)), minutes = select(w, "minutes").value;
    const message = select(w, "message");
    button.disabled = true;
    try {
      if (!root.dataset.generateUrl) throw new Error("Генератор не подключён. Добавьте сеансы вручную.");
      const response = await fetch(root.dataset.generateUrl, {
        method: "POST", credentials: "same-origin",
        headers: {"X-CSRFToken": root.closest("form").elements.csrfmiddlewaretoken.value},
        body: new URLSearchParams({start: field(w, "start").value, end: field(w, "end").value, minutes})
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Не удалось заполнить окно.");
      if (!w.isConnected || JSON.stringify(asRow(w)) !== before || select(w, "minutes").value !== minutes) {
        message.textContent = "Окно изменилось. Нажмите «Заполнить окно» ещё раз.";
        return;
      }
      const prior = rows(w, "slots").map(asRow);
      const available = new Map(prior.map(s => [keyOf(s), s]));
      const added = [];
      const next = data.slots.map(([start, end]) => {
        const slot = {...fresh("slot"), start, end};
        const matched = available.get(keyOf(slot));
        if (matched) { available.delete(keyOf(slot)); return matched; }
        added.push(slot);
        return slot;
      });
      const kept = new Set(next);
      const removed = prior.filter(s => !kept.has(s));
      if (!added.length && !removed.length) {
        message.textContent = "Такие интервалы уже заполнены.";
      } else if (prior.length || w.dataset.manual === "true") {
        const panel = piece(root, "confirm");
        select(panel, "old").textContent = removed.map(titleOf).join(", ") || "нет";
        select(panel, "new").textContent = added.map(titleOf).join(", ") || "нет новых интервалов";
        message.after(panel);
        plans.set(w, next);
        panel.querySelector('[data-action="cancel"]').focus();
      } else {
        replaceSlots(root, w, next);
      }
    } catch (error) {
      message.textContent = error instanceof SyntaxError || error instanceof TypeError
        ? "Генератор недоступен. Введённые интервалы сохранены в форме." : error.message;
    } finally {
      button.disabled = false;
    }
  }

  function edited(event) {
    const el = event.target, root = el.closest("[data-schedule-editor]");
    if (!root || !el.matches("input[data-field], [data-weekday], [data-minutes]")) return;
    const w = el.closest('[data-kind="window"]');
    if (el.closest('[data-kind="slot"]')) w.dataset.manual = "true";
    clearPlan(w);
    if (el.matches("[data-minutes]")) return;
    if (el.matches('[data-field="scheduled"]')) {
      // Один клик отправляет и input, и change. Обработаем смену типа один раз.
      if (event.type !== "change") return;
      if (!el.checked && rows(w, "slots").length) {
        if (!window.confirm("Перевести окно в свободное и удалить его сеансы при сохранении?")) {
          el.checked = true;
          return;
        }
        select(w, "slots").replaceChildren();
      }
      select(w, "panel").hidden = !el.checked;
      captions(root);
    }
    sync(root);
  }
  document.addEventListener("input", edited);
  document.addEventListener("change", edited);
  document.addEventListener("click", event => {
    const b = event.target.closest("button[data-action]"), root = b?.closest("[data-schedule-editor]");
    if (!root) return;
    const node = b.closest("[data-kind]"), w = b.closest('[data-kind="window"]');
    const action = b.dataset.action;
    if (action === "generate") { generate(root, w, b); return; }
    if (action === "cancel" || action === "apply") {
      const next = plans.get(w);
      if (action === "apply" && next) replaceSlots(root, w, next);
      else clearPlan(w);
      w.querySelector('[data-action="generate"]').focus();
      return;
    }
    clearPlan(w);
    if (action === "remove") {
      if (node.dataset.kind === "slot") w.dataset.manual = "true";
      const target = node.parentElement;
      node.remove();
      target.parentElement.querySelector(`button[data-action^="add-"]`)?.focus();
    } else if (["add-rule", "add-window", "add-slot"].includes(action)) {
      const kind = action.slice(4);
      if (kind === "slot") w.dataset.manual = "true";
      const item = build(root, kind, fresh(kind));
      select(node || root, `${kind}s`).append(item);
      item.querySelector("input").focus();
    } else return;
    captions(root);
    sync(root, true);
  });

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mount);
  else mount();
  document.addEventListener("htmx:load", mount);
})();
