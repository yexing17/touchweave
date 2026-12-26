import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const fixturePath = path.join(here, "m0-touch-test.html");
const serverPath = path.join(here, "..", "m0_device_page_server.mjs");
const fixtureBytes = fs.readFileSync(fixturePath);
const fixtureSha256 = crypto.createHash("sha256").update(fixtureBytes).digest("hex");

const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "m0-device-server-"));
const readyPath = path.join(tmpDir, "ready.json");
const child = spawn(process.execPath, [
  serverPath,
  "--fixture", fixturePath,
  "--out-dir", tmpDir,
  "--port", "0",
  "--ready-file", readyPath,
], { stdio: ["ignore", "pipe", "pipe"] });

let stderr = "";
child.stderr.on("data", (chunk) => { stderr += chunk.toString(); });
child.stdout.on("data", () => {});

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function request(port, method, requestPath, body) {
  return new Promise((resolve, reject) => {
    const payload = body === undefined ? null : Buffer.from(body);
    const req = http.request({
      host: "127.0.0.1",
      port,
      method,
      path: requestPath,
      headers: payload ? {
        "content-type": "application/json",
        "content-length": payload.length,
      } : {},
    }, (res) => {
      const chunks = [];
      res.on("data", (chunk) => chunks.push(chunk));
      res.on("end", () => resolve({
        status: res.statusCode,
        headers: res.headers,
        body: Buffer.concat(chunks),
      }));
    });
    req.on("error", reject);
    if (payload) req.write(payload);
    req.end();
  });
}

async function waitReady() {
  const deadline = Date.now() + 5000;
  while (Date.now() < deadline) {
    if (fs.existsSync(readyPath)) return JSON.parse(fs.readFileSync(readyPath, "utf8"));
    if (child.exitCode !== null) throw new Error("server exited early: " + stderr);
    await sleep(25);
  }
  throw new Error("server did not become ready: " + stderr);
}

