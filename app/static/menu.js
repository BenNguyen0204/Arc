// On phones, the three-line button in the top bar slides the main menu in from the left
const menuToggle = document.querySelector(".menu-toggle"); // not on the log in and sign up pages
if (menuToggle) {
  const menu = document.getElementById("menu");
  const setOpen = (open) => {
    if (open === menu.classList.contains("open")) return;
    menu.classList.toggle("open", open);
    menuToggle.setAttribute("aria-expanded", open);
    menuToggle.setAttribute("aria-label", open ? "Close menu" : "Open menu");
    // Keeps Tab out of the page behind the menu
    for (const part of document.querySelectorAll("main, .glance, .toast")) part.inert = open;
    (open ? menu.querySelector("a") : menuToggle).focus();
  };
  menuToggle.addEventListener("click", () => setOpen(!menu.classList.contains("open")));
  document.querySelector(".menu-overlay").addEventListener("click", () => setOpen(false));
  // Also closes it for the browser's Back button, which can bring the page back as it was left
  menu.addEventListener("click", (event) => { if (event.target.closest("a, button")) setOpen(false); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") setOpen(false); });
  // Same width as in style.css: a wider window shows the menu all the time, so the page must work again
  matchMedia("(max-width: 796px)").addEventListener("change", () => setOpen(false));
}
