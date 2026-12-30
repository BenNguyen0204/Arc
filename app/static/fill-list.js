// Keeps the Discover list filled without a reload: with what comes in while it says "Loading more…",
// and with the next best series when one leaves (hide.js).
const list = document.querySelector(".titles");
const more = document.querySelector(".more");
const allRows = () => [...list.querySelectorAll("[data-row]")];
const shownRows = () => allRows().filter((row) => !row.gone);
const size = 50; // as in series.py

function showRanks() {
  shownRows().forEach((row, index) => { row.querySelector(".rank").textContent = index + 1; });
}

// Asks for this same list again and adds what is missing, each row after the one it follows there.
async function fillList() {
  try {
    const response = await fetch(location.href);
    if (!response.ok || response.redirected) throw new Error(response.status);
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    const here = new Map(allRows().map((row) => [row.dataset.row, row]));
    const inView = shownRows().find((row) => row.getBoundingClientRect().bottom > 0);
    const top = inView?.getBoundingClientRect().top;
    let last = null;
    for (const row of page.querySelectorAll(".titles [data-row]")) {
      const known = here.get(row.dataset.row);
      if (!known) {
        if (shownRows().length >= size) break; // also when Undo was faster
        last ? last.after(row) : list.prepend(row);
      }
      last = known ?? row;
    }
    if (inView && scrollY > 0) scrollBy(0, inView.getBoundingClientRect().top - top); // rows can come in above it
    showRanks();
    showMore(page.querySelector(".more").textContent);
  } catch {
    // no connection: the list stays as it is
    if (more.textContent) showMore(`Showing ${shownRows().length} series. More will load later.`);
  }
}

let timer;
function showMore(text) {
  if (more.textContent !== text) more.textContent = text;
  clearTimeout(timer);
  if (text.startsWith("Loading")) timer = setTimeout(fillList, 3000);
}
showMore(more.textContent);
