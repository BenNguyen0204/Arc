// Filters the library by name as you type.
const input = document.getElementById("library-q");
const rows = document.querySelectorAll("[data-name]");
const noMatch = document.getElementById("no-match");

// Keeps the search when you change tab or sort, or come back from a series.
function withSearch(address) {
  const url = new URL(address);
  if (input.value) url.searchParams.set("q", input.value);
  else url.searchParams.delete("q");
  return url.href;
}

function filter() {
  const q = input.value.trim().toLowerCase();
  let shown = 0;
  for (const row of rows) {
    row.hidden = !row.dataset.name.toLowerCase().includes(q);
    if (!row.hidden) shown++;
  }
  if (noMatch) {
    noMatch.hidden = shown > 0;
    document.getElementById("no-match-q").textContent = input.value.trim();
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
