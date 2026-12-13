// The wall beside the story changes with the words on the screen: data-step on .side is the number
// of the last part whose top has come far enough up, 0 for the form. app.css holds each state.
(() => {
  const side = document.querySelector(".side[data-step]");
  const parts = [...document.querySelectorAll("#flow, .step")];
  const inView = new Set();
  const phone = matchMedia("(width < 960px)");
  let watch;

  const start = () => {
    watch?.disconnect();
    inView.clear();
    watch = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) inView[entry.isIntersecting ? "add" : "delete"](entry.target);
        const at = parts.findLastIndex((part) => inView.has(part));
        if (at >= 0) side.dataset.step = at;
      },
      // On a phone the wall covers the top of the screen, so the words come in lower down.
      { rootMargin: phone.matches ? "0px 0px -25% 0px" : "0px 0px -50% 0px" },
    );
    parts.forEach((part) => watch.observe(part));
  };

  phone.addEventListener("change", start);
  start();
})();
