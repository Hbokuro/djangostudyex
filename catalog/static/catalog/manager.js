(() => {
  const one = (root, sel) => root.querySelector(sel);
  const rows = () => document.querySelectorAll(".mgr-row");
  const dirty = new Set();
  function note(section) {
    if (section) dirty.add(section.dataset.section);
    const note = one(document, "[data-unsaved]");
    if (note) note.textContent = dirty.size
      ? "Есть несохранённые изменения. Сохраните их перед предпросмотром."
      : "Все текущие изменения сохранены.";
  }
  function field(row, name) { return one(row, `[name$="-${name}"]`); }
  function styleRow(row) {
    const removing = ["on", "true", "1"].includes(field(row, "DELETE").value.toLowerCase());
    one(row, "[data-row-body]").hidden = removing;
    one(row, "[data-remove]").textContent = removing ? "Отменить удаление строки" : "Убрать строку";
    const places = one(row, "[data-places]");
    if (places) places.hidden = field(row, "at_group").checked;
    const basis = field(row, "basis");
    if (!basis) return;
    const terms = one(document, '[name="basic-child_terms"]').value.trim();
    const adult = field(row, "adult_price"), child = field(row, "child_price");
    const different = child.value !== "" && (adult.value === "" || Number(child.value) !== Number(adult.value));
    const split = !!terms || different;
    for (const [name, show] of [
      ["group", basis.value === "group"], ["adult", basis.value === "person"],
      ["child", basis.value === "person" && split]
    ]) {
      const wrapper = one(row, `[data-field="${name}"]`);
      wrapper.hidden = !show;
      one(wrapper, "input").disabled = !show;
    }
    one(row, '[data-field="adult"] label').textContent = split ? "За взрослого, ₽" : "За человека, ₽";
  }
  document.addEventListener("input", event => {
    const target = event.target, section = target.closest("[data-section]");
    if (!section) return;
    note(section);
    if (target.name === "basic-child_terms") rows().forEach(styleRow);
    const row = target.closest(".mgr-row");
    if (row) {
      if (target.name.endsWith("-adult_price") && field(row, "child_price").disabled && field(row, "basis").value === "person") {
        field(row, "child_price").value = target.value;
      }
      if (target.checked && (target.name.endsWith("-is_default") || target.name.endsWith("-is_cover"))) {
        const suffix = target.name.substring(target.name.lastIndexOf("-"));
        section.querySelectorAll(`input[name$="${suffix}"]`).forEach(other => { if (other !== target) other.checked = false; });
      }
      styleRow(row);
    }
  });
  document.addEventListener("click", event => {
    const button = event.target.closest("[data-remove]");
    if (button) {
      const row = button.closest(".mgr-row"), input = field(row, "DELETE");
      input.value = one(row, "[data-row-body]").hidden ? "" : "on";
      styleRow(row);
      note(row.closest("[data-section]"));
    }
    if (event.target.closest("[data-schedule-editor] button")) note(event.target.closest("[data-section]"));
  });
  document.addEventListener("submit", event => {
    if (dirty.size && event.target.matches("[data-status-form]") &&
        !confirm("Будет изменён статус сохранённой карточки. Несохранённые правки пропадут. Продолжить?")) {
      event.preventDefault();
    }
  });
  // htmx collects the enclosing multipart form for POST. Send only the
  // requested section (including its files) and the CSRF token.
  document.addEventListener("htmx:configRequest", ({detail}) => {
    const section = detail.elt.dataset.save;
    if (!section) return;
    for (const name of Array.from(detail.formData.keys())) {
      if (!name.startsWith(section + "-") && name !== "action" && name !== "csrfmiddlewaretoken")
        detail.formData.delete(name);
    }
  });
  // Browser file controls cannot be filled by server HTML. Restore the
  // original FileList after an invalid response, including "save everything".
  const filesByRequest = new WeakMap();
  document.addEventListener("htmx:beforeSwap", ({detail}) => {
    if (!detail.shouldSwap || !detail.target.closest(".mgr")) return;
    const files = Array.from(detail.target.querySelectorAll("input[type=file]"))
      .filter(input => input.files.length).map(input => [input.id, input.files]);
    filesByRequest.set(detail.xhr, files);
  });
  document.addEventListener("htmx:afterSwap", ({detail}) => {
    const network = document.getElementById("mgr-network");
    if (!network) return;
    network.hidden = true;
    const source = detail.requestConfig.elt;
    if (source.dataset.add) {
      const list = document.getElementById("rows-" + source.dataset.add), row = list.lastElementChild;
      if (source.dataset.add === "photos") {
        let highest = 0;
        list.querySelectorAll(".mgr-row").forEach(other => {
          if (other !== row) highest = Math.max(highest, Number(field(other, "position").value) || 0);
        });
        field(row, "position").value = highest + 1;
      }
      note(list.closest("[data-section]"));
      one(row, "input:not([type=hidden]),textarea,select")?.focus();
    } else {
      const key = source.dataset.save, all = source.value === "all";
      const selected = key ? [document.getElementById("section-" + key)] :
        (all ? Array.from(document.querySelectorAll("[data-section]")) : []);
      for (const section of selected) {
        if (section.hasAttribute("data-saved")) dirty.delete(section.dataset.section);
        else dirty.add(section.dataset.section);
      }
      for (const [id, files] of filesByRequest.get(detail.xhr) || []) {
        const input = document.getElementById(id);
        if (input && !input.closest("[data-saved]")) input.files = files;
      }
      note();
      const basic = document.getElementById("section-basic");
      if ((key === "basic" || all) && basic.hasAttribute("data-saved")) {
        const title = one(basic, '[name="basic-title"]').value;
        document.getElementById("mgr-title").textContent = title || "Черновик без названия";
      }
      if (all && selected.some(section => !section.hasAttribute("data-saved"))) {
        one(document, "#mgr-editor .errorlist, #mgr-editor .schedule-errors, #mgr-editor .mgr-error")?.scrollIntoView({block: "center"});
      }
    }
    rows().forEach(styleRow);
  });
  for (const reason of ["responseError", "sendError", "timeout"]) {
    document.addEventListener("htmx:" + reason, () => {
      const node = document.getElementById("mgr-network");
      if (!node) return;
      node.textContent = "Не удалось выполнить запрос. Введённые данные остались в редакторе; попробуйте снова.";
      node.hidden = false;
    });
  }
  rows().forEach(styleRow);
})();
