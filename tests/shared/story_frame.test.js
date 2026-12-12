// The story's frame function (plan 12.8): pure numbers, so every moment can be checked here.
// Run by tests/shared/test_story_frame.py.
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { test } = require("node:test");

const source = join(__dirname, "../../app/shared/web/static/story-frame.js");
const { SLIP, getLayout, getFrame } = new Function(
  `${readFileSync(source, "utf-8")}; return StoryFrame;`,
)();

const SEEN = 0.05;
const STEPS = Array.from({ length: 501 }, (_, step) => step / 100);
// Width and height of the stage, then the words' strip and the opening's strip as measured in Chrome.
const STAGES = [
  [1920, 944, 191, 140],
  [1536, 639, 191, 140],
  [1440, 844, 191, 140],
  [1280, 639, 191, 140],
  [1024, 712, 191, 140],
  [768, 968, 341, 140],
  [390, 788, 341, 213],
  [375, 756, 341, 213],
  [375, 634, 341, 213],
  [360, 584, 341, 213],
];
const each = (check) => {
  for (const [width, height, strip, opening] of STAGES) {
    // The page's own left edge, as story.css has it for the strip.
    const edge = Math.max(width < 640 ? 16 : 40, (width - 1160) / 2);
    const layout = getLayout(width, height, strip, { opening, ratio: 1.5, edge });
    check(layout, `${width} by ${height}`, width, height, edge);
  }
};

const visible = (frame) =>
  [...frame.slips, frame.original].filter((slip) => slip.opacity > 0);

// The slip's box on the stage, worked out here from the CSS transform and not by the module:
// translate, scale, rotateX, rotateZ, with no perspective.
function box(slip, { x, y, scale, tiltX, tiltZ }) {
  const [flat, turn] = [tiltX, tiltZ].map((degrees) => (degrees * Math.PI) / 180);
  const xs = [];
  const ys = [];
  for (const sideX of [-0.5, 0.5]) {
    for (const sideY of [-0.5, 0.5]) {
      const planeX = slip.x + sideX * SLIP.width * slip.scale;
      const planeY = slip.y + sideY * SLIP.height * slip.scale;
      xs.push(x + scale * (planeX * Math.cos(turn) - planeY * Math.sin(turn)));
      ys.push(y + scale * Math.cos(flat) * (planeX * Math.sin(turn) + planeY * Math.cos(turn)));
    }
  }
  return { left: Math.min(...xs), right: Math.max(...xs), top: Math.min(...ys), bottom: Math.max(...ys) };
}
const meet = (a, b) =>
  a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;

test("position 0 is the still opening", () => {
  each((layout, size, width, height) => {
    const { photo, slips, original, words } = getFrame(0, layout);
    assert.deepEqual([photo.x, photo.y, photo.scale, photo.opacity].map((n) => n + 0), [layout.photo.x, layout.photo.y, 1, 1], size);
    assert.equal(visible({ slips, original }).length, 0, size);
    assert.deepEqual(words, [1, 0, 0, 0, 0, 0], size);
    assert.deepEqual(getFrame(0.1, layout), { ...getFrame(0, layout), position: 0.1 }, size);
  });
});

test("position 5 is the end, and the ends clamp", () => {
  each((layout, size) => {
    const end = getFrame(5, layout);
    assert.equal(visible(end).length, 1, size);
    assert.equal(end.original.opacity, 1, size);
    assert.deepEqual(end.words, [0, 0, 0, 0, 0, 1], size);
    assert.deepEqual(getFrame(7, layout), end, size);
    assert.deepEqual(getFrame(-1, layout), getFrame(0, layout), size);
  });
});

test("nothing jumps between two steps", () => {
  each((layout, size, width, height) => {
    let last = getFrame(0, layout);
    for (const position of STEPS.slice(1)) {
      const now = getFrame(position, layout);
      const at = `${size} at ${position}`;
      const things = (f) => [...f.slips, f.original, f.photo];
      const opacities = (f) => [...things(f).map((thing) => thing.opacity), ...f.words, f.pay];
      opacities(now).forEach((opacity, i) => {
        assert.ok(Math.abs(opacity - opacities(last)[i]) <= 0.15, `opacity ${i}, ${at}`);
      });
      const scales = (f) => [...things(f).map((thing) => thing.scale), f.camera.scale];
      scales(now).forEach((scale, i) => {
        assert.ok(Math.abs(scale - scales(last)[i]) <= 0.04 * scales(last)[i], `scale ${i}, ${at}`);
      });
      for (const axis of ["x", "y"]) {
        const limit = 0.04 * (axis === "x" ? width : height);
        assert.ok(Math.abs(now.photo[axis] - last.photo[axis]) <= limit, `photo ${axis}, ${at}`);
        assert.ok(Math.abs(now.camera[axis] - last.camera[axis]) <= limit, `camera ${axis}, ${at}`);
      }
      const places = (f) => [...f.slips, f.original].map((slip) => box(slip, f.camera));
      const shown = [...now.slips, now.original].map((slip) => slip.opacity > 0);
      const before = places(last);
      places(now).forEach((place, i) => {
        if (!shown[i]) return;
        assert.ok(Math.abs(place.left + place.right - before[i].left - before[i].right) / 2 <= 0.04 * width, `slip ${i} x, ${at}`);
        assert.ok(Math.abs(place.top + place.bottom - before[i].top - before[i].bottom) / 2 <= 0.04 * height, `slip ${i} y, ${at}`);
      });
      last = now;
    }
  });
});

