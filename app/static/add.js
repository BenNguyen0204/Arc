// Adding without leaving the page: the Add box, quick add, and the message with Undo.
{
  const box = document.getElementById("add-box");
  const body = document.getElementById("add-body");
  let opened = 0; // goes up each time, so a slow answer can't fill a box that was opened later

  // Shows "In library" in place of the buttons. data is the server's answer, or null to show the buttons again.
  function mark(form, data) {
    form.saved = data;
    form.nextElementSibling?.matches(".tag") && form.nextElementSibling.remove();
    form.hidden = data !== null;
    if (!data) return;
    const link = document.createElement("a");
    link.className = "tag";
    link.href = data.url;
    link.textContent = "In library";
    form.after(link);
  }

  // Marking a row drops the focus if it was on one of its buttons.
  function focusRow(form) {
    const focused = document.activeElement;
    if (box.open || (focused !== document.body && !form.contains(focused))) return;
    (form.hidden ? form.nextElementSibling : form.querySelector("button")).focus({ preventScroll: true });
  }

  async function undo(form, url, values, before) {
    try {
      await sendForm(url, values);
      mark(form, before);
      focusRow(form);
    } catch (error) {
      showToast(saveError(error));
    }
  }

  function saved(form, data, quick) {
    const before = form.saved ?? null;
    mark(form, data.in_library ? data : null);
    const actions = [];
    if (quick) actions.push(["Edit", () => open(form, data.edit)]);
    if (data.removed) actions.push(["Undo", () => undo(form, box.dataset.restore, data.removed, before)]);
    else if (data.undo) actions.push(["Undo", () => undo(form, box.dataset.undo, data.undo, before)]);
    const text = data.removed ? `Removed from ${data.name}` : data.undo ? `Added ${data.name}` : `Saved ${data.name}`;
    showToast(text, actions);
    focusRow(form);
  }

  async function open(form, url) {
    const id = (opened += 1);
    document.getElementById("add-title").textContent = form.dataset.title;
    body.innerHTML = '<p class="empty">Loading…</p>';
    box.showModal();
    let html = '<p class="error" role="alert">AniList isn’t answering right now. Close this and try again in a minute.</p>';
    try {
      const response = await fetch(`${url}?stay=1`);
      if (response.ok && !response.redirected) html = await response.text();
    } catch {
      // no connection: show the error
    }
    if (id !== opened) return;
    body.innerHTML = html;
    const checklist = body.querySelector("form");
    if (!checklist) return;
    setUpControls(body);
    setUpChecklist(checklist, () => save(form, checklist, id));
  }

  async function save(form, checklist, id) {
    const error = checklist.querySelector(".error");
    error.hidden = true;
    if (!checklist.querySelector("[data-opens]:checked, [data-removes]")) {
      error.textContent = "Tick at least one title.";
      error.hidden = false;
      return;
    }
    const sending = sendForm(checklist.action, checklist); // reads the form before the button turns off
    showSaving(checklist);
    try {
      const data = await (await sending).json();
      if (id === opened) box.close();
      saved(form, data, false);
    } catch (problem) {
      if (id !== opened) return showToast(saveError(problem)); // closed while it was saving
      resetSaving(checklist);
      error.textContent = saveError(problem);
      error.hidden = false;
    }
  }

  async function quickAdd(form, button) {
    button.disabled = true;
    try {
      const response = await sendForm(form.action, { external_id: form.elements.external_id.value });
      saved(form, await response.json(), true);
    } catch (error) {
      showToast(saveError(error));
    }
    button.disabled = false;
  }

  for (const form of document.querySelectorAll(".add-form")) {
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      open(form, form.dataset.form);
    });
    const quick = form.querySelector(".quick");
    quick.addEventListener("click", () => quickAdd(form, quick));
  }

  // Esc closes a dialog by itself, and the browser gives the focus back to the button that opened it.
  box.addEventListener("close", () => {
    opened += 1;
    body.replaceChildren();
  });
  document.getElementById("add-close").addEventListener("click", () => box.close());
  // Both press and release outside, so dragging out of a number box doesn't close it.
  let pressedOutside = false;
  box.addEventListener("pointerdown", (event) => { pressedOutside = event.target === box; });
  box.addEventListener("click", (event) => { if (pressedOutside && event.target === box) box.close(); });
}
