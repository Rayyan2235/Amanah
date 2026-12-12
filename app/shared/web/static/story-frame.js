// Where everything in the story is at one moment (plan 12.8). Two pure functions that touch no
// page: story.js writes what they return. Positions run from 0 (the opening) to 5 (the answer).
const StoryFrame = (() => {
  // story.css gives a slip on the stage this size, with its photo in this box.
  const SLIP = { width: 340, height: 412 };
  const SLIP_PHOTO = { x: 10, y: 38, width: 320, height: 240 };
  const GAP = 24;
  // Where the photo looks, as story.css has it: object-position 44% 50%.
  const LOOK = { x: 0.44, y: 0.5 };
  const FIELD = { tiltX: 52, tiltZ: -30 };
  const FLAT = { tiltX: 0, tiltZ: 0 };

  const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
  const mix = (from, to, part) => from + (to - from) * part;
  const part = (position, start, end) => clamp((position - start) / (end - start), 0, 1);
  const ease = (position, start, end) => {
    const t = part(position, start, end);
    return t * t * (3 - 2 * t);
  };
  const mixAll = (from, to, t) =>
    Object.fromEntries(Object.keys(from).map((key) => [key, mix(from[key], to[key], t)]));

  // The CSS transform translate, scale, rotateX, rotateZ, without perspective.
  const project = (x, y, camera) => {
    const turn = (camera.tiltZ * Math.PI) / 180;
    const flat = Math.cos((camera.tiltX * Math.PI) / 180);
    return {
      x: camera.x + camera.scale * (x * Math.cos(turn) - y * Math.sin(turn)),
      y: camera.y + camera.scale * flat * (x * Math.sin(turn) + y * Math.cos(turn)),
    };
  };
  const reach = (camera) => {
    const turn = (Math.abs(camera.tiltZ) * Math.PI) / 180;
    const flat = Math.cos((camera.tiltX * Math.PI) / 180);
    const [w, h] = [SLIP.width / 2, SLIP.height / 2];
    return {
      x: camera.scale * (w * Math.cos(turn) + h * Math.sin(turn)),
      y: camera.scale * flat * (w * Math.sin(turn) + h * Math.cos(turn)),
    };
  };

  // The whole picture when it covers a box, as object-fit: cover places it.
  const cover = (box, ratio) => {
    const width = Math.max(box.width, box.height * ratio);
    const height = width / ratio;
    return {
      x: box.x + (box.width - width) * LOOK.x,
      y: box.y + (box.height - height) * LOOK.y,
      width,
      height,
    };
  };

  // strip is the height kept for words at the bottom; opening is the opening's own strip; ratio
  // is the photo's width over its height; edge is where the page's content starts.
  function getLayout(width, height, strip, { opening, ratio, edge }) {
    const wide = width >= 960;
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

    const near = { ...middle, ...FLAT, scale: one };
    // Half the size, or a little more when the copies would not fill a large stage.
    const pitch = { x: SLIP.width + GAP, y: SLIP.height + GAP };
    const count = wide ? 25 : 15;
    const tile = pitch.x * pitch.y * Math.cos((FIELD.tiltX * Math.PI) / 180);
    const full = Math.sqrt((1.4 * width * (height - strip)) / (count * tile));
    const far = { ...open, ...FIELD, scale: clamp(full, 0.5 * one, 0.75 * one) };
    const pair = { ...middle, ...FLAT, scale: two };

    // The copies: the places in the plane that fill the open stage best, the middle one first.
    const places = [];
    for (let column = -6; column <= 6; column++) {
      for (let row = -6; row <= 6; row++) {
        const [x, y] = [column * pitch.x, row * pitch.y];
        const seen = project(x, y, far);
        const off = Math.max(
          Math.abs(seen.x - far.x) / width,
          Math.abs(seen.y - far.y) / (height - strip),
        );
        places.push({ x, y, off, ring: Math.max(Math.abs(column), Math.abs(row)) });
      }
    }
    places.sort((a, b) => a.off - b.off);
    const layout = { width, height, words, near, far, pair, pairX: (SLIP.width + GAP / two) / 2 };
    const copies = places.slice(0, count).map(({ x, y, ring }) => {
      const start = 1.12 + 0.07 * ring;
      // A copy whose place is still under the first words waits until they are gone.
      for (let position = WORDS[1].out[1]; position > start; position -= 0.02) {
        if (covers(words, { x, y }, outward(position, layout))) {
          return { x, y, start: WORDS[1].out[1] };
        }
      }
      return { x, y, start };
    });

    const opened = { x: 0, y: 0, width, height: height - opening };
    const photo = cover(opened, ratio);
    const corner = { x: near.x - (near.scale * SLIP.width) / 2, y: near.y - (near.scale * SLIP.height) / 2 };
    const landed = {
      x: corner.x + near.scale * SLIP_PHOTO.x,
      y: corner.y + near.scale * SLIP_PHOTO.y,
      width: near.scale * SLIP_PHOTO.width,
      height: near.scale * SLIP_PHOTO.height,
    };
    return { ...layout, copies, photo, opened, landed, landedPhoto: cover(landed, ratio) };
  }

  const covers = (words, { x, y }, camera) => {
    const at = project(x, y, camera);
    const { x: across, y: down } = reach(camera);
    return (
      at.x - across < words.x + words.width && at.x + across > words.x &&
      at.y - down < words.y + words.height && at.y + down > words.y
    );
  };

  // When each chapter's words come in and go out. The opening's are there from the start.
  const WORDS = [
    { out: [0.1, 0.34] },
    { in: [0.66, 0.88], out: [1.3, 1.48] },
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

  function getPhoto(position, { photo, opened, landed, landedPhoto }) {
    // It shrinks by an even ratio, or the last steps on a wide screen would look like a jump.
    const least = landedPhoto.width / photo.width;
    const t = (1 - least ** ease(position, 0.12, 0.82)) / (1 - least);
    const picture = mixAll(photo, landedPhoto, t);
    const window = mixAll(opened, landed, t);
    const scale = picture.width / photo.width;
    return {
      x: picture.x,
      y: picture.y,
      scale,
      // The part of the picture that shows, in its own pixels before the scale.
      clip: {
        top: (window.y - picture.y) / scale,
        left: (window.x - picture.x) / scale,
        right: (picture.x + picture.width - window.x - window.width) / scale,
        bottom: (picture.y + picture.height - window.y - window.height) / scale,
      },
      // The slip has the same picture in the same place by then, so this is not seen.
      opacity: 1 - part(position, 0.86, 0.96),
    };
  }

  function getFrame(asked, layout) {
    const position = clamp(asked, 0, 5);
    const beside = ease(position, 3.36, 3.84);
    // The camera moves in once the appeal is nearly gone, or it would grow into the words.
    const alone = ease(position, 4.3, 4.8);
    const gone = 1 - ease(position, 2.25, 2.64);
    const slips = layout.copies.map(({ x, y, start }, i) => {
      if (i === 0) {
        const opacity = ease(position, 0.55, 0.85) * (1 - ease(position, 4.15, 4.42));
        return { x: -layout.pairX * beside, y: 0, scale: 1, opacity };
      }
      const here = ease(position, start, start + 0.3);
      return { x, y, scale: mix(0.94, 1, here), opacity: here * gone };
    });
    return {
      position,
      camera: getCamera(position, layout),
      photo: getPhoto(position, layout),
      slips,
      original: {
        // It comes in from the right, so it never crosses the appeal.
        x: mix(layout.pairX, 0, alone) + (1 - beside) * 0.6 * SLIP.width,
        y: 0,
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

  return { SLIP, getLayout, getFrame };
})();
