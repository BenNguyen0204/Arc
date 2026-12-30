// Shows "Saving…" on the button and turns it off while the request runs, so it can't be pressed twice.
function showSaving(form) {
  const button = form.querySelector("button[data-saving]");
  // A moment later: a button that is already off would be left out of the request.
  if (button) setTimeout(() => {
    button.dataset.text = button.textContent;
    button.dataset.label = button.ariaLabel ?? "";
    button.textContent = button.ariaLabel = button.dataset.saving;
    button.disabled = true;
  });
}
document.addEventListener("submit", (event) => {
  if (!event.defaultPrevented) showSaving(event.target); // prevented = a question is asked first
});
// The browser's Back button can bring the page back as it was, so turn the buttons on again.
window.addEventListener("pageshow", () => resetSaving(document));
function resetSaving(root) {
  for (const button of root.querySelectorAll("button[data-text]")) {
    button.textContent = button.dataset.text;
    button.ariaLabel = button.dataset.label || null;
    button.disabled = false;
    delete button.dataset.text;
  }
}
