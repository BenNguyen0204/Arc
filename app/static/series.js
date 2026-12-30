// Saves ratings, statuses, reading progress and notes without reloading the page.
const score = document.getElementById("series-score");
let queue = Promise.resolve(); // one save at a time, so quick taps are saved in order

for (const row of document.querySelectorAll("[data-save]")) {
  const error = row.querySelector(".save-error");
  const note = row.querySelector("textarea");
  const noteStatus = row.querySelector(".note-box small");
  const current = { note: note.value };
  for (const element of row.querySelectorAll("[data-field]")) current[element.dataset.field] = element.value;
  const saved = { ...current };
  const timers = {};

  // Waits a moment before saving, so typing or quick taps become one save.
  function saveSoon(field, value, wait) {
    current[field] = value;
    clearTimeout(timers[field]);
    timers[field] = setTimeout(() => save(field, value), wait);
  }

  function send(values) {
    // keepalive lets the save finish even if you leave the page.
    return fetch(row.dataset.save, { method: "POST", body: new URLSearchParams(values), keepalive: true });
  }

  function save(field, value) {
    clearTimeout(timers[field]);
    queue = queue.then(async () => {
      if (current[field] !== value) return; // a newer change is already waiting
      try {
        const response = await send({ [field]: value });
        // A redirect means you were logged out, so nothing was saved.
        if (!response.ok || response.redirected) throw new Error(response.status);
        const html = await response.text();
        saved[field] = value;
        if (field === "rating") score.innerHTML = html;
        if (field === "note") noteStatus.textContent = current.note === value ? "Saved" : "";
        else error.hidden = true;
      } catch {
        if (field === "note") {
          // Keep the text: it is the only copy.
          noteStatus.textContent = "Not saved. Check your connection, then type again to retry.";
        } else {
          if (current[field] === value) {
            current[field] = saved[field];
            setControl(row, field, saved[field]);
          }
          error.hidden = false;
        }
      }
    });
  }

  row.addEventListener("control", ({ detail: { field, value } }) => {
    saveSoon(field, value, field === "progress" ? 400 : 0);
  });
  note.addEventListener("input", () => {
    noteStatus.textContent = "";
    saveSoon("note", note.value, 600);
  });
  note.addEventListener("change", () => {
    if (note.value !== saved.note) save("note", note.value);
  });
  // Leaving the page: send whatever is still waiting. beforeunload runs before a reload asks for the
  // page again, so the reloaded page usually has the change; phones may skip it, so pagehide is the backup.
  function sendWaiting() {
    const waiting = Object.entries(current).filter(([field, value]) => value !== saved[field]);
    if (waiting.length) send(waiting).catch(() => {});
  }
  addEventListener("beforeunload", sendWaiting);
  addEventListener("pagehide", sendWaiting);
}

// The arrow goes back to the list you came from, at the same place.
const back = document.getElementById("back");
const from = document.referrer && new URL(document.referrer);
const lists = { "/": "Discover", "/recommend": "Recommend", "/library": "library" };
if (from && from.origin === location.origin) {
  if (lists[from.pathname]) sessionStorage.setItem("list", from.pathname + from.search);
  else if (from.pathname !== location.pathname) sessionStorage.removeItem("list"); // the same path is a save on this page
}
const list = sessionStorage.getItem("list");
if (list) {
  back.href = list;
  back.ariaLabel = `Back to ${lists[new URL(list, location).pathname]}`;
}
back.addEventListener("click", () => sessionStorage.setItem("arrow-back", "1"));

// Rename: swaps the title for a text box.
const rename = document.getElementById("rename");
const renameForm = document.getElementById("rename-form");
function showRename(open) {
  renameForm.hidden = !open;
  document.getElementById("series-name").hidden = open;
  rename.hidden = open;
  if (open) renameForm.elements.name.select();
  else {
    renameForm.reset();
    rename.focus();
  }
}
rename.addEventListener("click", () => showRename(true));
document.getElementById("rename-cancel").addEventListener("click", () => showRename(false));
renameForm.addEventListener("keydown", (event) => {
  if (event.key === "Escape") showRename(false);
});

// Change poster, and Move to another series
for (const button of document.querySelectorAll("[data-dialog]")) {
  button.addEventListener("click", () => {
    const dialog = document.getElementById(button.dataset.dialog);
    if (button.dataset.moveUrl) {
      // The address carries the id of the entry this button belongs to.
      dialog.querySelector("form").action = button.dataset.moveUrl;
      document.getElementById("move-title").textContent = `Move ${button.dataset.moveTitle} to another series`;
    }
    dialog.showModal();
  });
}
