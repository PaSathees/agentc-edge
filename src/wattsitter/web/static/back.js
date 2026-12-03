// Back goes to the page you came from (F2, F3). A link marked data-back goes back in the
// tab's history if the page before was this app's own; else it follows its own link.
// The app sends no referrer, so the tab remembers it saw a page of the app.
(() => {
  let before = false;
  try {
    before = sessionStorage.getItem("wattsitter-seen") === "1";
    sessionStorage.setItem("wattsitter-seen", "1");
  } catch (_) {}
  document.addEventListener("click", (e) => {
    const a = e.target.closest && e.target.closest("a[data-back]");
    if (!a || !before || window.history.length < 2) return;
    e.preventDefault();
    window.history.back();
  });
})();
