// Taking series out of the Discover list without reloading: after "Not interested", and after adding one while
// "Hide my series" is on (add.js). The next best series comes in at the bottom, and Undo turns it all back.
const list = document.querySelector(".titles");
const allRows = () => [...list.querySelectorAll("[data-row]")];
const shownRows = () => allRows().filter((row) => !row.gone);
const size = allRows().length; // how long the list should stay

function showRanks() {
  shownRows().forEach((row, index) => { row.querySelector(".rank").textContent = index + 1; });
}

// focus says which button of the next row gets the focus, because the one that had it goes away.
function takeOut(row, focus) {
  row.gone = true;
  showRanks();
  const next = shownRows().find((other) => row.compareDocumentPosition(other) & Node.DOCUMENT_POSITION_FOLLOWING);
  (next ?? shownRows().at(-1))?.querySelector(focus)?.focus({ preventScroll: true });
  const { height, paddingTop, paddingBottom } = getComputedStyle(row);
  row.style.overflow = "hidden";
  row.animate([
    { height, paddingTop, paddingBottom, opacity: 1 },
    { height: 0, paddingTop: 0, paddingBottom: 0, opacity: 0 },
  ], { duration: matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 200, easing: "ease-out" })
    .finished.then(() => { row.hidden = true; }, () => {}); // cancelled by a quick Undo
}

function putBack(row, focus) {
  row.gone = false;
  for (const animation of row.getAnimations()) animation.cancel();
  row.hidden = false;
  row.style.overflow = "";
  const shown = shownRows();
  if (shown.length > size) shown.at(-1).remove(); // the one that came in for it
  showRanks();
  row.querySelector(focus)?.focus({ preventScroll: true });
}

// Asks for this same list again, now without the series that left, and adds what is missing at the bottom.
async function fillList() {
  try {
    const response = await fetch(location.href);
    if (!response.ok || response.redirected) return;
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    const here = new Set(allRows().map((row) => row.dataset.row));
    for (const row of page.querySelectorAll(".titles [data-row]")) {
      if (shownRows().length >= size) break; // also when Undo was faster
      if (!here.has(row.dataset.row)) list.append(row);
    }
    showRanks();
  } catch {
    // no connection: the list is just one shorter
  }
}

async function setHidden(button, hide) {
  const row = button.closest("li");
  (hide ? takeOut : putBack)(row, "[data-hide]");
  if (hide) showToast(`${button.dataset.title} is hidden.`, [["Undo", () => setHidden(button, false)]]);
  // One at a time, so a quick Undo can't arrive before the save it undoes.
  const before = button.saving;
  button.saving = (async () => {
    await before;
    try {
      const body = new URLSearchParams({ hide: hide ? "1" : "0" });
      const response = await fetch(button.dataset.hide, { method: "POST", body, keepalive: true });
      // A redirect means you were logged out, so nothing was saved.
      if (!response.ok || response.redirected) throw new Error(response.status);
      if (hide) await fillList();
    } catch {
      (hide ? putBack : takeOut)(row, "[data-hide]");
      showToast("Couldn’t save that. Check your connection and try again.");
    }
  })();
}

// On the whole list, so it also works for rows that come in later.
list.addEventListener("click", (event) => {
  const button = event.target.closest("[data-hide]");
  if (button) setHidden(button, true);
});
