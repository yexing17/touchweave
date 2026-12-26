// Loopback-only test page server for M0.1 real-device T40 evidence.
// Serves only the unchanged fixture and a minimal wrapper that posts the
// fixture's own event records (and a small page-health heartbeat) to localhost.
// It records no request metadata, addresses, headers, cookies or other content.
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";

function usage(message) {
  if (message) console.error(message);
  console.error("usage: node m0_device_page_server.mjs --fixture <html> --out-dir <dir> [--port 0] [--ready-file <json>]");
  process.exit(2);
}

function parseArgs(argv) {
  const out = { port: 0 };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--fixture") out.fixture = argv[++i];
    else if (arg === "--out-dir") out.outDir = argv[++i];
    else if (arg === "--port") out.port = Number(argv[++i]);
    else if (arg === "--ready-file") out.readyFile = argv[++i];
    else usage("unknown argument: " + arg);
  }
  if (!out.fixture || !out.outDir) usage("--fixture and --out-dir are required");
  if (!Number.isInteger(out.port) || out.port < 0 || out.port > 65535) usage("invalid --port");
  return out;
}

const args = parseArgs(process.argv.slice(2));
const fixtureBytes = fs.readFileSync(args.fixture);
const fixtureSha256 = crypto.createHash("sha256").update(fixtureBytes).digest("hex");
const outDir = path.resolve(args.outDir);
fs.mkdirSync(outDir, { recursive: true });
const eventsPath = path.join(outDir, "page-events.jsonl");
const statePath = path.join(outDir, "page-state.json");
const readyFile = path.resolve(args.readyFile || path.join(outDir, "server-ready.json"));
fs.mkdirSync(path.dirname(readyFile), { recursive: true });

const EVENT_RE = /^round=\d+ seq=\d+ t_ms=\d+(?:\.\d+)? type=pointer(?:down|move|up|cancel) pointerId=-?\d+ x=-?\d+ y=-?\d+ active=\d+ cancels=\d+$/;
const EXPECTED_TITLE = "TouchWeave · M0.1 独立触摸测试页";
const LOOPBACK = "127.0.0.1";

