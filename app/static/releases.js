// Ticks on the Releases page: marks posts seen or unseen without reloading, and keeps the menu's badge right.
const panel = document.getElementById("releases");
const seenError = document.getElementById("seen-error");
const badge = document.querySelector("nav .badge");
const { tab, show: pill } = panel.dataset;
const saved = new Map(); // row -> what the server has
for (const row of panel.querySelectorAll("[data-order]")) saved.set(row, row.classList.contains("seen"));
let savedCount = Number(badge.dataset.count);
let queue = Promise.resolve(); // one save at a time, so quick taps are saved in order
let waiting = 0;

function showBadge(count) {
  badge.dataset.count = count;
  badge.textContent = count > 99 ? "99+" : count;
  badge.ariaLabel = `${count} unseen`;
  badge.hidden = count === 0;
}

function showSeen(row, seen) {
  row.classList.toggle("seen", seen);
  row.querySelector(".tick").ariaPressed = String(seen);
}

// Unseen first, and the page's own order within both groups.
function sortRows() {
  const focused = document.activeElement;
  const place = (row) => row.classList.contains("seen") * 1000 + Number(row.dataset.order);
  const rows = [...saved.keys()].sort((a, b) => place(a) - place(b));
  rows[0]?.parentElement.append(...rows);
  focused.focus({ preventScroll: true }); // moving a row drops the focus
}

function save(rows, seen, id) {
  const values = new URLSearchParams({ tab, show: pill, seen: seen ? "1" : "0" });
  if (id) values.set("id", id);
  seenError.hidden = true;
  waiting += 1;
  for (const row of rows) showSeen(row, seen);
  sortRows();
  queue = queue.then(async () => {
    try {
      // keepalive lets the save finish even if you leave the page.
      const response = await fetch(panel.dataset.save, { method: "POST", body: values, keepalive: true });
      // A redirect means you were logged out, so nothing was saved.
      if (!response.ok || response.redirected) throw new Error(response.status);
      savedCount = Number(await response.text());
      for (const row of rows) saved.set(row, seen);
    } catch {
      seenError.hidden = false;
    }
    waiting -= 1;
    if (waiting) return; // a later tap is still on its way
    // Show what the server has. After a failed save, this undoes the tick.
    for (const [row, isSeen] of saved) showSeen(row, isSeen);
    sortRows();
    showBadge(savedCount);
  });
}

for (const row of saved.keys()) {
  const tick = row.querySelector(".tick");
  tick.addEventListener("click", () => {
    const seen = !row.classList.contains("seen");
    if (tab === "you") showBadge(Math.max(Number(badge.dataset.count) + (seen ? -1 : 1), 0));
    save([row], seen, tick.value);
  });
}
document.getElementById("seen-all")?.addEventListener("click", () => {
  if (tab === "you") showBadge(0);
  save([...saved.keys()], true);
});
