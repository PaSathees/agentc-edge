// Every chat in the browser: keep the newest message in view, grow the message box, send
// with Enter on a desktop, talk instead of typing, and hear the replies. Voice uses only
// the browser's own speech features, so nothing is installed. Browsers allow the mic on
// https pages only.
(() => {
  const main = document.querySelector("main");
  const chat = document.getElementById("chat");
  const form = document.querySelector("footer.msgbar form");
  const box = form && form.querySelector("textarea");
  if (!main || !chat || !box) return;

  // Scrolling: open at the newest message, and follow new words as they arrive,
  // unless the owner has scrolled up to read something older.
  let follow = true;
  const toEnd = () => { main.scrollTop = main.scrollHeight; };
  main.addEventListener("scroll", () => {
    follow = main.scrollHeight - main.scrollTop - main.clientHeight < 80;
  }, { passive: true });
  new MutationObserver(() => { if (follow) toEnd(); })
    .observe(chat, { childList: true, subtree: true, characterData: true });
  toEnd();
  form.addEventListener("submit", () => { follow = true; });
  // Empty the box once the message is sent (here, not in an hx-on attribute: those need
  // eval, which the content policy forbids).
  form.addEventListener("htmx:afterRequest", (e) => {
    if (e.target === form && e.detail.successful) form.reset();
  });

  // A starter on a fresh Ask chat asks its question; the starters and the recent chats
  // go once something is asked.
  const gone = () => ["starters", "recent"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.remove();
  });
  form.addEventListener("submit", gone);
  document.querySelectorAll("button.starter").forEach((b) => b.addEventListener("click", () => {
    box.value = b.textContent;
    form.requestSubmit();
  }));

  // iPhone: the keyboard covers the bottom of the screen and pans the page. The chat is
  // held to the part still seen (its top and height), so nothing jumps, and the tab bar
  // hides while typing (body.typing), so the talk keeps its room.
  const view = window.visualViewport;
  if (view) {
    const size = () => {
      document.body.style.setProperty("--seen-h", view.height + "px");
      document.body.style.setProperty("--seen-top", view.offsetTop + "px");
      if (follow) toEnd();
    };
    view.addEventListener("resize", size);
    view.addEventListener("scroll", size);
    size();
  }
  box.addEventListener("focus", () => document.body.classList.add("typing"));
  box.addEventListener("blur", () => {
    document.body.classList.remove("typing");
    setTimeout(() => window.scrollTo(0, 0), 100);
  });

  // While an answer is on its way: Send waits (a second tap would send twice), and if no
  // answer comes in time, say so with a way to load the chat again. Once an answer with a
  // run has come, the header's link to this chat's log shows.
  const send = form.querySelector("button.primary");
  const log = document.getElementById("chat-log");
  const LATE_MS = 120000;
  let late = null;
  const watch = () => {
    const waiting = chat.querySelector('.reply[aria-busy="true"]');
    send.disabled = Boolean(waiting);
    if (log && log.hidden && chat.querySelector(".chip.run")) log.hidden = false;
    if (waiting && !late) late = setTimeout(() => stuck(waiting), LATE_MS);
    if (!waiting && late) { clearTimeout(late); late = null; }
  };
  const stuck = (reply) => {
    late = null;
    if (!reply.isConnected) return;
    reply.removeAttribute("aria-busy");
    reply.querySelector(".bubble").innerHTML =
      'No answer came. <button type="button" class="btn btn-secondary again">Load the chat again</button>';
    reply.querySelector(".again").addEventListener("click", () => location.reload());
    watch();
  };
  new MutationObserver(watch).observe(chat, { childList: true, subtree: true, attributes: true,
                                              attributeFilter: ["aria-busy"] });
  watch();

  // The message box grows with the text, up to a few lines, and shrinks after sending.
  const fit = () => {
    box.style.height = "auto";
    box.style.height = Math.min(box.scrollHeight + 2, 160) + "px";
  };
  box.addEventListener("input", fit);
  form.addEventListener("reset", () => setTimeout(fit));

  // Enter sends where there is a mouse; Shift+Enter adds a line. Phones keep Enter as a
  // new line: their keyboards have no Shift+Enter.
  const desk = window.matchMedia("(hover: hover) and (pointer: fine)");
  box.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.shiftKey || e.isComposing || !desk.matches) return;
    e.preventDefault();
    if (box.value.trim()) form.requestSubmit();
  });

  // The "more" menu closes on a tap anywhere else.
  const menu = document.querySelector("details.menu");
  document.addEventListener("click", (e) => {
    if (menu && menu.open && !menu.contains(e.target)) menu.open = false;
  });

  // Read aloud. iPhones speak only after a tap on the page, so the first tap
  // (the speaker button, or any tap later) starts the voice once.
  const speak = document.getElementById("speak");
  const voice = "speechSynthesis" in window ? window.speechSynthesis : null;
  let on = false;
  let woken = false;
  const wake = () => {
    if (!voice || woken) return;
    woken = true;
    voice.speak(new SpeechSynthesisUtterance(""));
  };
  const say = (text) => {
    voice.cancel();
    // short pieces: some browsers stop a long one part way
    for (const part of text.match(/[^.!?\n]+[.!?]*/g) || []) {
      if (part.trim()) voice.speak(new SpeechSynthesisUtterance(part.trim()));
    }
  };
  const show = () => { speak.setAttribute("aria-pressed", String(on)); };
  if (voice && speak) {
    speak.hidden = false;
    try { on = localStorage.getItem("wattsitter-speak") === "1"; } catch (_) {}
    show();
    document.addEventListener("pointerdown", wake, { once: true });
    speak.addEventListener("click", () => {
      on = !on;
      show();
      try { localStorage.setItem("wattsitter-speak", on ? "1" : "0"); } catch (_) {}
      if (on) { woken = true; say("Replies will be read aloud."); } else voice.cancel();
    });
    document.body.addEventListener("htmx:load", (e) => {  // a finished reply arrived
      const el = e.detail.elt;
      if (!on || el === document.body || !el.querySelector) return;
      const said = el.matches("[data-say]") ? el : el.querySelector("[data-say]");
      if (said) say(said.textContent);
    });
  }

  // Talk. Tap the mic, speak (pauses are fine), tap stop. The words land in the box
  // to check, then Send. Browsers end listening after a silence, so it starts again
  // until the owner taps stop.
  const Listen = window.SpeechRecognition || window.webkitSpeechRecognition;
  const mic = document.getElementById("mic");
  const note = document.getElementById("heard");
  if (!Listen || !window.isSecureContext || !mic) return;
  mic.hidden = false;
  let ear = null;      // the recogniser while listening
  let before = "";     // the box's text before this round of listening
  let heard = "";      // what this round heard
  const join = (a, b) => [a.trim(), b.trim()].filter(Boolean).join(" ");
  const stop = () => {
    const e = ear;
    ear = null;
    mic.classList.remove("listening");
    mic.setAttribute("aria-label", "Talk");
    note.hidden = true;
    if (e) e.stop();
    fit();
  };
  const round = () => {
    const e = new Listen();
    e.lang = navigator.language || "en-GB";
    e.continuous = true;
    e.interimResults = true;  // the words appear as you speak
    heard = "";
    e.onresult = (r) => {
      heard = Array.from(r.results).map((x) => x[0].transcript).join(" ").replace(/\s+/g, " ");
      box.value = join(before, heard);
      fit();
    };
    e.onend = () => {
      if (ear !== e) return;  // stopped by the owner
      before = join(before, heard);  // a silence ended it: keep the words, listen again
      try { round(); } catch (_) { stop(); }
    };
    e.onerror = (err) => {
      if (err.error === "no-speech" || err.error === "aborted") return;
      box.placeholder = "Could not use the mic. Type instead.";
      stop();
    };
    ear = e;
    e.start();
  };
  mic.addEventListener("click", () => {
    wake();
    if (ear) { stop(); return; }
    before = box.value;
    mic.classList.add("listening");
    mic.setAttribute("aria-label", "Stop listening");
    note.hidden = false;
    try { round(); } catch (_) { stop(); }
  });
  form.addEventListener("submit", () => { if (ear) stop(); });
})();
