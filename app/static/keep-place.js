// Comes back to the same place in a list after Back, a reload, or the arrow on a series page.
// Saved per address, and the address holds the tab, genre, sort and search. Opening the page from the menu starts at the top.
{
  const key = () => `place:${location.pathname}${location.search}`;
  const rows = () => [...document.querySelectorAll("[data-row]")].filter((row) => !row.hidden);
  history.scrollRestoration = "manual"; // the browser would move the page a second time

  addEventListener("pagehide", () => {
    const row = rows().find((row) => row.getBoundingClientRect().bottom > 0); // the first one in view
    sessionStorage.setItem(key(), JSON.stringify({
      y: scrollY, row: row?.dataset.row, top: row?.getBoundingClientRect().top,
    }));
  });

  const place = JSON.parse(sessionStorage.getItem(key()));
  const arrow = sessionStorage.getItem("arrow-back");
  sessionStorage.removeItem("arrow-back");
  const { type } = performance.getEntriesByType("navigation")[0];
  if (place && (arrow || type === "back_forward" || type === "reload")) {
    const row = rows().find((row) => row.dataset.row === place.row);
    // By row if it is still there, because the list can have changed above it.
    scrollTo(0, place.y > 0 && row ? scrollY + row.getBoundingClientRect().top - place.top : place.y);
  }
}