try {
  const ready = await waitReady();
  assert.equal(ready.host, "127.0.0.1");
  assert.ok(Number.isInteger(ready.port) && ready.port > 0 && ready.port < 65536);
  assert.equal(ready.fixture_sha256, fixtureSha256);
  assert.equal(ready.pid, child.pid);
  const port = ready.port;

  const wrapper = await request(port, "GET", "/");
  assert.equal(wrapper.status, 200);
  const wrapperText = wrapper.body.toString("utf8");
  assert.match(wrapper.headers["content-security-policy"] || "", /frame-src 'self'/);
  assert.match(wrapper.headers["content-security-policy"] || "", /connect-src 'self'/);
  assert.match(wrapperText, /<iframe[^>]+src="\/m0-touch-test\.html"/);
  assert.ok(!/(src|href)=["']https?:/i.test(wrapperText), "wrapper has no external resource URLs");
  assert.ok(!/fetch\(["']https?:/i.test(wrapperText), "wrapper posts only to same-origin local routes");
  assert.match(wrapperText, /keepalive:\s*false/, "wrapper fetch disables keepalive");
  assert.ok(!/keepalive:\s*true/.test(wrapperText), "wrapper fetch does not use keepalive");

  const fixture = await request(port, "GET", "/m0-touch-test.html");
  assert.equal(fixture.status, 200);
  assert.deepEqual(fixture.body, fixtureBytes, "fixture bytes are served unchanged");
  assert.match(fixture.headers["content-security-policy"] || "", /default-src 'none'/);
  assert.equal(fixture.headers["cache-control"], "no-store");

  const missing = await request(port, "GET", "/other");
  assert.equal(missing.status, 404);

  const validLine = "round=1 seq=1 t_ms=12.3 type=pointerdown pointerId=7 x=806 y=328 active=1 cancels=0";
  const accepted = await request(port, "POST", "/__events", JSON.stringify({ lines: [validLine] }));
  assert.equal(accepted.status, 204);
  const eventsPath = path.join(tmpDir, "page-events.jsonl");
  const eventRecords = fs.readFileSync(eventsPath, "utf8").trim().split("\n").map((l) => JSON.parse(l));
  assert.equal(eventRecords.length, 1);
  assert.equal(eventRecords[0].line, validLine);
  assert.ok(Number.isFinite(eventRecords[0].received_at_ms));

  const rejected = await request(port, "POST", "/__events", JSON.stringify({
    lines: [validLine, "secret=do-not-record"],
  }));
  assert.equal(rejected.status, 400);
  const eventRecordsAfter = fs.readFileSync(eventsPath, "utf8").trim().split("\n");
  assert.equal(eventRecordsAfter.length, 1, "rejected payload appends nothing");

  const hb = await request(port, "POST", "/__heartbeat", JSON.stringify({
    ready: true,
    title: "TouchWeave · M0.1 独立触摸测试页",
    visible: true,
    focused: true,
    topFocused: true,
    frameFocused: false,
    width: 800,
    height: 360,
    innerWidth: 800,
    innerHeight: 360,
    dpr: 2,
    round: 1,
    active: 0,
    count: 0,
    zero: "已归零",
    secret: "do-not-record",
  }));
  assert.equal(hb.status, 200);
  const statePath = path.join(tmpDir, "page-state.json");
  const state = JSON.parse(fs.readFileSync(statePath, "utf8"));
  assert.equal(state.ready, true);
  assert.equal(state.title, "TouchWeave · M0.1 独立触摸测试页");
  assert.equal(state.visible, true);
  assert.equal(state.focused, true);
  assert.equal(state.topFocused, true);
  assert.equal(state.frameFocused, false);
  assert.equal(state.active, 0);
  assert.equal(state.zero, "已归零");
  assert.equal(state.secret, undefined, "heartbeat stores only whitelisted fields");
  assert.equal(state.heartbeat_seq, 1);

  const blank = await request(port, "POST", "/__heartbeat", JSON.stringify({
    ready: true,
    title: "",
    visible: true,
    focused: true,
  }));
  assert.equal(blank.status, 200);
  const stateIgnored = JSON.parse(fs.readFileSync(statePath, "utf8"));
  assert.equal(stateIgnored.heartbeat_seq, 1, "blank or foreign tab heartbeat is ignored");

  await request(port, "POST", "/__heartbeat", JSON.stringify({
    ready: true,
    title: "TouchWeave · M0.1 独立触摸测试页",
    visible: false,
  }));
  const state2 = JSON.parse(fs.readFileSync(statePath, "utf8"));
  assert.equal(state2.heartbeat_seq, 2);
  assert.equal(state2.visible, false);

  const hbBody = JSON.stringify({
    ready: true,
    title: "TouchWeave · M0.1 独立触摸测试页",
    visible: true,
    focused: true,
    active: 0,
    count: 0,
    zero: "已归零",
  });
  for (let i = 0; i < 260; i += 1) {
    const res = await request(port, "POST", "/__heartbeat", hbBody);
    assert.equal(res.status, 200);
    assert.equal(res.headers.connection, "close", "each response closes its connection");
  }
  const state3 = JSON.parse(fs.readFileSync(statePath, "utf8"));
  assert.equal(state3.heartbeat_seq, 2 + 260, "heartbeat sequence advances across 260 requests");
  assert.equal(state3.active, 0);
  assert.equal(state3.zero, "已归零");

  const lineAfter = "round=1 seq=2 t_ms=99.5 type=pointerdown pointerId=8 x=10 y=20 active=1 cancels=0";
  const eventAfter = await request(port, "POST", "/__events", JSON.stringify({ lines: [lineAfter] }));
  assert.equal(eventAfter.status, 204);
  assert.equal(eventAfter.headers.connection, "close");
  const recordsAfter = fs.readFileSync(eventsPath, "utf8").trim().split("\n").map((l) => JSON.parse(l));
  assert.equal(recordsAfter.length, 2, "event forwarding still writes after 260 heartbeats");
  assert.equal(recordsAfter[1].line, lineAfter);

  const files = fs.readdirSync(tmpDir).sort();
  assert.deepEqual(files, ["page-events.jsonl", "page-state.json", "ready.json"]);
  console.log("device page server tests passed");
} finally {
  child.kill();
  await new Promise((resolve) => {
    if (child.exitCode !== null) return resolve();
    child.once("exit", resolve);
    setTimeout(resolve, 1000);
  });
  fs.rmSync(tmpDir, { recursive: true, force: true });
}
