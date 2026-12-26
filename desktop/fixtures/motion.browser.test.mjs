import assert from "node:assert/strict";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { CDP, cleanupBrowser, findBrowser, launchBrowser, sleep } from "./browser-harness.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const htmlPath = path.join(here, "motion.html");

const browser = findBrowser();
if (!browser) {
  console.error(
    "SKIP: motion fixture browser verification not run: no Chromium browser found " +
      "(set CHROME_PATH or install Chrome/Edge); this is not a pass.",
  );
  process.exit(2);
}

const { child, profile, pageWsUrl } = await launchBrowser(browser);
const cdp = new CDP(pageWsUrl);
const pageErrors = [];
let exitCode = 0;
try {
  await cdp.ready();
  await cdp.send("Page.enable");
  await cdp.send("Runtime.enable");
  cdp.on("Runtime.exceptionThrown", (event) => pageErrors.push(event.exceptionDetails));
  const evalJs = async (expression) => {
    const result = await cdp.send("Runtime.evaluate", {
      expression,
      returnByValue: true,
      awaitPromise: true,
    });
    if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails));
    return result.result.value;
  };
  const loaded = cdp.once("Page.loadEventFired");
  await cdp.send("Page.navigate", { url: pathToFileURL(htmlPath).href });
  await loaded;

  // Wait for the live source rAF loop to log a few real callbacks.
  let status = null;
  for (let i = 0; i < 80; i++) {
    status = await evalJs("window.motionTest && window.motionTest.status()");
    if (status && status.sample_count >= 3) break;
    await sleep(25);
  }
  assert.ok(status && status.sample_count >= 3, "live rAF loop logs callbacks");

  const live = await evalJs(`(() => {
    const m = window.motionTest;
    const data = m.exportData();
    const rect = document.getElementById('stage').getBoundingClientRect();
    const samples = data.samples;
    return {
      schema: data.schema,
      source_hz: data.source_hz,
      evidence: data.evidence,
      note: data.note,
      run_id: data.run_id,
      started_raf_ms: data.started_raf_ms,
      sample_count: samples.length,
      source_frames: data.source_frames.slice(),
      first: samples[0],
      last: samples[samples.length - 1],
      monotonic_time: samples.every((s, i) => i === 0 || s.raf_ms >= samples[i - 1].raf_ms),
      monotonic_t: samples.every((s, i) => i === 0 || s.t_ms >= samples[i - 1].t_ms),
      monotonic_frame: samples.every((s, i) => i === 0 || s.frame >= samples[i - 1].frame),
      canvas: { width: m.canvas.width, height: m.canvas.height, cssW: rect.width, cssH: rect.height },
      disclaimer: document.getElementById('disclaimer').textContent,
      status: m.status(),
    };
  })()`);
  assert.equal(live.schema, "touchweave.motion.v1");
  assert.equal(live.source_hz, 60);
  assert.equal(live.evidence, "source_raf");
  assert.match(live.note, /requestAnimationFrame/);
  assert.match(live.note, /not.*presentation/i);
  assert.match(live.disclaimer, /requestAnimationFrame/);
  assert.match(live.disclaimer, /不代表/);
  assert.equal(live.canvas.width, 2400);
  assert.equal(live.canvas.height, 1080);
  assert.ok(live.canvas.cssW > 0 && live.canvas.cssH > 0, "canvas is rendered in layout");
  assert.ok(live.sample_count >= 3);
  assert.equal(live.first.frame, 0);
  assert.equal(live.first.t_ms, 0);
  assert.equal(live.monotonic_time, true);
  assert.equal(live.monotonic_t, true);
  assert.equal(live.monotonic_frame, true);
  assert.ok(live.source_frames[0] === 0, "first source frame is 0");
  assert.ok(live.last.raf_ms >= live.started_raf_ms);

  // Pixel-level checks: 17-bit black/white frame bar, fixed static reference,
  // moving texture during scroll and held texture during stop/settle.
  const probe = await evalJs(`(() => {
    const m = window.motionTest;
    const canvas = document.getElementById('stage');
    const ctx = canvas.getContext('2d');
    const layout = m.layout;
    function barBits(frame) {
      m.renderFrame(frame);
      const bar = layout.frame_bar;
      const out = [];
      for (let i = 0; i < bar.cells; i++) {
        const x = bar.x + i * (bar.cell_width + bar.gap) + Math.floor(bar.cell_width / 2);
        const y = bar.y + Math.floor(bar.cell_height / 2);
        const px = ctx.getImageData(x, y, 1, 1).data;
        out.push(px[0] > 127 ? 1 : 0);
      }
      return out;
    }
    function digest(rect) {
      const data = ctx.getImageData(rect.x, rect.y, rect.width, rect.height).data;
      let h = 2166136261 >>> 0;
      for (let i = 0; i < data.length; i += 4) {
        h = Math.imul(h ^ data[i], 16777619) >>> 0;
        h = Math.imul(h ^ data[i + 1], 16777619) >>> 0;
        h = Math.imul(h ^ data[i + 2], 16777619) >>> 0;
      }
      return h.toString(16).padStart(8, '0');
    }
    function snapshot(frame) {
      m.renderFrame(frame);
      return {
        static: digest(layout.static_reference),
        motion: digest(layout.motion),
      };
    }
    const frames = [0, 119, 120, 121, 299, 300, 301, 479, 480, 599, 600, 601, 779, 780, 899];
    const snaps = {};
    for (const f of frames) snaps[f] = snapshot(f);
    return {
      bits: {
        0: barBits(0),
        42: barBits(42),
        480: barBits(480),
        599: barBits(599),
        108000: barBits(108000),
        131071: barBits(131071),
      },
      expectedBits: {
        0: m.frame_bits(0),
        42: m.frame_bits(42),
        480: m.frame_bits(480),
        599: m.frame_bits(599),
        108000: m.frame_bits(108000),
        131071: m.frame_bits(131071),
      },
      snaps,
    };
  })()`);
  for (const frame of [0, 42, 480, 599, 108000, 131071]) {
    assert.deepEqual(probe.bits[frame], probe.expectedBits[frame], `bar pixels match bits for ${frame}`);
  }
  assert.equal(probe.bits[0].every((b) => b === 0), true, "frame 0 bar is all black cells");
  assert.equal(probe.bits[131071].every((b) => b === 1), true, "17-bit max bar is all white cells");
  assert.ok(probe.bits[108000].some((b) => b === 1) && probe.bits[108000].some((b) => b === 0));
  assert.notDeepEqual(probe.bits[480], probe.bits[599], "frame bar keeps updating while motion is stopped");

  const s = probe.snaps;
  const staticDigest = s[0].static;
  for (const frame of Object.keys(s)) {
    assert.equal(s[frame].static, staticDigest, `static reference unchanged at frame ${frame}`);
  }
  assert.equal(s[0].motion, s[119].motion, "initial static phase holds texture");
  assert.equal(s[120].motion, s[0].motion, "scroll phase starts at baseline offset");
  assert.notEqual(s[120].motion, s[121].motion, "uniform phase scrolls");
  assert.notEqual(s[300].motion, s[301].motion, "fast phase scrolls");
  assert.equal(s[480].motion, s[599].motion, "stop phase holds texture");
  assert.equal(s[600].motion, s[480].motion, "resume phase continues without jump");
  assert.notEqual(s[600].motion, s[601].motion, "resume phase scrolls again");
  assert.equal(s[780].motion, s[899].motion, "settle phase holds texture");
  assert.notEqual(s[779].motion, s[780].motion, "settle holds the resumed offset");

  // Replay via the real button starts a fresh run, then export dialog contains source-only JSON.
  const before = await evalJs("window.motionTest.status()");
  await evalJs("document.getElementById('replay').click()");
  let after = null;
  for (let i = 0; i < 60; i++) {
    after = await evalJs("window.motionTest.status()");
    if (after.run_id > before.run_id && after.sample_count >= 2) break;
    await sleep(20);
  }
  assert.ok(after, "status available after replay");
  assert.equal(after.run_id, before.run_id + 1);
  assert.equal(after.sample_count >= 2, true);
  const dialog = await evalJs(`(() => {
    document.getElementById('export').click();
    const text = document.getElementById('exportText').value;
    const open = !document.getElementById('exportDialog').hidden;
    document.getElementById('closeExport').click();
    return { open, closed: document.getElementById('exportDialog').hidden, text };
  })()`);
  assert.equal(dialog.open, true);
  assert.equal(dialog.closed, true);
  const exported = JSON.parse(dialog.text);
  assert.equal(exported.schema, "touchweave.motion.v1");
  assert.equal(exported.evidence, "source_raf");
  assert.equal(exported.run_id, after.run_id);
  assert.ok(exported.samples.length >= 2);
  assert.equal(exported.samples[0].frame, 0);
  assert.equal(exported.samples[0].t_ms, 0);
  assert.equal(pageErrors.length, 0, "no uncaught page errors");

  console.log("motion fixture headless browser pixel and rAF tests passed");
} catch (error) {
  exitCode = 1;
  console.error(error);
  process.exitCode = 1;
} finally {
  cdp.close();
  await cleanupBrowser(child, profile);
}
process.exit(exitCode);
