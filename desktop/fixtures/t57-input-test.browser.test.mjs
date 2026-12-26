import assert from "node:assert/strict";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { CDP, cleanupBrowser, findBrowser, launchBrowser, sleep } from "./browser-harness.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const htmlPath = path.join(here, "t57-input-test.html");

const browser = findBrowser();
if (!browser) {
  console.error(
    "SKIP: T57 fixture browser verification not run: no Chromium browser found " +
      "(set CHROME_PATH or install Chrome/Edge); this is not a pass.",
  );
  process.exit(2);
}

const { child, profile, pageWsUrl, browserWsUrl } = await launchBrowser(browser);
const cdp = new CDP(pageWsUrl);
const browserCdp = new CDP(browserWsUrl);
let exitCode = 0;
try {
  await cdp.ready();
  await browserCdp.ready();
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
  const state = () =>
    evalJs(`(() => {
      const dialog = document.getElementById('exportDialog');
      const wasHidden = dialog.hidden;
      document.getElementById('export').click();
      const dump = document.getElementById('exportText').textContent;
      if (wasHidden) document.getElementById('closeExport').click();
      return {
        status: document.getElementById('status').textContent,
        epoch: document.getElementById('epoch').textContent,
        count: document.getElementById('count').textContent,
        activeKeys: document.getElementById('activeKeys').textContent,
        activeMouse: document.getElementById('activeMouse').textContent,
        cancels: document.getElementById('cancels').textContent,
        zero: document.getElementById('zeroState').textContent,
        note: document.getElementById('note').textContent,
        dump,
        dialogHidden: document.getElementById('exportDialog').hidden,
        focused: document.hasFocus()
      };
    })()`);
  const linesOf = (s) => s.dump.split("\n").filter(Boolean);
  const centerOf = async (selector) =>
    evalJs(`(() => {
      const r = document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect();
      return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
    })()`);
  const clickSelector = async (selector) => {
    const p = await centerOf(selector);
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
  };
  const keyEvent = (type, code, vk, extra = {}) =>
    cdp.send("Input.dispatchKeyEvent", {
      type,
      code,
      key: extra.key ?? "",
      windowsVirtualKeyCode: vk,
      nativeVirtualKeyCode: vk,
      ...extra,
    });
  async function loadAt(width, height) {
    await cdp.send("Emulation.setDeviceMetricsOverride", {
      width,
      height,
      deviceScaleFactor: 1,
      mobile: true,
      screenOrientation: { type: "landscapePrimary", angle: 90 },
    });
    const loaded = cdp.once("Page.loadEventFired");
    await cdp.send("Page.navigate", { url: pathToFileURL(htmlPath).href });
    await loaded;
    await cdp.send("Page.bringToFront");
    await sleep(60);
  }

  for (const [width, height] of [
    [568, 320],
    [640, 360],
  ]) {
    await loadAt(width, height);
    const layout = await evalJs(`(() => {
      const ids = ['start', 'stop', 'export', 'fullscreen'];
      const buttons = ids.map((id) => {
        const node = document.getElementById(id);
        const r = node.getBoundingClientRect();
        const x = r.left + r.width / 2;
        const y = r.top + r.height / 2;
        const hit = document.elementFromPoint(x, y);
        return {
          id,
          inside: r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight,
          hit: !!(hit && (hit.id === id || hit.closest('#' + id)))
        };
      });
      const center = document.elementFromPoint(innerWidth / 2, innerHeight / 2);
      return {
        buttons,
        padCenter: !!(center && (center.id === 'pad' || center.closest('#pad')))
      };
    })()`);
    for (const b of layout.buttons) {
      assert.equal(b.inside, true, `${width}x${height} button ${b.id} stays inside viewport`);
      assert.equal(b.hit, true, `${width}x${height} button ${b.id} is reachable`);
    }
    assert.equal(layout.padCenter, true, `${width}x${height} center hits capture area`);
    console.log(`layout ${width}x${height}: controls reachable; center hits pad`);
  }

  await loadAt(640, 360);
  let s = await state();
  assert.equal(s.status, "未开始");
  assert.equal(s.epoch, "0");
  assert.equal(s.focused, true, "headless page receives focus");
  await keyEvent("rawKeyDown", "KeyW", 87, { key: "w" });
  await keyEvent("keyUp", "KeyW", 87, { key: "w" });
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mousePressed",
    x: 220,
    y: 180,
    button: "left",
    buttons: 1,
    clickCount: 1,
  });
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mouseReleased",
    x: 220,
    y: 180,
    button: "left",
    buttons: 0,
    clickCount: 1,
  });
  s = await state();
  assert.equal(s.count, "0", "nothing is recorded before the user starts");
  assert.equal(linesOf(s).length, 0);

  await clickSelector("#start");
  s = await state();
  assert.equal(s.status, "记录中");
  assert.equal(s.epoch, "1");
  assert.equal(s.focused, true);
  await keyEvent("rawKeyDown", "KeyW", 87, { key: "w" });
  await keyEvent("rawKeyDown", "KeyW", 87, { key: "w", autoRepeat: true });
  await keyEvent("rawKeyDown", "KeyA", 65, { key: "a", modifiers: 8 });
  s = await state();
  assert.equal(s.activeKeys, "2");
  assert.equal(s.zero, "未归零");
  let lines = linesOf(s);
  assert.equal(lines.length, 3);
  assert.match(lines[0], /type=keydown code=KeyW keyCode=87 repeat=0 .*activeKeys=1/);
  assert.match(lines[1], /type=keydown code=KeyW keyCode=87 repeat=1 .*activeKeys=1/);
  assert.match(lines[2], /type=keydown code=KeyA keyCode=65 repeat=0 .*shift=1 .*activeKeys=2/);
  await keyEvent("keyUp", "KeyW", 87, { key: "w" });
  await keyEvent("keyUp", "KeyA", 65, { key: "a" });
  await keyEvent("rawKeyDown", "KeyZ", 90, { key: "z" });
  await keyEvent("keyUp", "KeyZ", 90, { key: "z" });
  s = await state();
  assert.equal(s.activeKeys, "0");
  assert.equal(s.zero, "已归零");
  lines = linesOf(s);
  assert.equal(lines.length, 5, "non-whitelisted KeyZ is not recorded");
  assert.match(lines[3], /type=keyup code=KeyW keyCode=87/);
  assert.match(lines[4], /type=keyup code=KeyA keyCode=65/);

  // Active stop ends the round; later real release events are not recorded.
  await clickSelector("#stop");
  s = await state();
  assert.equal(s.status, "已停止");
  assert.equal(s.zero, "已归零");
  assert.match(s.note, /不是收到抬起/);
  lines = linesOf(s);
  const stopCount = lines.length;
  assert.match(lines[stopCount - 1], /type=local_stop clearedKeys=0 clearedButtons=0/);
  await keyEvent("keyUp", "KeyW", 87, { key: "w" });
  s = await state();
  assert.equal(linesOf(s).length, stopCount, "stopped round ignores later input");

  // Mouse drag, multi-button, wheel, and release over the top bar are observed.
  await clickSelector("#start");
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mousePressed",
    x: 220,
    y: 180,
    button: "left",
    buttons: 1,
    clickCount: 1,
  });
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mousePressed",
    x: 220,
    y: 180,
    button: "right",
    buttons: 3,
    clickCount: 1,
  });
  s = await state();
  assert.equal(s.activeMouse, "2");
  assert.equal(s.zero, "未归零");
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mouseMoved",
    x: 230,
    y: 190,
    button: "none",
    buttons: 3,
  });
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mouseWheel",
    x: 230,
    y: 190,
    deltaX: 2,
    deltaY: -30,
  });
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mouseReleased",
    x: 240,
    y: 20,
    button: "left",
    buttons: 2,
    clickCount: 1,
  });
  s = await state();
  assert.equal(s.activeMouse, "1");
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mouseReleased",
    x: 240,
    y: 20,
    button: "right",
    buttons: 0,
    clickCount: 1,
  });
  s = await state();
  assert.equal(s.activeMouse, "0");
  assert.equal(s.zero, "已归零");
  lines = linesOf(s);
  assert.ok(lines.some((line) => /type=pointerdown pointerId=\d+ pointerType=mouse button=0 buttons=1 x=220 y=180 activeKeys=0 activeMouse=1/.test(line)));
  // Chromium reports an extra button press on the same pointer as pointermove + buttons mask.
  assert.ok(lines.some((line) => /type=pointermove .*button=2 buttons=3 x=220 y=180 activeKeys=0 activeMouse=2/.test(line)));
  assert.ok(lines.some((line) => /type=pointermove .*buttons=3 x=230 y=190 activeKeys=0 activeMouse=2/.test(line)));
  assert.ok(lines.some((line) => /type=wheel dx=2 dy=-30 mode=0 x=230 y=190 activeKeys=0 activeMouse=2/.test(line)));
  assert.ok(lines.some((line) => /type=pointermove .*button=0 buttons=2 x=240 y=20 activeKeys=0 activeMouse=1/.test(line)));
  assert.ok(lines.some((line) => /type=pointerup .*button=2 buttons=0 x=240 y=20 activeKeys=0 activeMouse=0/.test(line)));

  // Real stop click while a key is held clears local active state.
  await clickSelector("#stop");
  await clickSelector("#start");
  await keyEvent("rawKeyDown", "KeyD", 68, { key: "d" });
  s = await state();
  assert.equal(s.activeKeys, "1");
  await clickSelector("#stop");
  s = await state();
  assert.equal(s.status, "已停止");
  assert.equal(s.activeKeys, "0");
  lines = linesOf(s);
  assert.match(lines[lines.length - 1], /type=local_stop clearedKeys=1 clearedButtons=0/);
  await keyEvent("keyUp", "KeyD", 68, { key: "d" });

  // Export dialog shows the in-memory text only; no persistent storage is used.
  await clickSelector("#export");
  s = await state();
  assert.equal(s.dialogHidden, false);
  assert.ok(linesOf(s).length > 0 && s.dump.includes("type=keydown code=KeyD"));
  await clickSelector("#closeExport");
  s = await state();
  assert.equal(s.dialogHidden, true);

  // Real focus loss (another tab becomes active) stops and clears locally, without auto-resume.
  await clickSelector("#start");
  const epochBeforeBlur = (await state()).epoch;
  await keyEvent("rawKeyDown", "KeyW", 87, { key: "w" });
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mousePressed",
    x: 220,
    y: 180,
    button: "left",
    buttons: 1,
    clickCount: 1,
  });
  s = await state();
  assert.equal(s.activeKeys, "1");
  assert.equal(s.activeMouse, "1");
  const beforeBlur = linesOf(s);
  const { targetId: blankTarget } = await browserCdp.send("Target.createTarget", { url: "about:blank" });
  await browserCdp.send("Target.activateTarget", { targetId: blankTarget });
  await sleep(200);
  s = await state();
  assert.equal(s.focused, false);
  assert.equal(s.status, "已停止");
  assert.equal(s.activeKeys, "0");
  assert.equal(s.activeMouse, "0");
  assert.equal(s.zero, "已归零");
  assert.match(s.note, /不是收到抬起/);
  lines = linesOf(s);
  assert.equal(lines.length, beforeBlur.length + 1);
  assert.match(
    lines[lines.length - 1],
    /type=local_(blur|hidden) clearedKeys=1 clearedButtons=1 activeKeys=0 activeMouse=0 cancels=0/,
  );
  assert.ok(!/type=(keyup|pointerup)/.test(lines[lines.length - 1]), "local clear is not a real release");
  const targets = await browserCdp.send("Target.getTargets");
  const fixtureTarget = targets.targetInfos.find((t) => t.url.includes("t57-input-test.html"));
  assert.ok(fixtureTarget, "fixture target still open");
  await browserCdp.send("Target.activateTarget", { targetId: fixtureTarget.targetId });
  await sleep(200);
  s = await state();
  assert.equal(s.focused, true);
  assert.equal(s.status, "已停止", "returning focus does not resume recording");
  assert.equal(linesOf(s).length, lines.length, "no events recorded after return until manual start");
  await keyEvent("keyUp", "KeyW", 87, { key: "w" });
  await cdp.send("Input.dispatchMouseEvent", {
    type: "mouseReleased",
    x: 220,
    y: 180,
    button: "left",
    buttons: 0,
    clickCount: 1,
  });
  assert.equal(linesOf(await state()).length, lines.length, "stale releases are ignored while stopped");
  await clickSelector("#start");
  s = await state();
  assert.equal(s.epoch, String(Number(epochBeforeBlur) + 1));
  assert.equal(s.status, "记录中");
  assert.equal(linesOf(s).length, 0, "manual restart starts a fresh round");
  await keyEvent("keyUp", "KeyW", 87, { key: "w" });
  s = await state();
  assert.equal(s.activeKeys, "0");
  lines = linesOf(s);
  assert.equal(lines.length, 1);
  assert.match(lines[0], /orphan=1 activeKeys=0/);
  await clickSelector("#stop");

  console.log("T57 browser layout, keyboard, mouse, stop, export and focus-loss tests passed");
} catch (error) {
  exitCode = 1;
  console.error(error);
  process.exitCode = 1;
} finally {
  cdp.close();
  browserCdp.close();
  await cleanupBrowser(child, profile);
}
process.exit(exitCode);
