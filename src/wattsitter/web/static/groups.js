// Edit groups: drag a device or a whole group by its row, then let go. On drop this fills
// the hidden form and sends it, the same as the up and down buttons (which need no drag).
(() => {
  const form = document.getElementById("drop");
  if (!form) return;
  let dragged = null;
  const clear = () => document.querySelectorAll(".over").forEach((el) => el.classList.remove("over"));

  // Where a drop would land: a device row (a device goes before it) or a group.
  const target = (e) => {
    if (!dragged) return null;
    const group = e.target.closest("[data-group]");
    if (!group) return null;
    const row = dragged.dataset.plug ? e.target.closest("[data-plug]") : null;
    if (row === dragged || group === dragged) return null; // let go in place: no move
    return { group, row, low: e.clientY > group.getBoundingClientRect().top + group.offsetHeight / 2 };
  };

  document.addEventListener("dragstart", (e) => {
    dragged = e.target.closest("[data-plug], [data-group]");
    if (!dragged) return;
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", dragged.dataset.plug || dragged.dataset.group);
    dragged.classList.add("moving");
  });
  document.addEventListener("dragend", () => {
    if (dragged) dragged.classList.remove("moving");
    dragged = null;
    clear();
  });
  document.addEventListener("dragover", (e) => {
    const t = target(e);
    if (!t) return;
    e.preventDefault();
    clear();
    (t.row || t.group).classList.add("over");
  });
  document.addEventListener("drop", (e) => {
    const t = target(e);
    if (!t) return;
    e.preventDefault();
    const set = (name, value) => { form.elements[name].value = value; };
    if (dragged.dataset.plug) {
      set("what", "plug");
      set("ref", dragged.dataset.plug);
      set("to", t.group.dataset.group);
      set("before", t.row ? t.row.dataset.plug : "");
    } else {
      // The top half of a group: before it. The bottom half: after it (last, at the end).
      let next = t.group;
      if (t.low) do { next = next.nextElementSibling; } while (next && !next.dataset.group);
      set("what", "group");
      set("ref", dragged.dataset.group);
      set("before", next ? next.dataset.group : "");
    }
    form.submit();
  });
})();
