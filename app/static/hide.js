// "Not interested" on Discover and Recommend: hides the series right away, with Undo for 5 seconds.

function showToast(text, undo) {
  document.querySelector(".toast")?.remove();
  const toast = document.createElement("div");
  toast.className = "toast";
  toast.role = undo ? "status" : "alert";
  const message = document.createElement("span");
  message.textContent = text;
  toast.append(message);
  if (undo) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Undo";
    button.addEventListener("click", () => {
      toast.remove();
      undo();
    });
    toast.append(button);
  }
  document.body.append(toast);
}

function showRow(row, visible) {
  row.hidden = !visible;
  let rank = 0;
  for (const other of row.parentElement.querySelectorAll("li:not([hidden]) .rank")) other.textContent = rank += 1;
}

async function setHidden(button, hide) {
  const row = button.closest("li");
  showRow(row, !hide);
  // Hiding a row drops the focus, so move it to the next one.
  const next = hide ? row.parentElement.querySelector("li:not([hidden]) [data-hide]") : button;
  const after = hide && [...row.parentElement.querySelectorAll("li:not([hidden]) [data-hide]")]
    .find((other) => row.compareDocumentPosition(other) & Node.DOCUMENT_POSITION_FOLLOWING);
  (after || next)?.focus({ preventScroll: true });
  if (hide) showToast(`${button.dataset.title} is hidden.`, () => setHidden(button, false));
  // One at a time, so a quick Undo can't arrive before the save it undoes.
  const before = button.saving;
  button.saving = (async () => {
    await before;
    try {
      const body = new URLSearchParams({ hide: hide ? "1" : "0" });
      const response = await fetch(button.dataset.hide, { method: "POST", body, keepalive: true });
      // A redirect means you were logged out, so nothing was saved.
      if (!response.ok || response.redirected) throw new Error(response.status);
    } catch {
      showRow(row, hide);
      showToast("Couldn’t save that. Check your connection and try again.");
    }
  })();
}

for (const button of document.querySelectorAll("[data-hide]")) {
  button.addEventListener("click", () => setHidden(button, true));
}
