// Filters the library by name as you type.
const input = document.getElementById("library-q");
const rows = document.querySelectorAll("[data-name]");
const noMatch = document.getElementById("no-match");
const removed = new Set(); // rows taken out since the page loaded

// Keeps the search when you change tab or sort, or come back from a series.
function withSearch(address) {
  const url = new URL(address);
  if (input.value) url.searchParams.set("q", input.value);
  else url.searchParams.delete("q");
  return url.href.replaceAll("%2C", ","); // genre=action,drama
}

function filter() {
  const q = input.value.trim().toLowerCase();
  let shown = 0;
  for (const row of rows) {
    row.hidden = removed.has(row) || !row.dataset.name.toLowerCase().includes(q);
    if (!row.hidden) shown++;
  }
  // Names that start with the text come first. Inside each group the chosen sort stays.
  const starts = (row) => row.dataset.name.toLowerCase().startsWith(q);
  noMatch?.before(...[...rows].sort((a, b) => starts(b) - starts(a)));
  if (noMatch) {
    noMatch.hidden = shown > 0 || !q;
    document.getElementById("all-gone").hidden = shown > 0 || Boolean(q);
    document.getElementById("no-match-q").textContent = input.value.trim();
  }
  const count = document.getElementById("match-count"); // only when the list is filtered by score or type
  if (count) {
    const total = [...rows].reduce((sum, row) => sum + (row.hidden ? 0 : Number(row.dataset.matches)), 0);
    count.textContent = `${total} ${total === 1 ? "entry" : "entries"}`;
  }
  for (const link of document.querySelectorAll(".keep-q")) link.href = withSearch(link.href);
  history.replaceState(null, "", withSearch(location.href));
}

input.addEventListener("input", filter);
document.getElementById("clear-q")?.addEventListener("click", () => {
  input.value = "";
  filter();
  input.focus();
});
filter();

// Select mode: tick several series and remove them together. Ticks stay on while you search for the next one.
const selectButton = document.getElementById("select"); // missing when the list is empty
const selected = document.getElementById("selected");
const picks = [...document.querySelectorAll(".pick input")];

function showSelected() {
  const count = picks.filter((pick) => pick.checked).length;
  document.getElementById("selected-count").textContent = `${count} selected`;
  document.getElementById("remove-selected").disabled = count === 0;
}

selectButton?.addEventListener("click", () => {
  const on = selectButton.ariaPressed !== "true";
  selectButton.ariaPressed = String(on);
  selected.hidden = !on;
  for (const pick of picks) {
    pick.checked = false;
    pick.parentElement.hidden = !on;
  }
  for (const menu of document.querySelectorAll(".row-menu")) menu.hidden = on;
  showSelected();
});
for (const pick of picks) pick.addEventListener("change", showSelected);
document.getElementById("select-all")?.addEventListener("click", () => {
  for (const pick of picks) if (!pick.closest(".library-row").hidden) pick.checked = true; // only what the search shows
  showSelected();
});
selected?.addEventListener("submit", (event) => {
  event.preventDefault();
  const names = picks.filter((pick) => pick.checked).map((pick) => pick.closest(".library-row").dataset.name);
  if (!names.length) return;
  const list = new Intl.ListFormat("en").formatToParts(names)
    .map(({ type, value }) => (type === "element" ? bold(value) : value));
  ask(names.length === 1 ? "Remove this series?" : `Remove ${names.length} series?`,
    [...list, " will be removed from your library."],
    "Your ratings, progress and notes go too.",
    [["Remove series", () => removeRows(picks.filter((pick) => pick.checked).map((pick) => pick.closest(".library-row")))]]);
});

// Removes series without leaving the page, so the tab, search and place in the list stay.
async function removeRows(gone) {
  const ids = { collection_id: gone.map((row) => row.dataset.row) };
  try {
    await sendForm(selected.action, ids);
  } catch (error) {
    return showToast(saveError(error));
  }
  showRemoved(gone, true);
  if (selectButton.ariaPressed === "true") selectButton.click(); // leaves select mode
  const name = gone.length === 1 ? gone[0].dataset.name : `${gone.length} series`;
  showToast(`Removed ${name}`, [["Undo", async () => {
    try {
      await sendForm(selected.dataset.restore, ids);
      showRemoved(gone, false);
      gone[0].querySelector("a").focus({ preventScroll: true });
    } catch (error) {
      showToast(saveError(error));
    }
  }]]);
}

function showRemoved(changed, isGone) {
  for (const row of changed) {
    if (isGone) removed.add(row);
    else removed.delete(row);
    for (const count of document.querySelectorAll(".tabs [data-count]")) {
      if (["all", row.dataset.category].includes(count.dataset.count)) {
        const number = count.querySelector("small");
        number.textContent = Number(number.textContent) + (isGone ? -1 : 1);
      }
    }
    for (const chip of document.querySelectorAll("[data-genre]")) {
      if (!row.dataset.genres.split(",").includes(chip.dataset.genre)) continue;
      const number = chip.querySelector("span");
      number.textContent = Number(number.textContent) + (isGone ? -1 : 1);
    }
  }
  filter();
}
