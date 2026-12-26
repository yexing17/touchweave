import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const html = fs.readFileSync(new URL("./motion.html", import.meta.url), "utf8");
const match = html.match(/<script>([\s\S]*?)<\/script>/);
assert.ok(match, "motion fixture has one inline script");
assert.equal((html.match(/<script\b/g) ?? []).length, 1, "motion fixture has exactly one script");
assert.ok(!/<script[^>]+src=/.test(html), "motion fixture has no external scripts");
assert.ok(!/<link\b/i.test(html), "motion fixture has no external links");
assert.match(html, /Content-Security-Policy[^>]+default-src 'none'/);
for (const forbidden of [
  /\blocalStorage\b/,
  /\bsessionStorage\b/,
  /\bdocument\.cookie\b/,
  /\bfetch\s*\(/,
  /\bXMLHttpRequest\b/,
  /\bWebSocket\b/,
  /\bsendBeacon\b/,
  /\bindexedDB\b/,
]) {
  assert.doesNotMatch(html, forbidden, `motion fixture must stay offline: ${forbidden}`);
}

class StubElement {
  constructor(id) {
    this.id = id;
    this.textContent = "";
    this.value = "";
    this.hidden = false;
    this.width = 0;
    this.height = 0;
    this.listeners = new Map();
    this.style = {};
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  click() {
    for (const fn of this.listeners.get("click") ?? []) fn({ preventDefault() {} });
  }
  select() {}
  focus() {}
  requestFullscreen() {
    fullscreenElement = this;
    for (const fn of documentStub.listeners.get("fullscreenchange") ?? []) fn({});
    return Promise.resolve();
  }
  getContext(kind) {
    assert.equal(kind, "2d");
    if (!this._ctx) {
      this._ctx = new Proxy({}, {
        get(target, prop) {
          if (prop === "measureText") return () => ({ width: 10 });
          if (!(prop in target)) target[prop] = () => {};
          return target[prop];
        },
        set(target, prop, value) {
          target[prop] = value;
          return true;
        },
      });
    }
    return this._ctx;
  }
}

const elements = new Map();
function element(id) {
  if (!elements.has(id)) elements.set(id, new StubElement(id));
  return elements.get(id);
}
for (const id of ["stage", "replay", "export", "fullscreen", "toggleUi", "exportDialog", "exportText", "closeExport"]) {
  element(id);
}
elements.get("exportDialog").hidden = true;
let fullscreenElement = null;
const documentStub = {
  listeners: new Map(),
  getElementById(id) {
    return element(id);
  },
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  },
  documentElement: element("root"),
  get fullscreenElement() {
    return fullscreenElement;
  },
  exitFullscreen() {
    fullscreenElement = null;
    for (const fn of this.listeners.get("fullscreenchange") ?? []) fn({});
    return Promise.resolve();
  },
};

const rafQueue = [];
let perfNow = 0;
function requestAnimationFrame(fn) {
  rafQueue.push(fn);
  return rafQueue.length;
}
const windowListeners = new Map();
const windowStub = {
  addEventListener(type, fn) {
    if (!windowListeners.has(type)) windowListeners.set(type, []);
    windowListeners.get(type).push(fn);
  },
  requestAnimationFrame,
  performance: { now: () => perfNow },
};
const sandbox = {
  window: windowStub,
  document: documentStub,
  requestAnimationFrame,
  performance: { now: () => perfNow },
  console,
};
vm.createContext(sandbox);
vm.runInContext(match[1], sandbox, { filename: "motion.html" });

const api = windowStub.motionTest;
assert.ok(api, "window.motionTest is exposed for capture and tests");
const plain = (value) => JSON.parse(JSON.stringify(value));

function stepRaf(timestampMs) {
  perfNow = timestampMs;
  assert.ok(rafQueue.length > 0, "next rAF callback is scheduled");
  const fn = rafQueue.shift();
  fn(timestampMs);
  // The page runs one callback at a time; drop any duplicate scheduled callbacks.
  while (rafQueue.length > 1) rafQueue.shift();
}

// 1. Deterministic 60 Hz phase schedule with static, scroll, stop and resume phases.
assert.equal(api.schema, "touchweave.motion.test.v1");
assert.equal(api.source_hz, 60);
assert.deepEqual(
  { width: api.canvas.width, height: api.canvas.height },
  { width: 2400, height: 1080 },
);
assert.deepEqual(
  plain(api.phase_schedule.map((p) => [p.id, p.frames, p.velocity_px_per_s])),
  [
    ["static", 120, 0],
    ["uniform", 180, 240],
    ["fast", 180, 960],
    ["stop", 120, 0],
    ["resume", 180, 240],
    ["settle", 120, 0],
  ],
);
assert.equal(api.phase_schedule.reduce((n, p) => n + p.frames, 0), 900);
const at = (frame) => api.describeFrame(frame);
assert.deepEqual(
  [at(0).phase, at(119).phase, at(120).phase, at(299).phase, at(300).phase, at(479).phase],
  ["static", "static", "uniform", "uniform", "fast", "fast"],
);
assert.deepEqual(
  [at(480).phase, at(599).phase, at(600).phase, at(779).phase, at(780).phase, at(899).phase],
  ["stop", "stop", "resume", "resume", "settle", "settle"],
);
assert.equal(at(900).phase, "static");
assert.equal(at(0).scroll_px, 0);
assert.equal(at(120).scroll_px, 0);
assert.equal(at(121).scroll_px, 4);
assert.equal(at(299).scroll_px, 716);
assert.equal(at(300).scroll_px, 720);
assert.equal(at(301).scroll_px, 736);
assert.equal(at(479).scroll_px, 3584);
assert.equal(at(480).scroll_px, 3600);
assert.equal(at(599).scroll_px, 3600);
assert.equal(at(600).scroll_px, 3600);
assert.equal(at(601).scroll_px, 3604);
assert.equal(at(780).scroll_px, 4320);
assert.equal(at(899).scroll_px, 4320);
assert.equal(at(900).scroll_px, 4320);
assert.equal(at(1021).scroll_px, 4324);
assert.equal(at(121).velocity_px_per_s, 240);
assert.equal(at(301).velocity_px_per_s, 960);
assert.equal(at(481).velocity_px_per_s, 0);

// 2. Frame number bar: at least 17 bits so 30 minutes at 60 Hz (108000 frames) is unambiguous.
const bits42 = plain(api.frame_bits(42));
assert.equal(bits42.length, 17);
assert.deepEqual(bits42, [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 1, 0, 1, 0]);
assert.deepEqual(plain(api.frame_bits(0)), new Array(17).fill(0));
assert.equal(plain(api.frame_bits(108000)).length, 17);
assert.equal(api.frame_bits(131071).every((b) => b === 1), true);
assert.deepEqual(plain(api.frame_bits(131072)), new Array(17).fill(0));
assert.deepEqual(
  [api.layout.frame_bar.cells, api.layout.frame_bar.white_is_one, api.layout.frame_bar.msb_first],
  [17, true, true],
);

// 3. Every real rAF callback is logged; duplicate callbacks keep the shown frame;
//    logical frames skipped by a late callback are not backfilled.
assert.equal(rafQueue.length, 1, "initial rAF is pending before first callback");
stepRaf(1000);
let data = plain(api.exportData());
assert.equal(data.schema, "touchweave.motion.v1");
assert.equal(data.source_hz, 60);
assert.equal(data.evidence, "source_raf");
assert.match(data.note, /requestAnimationFrame/);
assert.match(data.note, /not.*presentation|不代表.*呈现/i);
assert.equal(data.run_id, 1);
assert.equal(data.started_raf_ms, 1000);
assert.deepEqual(data.source_frames, [0]);
assert.deepEqual(
  data.samples.map((s) => [s.raf_ms, s.t_ms, s.frame, s.changed, s.phase]),
  [[1000, 0, 0, true, "static"]],
);
stepRaf(1008.3); // 120 Hz callback: still frame 0
stepRaf(1016.7); // first source frame advance
stepRaf(1033.4);
data = plain(api.exportData());
assert.deepEqual(data.source_frames, [0, 1, 2]);
assert.deepEqual(
  data.samples.map((s) => [s.raf_ms, s.t_ms, s.frame, s.changed]),
  [
    [1000, 0, 0, true],
    [1008.3, 8.3, 0, false],
    [1016.7, 16.7, 1, true],
    [1033.4, 33.4, 2, true],
  ],
);
stepRaf(1100.2); // elapsed 100.2 ms -> logical frame 6; 3,4,5 are skipped, not backfilled
data = plain(api.exportData());
assert.deepEqual(data.source_frames, [0, 1, 2, 6]);
assert.deepEqual(data.samples.at(-1), {
  raf_ms: 1100.2,
  t_ms: 100.2,
  frame: 6,
  changed: true,
  phase: "static",
});
assert.ok(!data.samples.some((s) => [3, 4, 5].includes(s.frame)));

// 4. Replay starts a fresh run on the next real rAF timestamp.
api.replay();
assert.equal(api.status().pending_replay, true);
stepRaf(2000);
data = plain(api.exportData());
assert.equal(data.run_id, 2);
assert.equal(data.started_raf_ms, 2000);
assert.deepEqual(data.source_frames, [0]);
assert.deepEqual(plain(data.samples.map((s) => [s.t_ms, s.frame])), [[0, 0]]);
assert.equal(api.status().run_id, 2);

// 5. Rendered frame inspection does not mutate the run log.
const described = api.renderFrame(301);
assert.equal(described.phase, "fast");
assert.equal(described.scroll_px, 736);
assert.equal(api.exportData().run_id, 2);
assert.equal(api.exportData().samples.length, 1);

// 6. Export dialog shows the same source-only JSON, with an explicit non-presentation note.
element("export").click();
assert.equal(element("exportDialog").hidden, false);
const exported = JSON.parse(element("exportText").value);
assert.equal(exported.evidence, "source_raf");
assert.match(exported.note, /requestAnimationFrame/);
element("closeExport").click();
assert.equal(element("exportDialog").hidden, true);

console.log("motion fixture behavior tests passed");
