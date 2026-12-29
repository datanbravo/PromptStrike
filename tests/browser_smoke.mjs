import {spawn} from "node:child_process";
import {mkdtemp, readFile, rm} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join} from "node:path";

const origin = process.env.FRONTEND_URL || "http://localhost:8000";
const chromePath = process.env.BROWSER_PATH || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const profile = await mkdtemp(join(tmpdir(), "promptstrike-browser-"));
const chrome = spawn(chromePath, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`,
  "--no-first-run", "--no-default-browser-check", "--disable-background-networking", "--disable-sync"], {stdio: "ignore"});
const pause = (ms) => new Promise(resolve => setTimeout(resolve, ms));
let socket;
try {
  let port;
  for (let attempt = 0; attempt < 100; attempt++) {
    try { port = Number((await readFile(join(profile, "DevToolsActivePort"), "utf8")).split("\n")[0]); break; }
    catch { await pause(200); }
  }
  if (!port) throw new Error("Chrome debugging endpoint did not start.");
  const browser = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
  socket = new WebSocket(browser.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {socket.onopen = resolve; socket.onerror = reject;});
  let nextId = 0;
  const pending = new Map(), errors = [];
  socket.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.id && pending.has(message.id)) {
      const {resolve, reject} = pending.get(message.id); pending.delete(message.id);
      message.error ? reject(new Error(JSON.stringify(message.error))) : resolve(message.result);
    }
    if (message.method === "Runtime.exceptionThrown") errors.push(message.params.exceptionDetails.text);
  };
  const call = (method, params = {}, sessionId) => new Promise((resolve, reject) => {
    const id = ++nextId; pending.set(id, {resolve, reject});
    socket.send(JSON.stringify({id, method, params, ...(sessionId ? {sessionId} : {})}));
  });
  const {targetId} = await call("Target.createTarget", {url: "about:blank"});
  const {sessionId} = await call("Target.attachToTarget", {targetId, flatten: true});
  await call("Page.enable", {}, sessionId);
  await call("Runtime.enable", {}, sessionId);
  await call("Emulation.setDeviceMetricsOverride", {width: 1440, height: 1100, deviceScaleFactor: 1, mobile: false}, sessionId);
  const evaluate = async (expression) => {
    const response = await call("Runtime.evaluate", {expression, awaitPromise: true, returnByValue: true}, sessionId);
    if (response.exceptionDetails) throw new Error(response.exceptionDetails.exception?.description || response.exceptionDetails.text);
    return response.result.value;
  };
  await call("Page.navigate", {url: origin}, sessionId);
  const wait = async (condition) => {
    for (let i = 0; i < 100; i++) { if (await evaluate(condition)) return; await pause(100); }
    throw new Error(`Browser condition timed out: ${condition}`);
  };

  await wait(`location.pathname === '/svelte/' && document.querySelector('.dashboard-home')`);
  await wait(`document.querySelector('button[aria-pressed]')`);
  const scripts = await evaluate(`Array.from(document.querySelectorAll('script[src], link[rel="modulepreload"]')).map(el => el.src || el.href)`);
  if (!scripts.length) throw new Error("Svelte build assets were not linked.");
  for (const url of scripts) {
    if (!(await fetch(url)).ok) throw new Error(`Svelte asset failed: ${url}`);
  }
  for (const theme of ['light', 'dark']) {
    await evaluate(`Array.from(document.querySelectorAll('button')).find(el => el.textContent.trim() === '${theme === 'light' ? 'Light' : 'Dark'} mode').click()`);
    await wait(`document.documentElement.dataset.theme === '${theme}'`);
  }
  await call("Page.navigate", {url: `${origin}/svelte/llm-connections`}, sessionId);
  await wait(`document.querySelector('h1')?.textContent.includes('LLM')`);
  await call("Page.reload", {}, sessionId);
  await wait(`document.querySelector('h1')?.textContent.includes('LLM')`);
  await call("Page.navigate", {url: origin}, sessionId);
  await wait(`location.pathname === '/svelte/' && document.querySelector('.dashboard-home')`);
  await call("Emulation.setDeviceMetricsOverride", {width: 390, height: 844, deviceScaleFactor: 1, mobile: true}, sessionId);
  await pause(300);
  if (!await evaluate(`document.documentElement.scrollWidth <= window.innerWidth`)) throw new Error("Mobile dashboard overflows.");
  if (errors.length) throw new Error(`Browser JavaScript errors: ${errors.join(', ')}`);
  console.log("PASS: root redirect, Svelte assets, direct navigation/reload, themes, and mobile layout.");
} finally {
  socket?.close();
  chrome.kill("SIGTERM");
  await new Promise(resolve => { if (chrome.exitCode !== null) resolve(); else {chrome.once("exit", resolve); setTimeout(resolve, 3000);} });
  await rm(profile, {recursive: true, force: true, maxRetries: 10, retryDelay: 200});
}
