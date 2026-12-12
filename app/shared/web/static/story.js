// The moving story (plan 12.8). story-frame.js says where everything is at one moment; this reads
// the scroll and writes it. Without it, or with motion off, the still story stays as it is.
(() => {
  const { SLIP, getLayout, getFrame } = StoryFrame;
  const LOWEST = 520;
  const root = document.documentElement;
  const story = document.querySelector(".story");
  if (!story) return;
  const stage = story.querySelector(".stage");
  const plane = story.querySelector(".plane");
  const photo = story.querySelector(".photo img");
  const chapters = [...story.querySelectorAll(".chapter")];
  const bar = document.querySelector(".topbar");
  let layout = null;
  let slips = [];
  let marks = [];
  let drawn = null;
  let waiting = 0;
  // Where the last frame left the reader. A resize has already moved everything when it is told.
  let at = 0;
  let below = 0;

  // What each element was last given, so a frame that changes nothing writes nothing.
  let written = new Map();
  const write = (element, name, value) => {
    if (!written.has(element)) written.set(element, {});
    if (written.get(element)[name] === value) return;
    written.get(element)[name] = value;
    element.style.setProperty(name, value);
  };
  const show = (element, opacity) => {
    write(element, "opacity", opacity.toFixed(3));
    write(element, "visibility", opacity ? "visible" : "hidden");
  };

  // One chapter of scroll. The stage itself stays for one window height more.
  const chapterLength = () => (story.offsetHeight - stage.offsetHeight) / 5;
  const start = () => story.getBoundingClientRect().top + scrollY - bar.offsetHeight;
  const positionNow = () => (scrollY - start()) / chapterLength();

  function build() {
    const count = innerWidth < 960 ? 15 : 25;
    const copy = document.querySelector("#story-copy").content.firstElementChild;
    const appeal = document.querySelector("#story-appeal").content.firstElementChild;
    const original = document.querySelector("#story-original").content.firstElementChild;
    slips = Array.from({ length: count }, (_, i) => (i ? copy : appeal).cloneNode(true));
    const last = original.cloneNode(true);
    plane.replaceChildren(...slips, last);
    slips.push(last);
    // The differing characters of the appeal's pay line, each with what stood there before.
    const before = [...last.querySelectorAll("mark")].map((mark) => mark.textContent);
    marks = [...slips[0].querySelectorAll("mark")].map((mark, i) => ({
      mark,
      before: before[i] ?? "",
      after: mark.textContent,
    }));
  }

  function measure() {
    const height = innerHeight - bar.offsetHeight;
    // From 960 the words stand beside the slips, and only chapter 2 needs the strip.
    const stacked = innerWidth < 960 ? chapters : chapters.filter((chapter) => chapter.matches(".wide"));
    write(story, "--strip", "auto");
    const strip = Math.max(...stacked.map((chapter) => chapter.offsetHeight));
    write(story, "--strip", `${strip}px`);
    const first = story.querySelector(".strip");
    const opening = first.offsetHeight;
    const edge = parseFloat(getComputedStyle(first).paddingLeft);
    const ratio = photo.naturalWidth / photo.naturalHeight || 1.5;
    layout = getLayout(stage.clientWidth, height, strip, { opening, ratio, edge });
    write(story, "--opening-strip", `${opening}px`);
    write(photo, "width", `${layout.photo.width}px`);
    write(photo, "height", `${layout.photo.height}px`);
    drawn = null;
  }

  const place = ({ x, y, scale }) =>
    `translate(${(x - SLIP.width / 2).toFixed(2)}px, ${(y - SLIP.height / 2).toFixed(2)}px) scale(${scale.toFixed(4)})`;

  function draw() {
    waiting = 0;
    if (!layout) return;
    at = positionNow();
    below = story.getBoundingClientRect().bottom;
    const frame = getFrame(at, layout);
    if (frame.position === drawn) return;
    drawn = frame.position;
    const { camera } = frame;
    const { clip } = frame.photo;
    write(plane, "transform", `translate(${camera.x.toFixed(2)}px, ${camera.y.toFixed(2)}px) scale(${camera.scale.toFixed(4)}) rotateX(${camera.tiltX.toFixed(2)}deg) rotateZ(${camera.tiltZ.toFixed(2)}deg)`);
    [...frame.slips, frame.original].forEach((slip, i) => {
      show(slips[i], slip.opacity);
      if (slip.opacity) write(slips[i], "transform", place(slip));
    });
    show(photo, frame.photo.opacity);
    write(photo, "transform", `translate(${frame.photo.x.toFixed(2)}px, ${frame.photo.y.toFixed(2)}px) scale(${frame.photo.scale.toFixed(4)})`);
    write(photo, "clip-path", `inset(${[clip.top, clip.right, clip.bottom, clip.left].map((side) => `${side.toFixed(2)}px`).join(" ")})`);
    write(story, "--opening", frame.words[0].toFixed(3));
    write(story, "--opening-shown", frame.words[0] ? "visible" : "hidden");
    chapters.forEach((chapter, i) => write(chapter, "opacity", frame.words[i + 1].toFixed(3)));
    for (const { mark, before, after } of marks) {
      const changed = Math.round(frame.pay * Math.max(before.length, after.length));
      const text = after.slice(0, changed) + before.slice(changed);
      if (mark.textContent !== text) mark.textContent = text;
      mark.classList.toggle("same", changed === 0);
    }
  }

  const drawSoon = () => {
    if (layout && !waiting) waiting = requestAnimationFrame(draw);
  };

  // Moving or still, whichever the page now asks for, at the same place in the story.
  function settle() {
    const moves =
      root.dataset.motion === "on" &&
      root.dataset.story !== "folded" &&
      innerHeight - bar.offsetHeight >= LOWEST;
    if (moves === Boolean(layout)) return;
    if (moves) {
      at = nearest();
      below = story.getBoundingClientRect().bottom;
      build();
      story.dataset.stage = "";
      measure();
      returnToPlace();
      draw();
    } else {
      delete story.dataset.stage;
      layout = null;
      written = new Map();
      plane.replaceChildren();
      for (const element of [story, photo, ...chapters]) element.removeAttribute("style");
      if (root.dataset.story !== "folded") returnToPlace();
    }
  }

  // The same moment of the story after its height changed, or the same place below it.
  function returnToPlace() {
    const chapter = Math.round(at);
    if (at > 5) scrollBy({ top: story.getBoundingClientRect().bottom - below, behavior: "instant" });
    else if (layout) scrollTo({ top: at > 0 ? start() + at * chapterLength() : scrollY, behavior: "instant" });
    else if (chapter > 0) chapters[chapter - 1].scrollIntoView({ behavior: "instant" });
    else scrollTo({ top: 0, behavior: "instant" });
  }

  // In the still story: the chapter nearest the top of the window, 0 for the opening, 6 below it.
  const nearest = () => {
    const parts = [story, ...chapters, document.querySelector("#flow")];
    const away = parts.map((part) => Math.abs(part.getBoundingClientRect().top - bar.offsetHeight));
    return away.indexOf(Math.min(...away));
  };

  addEventListener("scroll", drawSoon, { passive: true });
  new MutationObserver(settle).observe(root, { attributeFilter: ["data-motion", "data-story"] });
  // motion.js has changed data-motion by now. Play starts the story from its beginning.
  document.addEventListener("click", (event) => {
    if (!event.target.closest("[data-motion-switch]")) return;
    settle();
    if (layout) scrollTo({ top: 0, behavior: "instant" });
  });

  let width = innerWidth;
  addEventListener("resize", () => {
    // On a touch screen a new height alone is the address bar hiding.
    if (innerWidth === width && matchMedia("(pointer: coarse)").matches) return;
    const crossed = width < 960 !== innerWidth < 960;
    width = innerWidth;
    settle();
    if (!layout) return;
    if (crossed) build();
    measure();
    returnToPlace();
    draw();
  });
  photo.addEventListener("load", () => {
    if (!layout) return;
    measure();
    draw();
  });
  // The strip's height depends on the font.
  document.fonts.ready.then(() => {
    if (!layout) return;
    measure();
    draw();
  });
  settle();
})();
