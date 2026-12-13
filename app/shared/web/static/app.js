// Amanah's one script of its own (plan 9.1). The page works without it; it only adds comfort.

// Plan 9.8: Copy link shows only where the clipboard can be written. Its words come from the
// template: the button's own label, its data-copied label and its data-failed line.
function showCopy(root) {
  if (!navigator.clipboard) return;
  within(root, "[data-copy]").forEach((button) => {
    button.hidden = false;
  });
}

// The root itself as well as what it holds: htmx:load fires on each swapped-in element.
function within(root, selector) {
  const own = root.matches?.(selector) ? [root] : [];
  return [...own, ...root.querySelectorAll(selector)];
}

function setUp(root) {
  showCopy(root);
  setUpDrop(root);
}

document.addEventListener("DOMContentLoaded", () => setUp(document));
document.addEventListener("htmx:load", (event) => setUp(event.target));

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
  // The block shows once htmx marks the request, so scroll on the next frame.
  requestAnimationFrame(() => bringIntoView(counter.closest(".checking")));
});

// Scroll as little as needed; it glides only where the system allows motion. Focus does not move.
function bringIntoView(element) {
  const moves = matchMedia("(prefers-reduced-motion: no-preference)").matches;
  element.scrollIntoView({ block: "nearest", behavior: moves ? "smooth" : "auto" });
}

for (const name of ["htmx:afterRequest", "htmx:timeout", "htmx:sendError", "htmx:sendAbort"]) {
  document.addEventListener(name, stopCounter);
}

// An answer takes the form's place, so its top is what is on screen.
document.addEventListener("htmx:afterSwap", (event) => {
  if (event.target.id === "flow") scrollTo({ top: 0, behavior: "instant" });
});

// Where a card has taken the form's place, the form is a new page away. A click that opens another
// tab gets there by itself.
document.addEventListener("click", (event) => {
  if (!event.target.closest('a[href$="#check"]') || document.querySelector("#check")) return;
  if (event.ctrlKey || event.metaKey || event.shiftKey) return;
  event.preventDefault();
  location.assign("/");
});

// Plan 9.2: drop or paste screenshots, with thumbnails. The native file input stays the way in
// without a script. The chosen files live in one DataTransfer handed to that input, so the form
// posts as before. The page refuses in the server's words and limits; the server stays the rule.
function setUpDrop(root) {
  within(root, "[data-drop]").forEach((zone) => {
    if (zone.dataset.ready) return;
    zone.dataset.ready = "true";
    const input = zone.querySelector('input[type="file"]');
    const types = input.accept.split(",");
    const names = zone.querySelector("[data-files]");
    const thumbs = zone.querySelector("[data-thumbs]");
    const error = zone.querySelector("[data-file-error]");
    const hint = zone.querySelector("[data-drop-hint]");
    const files = [];
    let urls = [];

    const freeUrls = () => {
      urls.forEach((url) => URL.revokeObjectURL(url));
      urls = [];
    };

    // Two pasted screenshots are both image.png, so a repeated name gets its position.
    const shownNames = (list) =>
      list.map((file, index) =>
        list.filter((other) => other.name === file.name).length > 1
          ? `${file.name} (${index + 1})`
          : file.name,
      );
    let shown = [];

    const thumb = (file, index) => {
      const url = URL.createObjectURL(file);
      urls.push(url);
      const image = document.createElement("img");
      image.src = url;
      image.alt = "";
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "link-button";
      remove.textContent = zone.dataset.remove;
      remove.setAttribute("aria-label", `${zone.dataset.remove} ${shown[index]}`);
      remove.addEventListener("click", () => {
        files.splice(index, 1);
        sync();
        input.focus();
      });
      const item = document.createElement("li");
      item.append(image, remove);
      return item;
    };

    const sync = () => {
      const transfer = new DataTransfer();
      files.forEach((file) => transfer.items.add(file));
      input.files = transfer.files;
      shown = shownNames(files);
      names.textContent = shown.join(", ");
      freeUrls();
      thumbs.replaceChildren(...files.map(thumb));
    };

    const add = (list) => {
      let refusal = "";
      for (const file of list) {
        if (!types.includes(file.type)) refusal = zone.dataset.wrongFormat;
        else if (file.size > Number(zone.dataset.maxBytes)) refusal = zone.dataset.tooLarge;
        else if (files.length >= Number(zone.dataset.maxFiles)) refusal = zone.dataset.tooMany;
        else files.push(file);
      }
      error.textContent = refusal;
      error.hidden = !refusal;
      sync();
      // Plan 9.11: the thumbnails push the button down, so the donor sees it again after each add.
      bringIntoView(zone.querySelector(".button"));
    };

    const showTarget = (on) => {
      zone.classList.toggle("dragover", on);
      hint.hidden = !on;
    };

    input.addEventListener("change", () => add([...input.files]));
    input.form.addEventListener("submit", freeUrls);
    zone.addEventListener("dragover", (event) => {
      if (!event.dataTransfer.types.includes("Files")) return;
      event.preventDefault();
      showTarget(true);
    });
    zone.addEventListener("dragleave", (event) => {
      if (!zone.contains(event.relatedTarget)) showTarget(false);
    });
    zone.addEventListener("drop", (event) => {
      if (!event.dataTransfer.files.length) return;
      event.preventDefault();
      showTarget(false);
      add([...event.dataTransfer.files]);
    });
    // Only image items are taken; pasted text still goes into the text area as normal.
    zone.addEventListener("paste", (event) => {
      const images = [...event.clipboardData.files].filter((file) => file.type.startsWith("image/"));
      if (!images.length) return;
      if (!event.clipboardData.types.includes("text/plain")) event.preventDefault();
      add(images);
    });
  });
}

// A file dropped beside the sheet would make the browser open it in place of the page and lose
// what the donor typed, so outside the sheet a file drag is cancelled and nothing else happens.
["dragover", "drop"].forEach((type) => {
  document.addEventListener(type, (event) => {
    if (event.dataTransfer?.types.includes("Files") && !event.target.closest?.("[data-drop]")) {
      event.preventDefault();
    }
  });
});
