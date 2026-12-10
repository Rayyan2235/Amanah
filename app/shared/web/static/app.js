// Amanah's one script of its own (plan 9.1). The page works without it; it only adds comfort.

// Plan 9.8: Copy link shows only where the clipboard can be written. Its words come from the
// template: the button's own label and its data-copied label.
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
  try {
    await navigator.clipboard.writeText(button.dataset.copy);
  } catch {
    return; // The link above stays selectable.
  }
  const status = document.querySelector("[data-copy-status]");
  button.textContent = button.dataset.copied;
  if (status) status.textContent = button.dataset.copied;
  clearTimeout(button.copiedTimer);
  button.copiedTimer = setTimeout(() => {
    button.textContent = button.dataset.label;
    if (status) status.textContent = "";
  }, 2000);
});
