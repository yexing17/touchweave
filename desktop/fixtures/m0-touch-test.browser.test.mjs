import assert from "node:assert/strict";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { CDP, cleanupBrowser, findBrowser, launchBrowser, sleep } from "./browser-harness.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const htmlPath = path.join(here, "m0-touch-test.html");

const browser = findBrowser();
if (!browser) {
  console.error(
    "SKIP: browser layout/event verification not run: no Chromium browser found " +
      "(set CHROME_PATH or install Chrome/Edge); this is not a pass.",
  );
  process.exit(2);
}

const { child, profile, pageWsUrl } = await launchBrowser(browser);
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
  await cleanupBrowser(child, profile);
}
process.exit(exitCode);
