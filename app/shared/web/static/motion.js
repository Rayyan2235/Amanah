// Runs in the head, before the first paint (plan 12.7 and 12.8), so nothing is drawn and then
// taken away. It sets data-motion (on or off) and data-story (folded, or not there) on <html>.
(() => {
  const root = document.documentElement;
  const STORY = "amanah-story";
  const MOTION = "amanah-motion";

  // A private window can refuse storage. The page then forgets, and still works.
  const read = (key) => {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  };
  const write = (key, value) => {
    try {
      localStorage.setItem(key, value);
    } catch {
      // Refused: the story shows again next time.
    }
  };

  // The visitor's own choice first, then the system setting.
  const system = matchMedia("(prefers-reduced-motion: reduce)");
  const setMotion = () => {
    root.dataset.motion = read(MOTION) ?? (system.matches ? "off" : "on");
  };
  setMotion();
  system.addEventListener("change", setMotion);

  // An address with a # asks for a part of the page, and a returning visitor wants the form.
  if (location.hash || read(STORY)) root.dataset.story = "folded";

  const seen = () => write(STORY, "seen");
  document.addEventListener("submit", seen);
  document.addEventListener("click", (event) => {
    if (event.target.closest('a[href$="#check"]')) {
      seen();
      // A card has taken the form's place, so the form is a new page away. A click that opens
      // another tab gets there by itself.
      if (!document.querySelector("#check") && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
        event.preventDefault();
        location.assign("/");
      }
    }
    if (event.target.closest("[data-motion-switch]")) {
      write(MOTION, root.dataset.motion === "on" ? "off" : "on");
      setMotion();
    }
    if (!event.target.closest("[data-unfold]")) return;
    delete root.dataset.story;
    scrollTo(0, 0);
    document.querySelector(".story h1").focus({ preventScroll: true });
  });

  // Reaching the form block is the end of the story.
  document.addEventListener("DOMContentLoaded", () => {
    const end = document.querySelector("#flow");
    if (!end) return;
    const watch = new IntersectionObserver(
      ([entry]) => {
        if (!entry.isIntersecting || root.dataset.story === "folded") return;
        seen();
        watch.disconnect();
      },
      { threshold: 0.5 },
    );
    watch.observe(end);
  });
})();
