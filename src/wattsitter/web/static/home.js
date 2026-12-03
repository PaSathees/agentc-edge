// Home on a wide screen: load the Patterns charts into their slot. Phones skip them (the
// Patterns row links there). A script file, not an htmx trigger filter: filters need eval,
// which the content policy forbids (web/headers.py).
(() => {
  const slot = document.querySelector(".patterns-slot");
  if (slot && window.htmx && window.matchMedia("(min-width: 768px)").matches) {
    window.htmx.ajax("GET", "/patterns", { target: slot, swap: "outerHTML" });
  }
})();
