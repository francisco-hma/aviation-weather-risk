// Phase 8, task T14 (plan 8.3): does ``latest.js?v=`` bring new data to a page opened from disk?  Run by tests/test_nowcast_web.py:
//   node nowcast_reload.mjs <chrome> <empty profile dir> <site dir> <the next latest.js>
// Headless Chrome with a temporary profile and the mock keychain; it is closed before the script ends.  Prints one JSON line.
import { spawn } from 'node:child_process';
import { copyFileSync, existsSync, readFileSync, renameSync } from 'node:fs';
import path from 'node:path';

const [chrome, profile, site, next] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const until = async (what, check) => {
  for (let i = 0; i < 200; i++) { const v = await check(); if (v) return v; await sleep(100); }
  throw new Error('timeout: ' + what);
};

const child = spawn(chrome, ['--headless=new', '--disable-gpu', '--no-first-run', '--use-mock-keychain', '--disable-background-networking',
  '--remote-debugging-port=0', `--user-data-dir=${profile}`, `file://${site}/index.html#s=nowcast&map=0`], { stdio: 'ignore' });
const exited = new Promise((r) => child.on('exit', r));
let ws = null;
try {
  const portFile = path.join(profile, 'DevToolsActivePort');
  const port = await until('port', () => existsSync(portFile) && readFileSync(portFile, 'utf8').split('\n')[0]);
  const target = await until('page', async () => (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find((t) => t.type === 'page' && t.url.startsWith('file:')));
  ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
  let id = 0;
  const waiting = new Map();
  ws.onmessage = (ev) => { const m = JSON.parse(ev.data); if (waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } };
  const evaluate = (expression) => new Promise((resolve) => {
    waiting.set(++id, (m) => resolve(m.result && m.result.result ? m.result.result.value : undefined));
    ws.send(JSON.stringify({ id, method: 'Runtime.evaluate', params: { expression, awaitPromise: true, returnByValue: true } }));
  });
  const shown = () => evaluate("(document.querySelector('.nc-status .nc-chip') || {}).textContent || ''");
  const before = await until('first paint', shown);
  const latest = path.join(site, 'data', 'nowcast', 'latest.js');
  copyFileSync(next, latest + '.tmp');
  renameSync(latest + '.tmp', latest);
  await evaluate('AWR.nowcast.refresh().then(() => true)');
  const after = await shown();
  const errors = await evaluate("document.body.getAttribute('data-errors')");
  console.log(JSON.stringify({ before, after, errors }));
} finally {
  if (ws) ws.close();
  child.kill();
  await exited;
}
