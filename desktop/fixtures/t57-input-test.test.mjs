import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const html = fs.readFileSync(new URL("./t57-input-test.html", import.meta.url), "utf8");
const match = html.match(/<script>([\s\S]*?)<\/script>/);
assert.ok(match, "fixture has one inline script");
assert.ok(!/<script[^>]+src=/.test(html), "fixture has no external scripts");
assert.ok(html.includes("default-src 'none'"), "fixture blocks network with CSP");
assert.ok(html.includes("style-src 'unsafe-inline'") && html.includes("script-src 'unsafe-inline'"));
assert.doesNotMatch(html, /<input\b|<textarea\b|contenteditable/i, "fixture collects no editable text");
assert.doesNotMatch(html, /\.key\b/, "fixture never reads printable event.key text");
for (const forbidden of [
  "http://",
  "https://",
  "fetch(",
  "XMLHttpRequest",
  "WebSocket",
  "sendBeacon",
  "localStorage",
  "sessionStorage",
  "indexedDB",
  "document.cookie",
  "navigator.",
  "getUserMedia",
  "clipboard",
  "requestPermission",
]) {
  assert.ok(!html.includes(forbidden), `fixture must not contain ${forbidden}`);
}

class StubElement {
  constructor(id) {
    this.id = id;
    this._textContent = "";
    this.className = "";
    this.value = "";
    this.hidden = false;
    this.disabled = false;
    this.children = [];
    this.listeners = new Map();
    this.released = [];
  }
  get textContent() {
    return this._textContent;
  }
  set textContent(value) {
    this._textContent = String(value);
    if (this._textContent === "") this.children = [];
  }
  get firstChild() {
    return this.children[0] ?? null;
  }
  appendChild(child) {
    this.children.push(child);
    return child;
  }
  removeChild(child) {
    const i = this.children.indexOf(child);
    if (i >= 0) this.children.splice(i, 1);
    return child;
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  setPointerCapture() {
    this.captured = true;
  }
  releasePointerCapture(id) {
    this.released.push(id);
  }
  focus() {
    focused = true;
  }
}

const ids = [
  "pad",
  "log",
  "epoch",
  "count",
  "activeKeys",
  "activeMouse",
  "cancels",
  "zeroState",
  "status",
  "activeKeyList",
  "activeMouseList",
  "pos",
  "note",
  "start",
  "stop",
  "export",
  "closeExport",
  "fullscreen",
  "exportDialog",
  "exportText",
];
const elements = new Map(ids.map((id) => [id, new StubElement(id)]));
elements.get("exportDialog").hidden = true;
const documentListeners = new Map();
const windowListeners = new Map();
let focused = true;
let fullscreen = false;
let documentHidden = false;
function fireDocument(type) {
  for (const fn of documentListeners.get(type) ?? []) fn({});
}
const documentStub = {
  getElementById(id) {
    assert.ok(elements.has(id), `fixture referenced unknown id ${id}`);
    return elements.get(id);
  },
  createElement() {
    return new StubElement("");
  },
  addEventListener(type, fn) {
    if (!documentListeners.has(type)) documentListeners.set(type, []);
    documentListeners.get(type).push(fn);
  },
  hasFocus() {
    return focused;
  },
  documentElement: {
    requestFullscreen() {
      fullscreen = true;
      fireDocument("fullscreenchange");
      return Promise.resolve();
    },
  },
  exitFullscreen() {
    fullscreen = false;
    fireDocument("fullscreenchange");
    return Promise.resolve();
  },
  get fullscreenElement() {
    return fullscreen ? this.documentElement : null;
  },
  get hidden() {
    return documentHidden;
  },
};
const windowStub = {
  addEventListener(type, fn) {
    if (!windowListeners.has(type)) windowListeners.set(type, []);
    windowListeners.get(type).push(fn);
  },
};
let now = 0;
const sandbox = {
  document: documentStub,
  window: windowStub,
  performance: { now: () => now },
};
vm.createContext(sandbox);
vm.runInContext(match[1], sandbox, { filename: "t57-input-test.html" });

const el = (id) => elements.get(id);
const text = (id) => el(id).textContent;
const advance = (ms) => {
  now += ms;
};
function fire(target, type, init = {}) {
  const event = {
    code: init.code ?? "",
    keyCode: init.keyCode ?? 0,
    repeat: init.repeat ?? false,
    location: init.location ?? 0,
    ctrlKey: init.ctrlKey ?? false,
    altKey: init.altKey ?? false,
    shiftKey: init.shiftKey ?? false,
    metaKey: init.metaKey ?? false,
    isComposing: init.isComposing ?? false,
    pointerId: init.pointerId ?? 1,
    pointerType: init.pointerType ?? "mouse",
    button: init.button ?? 0,
    buttons: init.buttons ?? 0,
    clientX: init.clientX ?? 0,
    clientY: init.clientY ?? 0,
    deltaX: init.deltaX ?? 0,
    deltaY: init.deltaY ?? 0,
    deltaMode: init.deltaMode ?? 0,
    target: init.target ?? null,
    preventDefault() {
      this.defaultPrevented = true;
    },
  };
  const listeners = target === windowStub ? windowListeners : target.listeners;
  for (const fn of listeners.get(type) ?? []) fn(event);
  return event;
}
const lines = () => {
  const wasHidden = el("exportDialog").hidden;
  fire(el("export"), "click");
  const out = el("exportText").textContent.split("\n").filter(Boolean);
  if (wasHidden) fire(el("closeExport"), "click");
  return out;
};

// Starts off: no observation until the user explicitly starts a round.
assert.equal(text("status"), "未开始");
assert.equal(text("epoch"), "0");
assert.equal(text("activeKeys"), "0");
assert.equal(text("activeMouse"), "0");
assert.equal(text("zeroState"), "已归零");
fire(windowStub, "keydown", { code: "KeyW", keyCode: 87 });
fire(el("pad"), "pointerdown", { button: 0, buttons: 1 });
assert.equal(text("count"), "0");
assert.equal(lines().length, 0);

fire(el("start"), "click");
assert.equal(text("status"), "记录中");
assert.equal(text("epoch"), "1");
assert.equal(el("start").disabled, true);
assert.equal(el("stop").disabled, false);
assert.equal(text("zeroState"), "已归零");
fire(el("start"), "click");
assert.equal(text("epoch"), "1");

// Only whitelisted physical keys are observed; text/IME and other keys stay out.
advance(10);
let blocked = fire(windowStub, "keydown", { code: "KeyW", keyCode: 87 });
assert.equal(blocked.defaultPrevented, true);
advance(5);
fire(windowStub, "keydown", { code: "KeyW", keyCode: 87, repeat: true });
fire(windowStub, "keydown", { code: "KeyA", keyCode: 65, shiftKey: true });
assert.equal(text("activeKeys"), "2");
assert.equal(text("zeroState"), "未归零");
assert.equal(text("activeKeyList"), "KeyW KeyA");
let out = lines();
assert.equal(out.length, 3);
assert.ok(out[0].includes("round=1 seq=1 t_ms=10.0 type=keydown code=KeyW keyCode=87 repeat=0 loc=0 ctrl=0 alt=0 shift=0 meta=0 activeKeys=1 activeMouse=0 cancels=0"));
assert.ok(out[1].includes("seq=2 t_ms=15.0 type=keydown code=KeyW keyCode=87 repeat=1"));
assert.ok(out[2].includes("type=keydown code=KeyA keyCode=65 repeat=0 loc=0 ctrl=0 alt=0 shift=1 meta=0 activeKeys=2"));
advance(5);
fire(windowStub, "keyup", { code: "KeyW", keyCode: 87 });
assert.equal(text("activeKeys"), "1");
assert.equal(text("activeKeyList"), "KeyA");
assert.ok(lines()[3].includes("type=keyup code=KeyW keyCode=87 repeat=0 loc=0 ctrl=0 alt=0 shift=0 meta=0 activeKeys=1"));
// A release without a matching recorded down stays visible as orphan, never invents a held key.
fire(windowStub, "keyup", { code: "KeyQ", keyCode: 81 });
assert.ok(lines()[4].includes("type=keyup code=KeyQ keyCode=81 repeat=0 loc=0 ctrl=0 alt=0 shift=0 meta=0 orphan=1 activeKeys=1"));
assert.equal(text("activeKeys"), "1");
// Non-whitelisted physical keys and IME composition are ignored without touching active state.
let ignored = fire(windowStub, "keydown", { code: "KeyZ", keyCode: 90 });
assert.equal(ignored.defaultPrevented, undefined);
fire(windowStub, "keydown", { code: "toString", keyCode: 0 });
fire(windowStub, "keydown", { code: "KeyS", keyCode: 83, isComposing: true });
focused = false;
fire(windowStub, "keyup", { code: "KeyA", keyCode: 65 });
focused = true;
assert.equal(lines().length, 5);
assert.equal(text("activeKeys"), "1");
// Losing page focus stops the round and clears local state, never synthesizing keyup.
focused = false;
for (const fn of windowListeners.get("blur") ?? []) fn({});
assert.equal(text("status"), "已停止");
assert.equal(text("activeKeys"), "0");
assert.equal(text("zeroState"), "已归零");
assert.match(text("note"), /按键 1→0/);
assert.match(text("note"), /不是收到抬起/);
out = lines();
assert.equal(out.length, 6);
assert.ok(out[5].includes("type=local_blur clearedKeys=1 clearedButtons=0 activeKeys=0 activeMouse=0 cancels=0"));
assert.ok(!out[5].includes("keyup"));
fire(windowStub, "keyup", { code: "KeyA", keyCode: 65 });
fire(windowStub, "keydown", { code: "KeyW", keyCode: 87 });
assert.equal(lines().length, 6, "no events recorded after focus loss stops the round");
focused = true;
// Manual restart begins a fresh round; a stale physical release is marked orphan only.
fire(el("start"), "click");
assert.equal(text("epoch"), "2");
assert.equal(lines().length, 0);
fire(windowStub, "keyup", { code: "KeyA", keyCode: 65 });
assert.equal(lines().length, 1);
assert.ok(lines()[0].includes("round=2 seq=1") && lines()[0].includes("orphan=1 activeKeys=0"));
fire(el("stop"), "click");
assert.equal(text("status"), "已停止");

// Mouse: only test-area presses count; drag moves, wheel, buttons and outside release clear.
fire(el("start"), "click");
assert.equal(text("epoch"), "3");
assert.equal(text("activeMouse"), "0");
fire(el("pad"), "pointerdown", { pointerType: "touch", pointerId: 7, button: 0, buttons: 1, clientX: 11, clientY: 12 });
fire(el("pad"), "pointerdown", { pointerType: "pen", pointerId: 8, button: 0, buttons: 1, clientX: 12, clientY: 13 });
assert.equal(lines().length, 0, "touch and pen pointers are not this keyboard/mouse fixture");
fire(el("pad"), "pointerdown", { pointerId: 1, button: 0, buttons: 1, clientX: 120, clientY: 140 });
assert.equal(text("activeMouse"), "1");
assert.equal(text("zeroState"), "未归零");
assert.equal(el("pad").captured, true);
fire(el("pad"), "pointerdown", { pointerId: 1, button: 2, buttons: 3, clientX: 120, clientY: 140 });
assert.equal(text("activeMouse"), "2");
assert.equal(text("activeMouseList"), "P1:B0 P1:B2");
advance(10);
fire(windowStub, "pointermove", { pointerId: 1, button: 0, buttons: 3, clientX: 125.4, clientY: 146.6 });
fire(el("pad"), "wheel", { pointerId: 1, deltaX: 2, deltaY: -30, deltaMode: 0, clientX: 130, clientY: 150 });
out = lines();
assert.equal(out.length, 4);
assert.ok(out[0].includes("type=pointerdown pointerId=1 pointerType=mouse button=0 buttons=1 x=120 y=140 activeKeys=0 activeMouse=1"));
assert.ok(out[1].includes("type=pointerdown pointerId=1 pointerType=mouse button=2 buttons=3 x=120 y=140 activeKeys=0 activeMouse=2"));
assert.ok(out[2].includes("type=pointermove pointerId=1 pointerType=mouse button=0 buttons=3 x=125 y=147 activeKeys=0 activeMouse=2"));
assert.ok(out[3].includes("type=wheel dx=2 dy=-30 mode=0 x=130 y=150 activeKeys=0 activeMouse=2"));
assert.equal(text("pos"), "130,150");
// Releasing over the top bar still ends the held state because tracking is on window.
fire(windowStub, "pointerup", { pointerId: 1, button: 0, buttons: 2, clientX: 80, clientY: 20 });
assert.equal(text("activeMouse"), "1");
assert.ok(lines()[4].includes("type=pointerup pointerId=1 pointerType=mouse button=0 buttons=2 x=80 y=20 activeKeys=0 activeMouse=1"));
fire(windowStub, "pointerup", { pointerId: 99, button: 0, buttons: 0, clientX: 80, clientY: 20 });
assert.equal(lines().length, 5, "untracked pointerup outside test area is ignored");
// Browser pointercancel is distinct from real pointerup and clears tracked buttons.
fire(windowStub, "pointercancel", { pointerId: 1, button: -1, buttons: 0, clientX: 81, clientY: 21 });
assert.equal(text("activeMouse"), "0");
assert.equal(text("zeroState"), "已归零");
assert.equal(text("cancels"), "1");
assert.ok(lines()[5].includes("type=pointercancel pointerId=1 pointerType=mouse button=-1 buttons=0 x=81 y=21 activeKeys=0 activeMouse=0 cancels=1"));
fire(el("stop"), "click");
// Active stop clears both keyboard and mouse state locally and records the before -> after counts.
fire(el("start"), "click");
assert.equal(text("epoch"), "4");
fire(windowStub, "keydown", { code: "KeyD", keyCode: 68 });
fire(el("pad"), "pointerdown", { pointerId: 2, button: 0, buttons: 1, clientX: 50, clientY: 60 });
assert.equal(text("activeKeys"), "1");
assert.equal(text("activeMouse"), "1");
fire(el("stop"), "click");
assert.equal(text("status"), "已停止");
assert.equal(text("activeKeys"), "0");
assert.equal(text("activeMouse"), "0");
assert.equal(text("zeroState"), "已归零");
assert.match(text("note"), /按键 1→0/);
assert.match(text("note"), /鼠标 1→0/);
assert.match(text("note"), /不是收到抬起/);
out = lines();
assert.ok(out[out.length - 1].includes("type=local_stop clearedKeys=1 clearedButtons=1 activeKeys=0 activeMouse=0 cancels=0"));
assert.ok(!out[out.length - 1].includes("keyup") && !out[out.length - 1].includes("pointerup"));
assert.ok(el("pad").released.includes(2), "stop releases pointer capture");
assert.match(text("note"), /不涉及系统权限撤销/);
fire(windowStub, "pointerup", { pointerId: 2, button: 0, buttons: 0, clientX: 50, clientY: 60 });
fire(windowStub, "keyup", { code: "KeyD", keyCode: 68 });
assert.equal(lines().length, out.length, "events after active stop are ignored");
// Hidden document and pagehide also stop and clear locally, never auto-resume.
fire(el("start"), "click");
fire(windowStub, "keydown", { code: "Space", keyCode: 32 });
documentHidden = true;
fireDocument("visibilitychange");
assert.equal(text("status"), "已停止");
assert.equal(text("activeKeys"), "0");
assert.ok(lines().some((line) => line.includes("type=local_hidden clearedKeys=1 clearedButtons=0 activeKeys=0 activeMouse=0 cancels=0")));
documentHidden = false;
focused = true;
fire(el("start"), "click");
fire(el("pad"), "pointerdown", { pointerId: 3, button: 0, buttons: 1, clientX: 20, clientY: 30 });
for (const fn of windowListeners.get("pagehide") ?? []) fn({});
assert.equal(text("status"), "已停止");
assert.equal(text("activeMouse"), "0");
assert.ok(lines().some((line) => line.includes("type=local_pagehide clearedKeys=0 clearedButtons=1 activeKeys=0 activeMouse=0 cancels=0")));

// Export dialog, bounded visible log, fullscreen toggle and fresh round reset.
fire(el("start"), "click");
assert.equal(text("epoch"), "7");
assert.equal(lines().length, 0);
for (let i = 0; i < 6; i++) {
  fire(windowStub, "keydown", { code: "KeyR", keyCode: 82 });
  fire(windowStub, "keyup", { code: "KeyR", keyCode: 82 });
}
assert.equal(lines().length, 12);
assert.ok(el("log").children.length <= 8, "visible log is bounded to the tail");
fire(el("export"), "click");
assert.equal(el("exportDialog").hidden, false);
assert.equal(el("exportText").textContent, lines().join("\n"));
fire(el("closeExport"), "click");
assert.equal(el("exportDialog").hidden, true);
fire(el("fullscreen"), "click");
assert.equal(text("fullscreen"), "退出全屏");
fire(el("fullscreen"), "click");
assert.equal(text("fullscreen"), "全屏");
fire(el("stop"), "click");

// Mouse hover is only observed in the capture area; toolbar hover is ignored.
fire(el("start"), "click");
fire(windowStub, "pointermove", { pointerId: 9, pointerType: "mouse", buttons: 0, clientX: 10, clientY: 10, target: el("export") });
assert.equal(lines().length, 0, "toolbar hover is not recorded");
fire(windowStub, "pointermove", { pointerId: 9, pointerType: "mouse", buttons: 0, clientX: 150, clientY: 160, target: el("pad") });
out = lines();
assert.equal(out.length, 1);
assert.ok(out[0].includes("type=pointermove pointerId=9 pointerType=mouse button=0 buttons=0 x=150 y=160 activeKeys=0 activeMouse=0"));
assert.equal(text("pos"), "150,160");
fire(el("stop"), "click");

// In-memory event log is bounded so continuous mouse movement cannot grow without limit.
fire(el("start"), "click");
for (let i = 0; i < 160; i++) {
  fire(windowStub, "keydown", { code: "KeyR", keyCode: 82 });
  fire(windowStub, "keyup", { code: "KeyR", keyCode: 82 });
}
out = lines();
assert.equal(out[0], "truncated_earlier_events=20");
assert.equal(out.length, 301);
assert.match(out[1], /round=\d+ seq=21 /);
assert.match(out[out.length - 1], /seq=320 /);
fire(el("stop"), "click");

console.log("t57 fixture behavior tests passed");