test("one chapter's words show at a time", () => {
  each((layout, size) => {
    for (const position of STEPS) {
      const showing = getFrame(position, layout).words.filter((opacity) => opacity > SEEN);
      assert.ok(showing.length <= 1, `${size} at ${position}`);
    }
  });
});

test("beside the slips the words start at the page's left edge", () => {
  each(({ words }, size, width, height, edge) => {
    if (width >= 960) assert.equal(words.x, edge, size);
  });
});

test("no slip and no photo enters the words' box", () => {
  each((layout, size, width, height) => {
    const { x, y, width: across, height: down } = layout.words;
    const words = { left: x, right: x + across, top: y, bottom: y + down };
    assert.ok(words.left >= 0 && words.right <= width && words.bottom <= height, size);
    for (const position of STEPS) {
      const frame = getFrame(position, layout);
      if (![1, 3, 4, 5].some((chapter) => frame.words[chapter] > SEEN)) continue;
      const at = `${size} at ${position}`;
      for (const slip of visible(frame)) assert.ok(!meet(box(slip, frame.camera), words), at);
      const { photo } = frame;
      if (photo.opacity > 0) {
        const { top, right, bottom, left } = photo.clip;
        const shown = {
          left: photo.x + left * photo.scale,
          right: photo.x + (layout.photo.width - right) * photo.scale,
          top: photo.y + top * photo.scale,
          bottom: photo.y + (layout.photo.height - bottom) * photo.scale,
        };
        assert.ok(!meet(shown, words), `photo, ${at}`);
      }
    }
  });
});

test("the slips of chapters 1, 3, 4 and 5 are whole on the stage", () => {
  each((layout, size, width, height) => {
    for (const position of [1, 3, 4, 5]) {
      const frame = getFrame(position, layout);
      for (const slip of visible(frame)) {
        const place = box(slip, frame.camera);
        const whole = place.left >= 0 && place.right <= width && place.top >= 0 && place.bottom <= height;
        assert.ok(whole, `${size} at ${position}`);
      }
    }
  });
});

test("beside the words the slips end at the page's right edge", () => {
  each((layout, size, width, height, edge) => {
    if (width < 960) return;
    for (const position of [1, 3, 4, 5]) {
      const frame = getFrame(position, layout);
      for (const slip of visible(frame)) {
        const place = box(slip, frame.camera);
        assert.ok(place.left > layout.words.x + layout.words.width, `${size} at ${position}`);
        assert.ok(place.right <= width - edge, `${size} at ${position}`);
      }
    }
  });
});

test("the copies leave for good", () => {
  each((layout, size) => {
    for (const position of STEPS) {
      const showing = visible(getFrame(position, layout)).length;
      if (position >= 2.66) assert.ok(showing <= 2, `${size} at ${position}`);
      if (position >= 4.8) assert.equal(showing, 1, `${size} at ${position}`);
    }
  });
});

test("a copy keeps its own place", () => {
  each((layout, size, width) => {
    const first = getFrame(2, layout).slips;
    assert.equal(first.length, width < 960 ? 15 : 25, size);
    assert.ok(first.every((slip) => slip.opacity === 1), size);
    assert.equal(new Set(first.map(({ x, y }) => `${x} ${y}`)).size, first.length, size);
    for (const position of STEPS) {
      // The first slip is the appeal, which later makes room for the original.
      getFrame(position, layout).slips.slice(1).forEach(({ x, y, opacity }, i) => {
        if (opacity > 0) assert.deepEqual([x, y], [first[i + 1].x, first[i + 1].y], `${size} at ${position}`);
      });
    }
  });
});

test("the pay line changes in one turn of the wheel and is done at chapter 3", () => {
  each((layout, size) => {
    assert.equal(getFrame(2.88, layout).pay, 0, size);
    assert.equal(getFrame(3, layout).pay, 1, size);
  });
});
