// A run's steps, with no reload (UI review). Each step link keeps ?step=N, so a page with no
// script still opens the step as before.
// - Desktop: every step's card sits on the right and the steps stay on the left. A tap on a
//   step scrolls to its card; scrolling marks the step whose card is at the top.
// - Phone: each card opens right under its step. A tap opens it, a second tap closes it.
(() => {
  const wide = window.matchMedia("(min-width: 1024px)");
  const links = [...document.querySelectorAll(".steps .step-row")];
  const cards = links.map((a) => document.getElementById(`step-${new URL(a.href).searchParams.get("step")}`));
  if (!links.length || cards.some((c) => !c)) return;
  const home = cards[0].parentElement;  // the right column, where a desktop shows the cards
  let held = 0;  // while a tap's smooth scroll runs, scrolling marks nothing
  const mark = (i) => {
    links.forEach((a) => a.removeAttribute("aria-current"));
    links[i].setAttribute("aria-current", "true");
    history.replaceState(null, "", links[i].href);
  };
  const open = (i, on) => {
    cards[i].classList.toggle("open", on);
    links[i].setAttribute("aria-expanded", on ? "true" : "false");
  };
  const lay = () => {  // the cards under their steps on a phone, in the right column on a desktop
    cards.forEach((c, i) => {
      if (wide.matches) home.appendChild(c);
      else links[i].after(c);
      open(i, !wide.matches && links[i].getAttribute("aria-current") === "true");
    });
    if (wide.matches) links.forEach((a) => a.removeAttribute("aria-expanded"));
  };
  document.addEventListener("click", (e) => {
    const i = links.indexOf(e.target.closest && e.target.closest(".steps .step-row"));
    if (i < 0) return;
    e.preventDefault();
    if (!wide.matches) {
      const shut = cards[i].classList.contains("open");
      cards.forEach((_, n) => open(n, false));
      if (!shut) { open(i, true); mark(i); links[i].scrollIntoView({ block: "nearest" }); }
      return;
    }
    mark(i);
    held = Date.now() + 900;
    cards[i].scrollIntoView({ behavior: "smooth", block: "start" });
  });
  let queued = false;
  const spy = () => {
    queued = false;
    if (!wide.matches || Date.now() < held) return;
    const bottom = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2;
    const line = window.innerHeight * 0.3;
    let i = 0;
    cards.forEach((c, n) => { if (c.getBoundingClientRect().top <= line) i = n; });
    i = bottom ? cards.length - 1 : i;
    if (links[i].getAttribute("aria-current") !== "true") mark(i);
  };
  window.addEventListener("scroll", () => {
    if (!queued) { queued = true; window.requestAnimationFrame(spy); }
  }, { passive: true });
  wide.addEventListener("change", lay);
  lay();
  const asked = new URLSearchParams(window.location.search).has("step");  // a link to one step
  const picked = document.querySelector(".step-detail.picked");
  if (wide.matches && asked && picked && picked !== cards[0]) {
    held = Date.now() + 300;
    picked.scrollIntoView({ block: "start" });
  }
})();
