// The story's frame function (plan 12.8): pure numbers, so every moment can be checked here.
// Run by tests/shared/test_story_frame.py.
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { test } = require("node:test");

const source = join(__dirname, "../../app/shared/web/static/story-frame.js");
const { SLIP, getLayout, getFrame, getSheet } = new Function(
  `${readFileSync(source, "utf-8")}; return StoryFrame;`,
)();

const SEEN = 0.05;
const STEPS = Array.from({ length: 401 }, (_, step) => 1 + step / 100);
// Width and height of the stage, then the words' strip as measured in Chrome. The window that is
// 945 wide inside its scrollbar is 960 to CSS, so its words stand beside the slips.
const STAGES = [
  [1920, 944, 195],
  [1536, 639, 195],
  [1440, 844, 195],
  [1280, 639, 190],
  [1024, 712, 177],
  [945, 644, 174],
  [768, 968, 262],
  [390, 788, 318],
  [375, 756, 360],
  [375, 634, 360],
  [360, 584, 360],
  [320, 584, 416],
];
const isWide = (width) => width >= 945;
const each = (check) => {
  for (const [width, height, strip] of STAGES) {
    // The page's own left edge, as story.css has it.
    const edge = Math.max(width < 640 ? 16 : 40, (width - 1120) / 2);
    const layout = getLayout(width, height, strip, { edge, wide: isWide(width) });
    check(layout, `${width} by ${height}`, width, height, edge);
  }
};

const visible = (frame) =>
  [...frame.slips, frame.original].filter((slip) => slip.opacity > 0);

// The slip's box on the stage, worked out here from the CSS transforms and not by the module: the
// slip's own turn and scale about its middle, then the plane's translate and scale.
function box(slip, { x, y, scale }) {
  const turn = (slip.turn * Math.PI) / 180;
  const xs = [];
  const ys = [];
  for (const sideX of [-0.5, 0.5]) {
    for (const sideY of [-0.5, 0.5]) {
      const [w, h] = [sideX * SLIP.width * slip.scale, sideY * SLIP.height * slip.scale];
      xs.push(x + scale * (slip.x + w * Math.cos(turn) - h * Math.sin(turn)));
      ys.push(y + scale * (slip.y + w * Math.sin(turn) + h * Math.cos(turn)));
    }
  }
  return { left: Math.min(...xs), right: Math.max(...xs), top: Math.min(...ys), bottom: Math.max(...ys) };
}
const meet = (a, b) =>
  a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;

test("the stage opens on chapter 1, so the reader scrolls from the hero to a whole slip", () => {
  each((layout, size) => {
    const { position, slips, original, words, pay } = getFrame(0, layout);
    assert.equal(position, 1, size);
    assert.equal(slips[0].opacity, 1, size);
    assert.ok([...slips.slice(1), original].every((slip) => slip.opacity === 0), size);
    assert.deepEqual([words[0], pay], [1, 0], size);
  });
});

test("position 5 is the end, and the ends clamp", () => {
  each((layout, size) => {
    const end = getFrame(5, layout);
    assert.equal(visible(end).length, 1, size);
    assert.equal(end.original.opacity, 1, size);
    assert.deepEqual(end.words, [0, 0, 0, 0, 1], size);
    assert.deepEqual(getFrame(7, layout), end, size);
    assert.deepEqual(getFrame(0, layout), getFrame(1, layout), size);
  });
});

test("nothing jumps between two steps", () => {
  each((layout, size, width, height) => {
    let last = getFrame(1, layout);
    for (const position of STEPS.slice(1)) {
      const now = getFrame(position, layout);
      const at = `${size} at ${position}`;
      const things = (f) => [...f.slips, f.original];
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

test("the stage opens with the first slip and its words at full strength", () => {
  each((layout, size) => {
    const { slips, original, words } = getFrame(1, layout);
    assert.deepEqual([slips[0].opacity, words[0]], [1, 1], size);
    assert.ok([...slips.slice(1), original].every(({ opacity }) => opacity === 0), size);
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

// Chapter 2's words lie on a strip of paper over the slips.
test("the paper is solid before its first word shows, and until its last one has gone", () => {
  each((layout, size) => {
    for (const position of STEPS) {
      const { paper, words } = getSheet(getFrame(position, layout).words[1]);
      assert.ok(words === 0 || paper === 1, `${size} at ${position}`);
    }
  });
  assert.deepEqual([0, 0.25, 0.5, 0.75, 1].map(getSheet), [
    { paper: 0, words: 0 },
    { paper: 0.5, words: 0 },
    { paper: 1, words: 0 },
    { paper: 1, words: 0.5 },
    { paper: 1, words: 1 },
  ]);
});

test("beside the slips the words start at the page's left edge", () => {
  each(({ words }, size, width, height, edge) => {
    if (isWide(width)) assert.equal(words.x, edge, size);
  });
});

test("no slip enters the words' box", () => {
  each((layout, size, width, height) => {
    const { x, y, width: across, height: down } = layout.words;
    const words = { left: x, right: x + across, top: y, bottom: y + down };
    assert.ok(words.left >= 0 && words.right <= width && words.bottom <= height, size);
    for (const position of STEPS) {
      const frame = getFrame(position, layout);
      if (![1, 3, 4, 5].some((chapter) => frame.words[chapter - 1] > SEEN)) continue;
      const at = `${size} at ${position}`;
      for (const slip of visible(frame)) assert.ok(!meet(box(slip, frame.camera), words), at);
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
    if (!isWide(width)) return;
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

test("each copy lies turned a little, and only the slips the words speak of are straight", () => {
  each((layout, size) => {
    const turns = getFrame(2, layout).slips.map(({ turn }) => turn);
    assert.equal(turns[0], 0, size);
    assert.ok(turns.slice(1, 15).every((turn) => turn !== 0 && Math.abs(turn) <= 5), size);
    assert.ok(new Set(turns).size > 10, size);
    for (const position of STEPS) {
      const { slips, original } = getFrame(position, layout);
      assert.deepEqual(slips.map(({ turn }) => turn), turns, `${size} at ${position}`);
      assert.equal(original.turn, 0, size);
    }
  });
});

test("the copies fill the open stage from edge to edge at chapter 2", () => {
  each((layout, size, width) => {
    const frame = getFrame(2, layout);
    const boxes = visible(frame).map((slip) => box(slip, frame.camera));
    assert.ok(Math.min(...boxes.map(({ left }) => left)) <= 0, size);
    assert.ok(Math.max(...boxes.map(({ right }) => right)) >= width, size);
    assert.ok(Math.min(...boxes.map(({ top }) => top)) <= 0, size);
    assert.ok(Math.max(...boxes.map(({ bottom }) => bottom)) >= layout.height - layout.strip, size);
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
    assert.equal(first.length, isWide(width) ? 25 : 15, size);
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
