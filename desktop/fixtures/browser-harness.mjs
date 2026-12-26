import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));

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

export function findBrowser() {
  return browserCandidates.find((p) => fs.existsSync(p)) ?? null;
}

export const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export class CDP {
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

export async function launchBrowser(browser) {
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
  if (!page || !page.webSocketDebuggerUrl) throw new Error("browser page target available");
  return { child, profile, pageWsUrl: page.webSocketDebuggerUrl, browserWsUrl: wsUrl };
}

export async function cleanupBrowser(child, profile) {
  try {
    child.kill();
  } catch {}
  await sleep(100);
  try {
    fs.rmSync(profile, { recursive: true, force: true });
  } catch {}
}
