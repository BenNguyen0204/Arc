// Asks before removing. The server hides the item and the next page offers Undo.
const confirmBox = document.getElementById("confirm");

// choices is a list of [button label, what it does]. Cancel and Escape close the box and do nothing.
// The browser moves focus into the box, and back to where it was when the box closes.
function ask(title, detail, choices) {
  document.getElementById("confirm-title").textContent = title;
  document.getElementById("confirm-detail").textContent = detail;
  const buttons = confirmBox.querySelector("form");
  for (const old of buttons.querySelectorAll("[type=button]")) old.remove();
  for (const [label, run] of choices) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "danger";
    button.textContent = label;
    button.addEventListener("click", () => {
      confirmBox.close(); // so a double click can't send it twice
      run();
    });
    buttons.append(button);
  }
  confirmBox.showModal();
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
    const { removeUrl, removeSeriesUrl, removeTitle, removeDetail } = button.dataset;
    const choices = removeSeriesUrl
      ? [["Remove series", () => post(removeSeriesUrl)], ["Keep empty series", () => post(removeUrl)]]
      : [["Remove", () => post(removeUrl)]];
    closeMenus(); // first, so focus can come back to the "..." button
    ask(removeTitle, removeDetail, choices);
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
const checklist = document.getElementById("checklist");
for (const box of document.querySelectorAll("[data-removes]")) {
  box.addEventListener("change", () => {
    document.getElementById(box.dataset.removes).disabled = box.checked;
    document.getElementById(`${box.dataset.removes}-note`).hidden = box.checked;
  });
}
checklist?.addEventListener("submit", (event) => {
  const removing = [...checklist.querySelectorAll("[data-removes]:not(:checked)")];
  if (!removing.length) return;
  event.preventDefault();
  const here = removing.filter((box) => "here" in box.dataset); // the others belong to another series
  const adding = checklist.querySelector("[name=external_id]:checked");
  const last = !adding && here.length > 0 && here.length === Number(checklist.dataset.entryCount);
  const what = removing.length === 1 ? removing[0].dataset.title : `${removing.length} entries`;
  const from = here.length === removing.length ? checklist.dataset.series : "your library";
  const names = removing.length === 1 ? "" : `${removing.map((box) => box.dataset.title).join(", ")}. `;
  const save = () => {
    showSaving(checklist); // submit() doesn't send the event saving.js listens for
    checklist.submit();
  };
  if (last) {
    const removeSeries = () => {
      document.getElementById("remove-series").disabled = false;
      save();
    };
    const question = here.length === 1 ? "This is the last entry." : "These are the last entries.";
    ask(`Remove ${what} from ${from}?`, `${names}${question} Remove the whole series too?`, [
      ["Remove series", removeSeries],
      ["Keep empty series", save],
    ]);
  } else {
    ask(`Remove ${what} from ${from}?`, `${names}Your ratings, progress and notes go too.`, [["Remove", save]]);
  }
});
