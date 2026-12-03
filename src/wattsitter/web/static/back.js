// Back goes to the page you came from (F2, F3). The tab keeps a short list of the app's
// pages it opened (sessionStorage; the app sends no referrer). A link marked data-back
// opens the one before this page; with none, it follows its own link.
// - The login page is left out, and so is any other site.
// - A page that opens again with a new "?" part (a form's answer, such as ?said=) takes
//   the place of the first, so Back never shows the same page again.
// - The browser's own back button works too: landing on the page before pops the list.
(() => {
  const KEY = "wattsitter-pages";
  const here = location.pathname + location.search;
  const path = (url) => url.split("?")[0];
  let pages = [];
  try { pages = JSON.parse(sessionStorage.getItem(KEY) || "[]"); } catch (_) {}
  if (!Array.isArray(pages)) pages = [];
  if (path(here) !== "/login") {
    const top = pages[pages.length - 1];
    if (pages.length > 1 && pages[pages.length - 2] === here) pages.pop();  // went back
    else if (top && path(top) === path(here)) pages[pages.length - 1] = here;  // same page
    else pages.push(here);
    pages = pages.slice(-20);
    try { sessionStorage.setItem(KEY, JSON.stringify(pages)); } catch (_) {}
  }
  document.addEventListener("click", (e) => {
    const a = e.target.closest && e.target.closest("a[data-back]");
    const before = pages.length > 1 ? pages[pages.length - 2] : null;
    if (!a || !before || path(before) === path(here)) return;
    e.preventDefault();
    location.assign(before);
  });
})();
