import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const html = fs.readFileSync(new URL("./m0-touch-test.html", import.meta.url), "utf8");
const match = html.match(/<script>([\s\S]*?)<\/script>/);
assert.ok(match, "fixture has one inline script");
assert.ok(!/<script[^>]+src=/.test(html), "fixture has no external scripts");

class StubElement {
  constructor(id) {
    this.id = id;
    this._textContent = "";
    this.className = "";
    this.value = "";
    this.hidden = false;
    this.children = [];
    this.listeners = new Map();
    this.scrollTop = 0;
    this.scrollHeight = 0;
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
  setPointerCapture() {}
  focus() {}
  select() {}
}

const ids = [
  "pad",
  "log",
  "active",
  "activeList",
  "epoch",
  "count",
  "maxActive",
  "cancels",
  "zeroState",
  "note",
  "clear",
  "fullscreen",
  "export",
  "closeExport",
  "exportDialog",
  "exportText",
];
const elements = new Map(ids.map((id) => [id, new StubElement(id)]));
elements.get("exportDialog").hidden = true;
const documentListeners = new Map();
let fullscreen = false;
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
};
const windowListeners = new Map();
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
vm.runInContext(match[1], sandbox, { filename: "m0-touch-test.html" });

const el = (id) => elements.get(id);
const text = (id) => el(id).textContent;
const advance = (ms) => {
  now += ms;
};
function fire(target, type, init = {}) {
  assert.ok(typeof target.addEventListener === "function", "event target has listeners");
  const event = {
    pointerId: init.pointerId ?? 1,
    pointerType: init.pointerType ?? "touch",
    button: init.button ?? 0,
    clientX: init.x ?? 0,
    clientY: init.y ?? 0,
    preventDefault() {
      this.defaultPrevented = true;
    },
  };
  const listeners = target === windowStub ? windowListeners : target.listeners;
  for (const fn of listeners.get(type) ?? []) fn(event);
  return event;
}
const lines = () => el("exportText").value.split("\n").filter(Boolean);

assert.equal(text("active"), "0");
assert.equal(text("zeroState"), "已归零");
assert.equal(text("activeList"), "无");
assert.equal(text("maxActive"), "0");

// Two independent pointers, order, id, coordinates and natural return to zero.
advance(10);
fire(el("pad"), "pointerdown", { pointerId: 11, x: 100, y: 140 });
advance(5);
fire(el("pad"), "pointerdown", { pointerId: 12, x: 470, y: 230 });
assert.equal(text("active"), "2");
assert.equal(text("zeroState"), "未归零");
assert.equal(text("maxActive"), "2");
assert.match(text("activeList"), /ID 11 touch \(100, 140\)/);
assert.match(text("activeList"), /ID 12 touch \(470, 230\)/);
let out = lines();
assert.equal(out.length, 2);
assert.match(
  out[0],
  /round=1 seq=1 t_ms=10\.0 type=pointerdown pointerId=11 x=100 y=140 active=1 cancels=0/,
);
assert.match(
  out[1],
  /round=1 seq=2 t_ms=15\.0 type=pointerdown pointerId=12 x=470 y=230 active=2 cancels=0/,
);
advance(5);
fire(windowStub, "pointermove", { pointerId: 11, x: 110, y: 150 });
out = lines();
assert.match(out[2], /seq=3 .*type=pointermove pointerId=11 x=110 y=150 active=2/);
fire(windowStub, "pointerup", { pointerId: 11, x: 110, y: 150 });
assert.equal(text("active"), "1");
assert.equal(text("zeroState"), "未归零");
assert.match(text("activeList"), /ID 12 touch \(470, 230\)/);
assert.doesNotMatch(text("activeList"), /ID 11/);
fire(windowStub, "pointerup", { pointerId: 12, x: 470, y: 230 });
assert.equal(text("active"), "0");
assert.equal(text("zeroState"), "已归零");
assert.equal(text("activeList"), "无");
assert.equal(text("maxActive"), "2");
out = lines();
assert.match(out[4], /seq=5 .*type=pointerup pointerId=12 x=470 y=230 active=0/);
const beforeUnknown = el("exportText").value;
fire(windowStub, "pointerup", { pointerId: 99, x: 1, y: 1 });
assert.equal(el("exportText").value, beforeUnknown);

// Cancellation removes only that pointer, records pointercancel and counts it.
fire(el("pad"), "pointerdown", { pointerId: 21, x: 200, y: 80 });
fire(el("pad"), "pointerdown", { pointerId: 22, x: 330, y: 90 });
assert.equal(text("active"), "2");
fire(windowStub, "pointercancel", { pointerId: 21, x: 210, y: 85 });
assert.equal(text("active"), "1");
assert.equal(text("cancels"), "1");
assert.equal(text("zeroState"), "未归零");
assert.match(text("activeList"), /ID 22/);
assert.doesNotMatch(text("activeList"), /ID 21/);
out = lines();
assert.match(
  out[out.length - 1],
  /type=pointercancel pointerId=21 x=210 y=85 active=1 cancels=1/,
);
fire(windowStub, "pointerup", { pointerId: 22, x: 330, y: 90 });
assert.equal(text("active"), "0");
assert.equal(text("zeroState"), "已归零");
assert.equal(text("cancels"), "1");

// Clearing history while a contact is held must not pretend the contact lifted.
fire(el("pad"), "pointerdown", { pointerId: 31, x: 60, y: 260 });
assert.equal(text("active"), "1");
fire(el("clear"), "click");
assert.equal(text("active"), "1");
assert.equal(text("zeroState"), "未归零");
assert.match(text("note"), /未归零/);
assert.match(text("note"), /不会抬起/);
assert.equal(text("epoch"), "2");
assert.equal(text("count"), "0");
assert.equal(text("cancels"), "0");
assert.equal(text("maxActive"), "1");
assert.equal(el("log").children.length, 0);
assert.equal(el("exportText").value, "");
assert.match(text("activeList"), /ID 31 touch \(60, 260\)/);
advance(20);
fire(windowStub, "pointerup", { pointerId: 31, x: 60, y: 260 });
assert.equal(text("active"), "0");
assert.equal(text("zeroState"), "已归零");
out = lines();
assert.equal(out.length, 1);
assert.match(
  out[0],
  /round=2 seq=1 .*type=pointerup pointerId=31 x=60 y=260 active=0 cancels=0/,
);
fire(el("clear"), "click");
assert.equal(text("active"), "0");
assert.equal(text("zeroState"), "已归零");
assert.match(text("note"), /已归零/);
assert.equal(text("epoch"), "3");
assert.equal(el("exportText").value, "");

// Read-only log shows only a short tail while export keeps every event.
for (let i = 0; i < 12; i++) {
  fire(el("pad"), "pointerdown", { pointerId: 40 + i, x: 10 + i, y: 20 });
  fire(windowStub, "pointerup", { pointerId: 40 + i, x: 10 + i, y: 20 });
}
assert.equal(lines().length, 24);
assert.ok(el("log").children.length <= 8, "visible log is bounded");
fire(el("export"), "click");
assert.equal(el("exportDialog").hidden, false);
assert.equal(el("exportText").value, lines().join("\n"));
fire(el("closeExport"), "click");
assert.equal(el("exportDialog").hidden, true);

fire(el("fullscreen"), "click");
assert.equal(text("fullscreen"), "退出全屏");
fire(el("fullscreen"), "click");
assert.equal(text("fullscreen"), "全屏");

console.log("fixture behavior tests passed");
