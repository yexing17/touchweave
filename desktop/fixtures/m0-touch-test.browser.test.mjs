import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const htmlPath = path.join(here, "m0-touch-test.html");

const browserCandidates = [
  process.env.CHROME_PATH,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/usr/bin/chromium-browser",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
].filter(Boolean);
const browser = browserCandidates.find((p) => fs.existsSync(p));
if (!browser) {
  console.error(
    "SKIP: browser layout/event verification not run: no Chromium browser found " +
      "(set CHROME_PATH or install Chrome/Edge); this is not a pass.",
  );
  process.exit(2);
}

class CDP {
  constructor(url) {
    this.nextId = 1;
    this.pending = new Map();
    this.listeners = new Map();
    this.ws = new WebSocket(url);
  }
  ready() {
    return new Promise((resolve, reject) => {
      this.ws.addEventListener("open", () => resolve());
      this.ws.addEventListener("error", (e) => reject(e));
      this.ws.addEventListener("message", (event) => {
        const message = JSON.parse(String(event.data));
        if (message.id) {
          const waiter = this.pending.get(message.id);
          if (!waiter) return;
          this.pending.delete(message.id);
          if (message.error) waiter.reject(new Error(JSON.stringify(message.error)));
          else waiter.resolve(message.result);
        } else if (message.method) {
          for (const fn of this.listeners.get(message.method) ?? []) fn(message.params);
        }
      });
    });
  }
  send(method, params = {}) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  once(method, timeoutMs = 10000) {
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(`timeout waiting for ${method}`)), timeoutMs);
      const fn = (params) => {
        clearTimeout(timer);
        const list = this.listeners.get(method) ?? [];
        this.listeners.set(
          method,
          list.filter((x) => x !== fn),
        );
        resolve(params);
      };
      const list = this.listeners.get(method) ?? [];
      list.push(fn);
      this.listeners.set(method, list);
    });
  }
  on(method, fn) {
    const list = this.listeners.get(method) ?? [];
    list.push(fn);
    this.listeners.set(method, list);
  }
  close() {
    try {
      this.ws.close();
    } catch {}
  }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function launch() {
  const tmpBase = process.env.TW_FIXTURE_TMP || path.resolve(here, "..", "target");
  fs.mkdirSync(tmpBase, { recursive: true });
  const profile = fs.mkdtempSync(path.join(tmpBase, "fixture-browser-"));
  const args = [
    "--headless=new",
    "--disable-gpu",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-default-apps",
    "--disable-extensions",
    "--disable-sync",
    "--metrics-recording-only",
    "--mute-audio",
    "--hide-scrollbars",
    `--user-data-dir=${profile}`,
    "--remote-debugging-port=0",
    "--window-size=640,360",
    "about:blank",
  ];
  const child = spawn(browser, args, { stdio: ["ignore", "ignore", "pipe"] });
  let stderr = "";
  const wsUrl = await new Promise((resolve, reject) => {
    const timer = setTimeout(
      () => reject(new Error(`browser did not expose devtools: ${stderr.slice(-500)}`)),
      15000,
    );
    child.stderr.on("data", (chunk) => {
      stderr += String(chunk);
      const match = stderr.match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (match) {
        clearTimeout(timer);
        resolve(match[1]);
      }
    });
    child.on("exit", (code) => {
      clearTimeout(timer);
      reject(new Error(`browser exited early (${code}): ${stderr.slice(-500)}`));
    });
  });
  const port = new URL(wsUrl).port;
  let targets = [];
  for (let i = 0; i < 50 && targets.length === 0; i++) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/list`);
      targets = await res.json();
    } catch {
      await sleep(50);
    }
  }
  const page = targets.find((t) => t.type === "page");
  assert.ok(page && page.webSocketDebuggerUrl, "browser page target available");
  return { child, profile, pageWsUrl: page.webSocketDebuggerUrl };
}

const { child, profile, pageWsUrl } = await launch();
const cdp = new CDP(pageWsUrl);
let exitCode = 0;
try {
  await cdp.ready();
  await cdp.send("Page.enable");
  await cdp.send("Runtime.enable");
  const evalJs = async (expression) => {
    const result = await cdp.send("Runtime.evaluate", {
      expression,
      returnByValue: true,
      awaitPromise: true,
    });
    if (result.exceptionDetails) {
      throw new Error(JSON.stringify(result.exceptionDetails));
    }
    return result.result.value;
  };

  async function loadAt(width, height) {
    await cdp.send("Emulation.setDeviceMetricsOverride", {
      width,
      height,
      deviceScaleFactor: 2,
      mobile: true,
      screenOrientation: { type: "landscapePrimary", angle: 90 },
    });
    const loaded = cdp.once("Page.loadEventFired");
    await cdp.send("Page.navigate", { url: pathToFileURL(htmlPath).href });
    await loaded;
    await evalJs("document.fonts && document.fonts.ready ? document.fonts.ready.then(() => true) : true");
    await sleep(60);
  }

  const pointsExpr = `(() => {
    const pts = {
      Left: [0.14, 0.79], Right: [0.26, 0.79], Q: [0.84, 0.76], E: [0.82, 0.55],
      Boost: [0.74, 0.64], Brake: [0.74, 0.85], Reset: [0.10, 0.49], Alt: [0.69, 0.76]
    };
    return {
      width: innerWidth, height: innerHeight,
      bar: document.getElementById('bar').getBoundingClientRect().toJSON(),
      points: Object.entries(pts).map(([name, [u, v]]) => {
        const x = Math.round(u * (innerWidth - 1));
        const y = Math.round(v * (innerHeight - 1));
        const el = document.elementFromPoint(x, y);
        return {
          name, x, y,
          id: el ? el.id : null,
          tag: el ? el.tagName : null,
          insidePad: !!(el && (el.id === 'pad' || el.closest('#pad')))
        };
      })
    };
  })()`;

  for (const [width, height] of [
    [568, 320],
    [480, 270],
    [640, 360],
  ]) {
    await loadAt(width, height);
    const layout = await evalJs(pointsExpr);
    for (const p of layout.points) {
      assert.equal(
        p.insidePad,
        true,
        `${width}x${height} ${p.name} (${p.x},${p.y}) hit ${p.id ?? p.tag}`,
      );
    }
    assert.ok(
      layout.bar.bottom < 0.49 * (height - 1),
      `${width}x${height} top bar bottom ${layout.bar.bottom} overlaps Reset y=${Math.round(0.49 * (height - 1))}`,
    );
    console.log(
      `layout ${width}x${height}: 8 default points hit pad; bar bottom=${layout.bar.bottom.toFixed(1)}`,
    );
  }

  // Use a small landscape viewport and drive real browser mouse input at all eight
  // M0 default positions.
  await loadAt(568, 320);
  const layout = await evalJs(pointsExpr);
  for (const p of layout.points) {
    await cdp.send("Input.dispatchMouseEvent", {
      type: "mousePressed",
      x: p.x,
      y: p.y,
      button: "left",
      buttons: 1,
      clickCount: 1,
    });
    await cdp.send("Input.dispatchMouseEvent", {
      type: "mouseReleased",
      x: p.x,
      y: p.y,
      button: "left",
      buttons: 0,
      clickCount: 1,
    });
  }
  const mouseResult = await evalJs(`({
    count: document.getElementById('count').textContent,
    active: document.getElementById('active').textContent,
    zero: document.getElementById('zeroState').textContent,
    dump: document.getElementById('exportText').value
  })`);
  assert.equal(mouseResult.count, "16");
  assert.equal(mouseResult.active, "0");
  assert.equal(mouseResult.zero, "已归零");
  const mouseLines = mouseResult.dump.split("\n").filter(Boolean);
  assert.equal(mouseLines.length, 16);
  for (const p of layout.points) {
    const hits = mouseLines.filter((line) => line.includes(`type=pointerdown`) && line.includes(`x=${p.x} y=${p.y}`));
    assert.equal(hits.length, 1, `${p.name} pointerdown recorded at (${p.x},${p.y})`);
  }

  // Real touch sequence: two fingers, movement, cancel, then zero.
  await evalJs("document.getElementById('clear').click()");
  await cdp.send("Input.dispatchTouchEvent", {
    type: "touchStart",
    touchPoints: [
      { x: 80, y: 240, id: 1 },
      { x: 150, y: 200, id: 2 },
    ],
  });
  let touchState = await evalJs(`({
    active: document.getElementById('active').textContent,
    zero: document.getElementById('zeroState').textContent,
    max: document.getElementById('maxActive').textContent,
    list: document.getElementById('activeList').textContent,
    dump: document.getElementById('exportText').value
  })`);
  assert.equal(touchState.active, "2");
  assert.equal(touchState.zero, "未归零");
  assert.equal(touchState.max, "2");
  assert.match(touchState.list, /ID \d+/);
  const touchIds = [...touchState.list.matchAll(/ID (\d+)/g)].map((m) => m[1]);
  assert.equal(new Set(touchIds).size, 2, "two simultaneous pointers have independent ids");
  await cdp.send("Input.dispatchTouchEvent", {
    type: "touchMove",
    touchPoints: [
      { x: 85, y: 240, id: 1 },
      { x: 155, y: 205, id: 2 },
    ],
  });
  await cdp.send("Input.dispatchTouchEvent", {
    type: "touchCancel",
    touchPoints: [],
  });
  touchState = await evalJs(`({
    active: document.getElementById('active').textContent,
    zero: document.getElementById('zeroState').textContent,
    cancels: document.getElementById('cancels').textContent,
    dump: document.getElementById('exportText').value
  })`);
  assert.equal(touchState.active, "0");
  assert.equal(touchState.zero, "已归零");
  assert.equal(touchState.cancels, "2");
  assert.ok(touchState.dump.includes("type=pointercancel"), "cancel events recorded");
  assert.ok(touchState.dump.includes("type=pointermove"), "move events recorded");

  // Real touch same-finger round trip keeps one id and returns to zero.
  await evalJs("document.getElementById('clear').click()");
  await cdp.send("Input.dispatchTouchEvent", {
    type: "touchStart",
    touchPoints: [{ x: 90, y: 250, id: 1 }],
  });
  await cdp.send("Input.dispatchTouchEvent", {
    type: "touchMove",
    touchPoints: [{ x: 125, y: 252, id: 1 }],
  });
  await cdp.send("Input.dispatchTouchEvent", {
    type: "touchMove",
    touchPoints: [{ x: 90, y: 250, id: 1 }],
  });
  await cdp.send("Input.dispatchTouchEvent", {
    type: "touchEnd",
    touchPoints: [],
  });
  const roundTrip = await evalJs(`({
    active: document.getElementById('active').textContent,
    zero: document.getElementById('zeroState').textContent,
    dump: document.getElementById('exportText').value
  })`);
  assert.equal(roundTrip.active, "0");
  assert.equal(roundTrip.zero, "已归零");
  const roundLines = roundTrip.dump.split("\n").filter(Boolean);
  assert.equal(roundLines.length, 4);
  const roundTypes = roundLines.map((line) => line.match(/type=(\w+)/)[1]);
  assert.deepEqual(roundTypes, ["pointerdown", "pointermove", "pointermove", "pointerup"]);
  const roundIds = roundLines.map((line) => line.match(/pointerId=(\d+)/)[1]);
  assert.equal(new Set(roundIds).size, 1, "same finger keeps pointerId across moves and release");
  assert.match(roundLines[1], /x=125 y=252/);
  assert.match(roundLines[2], /x=90 y=250/);

  // Clear button while a touch is held must not lift or hide the active contact.
  await evalJs("document.getElementById('clear').click()");
  const epochBeforeClear = await evalJs("document.getElementById('epoch').textContent");
  await cdp.send("Input.dispatchTouchEvent", {
    type: "touchStart",
    touchPoints: [{ x: 95, y: 250, id: 1 }],
  });
  const clearPoint = await evalJs(`(() => {
    const r = document.getElementById('clear').getBoundingClientRect();
    return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
  })()`);
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mousePressed",
    x: clearPoint.x,
    y: clearPoint.y,
    button: "left",
    buttons: 1,
    clickCount: 1,
  });
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mouseReleased",
    x: clearPoint.x,
    y: clearPoint.y,
    button: "left",
    buttons: 0,
    clickCount: 1,
  });
  const heldClear = await evalJs(`({
    active: document.getElementById('active').textContent,
    zero: document.getElementById('zeroState').textContent,
    note: document.getElementById('note').textContent,
    epoch: document.getElementById('epoch').textContent
  })`);
  assert.equal(heldClear.active, "1");
  assert.equal(heldClear.zero, "未归零");
  assert.match(heldClear.note, /不会抬起/);
  assert.equal(heldClear.epoch, String(Number(epochBeforeClear) + 1));
  await cdp.send("Input.dispatchTouchEvent", {
    type: "touchEnd",
    touchPoints: [],
  });
  const afterLift = await evalJs(`({
    active: document.getElementById('active').textContent,
    zero: document.getElementById('zeroState').textContent
  })`);
  assert.equal(afterLift.active, "0");
  assert.equal(afterLift.zero, "已归零");

  console.log("browser layout and event tests passed");
} catch (error) {
  exitCode = 1;
  console.error(error);
  process.exitCode = 1;
} finally {
  cdp.close();
  try {
    child.kill();
  } catch {}
  await sleep(100);
  try {
    fs.rmSync(profile, { recursive: true, force: true });
  } catch {}
}
process.exit(exitCode);
