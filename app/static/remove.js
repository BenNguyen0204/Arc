// Asks before removing. The server hides the item and the next page offers Undo.
const confirmBox = document.getElementById("confirm");

// text is a list of strings and elements. choices is a list of [button label, what it does]; the last one is red.
// Cancel and Escape close the box and do nothing.
// The browser moves focus to Cancel, and back to where it was when the box closes.
function ask(title, text, note, choices) {
  document.getElementById("confirm-title").textContent = title;
  document.getElementById("confirm-text").replaceChildren(...text);
  document.getElementById("confirm-note").textContent = note;
  const buttons = confirmBox.querySelector("form");
  for (const old of buttons.querySelectorAll("[type=button]")) old.remove();
  for (const [label, run] of choices) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = label;
    button.addEventListener("click", () => {
      confirmBox.close(); // so a double click can't send it twice
      run();
    });
    buttons.append(button);
  }
  buttons.lastElementChild.className = "danger";
  confirmBox.showModal();
}

function bold(name) {
  const element = document.createElement("strong");
  element.textContent = name;
  return element;
}

function post(url) {
  const form = document.createElement("form");
  form.method = "post";
  form.action = url;
  document.body.append(form);
  form.submit();
}

for (const button of document.querySelectorAll("[data-remove-url]")) {
  button.addEventListener("click", () => {
    // Each address carries the id of the item this button belongs to.
    const { removeUrl, removeSeriesUrl, removeTitle, series, entryCount } = button.dataset;
    closeMenus(); // first, so focus can come back to the "..." button
    if (!removeTitle) {
      const entries = { 0: "", 1: " and its 1 entry" }[entryCount] ?? ` and its ${entryCount} entries`;
      ask("Remove this series?", [bold(series), `${entries} will be removed from your library.`],
        "Your ratings, progress and notes go too.", [["Remove series", () => {
          const row = button.closest(".library-row");
          if (row) removeRows([row]); // library.js, without leaving the page
          else post(removeUrl);
        }]]);
      return;
    }
    const text = [`${removeTitle} will be removed from `, bold(series), "."];
    if (removeSeriesUrl) {
      ask("Remove this entry?", text, "It’s the last entry in this series. Do you want to remove the series too?",
        [["Keep empty series", () => post(removeUrl)], ["Remove series", () => post(removeSeriesUrl)]]);
    } else {
      ask("Remove this entry?", text, "Your rating, progress and notes go too.", [["Remove entry", () => post(removeUrl)]]);
    }
  });
}

// "..." menus on the Library page
function closeMenus() {
  for (const button of document.querySelectorAll('.menu-button[aria-expanded="true"]')) {
    const menu = button.nextElementSibling;
    if (menu.contains(document.activeElement)) button.focus();
    menu.hidden = true;
    button.ariaExpanded = "false";
  }
}
for (const button of document.querySelectorAll(".menu-button")) {
  button.addEventListener("click", () => {
    const open = button.ariaExpanded === "true";
    closeMenus();
    button.ariaExpanded = String(!open);
    button.nextElementSibling.hidden = open;
  });
}
document.addEventListener("click", (event) => {
  if (!event.target.closest(".row-menu")) closeMenus();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeMenus();
});

// Checklist: unticking something you own marks it for removal, and Save asks first.
// send saves the form: as a normal page, or without leaving it (add.js).
function setUpChecklist(checklist, send) {
  for (const box of checklist.querySelectorAll("[data-removes]")) {
    box.addEventListener("change", () => {
      document.getElementById(box.dataset.removes).disabled = box.checked;
      document.getElementById(`${box.dataset.removes}-note`).hidden = box.checked;
    });
  }
  checklist.addEventListener("submit", (event) => {
    const removing = [...checklist.querySelectorAll("[data-removes]:not(:checked)")];
    event.preventDefault();
    if (!removing.length) return send();
    const here = removing.filter((box) => "here" in box.dataset); // the others belong to another series
    const adding = checklist.querySelector("[name=external_id]:checked");
    const last = !adding && here.length > 0 && here.length === Number(checklist.dataset.entryCount);
    const one = removing.length === 1;
    const allHere = here.length === removing.length;
    const names = removing.map((box) => (allHere ? box.dataset.here : box.dataset.title));
    const title = one ? "Remove this entry?" : `Remove ${removing.length} entries?`;
    const text = [`${new Intl.ListFormat("en").format(names)} will be removed from `,
      allHere ? bold(checklist.dataset.series) : "your library", "."];
    if (last) {
      const removeSeries = () => {
        document.getElementById("remove-series").disabled = false;
        send();
      };
      const question = here.length === 1 ? "It’s the last entry in this series." : "They’re the last entries in this series.";
      ask(title, text, `${question} Do you want to remove the series too?`, [
        ["Keep empty series", send],
        ["Remove series", removeSeries],
      ]);
    } else {
      ask(title, text, `Your ${one ? "rating" : "ratings"}, progress and notes go too.`,
        [[one ? "Remove entry" : "Remove entries", send]]);
    }
  });
}
const pageChecklist = document.getElementById("checklist");
if (pageChecklist) setUpChecklist(pageChecklist, () => {
  showSaving(pageChecklist); // submit() doesn't send the event saving.js listens for
  pageChecklist.submit();
});
