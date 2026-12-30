// The three-line button next to the search box shows and hides the main menu on phones
document.querySelector(".menu-toggle")?.addEventListener("click", ({ currentTarget }) => {
  const open = document.querySelector(".menu").classList.toggle("open");
  currentTarget.setAttribute("aria-expanded", open);
});
