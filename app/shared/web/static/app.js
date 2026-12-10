// Amanah's one script of its own (plan 9.1). The page works without it; it only adds comfort.

// Plan 9.8: Copy link shows only where the clipboard can be written. Its words come from the
// template: the button's own label, its data-copied label and its data-failed line.
function showCopy(root) {
  if (!navigator.clipboard) return;
  root.querySelectorAll("[data-copy]").forEach((button) => {
    button.hidden = false;
  });
}

document.addEventListener("DOMContentLoaded", () => showCopy(document));
document.addEventListener("htmx:load", (event) => showCopy(event.target));

document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-copy]");
  if (!button) return;
  button.dataset.label ??= button.textContent;
  const status = document.querySelector("[data-copy-status]");
  const note = button.parentElement.querySelector("[data-copy-note]");
  let copied = true;
  try {
    await navigator.clipboard.writeText(button.dataset.copy);
  } catch {
    copied = false; // Refused: say so, and point to the link that still works.
  }
  const words = copied ? button.dataset.copied : button.dataset.failed;
  button.textContent = copied ? words : button.dataset.label;
  if (note) {
    note.textContent = copied ? "" : words;
    note.hidden = copied;
  }
  if (status) status.textContent = words;
  clearTimeout(button.copyTimer);
  button.copyTimer = setTimeout(
    () => {
      button.textContent = button.dataset.label;
      if (note) note.hidden = true;
      if (status) status.textContent = "";
    },
    copied ? 2000 : 4000,
  );
});

// Plan 9.5: a seconds counter while the check runs. It is aria-hidden, so a screen reader hears
// "Checking" once. Its words come from the template; it stops on any end of the request. The
// block sits below the composer, so it is scrolled to as little as needed; focus stays put.
let counterTimer;

function stopCounter() {
  clearInterval(counterTimer);
}

document.addEventListener("htmx:beforeRequest", (event) => {
  const counter = event.target.querySelector?.("[data-counter]");
  if (!counter) return;
  const limit = Number(counter.dataset.limit);
  const started = Date.now();
  const show = () => {
    const seconds = Math.floor((Date.now() - started) / 1000);
    counter.textContent =
      seconds > limit ? counter.dataset.still : `${seconds} ${counter.dataset.counting}`;
  };
  stopCounter();
  show();
  counterTimer = setInterval(show, 1000);
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  // The block shows once htmx marks the request, so scroll on the next frame.
  requestAnimationFrame(() =>
    counter
      .closest(".checking")
      .scrollIntoView({ block: "nearest", behavior: reduced ? "auto" : "smooth" }),
  );
});

for (const name of ["htmx:afterRequest", "htmx:timeout", "htmx:sendError", "htmx:sendAbort"]) {
  document.addEventListener(name, stopCounter);
}
