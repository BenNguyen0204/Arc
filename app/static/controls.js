// Makes the controls from _controls.html work: rating dots, status dropdown and progress box.
// When someone changes one, its data-controls element gets a "control" event with detail { field, value }.

function control(box, field) {
  return box.querySelector(`[data-field="${field}"]`); // the select or input that holds the value
}

// Changes a value and how it looks, without sending an event.
function setControl(box, field, value) {
  const element = control(box, field);
  if (element.value !== value) element.value = value;
  showControls(box);
}

function changeControl(box, field, value) {
  setControl(box, field, value);
  box.dispatchEvent(new CustomEvent("control", { detail: { field, value } }));
}

function changeProgress(box, value) {
  changeControl(box, "progress", value);
  const status = control(box, "status");
  // The box has no real max while the total is unknown or a manga is still running, so those never complete here.
  if (Number(value) > 0 && value === control(box, "progress").max) {
    if (status.value !== "Completed") changeControl(box, "status", "Completed");
  } else if (Number(value) > 0 && status.value.startsWith("Plan to")) {
    changeControl(box, "status", status.value === "Plan to watch" ? "Watching" : "Reading");
  }
}

function showControls(box) {
  const rating = control(box, "rating").value;
  for (const dot of box.querySelectorAll(".dots button")) dot.ariaPressed = String(dot.value === rating);
  box.querySelector(".rating b").textContent = rating || "–";

  const status = control(box, "status");
  status.className = status.value.toLowerCase();

  const input = control(box, "progress");
  if (!input) return; // books have no progress yet
  const watched = box.querySelector("[data-watched]");
  if (watched) {
    watched.checked = status.value === "Completed";
    return;
  }
  const { total, unit } = box.querySelector(".progress").dataset;
  const reached = Number(input.value);
  box.querySelector('[data-step="-1"]').disabled = reached <= 0;
  box.querySelector('[data-step="1"]').disabled = reached >= Number(input.max);
  const badge = box.querySelector(".progress mark");
  if (badge) {
    const behind = total && status.value === "Reading" ? Number(total) - reached : 0;
    badge.hidden = behind <= 0;
    badge.textContent = `${behind} new ${unit}${behind === 1 ? "" : "s"}`;
  }
}

// Runs for the page, and again for a form that arrives later (add.js).
function setUpControls(root) {
  for (const box of root.querySelectorAll("[data-controls]")) {
    const watched = box.querySelector("[data-watched]"); // only films and one-episode specials
    box.addEventListener("click", (event) => {
      const dot = event.target.closest(".dots button");
      if (dot) changeControl(box, "rating", control(box, "rating").value === dot.value ? "" : dot.value);
      const step = event.target.dataset.step;
      if (step) changeProgress(box, String(Number(control(box, "progress").value) + Number(step)));
    });

    control(box, "status").addEventListener("change", (event) => {
      changeControl(box, "status", event.target.value);
      const total = box.querySelector(".progress")?.dataset.total;
      if (event.target.value === "Completed" && total) {
        // Never down: you can be ahead of the count of a manga that is still running.
        changeControl(box, "progress", String(Math.max(Number(total), Number(control(box, "progress").value))));
      }
      else if (watched && event.target.value !== "Completed") changeControl(box, "progress", "0");
    });

    watched?.addEventListener("change", () => {
      const done = watched.checked; // read first: changing a value redraws the checkbox
      changeControl(box, "progress", done ? "1" : "0");
      changeControl(box, "status", done ? "Completed" : "Plan to watch");
    });

    const input = control(box, "progress");
    // Keeps typed numbers whole and between 0 and the total.
    const typed = () => String(Math.min(Math.max(Math.trunc(Number(input.value)), 0), Number(input.max)));
    input?.addEventListener("input", () => {
      if (input.value !== "") changeProgress(box, typed()); // empty: still typing
    });
    input?.addEventListener("change", () => {
      if (input.value === "") changeProgress(box, "0");
    });

    showControls(box);
  }

  // A checkbox with data-opens="<id>" shows that panel while it is ticked. A disabled panel sends nothing.
  for (const checkbox of root.querySelectorAll("[data-opens]")) {
    checkbox.addEventListener("change", () => {
      const panel = document.getElementById(checkbox.dataset.opens);
      panel.hidden = panel.disabled = !checkbox.checked;
    });
  }
}
setUpControls(document);
