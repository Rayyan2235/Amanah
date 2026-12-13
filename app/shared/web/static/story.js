// The moving story (plan 12.8). story-frame.js says where everything is at one moment; this reads
// the scroll and writes it. Without it, or with motion off, the still story stays as it is.
(() => {
  const { SLIP, getLayout, getFrame, getSheet } = StoryFrame;
  const LOWEST = 520;
  // story.css asks the same question. The stage's own width leaves the scrollbar out, so it cannot.
  const WIDE = matchMedia("(min-width: 960px)");
  const root = document.documentElement;
  const story = document.querySelector(".story");
  if (!story) return;
  const track = story.querySelector(".track");
  const stage = story.querySelector(".stage");
  const plane = story.querySelector(".plane");
  const chapters = [...story.querySelectorAll(".chapter")];
  const sheetWords = story.querySelector(".wide .words");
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

  // One chapter of scroll. The stage itself stays for one window height more, and opens on 1.
  const chapterLength = () => (track.offsetHeight - stage.offsetHeight) / 4;
  const start = () => track.getBoundingClientRect().top + scrollY - bar.offsetHeight;
  const positionNow = () => 1 + (scrollY - start()) / chapterLength();

  function build() {
    const count = WIDE.matches ? 25 : 15;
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
    const stacked = WIDE.matches ? chapters.filter((chapter) => chapter.matches(".wide")) : chapters;
    write(story, "--strip", "auto");
    const strip = Math.max(...stacked.map((chapter) => chapter.offsetHeight));
    write(story, "--strip", `${strip}px`);
    const edge = parseFloat(getComputedStyle(story.querySelector(".first")).paddingLeft);
    layout = getLayout(stage.clientWidth, height, strip, { edge, wide: WIDE.matches });
    drawn = null;
  }

  const place = ({ x, y, turn, scale }) =>
    `translate(${(x - SLIP.width / 2).toFixed(2)}px, ${(y - SLIP.height / 2).toFixed(2)}px) scale(${scale.toFixed(4)}) rotate(${turn}deg)`;

  function draw() {
    waiting = 0;
    if (!layout) return;
    at = positionNow();
    below = story.getBoundingClientRect().bottom;
    const frame = getFrame(at, layout);
    if (frame.position === drawn) return;
    drawn = frame.position;
    const { camera } = frame;
    write(plane, "transform", `translate(${camera.x.toFixed(2)}px, ${camera.y.toFixed(2)}px) scale(${camera.scale.toFixed(4)})`);
    [...frame.slips, frame.original].forEach((slip, i) => {
      show(slips[i], slip.opacity);
      if (slip.opacity) write(slips[i], "transform", place(slip));
    });
    chapters.forEach((chapter, i) => {
      const strength = frame.words[i];
      const sheet = chapter.contains(sheetWords) && getSheet(strength);
      write(chapter, "opacity", (sheet ? sheet.paper : strength).toFixed(3));
      if (sheet) write(sheetWords, "opacity", sheet.words.toFixed(3));
    });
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
      for (const element of [story, ...chapters, sheetWords]) element.removeAttribute("style");
      if (root.dataset.story !== "folded") returnToPlace();
    }
  }

  // The same moment of the story after its height changed, or the same place below it.
  function returnToPlace() {
    // The opening is the same height either way.
    if (at < 1) return;
    if (at > 5) scrollBy({ top: story.getBoundingClientRect().bottom - below, behavior: "instant" });
    else if (layout) scrollTo({ top: start() + (at - 1) * chapterLength(), behavior: "instant" });
    else chapters[Math.round(at) - 1].scrollIntoView({ behavior: "instant" });
  }

  // In the still story: the chapter nearest the top of the window, 0 for the opening, 6 below it.
  const nearest = () => {
    const parts = [story, ...chapters, document.querySelector("#flow")];
    const away = parts.map((part) => Math.abs(part.getBoundingClientRect().top - bar.offsetHeight));
    return away.indexOf(Math.min(...away));
  };

  addEventListener("scroll", drawSoon, { passive: true });
  new MutationObserver(settle).observe(root, { attributeFilter: ["data-motion", "data-story"] });
  // motion.js has changed data-motion by now. Nothing moves on the opening, so Play goes to the
  // stage. The switch just used is gone or out of sight, so focus moves to the other one.
  document.addEventListener("click", (event) => {
    if (!event.target.closest("[data-motion-switch]")) return;
    settle();
    if (layout) scrollTo({ top: start(), behavior: "instant" });
    (layout ? stage : story).querySelector("[data-motion-switch]").focus({ preventScroll: true });
  });

  let width = innerWidth;
  let wide = WIDE.matches;
  addEventListener("resize", () => {
    // On a touch screen a new height alone is the address bar hiding.
    if (innerWidth === width && matchMedia("(pointer: coarse)").matches) return;
    const crossed = wide !== WIDE.matches;
    wide = WIDE.matches;
    width = innerWidth;
    settle();
    if (!layout) return;
    if (crossed) build();
    measure();
    returnToPlace();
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
