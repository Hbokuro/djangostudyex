(() => {
  const logo = new URL("addresses-dadata.svg", document.currentScript.src).href;
  const initialized = new WeakSet();
  let sequence = 0;

  function initialize(box) {
    if (initialized.has(box)) return;
    const input = box.querySelector("[data-address-text]");
    const token = box.querySelector("[data-address-token]");
    const label = box.querySelector("[data-address-label]");
    if (!input || !token || !label) return;
    initialized.add(box);
    box.querySelector("[data-address-ui]")?.remove(); // formset clone

    const ui = document.createElement("div");
    ui.dataset.addressUi = "";
    const list = document.createElement("ul");
    list.id = `catalog-address-list-${++sequence}`;
    list.setAttribute("role", "listbox");
    list.setAttribute("aria-label", "Подходящие адреса");
    list.hidden = true;
    const status = document.createElement("p");
    status.setAttribute("role", "status");
    status.textContent = "Для поиска введите от трёх символов.";
    const credit = document.createElement("a");
    credit.href = "https://dadata.ru/";
    credit.target = "_blank";
    credit.rel = "noopener noreferrer";
    credit.hidden = true;
    const img = document.createElement("img");
    img.src = logo;
    img.width = 80;
    img.alt = "Адресные подсказки DaData.ru";
    credit.append(img);
    ui.append(status, list, credit);
    (input.closest("label") || input).after(ui);

    input.setAttribute("role", "combobox");
    input.setAttribute("aria-controls", list.id);
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-expanded", "false");
    input.autocomplete = "off";

    let timer, controller, items = [], active = -1, generation = 0, mode = "";
    function close() {
      ++generation;
      clearTimeout(timer);
      controller?.abort();
      list.replaceChildren();
      items = [];
      list.hidden = credit.hidden = true;
      active = -1;
      input.removeAttribute("aria-activedescendant");
      input.setAttribute("aria-expanded", "false");
    }

    function choose(index) {
      const item = items[index];
      input.value = item.value;
      token.value = item.token;
      if (item.saved || item.label) label.value = item.label;
      close();
      status.textContent = (mode === "demo" ? "Деморежим. " : "") + "Адрес выбран.";
      input.dispatchEvent(new Event("change", {bubbles: true}));
    }

    function highlight(index) {
      active = index;
      for (let i = 0; i < list.children.length; i++) {
        list.children[i].setAttribute("aria-selected", String(i === index));
      }
      input.setAttribute("aria-activedescendant", list.children[index].id);
      list.children[index].scrollIntoView({block: "nearest"});
    }

    function search() {
      close();
      const query = input.value.trim();
      if (query.length < 3 || query.length > 300) {
        status.textContent = query.length > 300 ? "Сократите строку поиска до 300 символов."
                                               : "Для поиска введите от трёх символов.";
        return;
      }
      const current = generation;
      timer = setTimeout(async () => {
        status.textContent = "Поиск адреса…";
        controller = new AbortController();
        try {
          const url = new URL(box.dataset.url, location.href);
          url.searchParams.set("q", query);
          const response = await fetch(url, {signal: controller.signal, headers: {Accept: "application/json"}});
          if (!response.ok) throw new Error();
          const data = await response.json();
          if (generation !== current || !box.isConnected) return;
          items = data.items;
          mode = data.mode;
          items.forEach((item, i) => {
            const option = document.createElement("li");
            option.id = `${list.id}-${i}`;
            option.setAttribute("role", "option");
            option.setAttribute("aria-selected", "false");
            option.textContent = (item.saved ? "Сохранено: " : "") + item.value + (item.label ? ` · ${item.label}` : "");
            option.addEventListener("mousedown", e => e.preventDefault());
            option.addEventListener("click", () => choose(i));
            list.append(option);
          });
          list.hidden = !items.length;
          credit.hidden = mode !== "live" || !items.length;
          input.setAttribute("aria-expanded", String(!!items.length));
          const found = items.length ? `Вариантов: ${items.length}. Выберите стрелками и нажмите Enter.` : "Совпадений нет.";
          if (mode === "unavailable") {
            status.textContent = "Сервис временно недоступен. " +
              (items.length ? "Можно выбрать сохранённое место." : "Повторите поиск позже.");
          } else {
            status.textContent = (mode === "demo" ? "Деморежим: локальные адреса. " : "") + found;
          }
        } catch {
          if (generation === current) status.textContent = "Сервис временно недоступен. Повторите поиск позже.";
        }
      }, 350);
    }
    input.addEventListener("input", () => { token.value = ""; search(); });
    input.addEventListener("keydown", event => {
      if (event.key === "Escape") {
        close();
        status.textContent = "Подсказки закрыты.";
      } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (items.length) {
          const next = event.key === "ArrowDown" ? active + 1 : (active < 0 ? -1 : active - 1);
          highlight((next + items.length) % items.length);
        } else if (!token.value) search();
      } else if (event.key === "Enter" && items.length) {
        event.preventDefault();
        choose(active < 0 ? 0 : active);
      }
    });
    box.addEventListener("focusout", e => {
      if (e.relatedTarget !== credit && e.relatedTarget !== input) close();
    });
  }

  document.querySelectorAll("[data-address-widget]").forEach(initialize);
  // HTMX replacements and new formset rows use the same markup.
  document.addEventListener("focusin", e => {
    const box = e.target.closest("[data-address-widget]");
    if (box) initialize(box);
  });
})();