const wrapperHtml = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-src 'self'; connect-src 'self'">
<title>M0.1 触摸测试页包装</title>
<style>
  html, body { margin: 0; width: 100%; height: 100%; overflow: hidden; background: #fff; }
  #fixture { position: fixed; inset: 0; width: 100%; height: 100%; border: 0; display: block; }
</style>
</head>
<body>
<iframe id="fixture" src="/m0-touch-test.html" title="TouchWeave M0.1 独立触摸测试页"></iframe>
<script>
(function () {
  "use strict";
  var frame = document.getElementById("fixture");
  var lineRe = /^round=\\d+ seq=\\d+ t_ms=\\d+(?:\\.\\d+)? type=pointer(?:down|move|up|cancel) pointerId=-?\\d+ x=-?\\d+ y=-?\\d+ active=\\d+ cancels=\\d+$/;
  var seen = new Set();
  var queue = [];
  var sending = false;
  function frameDoc() {
    try { return frame.contentDocument || null; } catch (_) { return null; }
  }
  function post(pathname, body) {
    try {
      return fetch(pathname, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        cache: "no-store",
        credentials: "omit",
        keepalive: false
      }).catch(function () {});
    } catch (_) { return Promise.resolve(); }
  }
  function flush() {
    if (sending || queue.length === 0) return;
    var batch = queue.splice(0);
    sending = true;
    post("/__events", { lines: batch }).then(function () {
      sending = false;
      if (queue.length > 0) setTimeout(flush, 30);
    });
  }
  function pollEvents() {
    var d = frameDoc();
    if (d) {
      var t = d.getElementById("exportText");
      if (t && typeof t.value === "string") {
        var lines = t.value.split("\\n");
        for (var i = 0; i < lines.length; i += 1) {
          var line = lines[i];
          if (lineRe.test(line) && !seen.has(line)) {
            seen.add(line);
            queue.push(line);
          }
        }
      }
    }
    flush();
  }
  function textOf(d, id) {
    var el = d ? d.getElementById(id) : null;
    return el && typeof el.textContent === "string" ? el.textContent : "";
  }
  function numOf(d, id) {
    var n = Number(textOf(d, id));
    return Number.isFinite(n) ? n : 0;
  }
  function heartbeat() {
    var d = frameDoc();
    if (!d) {
      post("/__heartbeat", { ready: false });
      return;
    }
    var win = d.defaultView;
    post("/__heartbeat", {
      ready: true,
      title: d.title || "",
      visible: document.visibilityState === "visible" && d.visibilityState === "visible",
      focused: document.hasFocus(),
      topFocused: document.hasFocus(),
      frameFocused: d.hasFocus(),
      width: frame.clientWidth,
      height: frame.clientHeight,
      innerWidth: win ? win.innerWidth : 0,
      innerHeight: win ? win.innerHeight : 0,
      dpr: win ? Number(win.devicePixelRatio || 0) : 0,
      round: numOf(d, "epoch"),
      active: numOf(d, "active"),
      count: numOf(d, "count"),
      zero: textOf(d, "zeroState").slice(0, 20)
    });
  }
  setInterval(pollEvents, 100);
  setInterval(heartbeat, 400);
  frame.addEventListener("load", function () { pollEvents(); heartbeat(); });
  pollEvents();
  heartbeat();
})();
</script>
</body>
</html>
`;

function send(res, status, headers, body) {
  res.writeHead(status, {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    ...headers,
    "Connection": "close",
  });
  if (body === undefined) res.end();
  else res.end(body);
}

function readBody(req, limit = 65536) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on("data", (chunk) => {
      size += chunk.length;
      if (size > limit) {
        reject(new Error("body too large"));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    req.on("error", reject);
  });
}

function boundedNumber(value, max = 1e9) {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= max
    ? Math.round(value * 1000) / 1000
    : 0;
}

function boundedText(value, max) {
  return typeof value === "string" ? value.slice(0, max) : "";
}

let heartbeatSeq = 0;

async function handleEvents(req, res) {
  let body;
  try {
    body = JSON.parse(await readBody(req));
  } catch {
    send(res, 400, { "Content-Type": "text/plain; charset=utf-8" }, "bad request");
    return;
  }
  if (!body || !Array.isArray(body.lines) || body.lines.length > 500) {
    send(res, 400, { "Content-Type": "text/plain; charset=utf-8" }, "bad request");
    return;
  }
  for (const line of body.lines) {
    if (typeof line !== "string" || line.length > 200 || !EVENT_RE.test(line)) {
      send(res, 400, { "Content-Type": "text/plain; charset=utf-8" }, "bad event");
      return;
    }
  }
  if (body.lines.length > 0) {
    const now = Date.now();
    const payload = body.lines
      .map((line) => JSON.stringify({ received_at_ms: now, line }) + "\n")
      .join("");
    fs.appendFileSync(eventsPath, payload, "utf8");
  }
  send(res, 204, {});
}

async function handleHeartbeat(req, res) {
  let body;
  try {
    body = JSON.parse(await readBody(req, 16384));
  } catch {
    send(res, 400, { "Content-Type": "text/plain; charset=utf-8" }, "bad request");
    return;
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    send(res, 400, { "Content-Type": "text/plain; charset=utf-8" }, "bad request");
    return;
  }
  // Only the verified fixture wrapper may update page state; ignore blank or other tabs.
  if (body.title !== EXPECTED_TITLE) {
    send(res, 200, { "Content-Type": "application/json" }, '{"ok":true,"ignored":true}');
    return;
  }
  // Whitelist only page-own status fields; ignore any extra keys.
  const state = {
    ready: body.ready === true,
    title: boundedText(body.title, 120),
    visible: body.visible === true,
    focused: body.focused === true,
    topFocused: body.topFocused === true,
    frameFocused: body.frameFocused === true,
    width: boundedNumber(body.width, 100000),
    height: boundedNumber(body.height, 100000),
    innerWidth: boundedNumber(body.innerWidth, 100000),
    innerHeight: boundedNumber(body.innerHeight, 100000),
    dpr: boundedNumber(body.dpr, 100),
    round: boundedNumber(body.round),
    active: boundedNumber(body.active),
    count: boundedNumber(body.count),
    zero: boundedText(body.zero, 20),
    heartbeat_seq: ++heartbeatSeq,
    received_at_ms: Date.now(),
  };
  const tmp = statePath + ".tmp";
  fs.writeFileSync(tmp, JSON.stringify(state), "utf8");
  fs.renameSync(tmp, statePath);
  send(res, 200, { "Content-Type": "application/json" }, '{"ok":true}');
}

const server = http.createServer(async (req, res) => {
  let pathname;
  try {
    pathname = new URL(req.url, "http://127.0.0.1").pathname;
  } catch {
    send(res, 400, { "Content-Type": "text/plain; charset=utf-8" }, "bad request");
    return;
  }
  if (req.method === "GET" && pathname === "/") {
    send(res, 200, {
      "Content-Type": "text/html; charset=utf-8",
      "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-src 'self'; connect-src 'self'",
    }, wrapperHtml);
    return;
  }
  if (req.method === "GET" && pathname === "/m0-touch-test.html") {
    send(res, 200, {
      "Content-Type": "text/html; charset=utf-8",
      "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'",
    }, fixtureBytes);
    return;
  }
  if (req.method === "POST" && pathname === "/__events") {
    await handleEvents(req, res);
    return;
  }
  if (req.method === "POST" && pathname === "/__heartbeat") {
    await handleHeartbeat(req, res);
    return;
  }
  send(res, 404, { "Content-Type": "text/plain; charset=utf-8" }, "not found");
});

server.on("error", (err) => {
  console.error(err.message);
  process.exit(1);
});

server.listen(args.port, LOOPBACK, () => {
  const address = server.address();
  const ready = {
    pid: process.pid,
    host: LOOPBACK,
    port: address.port,
    fixture_sha256: fixtureSha256,
    started_at_ms: Date.now(),
  };
  const tmp = readyFile + ".tmp";
  fs.writeFileSync(tmp, JSON.stringify(ready), "utf8");
  fs.renameSync(tmp, readyFile);
  console.log(`LISTENING http://${LOOPBACK}:${address.port}/`);
});

function shutdown() {
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 300).unref();
}
process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);
