// Lists matching titles under a search box while you type. Enter still opens the full results.
for (const form of document.querySelectorAll("form[data-suggest]")) {
  const input = form.elements.q;
  const list = document.createElement("div");
  list.className = "suggestions";
  list.hidden = true;
  form.append(list);
  let timer;

  async function load() {
    const q = input.value.trim();
    try {
      const response = await fetch(`${form.dataset.suggest}?${new URLSearchParams({ q })}`);
      if (q !== input.value.trim() || !form.contains(document.activeElement)) return; // typed on, or left
      list.hidden = !response.ok || response.redirected; // redirected = logged out
      if (!list.hidden) list.innerHTML = await response.text();
    } catch {
      list.hidden = true;
    }
  }

  input.addEventListener("input", () => {
    clearTimeout(timer);
    list.hidden = true; // never leave titles for the old text there to be clicked
    if (input.value.trim().length >= 2) timer = setTimeout(load, 400); // AniList limits requests per minute
  });
  input.addEventListener("focus", () => {
    if (list.hidden && input.value.trim().length >= 2 && list.innerHTML) load();
  });
  form.addEventListener("keydown", (event) => {
    if (list.hidden) return;
    if (event.key === "Escape") {
      event.preventDefault(); // keep the text
      input.focus();
      list.hidden = true;
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const stops = [input, ...list.querySelectorAll("a")];
      const step = event.key === "ArrowDown" ? 1 : -1;
      stops.at((stops.indexOf(document.activeElement) + step) % stops.length).focus();
    }
  });
  list.addEventListener("mousedown", (event) => event.preventDefault()); // Safari would close the list before the click
  form.addEventListener("focusout", (event) => {
    if (!form.contains(event.relatedTarget)) list.hidden = true;
  });
}
