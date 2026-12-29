// Lists matching titles under a search box while you type. Enter still opens the full results.
for (const form of document.querySelectorAll("form[data-suggest]")) {
  const input = form.elements.q;
  const list = document.createElement("div");
  list.className = "suggestions";
  list.hidden = true;
  form.append(list);
  input.autocomplete = "off"; // the browser's own list would cover ours and take the arrow keys
  let timer, request;

  async function load() {
    request?.abort();
    const { signal } = (request = new AbortController());
    let html = '<p class="error" role="alert">AniList isn’t answering right now. Try again in a minute.</p>';
    try {
      const response = await fetch(`${form.dataset.suggest}?${new URLSearchParams({ q: input.value.trim() })}`, { signal });
      if (response.redirected) return; // logged out
      if (response.ok) html = await response.text();
    } catch {
      // no connection: show the error, unless this request was cancelled
    }
    if (signal.aborted || !form.contains(document.activeElement)) return; // typed on, or left
    list.innerHTML = html;
    list.hidden = false;
  }

  input.addEventListener("input", () => {
    clearTimeout(timer);
    request?.abort();
    list.hidden = true; // never leave titles for the old text there to be clicked
    if (input.value.trim().length >= 2) timer = setTimeout(load, 300); // AniList limits requests per minute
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
