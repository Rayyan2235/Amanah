// Where everything in the story is at one moment (plan 12.8). Two pure functions that touch no
// page: story.js writes what they return. Positions run from chapter 1 to chapter 5.
const StoryFrame = (() => {
  // story.css gives a slip on the stage this size.
  const SLIP = { width: 340, height: 412 };
  const GAP = 24;
  // How far each copy lies turned, in degrees, as sheets dropped on a table. The first stays
  // straight, because it is the one chapter 3 speaks of.
  const TURNS = [0, -3, 2.5, -1.5, 4, -4.5, 1.5, 3, -2.5, 5, -1, -3.5, 2, 4.5, -2];
  const MOST = (5 * Math.PI) / 180;

  const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
  const mix = (from, to, part) => from + (to - from) * part;
  const part = (position, start, end) => clamp((position - start) / (end - start), 0, 1);
  const ease = (position, start, end) => {
    const t = part(position, start, end);
    return t * t * (3 - 2 * t);
  };
  const mixAll = (from, to, t) =>
    Object.fromEntries(Object.keys(from).map((key) => [key, mix(from[key], to[key], t)]));

  // Half the window that a slip turned the most can cover.
  const reach = (scale) => ({
    x: (scale * (SLIP.width * Math.cos(MOST) + SLIP.height * Math.sin(MOST))) / 2,
    y: (scale * (SLIP.width * Math.sin(MOST) + SLIP.height * Math.cos(MOST))) / 2,
  });

  // strip is the height kept for words at the bottom; edge is where the page's content starts;
  // wide says the words stand beside the slips.
  function getLayout(width, height, strip, { edge, wide }) {
    const foot = 60;
    const words = wide
      ? { x: edge, y: 0, width: Math.min(470, 0.37 * width), height }
      : { x: 0, y: height - strip, width, height: strip };
    // The room slips keep to: beside the words up to the page's right edge, or above them.
    const left = wide ? words.x + words.width + 48 : 16;
    const room = wide
      ? { x: left, y: GAP, width: width - Math.max(56, edge) - left, height: height - GAP - foot }
      : { x: left, y: 16, width: width - 2 * left, height: height - strip - 2 * 16 };
    const middle = { x: room.x + room.width / 2, y: room.y + room.height / 2 };
    const one = Math.min(1, room.width / SLIP.width, room.height / SLIP.height);
    const two = Math.min(0.86, one, (room.width - GAP) / (2 * SLIP.width));
    const open = { x: width / 2, y: (height - strip) / 2 };

    const near = { ...middle, scale: one };
    // Half the size, or a little more when the copies would not fill a large stage.
    const pitch = { x: SLIP.width + GAP, y: SLIP.height + GAP };
    const count = wide ? 25 : 15;
    const full = Math.sqrt((1.4 * width * (height - strip)) / (count * pitch.x * pitch.y));
    const far = { ...open, scale: clamp(full, 0.5 * one, 0.75 * one) };
    const pair = { ...middle, scale: two };

    // The copies: the places in the plane that fill the open stage best, the middle one first.
    const places = [];
    for (let column = -6; column <= 6; column++) {
      for (let row = -6; row <= 6; row++) {
        const [x, y] = [column * pitch.x, row * pitch.y];
        const off = Math.max(Math.abs(x) / width, Math.abs(y) / (height - strip));
        places.push({ x, y, off, ring: Math.max(Math.abs(column), Math.abs(row)) });
      }
    }
    places.sort((a, b) => a.off - b.off);
    const layout = { width, height, strip, words, near, far, pair, pairX: (SLIP.width + GAP / two) / 2 };
    const copies = places.slice(0, count).map(({ x, y, ring }) => {
      const start = 1.12 + 0.07 * ring;
      // A copy whose place is still under the first words waits until they are gone.
      for (let position = WORDS[0].out[1]; position > start; position -= 0.02) {
        if (covers(words, { x, y }, outward(position, layout))) {
          return { x, y, start: WORDS[0].out[1] };
        }
      }
      return { x, y, start };
    });
    return { ...layout, copies };
  }

  const covers = (words, { x, y }, camera) => {
    const [left, top] = [camera.x + camera.scale * x, camera.y + camera.scale * y];
    const { x: across, y: down } = reach(camera.scale);
    return (
      left - across < words.x + words.width && left + across > words.x &&
      top - down < words.y + words.height && top + down > words.y
    );
  };

  // When each chapter's words come in and go out. The first are there from the start.
  const WORDS = [
    { out: [1.3, 1.48] },
    { in: [1.66, 1.88], out: [2.3, 2.48] },
    { in: [2.66, 2.88], out: [3.36, 3.52] },
    { in: [3.66, 3.88], out: [4.3, 4.48] },
    { in: [4.58, 4.8] },
  ];

  const outward = (position, { near, far }) => mixAll(near, far, ease(position, 1.12, 1.88));

  function getCamera(position, layout) {
    const { near, far, pair } = layout;
    if (position < 2.12) return outward(position, layout);
    if (position < 3.36) return mixAll(far, near, ease(position, 2.12, 2.88));
    if (position < 4.3) return mixAll(near, pair, ease(position, 3.36, 3.84));
    return mixAll(pair, near, ease(position, 4.3, 4.8));
  }

  function getFrame(asked, layout) {
    const position = clamp(asked, 1, 5);
    const beside = ease(position, 3.36, 3.84);
    // The camera moves in once the appeal is nearly gone, or it would grow into the words.
    const alone = ease(position, 4.3, 4.8);
    const gone = 1 - ease(position, 2.25, 2.64);
    const slips = layout.copies.map(({ x, y, start }, i) => {
      if (i === 0) {
        return { x: -layout.pairX * beside, y: 0, turn: 0, scale: 1, opacity: 1 - ease(position, 4.15, 4.42) };
      }
      const here = ease(position, start, start + 0.3);
      return { x, y, turn: TURNS[i % TURNS.length], scale: mix(0.94, 1, here), opacity: here * gone };
    });
    return {
      position,
      camera: getCamera(position, layout),
      slips,
      original: {
        // It comes in from the right, so it never crosses the appeal.
        x: mix(layout.pairX, 0, alone) + (1 - beside) * 0.6 * SLIP.width,
        y: 0,
        turn: 0,
        scale: 1,
        opacity: ease(position, 3.42, 3.84),
      },
      // How much of the pay line has changed.
      pay: part(position, 2.88, 3),
      words: WORDS.map(
        (chapter) =>
          (chapter.in ? ease(position, ...chapter.in) : 1) *
          (chapter.out ? 1 - ease(position, ...chapter.out) : 1),
      ),
    };
  }

  // Chapter 2's words lie on paper over the slips, so the paper comes first and leaves last.
  const getSheet = (strength) => ({
    paper: Math.min(1, 2 * strength),
    words: Math.max(0, 2 * strength - 1),
  });

  return { SLIP, getLayout, getFrame, getSheet };
})();
