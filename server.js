/**
 * 豆包桥接服务 (doubao-bridge)  v2
 * ------------------------------------------------------------------
 * 让手机（安卓 APP）通过公网访问这台电脑上的豆包工作任务：
 *   - 查看结果：豆包工作目录文件、UIA 对话全文、会话数据、窗口截图（可裁结果区）
 *   - 下发指令：① 文件队列 inbox（不碰窗口，推荐）
 *               ② UIA 后台输入（SetFocus + 剪贴板，需显式确认）
 *
 * 零外部依赖，仅用 Node 内置模块。Windows 平台。
 * 启动：node server.js
 *
 * 安全设计：
 *   - 所有接口需 token 鉴权（healthz 除外）
 *   - /api/send 必须 confirmed=true 才真正写入豆包输入框
 *   - 文件访问限制在 DOUBAO_WORKDIR / SESSIONS 目录内
 */
'use strict';

const http = require('http');
const fs = require('fs');
const path = require('path');
const { execFile, spawn } = require('child_process');

// ============ 配置（环境变量 > 统一配置 > 默认值）============
// 统一配置：cloud-relay/relay.config.json，云端中转、云代理、本机桥接、托盘共用一份
let _CFG = {};
try {
  _CFG = JSON.parse(fs.readFileSync(path.join(__dirname, 'cloud-relay', 'relay.config.json'), 'utf8')) || {};
} catch (_) { /* 没有配置文件时用下面的默认值，行为与历史版本一致 */ }

const PORT = Number(process.env.BRIDGE_PORT || 8787);
const TOKEN = process.env.BRIDGE_TOKEN || _CFG.localToken || _CFG.userToken || '';
// 路径不写死任何一台机器的用户名或盘符：全部从环境变量推导，
// 换电脑、换用户名、换安装位置都能直接用。
const LOCAL_APP = process.env.LOCALAPPDATA ||
  path.join(process.env.USERPROFILE || 'C:\\Users\\Default', 'AppData', 'Local');
const DOUBAO_WORKDIR = process.env.DOUBAO_WORKDIR ||
  path.join(LOCAL_APP, 'Temp', 'scbapp');
const DOUBAO_SESSIONS = process.env.DOUBAO_SESSIONS ||
  path.join(LOCAL_APP, 'Doubao', 'User Data', 'Default', '.doubao', 'agent_mode', 'workspace');
const WINDOW_TITLE_KEY = process.env.DOUBAO_TITLE_KEY || '豆包';

// Python 定位：显式指定 → 安装目录自带的运行时 → PATH 里的 python。
// 托盘拉起本服务时会通过 PYTHON_BIN 显式传入，这里单独跑 server.js 时的兜底。
function pickPython() {
  const cands = [];
  if (process.env.PYTHON_BIN) cands.push(process.env.PYTHON_BIN);
  cands.push(path.join(__dirname, 'runtime', 'python', 'python.exe'));
  for (const p of cands) {
    try { if (fs.statSync(p).isFile()) return p; } catch (_) { }
  }
  for (const name of ['python.exe', 'python3.exe']) {
    for (const dir of String(process.env.PATH || '').split(path.delimiter)) {
      if (!dir) continue;
      try {
        const p = path.join(dir, name);
        if (fs.statSync(p).isFile()) return p;
      } catch (_) { }
    }
  }
  return 'python';   // 交给 PATH / 系统报错，至少不会硬指向别人的 D:\python
}
const PY = pickPython();
const UI_HELPER = path.join(__dirname, 'ui_helper.py');
const QUEUE_FILE = path.join(__dirname, 'command_queue.json');
const INBOX_FILE = path.join(__dirname, 'inbox.json');
const CONV_CACHE_FILE = path.join(__dirname, 'conversations.json');
// 接收文件夹：托盘软件可指定（BRIDGE_TRANSFER_DIR），未指定则回退到程序目录下的 transfer
const TRANSFER_DIR = process.env.BRIDGE_TRANSFER_DIR
  ? path.resolve(process.env.BRIDGE_TRANSFER_DIR)
  : path.join(__dirname, 'transfer');
const AUTO_DIR = path.join(TRANSFER_DIR, 'auto');
const PS = process.env.POWERSHELL_BIN ||
  'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe';
const UIA_HELPER = path.join(__dirname, 'uia_helper.ps1');
const CONV_HELPER = path.join(__dirname, 'uia_conv.ps1');
const MSG_HELPER = path.join(__dirname, 'uia_messages.ps1');

// ============ 工具函数 ============
function sendJSON(res, code, data) {
  const body = Buffer.from(JSON.stringify(data), 'utf8');
  res.writeHead(code, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': body.length,
    'access-control-allow-origin': '*',
    'cache-control': 'no-store',
  });
  res.end(body);
}
function sendBuf(res, code, buf, contentType) {
  res.writeHead(code, {
    'content-type': contentType || 'application/octet-stream',
    'content-length': buf.length,
    'access-control-allow-origin': '*',
    'cache-control': 'no-store',
  });
  res.end(buf);
}

function sendHTML(res, code, html) {
  const body = Buffer.from(html, 'utf8');
  res.writeHead(code, {
    'content-type': 'text/html; charset=utf-8',
    'content-length': body.length,
    'cache-control': 'no-store',
  });
  res.end(body);
}

function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

// 给「打开服务状态页」用的可视化面板（阅读用，不改变任何状态）
function statusPage(info) {
  const up = Math.floor(process.uptime());
  const h = Math.floor(up / 3600), m = Math.floor((up % 3600) / 60), s = up % 60;
  const uptime = (h ? h + ' 小时 ' : '') + (h || m ? m + ' 分 ' : '') + s + ' 秒';
  const row = (k, v, ok) => `
      <div class="row">
        <span class="k">${esc(k)}</span>
        <span class="v">${ok === undefined ? '' : (ok ? '<i class="dot good"></i>' : '<i class="dot bad"></i>')}${esc(v)}</span>
      </div>`;
  return `<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>帮帮豆包 · 服务状态</title>
<style>
  :root { color-scheme: light; }
  * { box-sizing: border-box; }
  body { margin: 0; padding: 28px 18px 40px; background: #eef2f8;
         font: 15px/1.6 -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; color: #1f2329; }
  .wrap { max-width: 640px; margin: 0 auto; }
  h1 { font-size: 20px; margin: 0 0 4px; }
  .sub { color: #6b7785; font-size: 13px; margin-bottom: 18px; }
  .card { background: #fff; border-radius: 16px; padding: 6px 18px;
          box-shadow: 0 6px 24px rgba(16,36,86,.08); margin-bottom: 14px; }
  .row { display: flex; gap: 12px; padding: 11px 0; border-bottom: 1px solid #f0f3f7;
         align-items: flex-start; }
  .row:last-child { border-bottom: 0; }
  .k { flex: 0 0 96px; color: #6b7785; font-size: 13px; }
  .v { flex: 1; word-break: break-all; font-size: 13.5px; }
  .dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%;
         margin-right: 6px; vertical-align: 1px; }
  .dot.good { background: #2f9e44; }
  .dot.bad { background: #e5484d; }
  .big { font-size: 15px; font-weight: 600; }
  .tip { color: #8a94a6; font-size: 12px; margin-top: 6px; }
</style></head>
<body><div class="wrap">
  <h1>帮帮豆包 · 服务状态</h1>
  <div class="sub">电脑端桥接服务（端口 ${esc(PORT)}） · 已运行 ${esc(uptime)}</div>

  <div class="card">
${row('服务', info.ok ? '运行中，可正常接收手机请求' : '异常', info.ok)}
${row('工作目录', info.workdir, info.workdirOk)}
${row('会话数据', info.sessions, info.sessionsOk)}
${row('互传文件夹', info.transferDir)}
  </div>

  <div class="card">
${row('待发指令', info.queueCount + ' 条')}
${row('收件箱', info.inboxCount + ' 个文件')}
${row('自动发送', info.autoSendDefault ? '默认开启' : '默认关闭（需二次确认）')}
  </div>

  <div class="tip">本页 10 秒自动刷新；只读，不会改动任何设置。</div>
</div>
<script>setTimeout(function(){ location.reload(); }, 10000);</script>
</body></html>`;
}
function authorized(req) {
  const url = new URL(req.url, 'http://x');
  const q = url.searchParams.get('token');
  const h = req.headers['x-token'];
  const auth = req.headers.authorization || '';
  const bearer = auth.startsWith('Bearer ') ? auth.slice(7) : '';
  return (q || h || bearer) === TOKEN;
}
function readBody(req) {
  return new Promise((resolve, reject) => {
    let data = '';
    req.on('data', (c) => {
      data += c;
      if (data.length > 1024 * 1024) reject(new Error('body too large'));
    });
    req.on('end', () => {
      try { resolve(data ? JSON.parse(data) : {}); }
      catch (e) { reject(new Error('invalid json')); }
    });
    req.on('error', reject);
  });
}
function scopeBase(scope) {
  if (scope === 'sessions') return DOUBAO_SESSIONS;
  if (scope === 'transfer') return TRANSFER_DIR;
  if (scope === 'auto') return AUTO_DIR;
  return DOUBAO_WORKDIR;
}
function readBinary(req, maxBytes) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let total = 0;
    req.on('data', (c) => {
      total += c.length;
      if (total > maxBytes) { reject(new Error('file too large')); req.destroy(); return; }
      chunks.push(c);
    });
    req.on('end', () => resolve(Buffer.concat(chunks)));
    req.on('error', reject);
  });
}
function resolveSafe(base, rel) {
  const root = path.resolve(base);
  const p = path.resolve(base, rel || '');
  if (p !== root && !p.startsWith(root + path.sep)) return null;
  return p;
}
function listDir(dirPath, relBase) {
  const items = fs.readdirSync(dirPath, { withFileTypes: true });
  const out = [];
  for (const it of items) {
    if (it.name === 'node_modules' || it.name === '.git') continue;
    const full = path.join(dirPath, it.name);
    let size = 0, mtime = null;
    try { const st = fs.statSync(full); size = st.size; mtime = st.mtime.toISOString(); } catch (_) {}
    out.push({
      name: it.name,
      type: it.isDirectory() ? 'dir' : 'file',
      size: size, mtime: mtime,
      rel: path.posix.join(relBase || '', it.name).replace(/\\/g, '/'),
    });
  }
  out.sort((a, b) => {
    if (a.type !== b.type) return a.type === 'dir' ? -1 : 1;
    return a.name.localeCompare(b.name);
  });
  return out;
}
function loadJSON(file, fallback) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); }
  catch (_) { return fallback; }
}
function loadQueue() { return loadJSON(QUEUE_FILE, []); }
function saveQueue(q) { fs.writeFileSync(QUEUE_FILE, JSON.stringify(q, null, 2), 'utf8'); }
function loadInbox() { return loadJSON(INBOX_FILE, []); }
function saveInbox(a) { fs.writeFileSync(INBOX_FILE, JSON.stringify(a, null, 2), 'utf8'); }

// ============ 一起帮版：在线设备表 + 定向收件箱 ============
// 设备身份用 APP 持久化的 deviceId，不用 IP（IP 会变、多台手机可能同一 NAT 出口）。
// 云端中转把 /api/* 变成 job 转发到本机，所以这一层只在这里实现，两条链路都生效。
const DEV_TTL_MS = 30 * 1000;            // 30 秒无心跳视为离线
const DEV_MAX = 24;                      // 最多同时在线设备数
const DEV_INBOX_TTL_MS = 24 * 3600 * 1000;
// 已确认收件的文件不能立刻删：系统 DownloadManager 是异步发起 GET 的，
// 旧逻辑在下载入队后马上 ack 并 unlink，下载器随后只能拿到 404（通知栏「下载失败」）。
// 打标记后保留这段时间，让慢到的下载请求仍能取到文件。
const DEV_ACK_KEEP_MS = 15 * 60 * 1000;
const DEV_FILE_MAX = 200 * 1024 * 1024;  // 本机直连 / 托盘拖放
const DEV_RELAY_FILE_MAX = 1024 * 1024;  // 云主机链路（body 要 base64 进数据库）
const DEV_INBOX_FILE = path.join(__dirname, '_device_inbox.json');
const DEV_INBOX_ROOT = path.join(TRANSFER_DIR, 'inbox');
const _devices = new Map();

function devCleanId(s) {
  const v = String(s == null ? '' : s).trim();
  return /^[A-Za-z0-9_-]{1,64}$/.test(v) ? v : '';
}
function devCleanName(s) {
  const v = String(s == null ? '' : s).replace(/[\r\n\t<>]/g, ' ').trim();
  return v.slice(0, 32) || '未命名设备';
}
function devSafeFile(s) {
  const v = path.basename(String(s == null ? '' : s).replace(/\\/g, '/'))
    .replace(/[\\/:*?"<>|]/g, '_').trim();
  return (v && v !== '.' && v !== '..') ? v : '';
}
function devPrune(now) {
  for (const [k, d] of _devices) if (now - d.lastSeen > DEV_TTL_MS) _devices.delete(k);
  if (_devices.size > DEV_MAX) {
    const oldest = [..._devices.values()].sort((a, b) => a.lastSeen - b.lastSeen)
      .slice(0, _devices.size - DEV_MAX);
    for (const d of oldest) _devices.delete(d.id);
  }
}
function devPublic(d) {
  return { id: d.id, name: d.name, platform: d.platform, via: d.via, lastSeen: d.lastSeen };
}
function devList() {
  const now = Date.now();
  devPrune(now);
  return [..._devices.values()].sort((a, b) => a.name.localeCompare(b.name, 'zh')).map(devPublic);
}
function devInboxLoad() {
  const a = loadJSON(DEV_INBOX_FILE, []);
  return Array.isArray(a) ? a : [];
}
function devInboxSave(a) {
  try { fs.writeFileSync(DEV_INBOX_FILE, JSON.stringify(a, null, 2), 'utf8'); } catch (_) {}
}
function devInboxPrune(a) {
  const now = Date.now();
  const cutoff = now - DEV_INBOX_TTL_MS;      // 未确认：24 小时
  const ackCutoff = now - DEV_ACK_KEEP_MS;    // 已确认：再留 15 分钟给下载器
  return a.filter((x) => {
    const expired = x.ackedAt
      ? (x.ackedAt < ackCutoff)
      : ((x.createdAt || 0) < cutoff);
    // 物理文件被外部删掉的记录也没必要留着
    if (expired || !x.path || !fs.existsSync(x.path)) {
      try { fs.unlinkSync(x.path); } catch (_) {}
      try { fs.rmdirSync(path.dirname(x.path)); } catch (_) {}
      return false;
    }
    return true;
  });
}
function devContentType(file) {
  const ext = path.extname(file).toLowerCase();
  return {
    '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
    '.gif': 'image/gif', '.pdf': 'application/pdf', '.zip': 'application/zip',
    '.txt': 'text/plain; charset=utf-8', '.md': 'text/plain; charset=utf-8',
    '.json': 'application/json', '.apk': 'application/vnd.android.package-archive',
  }[ext] || 'application/octet-stream';
}

// 给 python 子进程一个干净的环境：强制 UTF-8 IO
const PY_ENV = Object.assign({}, process.env, {
  PYTHONIOENCODING: 'utf-8',
  PYTHONUTF8: '1',
});
// powershell 子进程：保证 PATH 含 powershell 目录，且 UTF-8
const PS_ENV = Object.assign({}, process.env, {
  PATH: (process.env.PATH || '') +
    ';C:\\Windows\\System32\\WindowsPowerShell\\v1.0;C:\\Windows\\System32;C:\\Windows',
});

// 统一的子进程执行：显式 stdio + CREATE_NO_WINDOW，避免 Windows 无控制台进程里
// execFile 反复调用后 uv_spawn 失败（code=5）的问题。
function runProc(bin, args, timeoutMs, env) {
  return new Promise((resolve) => {
    let child;
    try {
      child = spawn(bin, args, {
        env: env || PY_ENV,
        stdio: ['ignore', 'pipe', 'pipe'],
        windowsHide: true,
        creationFlags: 0x08000000,
      });
    } catch (e) {
      return resolve({ ok: false, stdout: '', stderr: '', error: 'spawn threw: ' + e.message,
        code: 'SPAWN', signal: null, killed: false });
    }
    let out = '', errout = '', done = false;
    const limit = 16 * 1024 * 1024;
    const finish = (r) => { if (done) return; done = true; clearTimeout(timer); resolve(r); };
    const timer = setTimeout(() => {
      try { child.kill(); } catch (_) {}
      finish({ ok: false, stdout: out.trim(), stderr: errout.trim(),
        error: 'timeout', code: 'TIMEOUT', signal: null, killed: true });
    }, timeoutMs || 30000);
    child.stdout.on('data', (d) => { if (out.length < limit) out += d.toString('utf8'); });
    child.stderr.on('data', (d) => { if (errout.length < limit) errout += d.toString('utf8'); });
    child.on('error', (e) => finish({ ok: false, stdout: out.trim(), stderr: errout.trim(),
      error: e.message, code: e.code || 'ERR', signal: null, killed: false }));
    child.on('close', (code, signal) => finish({
      ok: code === 0, stdout: out.trim(), stderr: errout.trim(),
      error: code === 0 ? null : ('exit ' + code), code: code || 0,
      signal: signal || null, killed: false,
    }));
  });
}

function runPython(args, timeoutMs) {
  return runProc(PY, [UI_HELPER, ...args], timeoutMs || 30000, PY_ENV);
}

// ---- 常驻 python worker：只 spawn 一次，行式 JSON 协议，避免反复 spawn 退化 ----
const UI_WORKER = path.join(__dirname, 'ui_worker.py');
let worker = null;
let workerBuf = '';
let workerSeq = 0;
const workerWaiters = new Map();

function startWorker() {
  if (worker && !worker.killed) return;
  try {
    worker = spawn(PY, [UI_WORKER], {
      env: PY_ENV, stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true,
      creationFlags: 0x08000000,
    });
  } catch (e) {
    console.log('[worker] spawn failed: ' + e.message);
    worker = null;
    return;
  }
  workerBuf = '';
  worker.stdout.on('data', (d) => {
    workerBuf += d.toString('utf8');
    let idx;
    while ((idx = workerBuf.indexOf('\n')) >= 0) {
      const line = workerBuf.slice(0, idx).trim();
      workerBuf = workerBuf.slice(idx + 1);
      if (!line) continue;
      let msg;
      try { msg = JSON.parse(line); } catch (_) { continue; }
      const w = workerWaiters.get(msg.id);
      if (w) { workerWaiters.delete(msg.id); w(msg); }
    }
  });
  worker.stderr.on('data', (d) => {
    // 记录但不影响主流程（诊断用：worker 崩溃时能留下原因）
    const s = d.toString('utf8').trim();
    if (s) console.log('[worker:err] ' + s.slice(0, 800));
  });
  worker.on('exit', (code) => {
    console.log('[worker] exited code=' + code);
    for (const [, w] of workerWaiters) {
      try { w({ ok: false, error: 'worker exited' }); } catch (_) {}
    }
    workerWaiters.clear();
    worker = null;
  });
  worker.on('error', (e) => { console.log('[worker] error: ' + e.message); worker = null; });
}

function workerCallOnce(req, timeoutMs) {
  startWorker();
  if (!worker) return Promise.resolve({ ok: false, error: 'worker unavailable' });
  const id = ++workerSeq;
  const payload = Object.assign({}, req, { id });
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      workerWaiters.delete(id);
      resolve({ ok: false, error: 'worker timeout' });
    }, timeoutMs || 30000);
    workerWaiters.set(id, (msg) => { clearTimeout(timer); resolve(msg); });
    try {
      worker.stdin.write(JSON.stringify(payload) + '\n');
    } catch (e) {
      clearTimeout(timer);
      workerWaiters.delete(id);
      resolve({ ok: false, error: 'worker write failed: ' + e.message });
    }
  });
}

async function workerCall(req, timeoutMs) {
  // worker 偶发访问违规崩溃（0xC0000005），崩溃后自动重启并重试，最多 3 次
  for (let attempt = 1; attempt <= 3; attempt++) {
    const r = await workerCallOnce(req, timeoutMs);
    if (r && r.ok) return r;
    const err = (r && r.error) || '';
    const crashed = /worker (exited|unavailable)/.test(err) || /write failed/.test(err);
    // 业务失败（如 no window matched）不重试；仅进程崩溃才重启重试
    if (!crashed || attempt === 3) return r;
    try { if (worker) { worker.kill(); } } catch (_) {}
    worker = null;
    await new Promise((res) => setTimeout(res, 200));
  }
}
// PowerShell 子进程串行队列：并发 spawn 会让子进程以 code 5 直接退出（无窗口进程的
// 老问题），而手机端/代理会同时打多个接口，所以这里强制排队，一次只跑一个。
let _psChain = Promise.resolve();
function runPSSerial(bin, args, timeoutMs, env) {
  const next = _psChain.then(
    () => runProc(bin, args, timeoutMs, env),
    () => runProc(bin, args, timeoutMs, env)
  );
  _psChain = next.then(() => {}, () => {});
  return next;
}
function runPS(action, text) {
  const args = ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', UIA_HELPER, '-Action', action];
  if (text !== undefined) args.push('-Text', text);
  return runPSSerial(PS, args, 45000, PS_ENV);
}
// 会话脚本：list / switch / send
function runConv(action, target, textFile) {
  const args = ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', CONV_HELPER, '-Action', action];
  if (target) args.push('-Target', target);
  if (textFile) args.push('-TextFile', textFile);
  return runPSSerial(PS, args, 45000, PS_ENV);
}
// 结构化消息脚本：写出 JSON 临时文件，读回后删除（避免 PS 输出流污染 JSON）
let _msgSeq = 0;
async function runMessages() {
  const tmp = path.join(__dirname, '_msg_' + process.pid + '_' + Date.now() + '_' + (++_msgSeq) + '.json');
  const args = ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', MSG_HELPER, '-Out', tmp];
  const r = await runPSSerial(PS, args, 45000, PS_ENV);
  try {
    if (!r.ok) {
      const tail = (r.stderr || '').trim().slice(0, 600);
      // 3 / 4 是脚本的固定语义：找不到豆包窗口 / 找不到聊天文档（通常是豆包被最小化到托盘了）
      const known = {
        3: '豆包窗口没打开：请把豆包主窗口显示出来（最小化到托盘时读不到），再下拉刷新',
        4: '豆包窗口已打开但没找到聊天区：请切到「豆包」的对话页面后再刷新',
      }[r.code];
      if (known) return { ok: false, error: known };
      return { ok: false, error: (r.error || ('exit ' + r.code)) + (tail ? ' | ' + tail : '') };
    }
    const data = JSON.parse(fs.readFileSync(tmp, 'utf8').replace(/^\uFEFF/, ''));
    return data;
  } catch (e) {
    return { ok: false, error: 'parse: ' + e.message };
  } finally {
    try { fs.unlinkSync(tmp); } catch (_) {}
  }
}

// ============ 路由 ============
async function handle(req, res) {
  const url = new URL(req.url, 'http://x');
  const p = url.pathname;

  // CORS 预检：手机 WebView / 浏览器跨域调 /api/* 时会先发 OPTIONS（带 X-Token、
  // JSON 或二进制 Content-Type 的请求都不是「简单请求」）。预检不带业务 token，
  // 所以必须在鉴权之前直接回 204，否则浏览器会认为跨域被拒，所有接口都调不通。
  if (req.method === 'OPTIONS') {
    res.writeHead(204, {
      'access-control-allow-origin': '*',
      'access-control-allow-methods': 'GET, POST, OPTIONS',
      'access-control-allow-headers': 'Content-Type, X-Token, Authorization, X-Bbd-Link',
      'access-control-max-age': '86400',
    });
    return res.end();
  }

  if (p === '/healthz') {
    return sendJSON(res, 200, { ok: true, service: 'doubao-bridge', v: 2, time: Date.now() });
  }
  // ---- 局域网地址（供手机在同网段时直连，免走公网隧道）----
  if (p === '/api/localip') {
    const os = require('os');
    const list = [];
    for (const [name, addrs] of Object.entries(os.networkInterfaces())) {
      for (const a of (addrs || [])) {
        if (a.family !== 'IPv4' || a.internal) continue;
        const ip = a.address;
        // 排除 Docker 默认网段 172.18.x；其余私有地址都列出，由手机端实测决定
        if (/^172\.18\./.test(ip)) continue;
        if (!/^(192\.168\.|10\.|172\.(1[6-9]|2\d|3[01])\.)/.test(ip)) continue;
        list.push({ name, ip });
      }
    }
    return sendJSON(res, 200, { ok: true, port: PORT, ips: list, hint: '优先尝试 192.168.x.x / 10.x.x.x' });
  }
  // ---- 手机直接下载安装包（免插 USB），/getapp 是一键下载页 ----
  if (p === '/apk') {
    let best = null;
    try {
      const dir = path.join(__dirname, 'app');
      for (const f of fs.readdirSync(dir)) {
        if (!/\.apk$/i.test(f)) continue;
        const st = fs.statSync(path.join(dir, f));
        if (!best || st.mtimeMs > best.mtime) best = { f: f, mtime: st.mtimeMs, size: st.size };
      }
    } catch (_) {}
    if (!best) return sendJSON(res, 404, { error: 'apk not found' });
    res.writeHead(200, {
      'Content-Type': 'application/vnd.android.package-archive',
      'Content-Length': best.size,
      'Content-Disposition': 'attachment; filename="bangbangdoubao.apk"',
      'Cache-Control': 'no-store',
    });
    return fs.createReadStream(path.join(__dirname, 'app', best.f)).pipe(res);
  }
  if (p === '/getapp') {
    const html = '<!doctype html><meta charset="utf-8">' +
      '<meta name="viewport" content="width=device-width,initial-scale=1">' +
      '<title>安装帮帮豆包</title>' +
      '<div style="font-family:system-ui,-apple-system,\'Microsoft YaHei\',sans-serif;padding:28px 20px;text-align:center">' +
      '<h2 style="margin:0 0 6px">帮帮豆包</h2>' +
      '<p style="color:#666;margin:0 0 26px;font-size:14px">点下面按钮下载安装包，安装后打开 APP 扫码配对</p>' +
      '<a href="/apk" style="display:block;background:#2f6fed;color:#fff;text-decoration:none;' +
      'padding:16px;border-radius:12px;font-size:17px;font-weight:600">下载安装包（APK）</a>' +
      '<p style="color:#999;font-size:12px;margin-top:22px;line-height:1.7">' +
      '下载完成后在通知栏点开文件安装<br>若提示“未知来源”，选择允许安装即可</p></div>';
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
    return res.end(html);
  }
  if (!authorized(req)) {
    return sendJSON(res, 401, { error: 'unauthorized', hint: '带 ?token= 或 X-Token 头' });
  }

  try {
    // ---- 一起帮版：设备注册 / 心跳（一次请求同时拿到在线列表）----
    if (p === '/api/device/hello' && req.method === 'POST') {
      const body = await readBody(req);
      const id = devCleanId(body.id);
      if (!id) return sendJSON(res, 400, { error: 'invalid device id' });
      const prev = _devices.get(id);
      _devices.set(id, {
        id,
        name: devCleanName(body.name || (prev && prev.name)),
        platform: String(body.platform || 'android').slice(0, 24),
        via: String(body.via || '').slice(0, 12),
        lastSeen: Date.now(),
      });
      return sendJSON(res, 200, {
        ok: true, self: devPublic(_devices.get(id)),
        devices: devList(), ttl: Math.round(DEV_TTL_MS / 1000),
      });
    }

    // ---- 一起帮版：在线设备列表（托盘走本机，APP 按链路降频轮询）----
    if (p === '/api/device/list') {
      return sendJSON(res, 200, { ok: true, count: devList().length, devices: devList(), now: Date.now() });
    }

    // ---- 一起帮版：定向投递文件（raw body + ?name=，一次一个文件，多文件由调用方循环）----
    // to=<deviceId> | to=pc（存进电脑互传文件夹）| to=all（广播给所有在线手机）
    if (p === '/api/device/send' && req.method === 'POST') {
      const rawTo = String(url.searchParams.get('to') || '').trim();
      const online = devList();
      let targets;
      if (rawTo === 'all') targets = online.map((d) => d.id);
      else if (rawTo === 'pc') targets = ['pc'];
      else {
        const ids = new Set(online.map((d) => d.id));
        targets = rawTo.split(',').map(devCleanId).filter((x) => x && ids.has(x));
      }
      if (!targets.length) {
        return sendJSON(res, 400, {
          error: 'target device offline or unknown',
          hint: 'to 必须是当前在线的 deviceId、pc 或 all',
          online: online.map((d) => ({ id: d.id, name: d.name })),
        });
      }
      const name = devSafeFile(url.searchParams.get('name'));
      if (!name) return sendJSON(res, 400, { error: 'invalid filename' });
      const from = devCleanId(url.searchParams.get('from')) || 'pc';
      const fromName = devCleanName(url.searchParams.get('fromName') || '电脑');
      const max = req.headers['x-bbd-link'] === 'relay' ? DEV_RELAY_FILE_MAX : DEV_FILE_MAX;
      let buf;
      try { buf = await readBinary(req, max); }
      catch (e) { return sendJSON(res, 413, { error: 'file too large', limit: max }); }
      if (!buf.length) return sendJSON(res, 400, { error: 'empty file' });

      const a = devInboxPrune(devInboxLoad());
      const made = [];
      for (const tid of targets.slice(0, DEV_MAX)) {
        let dest = null, rec = null, pub = null;
        if (tid === 'pc') {
          dest = resolveSafe(TRANSFER_DIR, name);
          if (dest && fs.existsSync(dest)) {
            const ext = path.extname(name), base = name.slice(0, name.length - ext.length);
            dest = path.join(TRANSFER_DIR, base + '_' + Date.now() + ext);
          }
        } else {
          const dir = resolveSafe(DEV_INBOX_ROOT, tid);
          if (!dir) continue;
          try { fs.mkdirSync(dir, { recursive: true }); } catch (_) { continue; }
          const fid = 'f' + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
          dest = path.join(dir, fid + '_' + name);
          rec = {
            id: fid, to: tid, from, fromName, name, size: buf.length,
            path: dest, createdAt: Date.now(),
          };
          pub = { id: fid, to: tid, name, size: buf.length };
        }
        if (!dest) continue;
        try { fs.writeFileSync(dest, buf); } catch (_) { continue; }
        if (rec) { a.push(rec); made.push(pub); }
        else made.push({ to: 'pc', name: path.basename(dest), size: buf.length });
      }
      devInboxSave(a);
      return sendJSON(res, 200, { ok: true, sent: made.length, items: made });
    }

    // ---- 一起帮版：我的待收文件 ----
    if (p === '/api/device/inbox') {
      const mine = devCleanId(url.searchParams.get('deviceId'));
      if (!mine) return sendJSON(res, 400, { error: 'invalid deviceId' });
      const a = devInboxPrune(devInboxLoad());
      devInboxSave(a);
      // 已确认收件（ackedAt）的不再出现在待收列表，但物理文件仍保留 DEV_ACK_KEEP_MS，
      // 供系统下载器慢到的 GET 取用。
      const items = a.filter((x) => x.to === mine && !x.ackedAt).map((x) => ({
        id: x.id, name: x.name, size: x.size, from: x.from,
        fromName: x.fromName, createdAt: x.createdAt,
      }));
      return sendJSON(res, 200, { ok: true, count: items.length, items });
    }

    // ---- 一起帮版：下载待收文件（只允许读收件箱目录内、且属于该设备的记录）----
    if (p === '/api/device/file') {
      const mine = devCleanId(url.searchParams.get('deviceId'));
      const fid = String(url.searchParams.get('id') || '');
      const a = devInboxPrune(devInboxLoad());
      devInboxSave(a);
      // 允许读「已确认但仍在保留期内」的文件：DownloadManager 的请求可能晚于 ack 到达。
      const rec = a.find((x) => x.id === fid && x.to === mine);
      if (!rec) return sendJSON(res, 404, { error: 'file not found' });
      const full = path.resolve(rec.path);
      const root = path.resolve(DEV_INBOX_ROOT) + path.sep;
      if (!full.startsWith(root) || !fs.existsSync(full)) {
        return sendJSON(res, 404, { error: 'file missing' });
      }
      const buf = fs.readFileSync(full);
      res.writeHead(200, {
        'content-type': devContentType(full),
        'content-length': buf.length,
        'content-disposition': "attachment; filename*=UTF-8''" + encodeURIComponent(rec.name),
        'access-control-allow-origin': '*',
      });
      return res.end(buf);
    }

    // ---- 一起帮版：确认收件（只打标记，不立刻删物理文件）----
    // 旧版在这里 unlinkSync，导致系统 DownloadManager 随后的 GET 必然 404。
    // 现在由 devInboxPrune 在 DEV_ACK_KEEP_MS 之后统一清掉文件与记录。
    if (p === '/api/device/ack' && req.method === 'POST') {
      const body = await readBody(req);
      const mine = devCleanId(body.deviceId || url.searchParams.get('deviceId'));
      if (!mine) return sendJSON(res, 400, { error: 'invalid deviceId' });
      const a = devInboxLoad();
      const ids = body.ids || [];
      let removed = 0;
      for (const x of a) {
        const hit = x.to === mine && (body.all === true || ids.indexOf(x.id) >= 0);
        if (!hit || x.ackedAt) continue;
        x.ackedAt = Date.now();
        removed++;
      }
      devInboxSave(a);
      // 兼容老客户端：body.purge=true 才立即清物理文件（管理/测试用）
      if (body.purge === true) {
        const keep = devInboxLoad().filter((x) => x.to !== mine);
        for (const x of a) {
          if (x.to === mine) { try { fs.unlinkSync(x.path); } catch (_) {} }
        }
        devInboxSave(keep);
      }
      return sendJSON(res, 200, { ok: true, removed: removed, retained: true });
    }

    // ---- 服务状态 ----
    if (p === '/api/status') {
      let wdOk = false, sessOk = false;
      try { wdOk = fs.statSync(DOUBAO_WORKDIR).isDirectory(); } catch (_) {}
      try { sessOk = fs.statSync(DOUBAO_SESSIONS).isDirectory(); } catch (_) {}
      const info = {
        ok: true, v: 2,
        workdir: DOUBAO_WORKDIR, workdirOk: wdOk,
        sessions: DOUBAO_SESSIONS, sessionsOk: sessOk,
        transferDir: TRANSFER_DIR,
        queueCount: loadQueue().length,
        inboxCount: loadInbox().length,
        autoSendDefault: false,
      };
      // format=html：给人看的可视化面板（托盘「打开服务状态页」走这个）
      if ((url.searchParams.get('format') || '') === 'html') {
        return sendHTML(res, 200, statusPage(info));
      }
      return sendJSON(res, 200, info);
    }

    // ---- UIA 读取豆包对话全文（只读，比截图清晰）----
    if (p === '/api/dialog') {
      const r = await runPS('read');
      // PowerShell 输出末尾带换行，截掉尾部空白
      const text = r.ok ? r.stdout.replace(/\s+$/, '') : '';
      return sendJSON(res, r.ok ? 200 : 500, {
        ok: r.ok, text, chars: text.length, error: r.ok ? null : (r.error || r.stderr),
      });
    }

    // ---- 结构化对话消息列表（只读：按消息气泡逐条，过滤侧边栏噪声）----
    if (p === '/api/dialog/list') {
      const d = await runMessages();
      if (!d.ok) return sendJSON(res, 500, { ok: false, error: d.error || 'read failed' });
      return sendJSON(res, 200, d);
    }

    // ---- 豆包会话列表（只读：列出左侧所有聊天窗口）----
    if (p === '/api/conversations') {
      const r = await runConv('list');
      const lines = r.ok ? r.stdout.split(/\r?\n/) : [];
      const items = [];
      for (const line of lines) {
        if (line.startsWith('COUNT') || line.startsWith('ERROR')) continue;
        const parts = line.split('\t');
        if (parts.length >= 2 && parts[0].startsWith('conversation_')) {
          items.push({ aid: parts[0], name: parts[1], invokable: /invoke=True/.test(parts[2] || '') });
        }
      }
      // 成功读到就刷新缓存；豆包最小化时 UIA 读不到，回退到缓存并标注 stale
      if (items.length) {
        try { fs.writeFileSync(CONV_CACHE_FILE, JSON.stringify({
          items, cachedAt: new Date().toISOString(),
        }, null, 2), 'utf8'); } catch (_) {}
        return sendJSON(res, 200, { ok: true, count: items.length, items, stale: false });
      }
      let cached = [];
      try { cached = JSON.parse(fs.readFileSync(CONV_CACHE_FILE, 'utf8')).items || []; } catch (_) {}
      return sendJSON(res, 200, {
        ok: true, count: cached.length, items: cached, stale: true,
        hint: '豆包窗口当前最小化或不可读，显示的是上次缓存的会话；在电脑上还原豆包窗口后刷新可更新。',
      });
    }

    // ---- 切换会话（只切换当前显示，不输入；仍受 confirmed 保护以免误碰界面）----
    if (p === '/api/conversation/switch' && req.method === 'POST') {
      const body = await readBody(req);
      if (body.confirmed !== true) {
        return sendJSON(res, 400, { error: 'confirm required', hint: '切换会话会改动豆包当前界面，需 confirmed=true' });
      }
      const target = String(body.target || '').trim();
      if (!target) return sendJSON(res, 400, { error: 'empty target' });
      const r = await runConv('switch', target);
      return sendJSON(res, r.ok ? 200 : 500, { ok: r.ok, output: r.stdout, error: r.ok ? null : (r.error || r.stderr) });
    }

    // ---- UIA 探测（只读，供诊断）----
    if (p === '/api/uia/probe') {
      const r = await runPS('probe');
      return sendJSON(res, r.ok ? 200 : 500, { ok: r.ok, output: r.stdout, error: r.ok ? null : r.stderr });
    }

    // ---- 临时诊断：定位 exit 5（定位完即删）----
    // ---- 文件列表 ----
    if (p === '/api/files') {
      const _sc = url.searchParams.get('scope');
      const scope = _sc === 'sessions' || _sc === 'transfer' || _sc === 'auto' ? _sc : 'workdir';
      const base = scopeBase(scope);
      const rel = url.searchParams.get('path') || '';
      if (scope === 'transfer') { try { fs.mkdirSync(TRANSFER_DIR, { recursive: true }); } catch (_) {} }
      if (scope === 'auto') { try { fs.mkdirSync(AUTO_DIR, { recursive: true }); } catch (_) {} }
      const full = resolveSafe(base, rel);
      if (!full || !fs.existsSync(full) || !fs.statSync(full).isDirectory()) {
        return sendJSON(res, 404, { error: 'dir not found', path: rel });
      }
      return sendJSON(res, 200, { scope, rel, items: listDir(full, rel) });
    }

    // ---- 读取文本文件 ----
    if (p === '/api/file') {
      const _sc = url.searchParams.get('scope');
      const scope = _sc === 'sessions' || _sc === 'transfer' || _sc === 'auto' ? _sc : 'workdir';
      const base = scopeBase(scope);
      const rel = url.searchParams.get('path') || '';
      const full = resolveSafe(base, rel);
      if (!full || !fs.existsSync(full) || !fs.statSync(full).isFile()) {
        return sendJSON(res, 404, { error: 'file not found', path: rel });
      }
      const st = fs.statSync(full);
      if (st.size > 2 * 1024 * 1024) {
        return sendJSON(res, 413, { error: 'file too large, use /api/download' });
      }
      return sendJSON(res, 200, {
        scope, rel, name: path.basename(full), size: st.size, content: fs.readFileSync(full, 'utf8'),
      });
    }

    // ---- 下载文件（二进制）----
    if (p === '/api/download') {
      const _sc = url.searchParams.get('scope');
      const scope = _sc === 'sessions' || _sc === 'transfer' || _sc === 'auto' ? _sc : 'workdir';
      const base = scopeBase(scope);
      const rel = url.searchParams.get('path') || '';
      const full = resolveSafe(base, rel);
      if (!full || !fs.existsSync(full) || !fs.statSync(full).isFile()) {
        return sendJSON(res, 404, { error: 'file not found' });
      }
      const buf = fs.readFileSync(full);
      const ext = path.extname(full).toLowerCase();
      const types = {
        '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
        '.gif': 'image/gif', '.pdf': 'application/pdf', '.zip': 'application/zip',
        '.apk': 'application/vnd.android.package-archive', '.json': 'application/json',
        '.txt': 'text/plain; charset=utf-8', '.md': 'text/plain; charset=utf-8',
      };
      res.writeHead(200, {
        'content-type': types[ext] || 'application/octet-stream',
        'content-length': buf.length,
        'content-disposition': 'attachment; filename*=UTF-8\'\'' + encodeURIComponent(path.basename(full)),
        'access-control-allow-origin': '*',
      });
      return res.end(buf);
    }

    // ---- 手机上传文件到电脑（保存进 transfer 目录）----
    if (p === '/api/upload' && req.method === 'POST') {
      const name = url.searchParams.get('name') || '';
      // 只取文件名，去掉路径，防目录穿越；拒绝空名和非法字符
      const safe = path.basename(name).replace(/[\\/:*?"<>|]/g, '_').trim();
      if (!safe || safe === '.' || safe === '..') {
        return sendJSON(res, 400, { error: 'invalid filename' });
      }
      try { fs.mkdirSync(TRANSFER_DIR, { recursive: true }); } catch (_) {}
      const buf = await readBinary(req, 200 * 1024 * 1024); // 上限 200MB
      const dest = resolveSafe(TRANSFER_DIR, safe);
      if (!dest) return sendJSON(res, 400, { error: 'unsafe path' });
      // 同名文件自动加时间戳，避免覆盖
      let finalPath = dest;
      if (fs.existsSync(finalPath)) {
        const ext = path.extname(safe);
        const base = safe.slice(0, safe.length - ext.length);
        finalPath = path.join(TRANSFER_DIR, base + '_' + Date.now() + ext);
      }
      fs.writeFileSync(finalPath, buf);
      return sendJSON(res, 200, {
        ok: true, name: path.basename(finalPath), size: buf.length,
        savedAt: new Date().toISOString(), path: 'transfer/' + path.basename(finalPath),
      });
    }

    // ---- 豆包窗口截图（只读）；region=result 只截结果区 ----
    // 走常驻 worker，避免每次 spawn python（Windows 上反复 spawn 会退化）
    if (p === '/api/screenshot') {
      const shotPath = path.join(__dirname, '_shot_' + process.pid + '_' + Date.now() + '.png');
      const region = url.searchParams.get('region') || 'full';
      const r = await workerCall({
        cmd: 'screenshot', key: WINDOW_TITLE_KEY, out: shotPath, region,
      }, 60000);
      const shotExists = fs.existsSync(shotPath);
      if (!r.ok || !shotExists) {
        console.log('[shot] FAIL ' + JSON.stringify(r));
        try { if (shotExists) fs.unlinkSync(shotPath); } catch (_) {}
        return sendJSON(res, 500, { error: 'screenshot failed', detail: r });
      }
      try {
        const buf = fs.readFileSync(shotPath);
        fs.unlinkSync(shotPath);
        return sendBuf(res, 200, buf, 'image/png');
      } catch (e) {
        try { if (shotExists) fs.unlinkSync(shotPath); } catch (_) {}
        return sendJSON(res, 500, { error: 'read screenshot failed', detail: String(e.message) });
      }
    }

    // ---- 方案C：inbox 文件队列（不碰窗口，豆包自行读取）----
    if (p === '/api/inbox' && req.method === 'GET') {
      return sendJSON(res, 200, { items: loadInbox() });
    }
    if (p === '/api/inbox' && req.method === 'POST') {
      const body = await readBody(req);
      const text = String(body.text || '').trim();
      if (!text) return sendJSON(res, 400, { error: 'empty text' });
      const a = loadInbox();
      const item = {
        id: Date.now() + '-' + Math.random().toString(36).slice(2, 7),
        text, createdAt: new Date().toISOString(),
        status: 'pending', takenAt: null,
      };
      a.push(item);
      saveInbox(a);
      return sendJSON(res, 200, { ok: true, item, count: a.length });
    }
    if (p === '/api/inbox/take' && req.method === 'POST') {
      const a = loadInbox();
      const item = a.find((x) => x.status === 'pending');
      if (!item) return sendJSON(res, 200, { ok: true, item: null, hint: 'no pending' });
      item.status = 'taken';
      item.takenAt = new Date().toISOString();
      saveInbox(a);
      return sendJSON(res, 200, { ok: true, item });
    }
    if (p === '/api/inbox/clear' && req.method === 'POST') {
      saveInbox([]);
      return sendJSON(res, 200, { ok: true });
    }

    // ---- 指令队列（旧路径，兼容）----
    if (p === '/api/commands' && req.method === 'GET') {
      return sendJSON(res, 200, { items: loadQueue() });
    }
    if (p === '/api/command' && req.method === 'POST') {
      const body = await readBody(req);
      const text = String(body.text || '').trim();
      if (!text) return sendJSON(res, 400, { error: 'empty text' });
      const q = loadQueue();
      const item = {
        id: Date.now() + '-' + Math.random().toString(36).slice(2, 7),
        text, createdAt: new Date().toISOString(), status: 'pending', sentAt: null,
      };
      q.push(item);
      saveQueue(q);
      return sendJSON(res, 200, { ok: true, item, queued: q.length, autoSend: false });
    }

    // ---- 方案A：UIA 后台输入（SetFocus + 剪贴板），需 confirmed ----
    if (p === '/api/send' && req.method === 'POST') {
      const body = await readBody(req);
      if (body.confirmed !== true) {
        return sendJSON(res, 400, {
          error: 'confirm required',
          hint: '需 body.confirmed=true；本操作会把指令写入豆包输入框',
        });
      }
      const text = String(body.text || '').trim();
      if (!text) {
        const q = loadQueue();
        const it = q.find((x) => x.status === 'pending');
        if (!it) return sendJSON(res, 404, { error: 'no pending command' });
        return sendJSON(res, 400, { error: 'missing text', hint: '请直接传 text，或先把队列指令取出发来' });
      }
      const target = String(body.conversation || '').trim();
      let r;
      if (target) {
        // 指定会话：文本写临时 UTF-8 文件，先 InvokePattern 切换会话再粘帖输入框
        const tmp = path.join(__dirname, '_send_text.tmp');
        fs.writeFileSync(tmp, text, 'utf8');
        try {
          r = await runConv('send', target, tmp);
        } finally {
          try { fs.unlinkSync(tmp); } catch (_) {}
        }
      } else {
        // 默认：当前会话，UIA SetFocus + 剪贴板粘帖，不依赖坐标
        r = await runPS('type', text);
      }
      const detail = (r.stdout || '').split(/\r?\n/).find((l) => /^ERROR/.test(l)) ||
        (r.stderr || '').split(/\r?\n/).find(Boolean) || '';
      return sendJSON(res, r.ok ? 200 : 500, {
        ok: r.ok, mode: target ? 'uia-conversation' : 'uia-focus-clipboard',
        conversation: target || null, output: r.stdout,
        error: r.ok ? null : (detail ? detail.replace(/^ERROR\s*/, '') : (r.error || r.stderr)),
      });
    }

    // ---- 清空队列 ----
    if (p === '/api/commands/clear' && req.method === 'POST') {
      saveQueue([]);
      return sendJSON(res, 200, { ok: true });
    }

    return sendJSON(res, 404, { error: 'not found', path: p });
  } catch (e) {
    return sendJSON(res, 500, { error: String(e && e.message || e) });
  }
}

const server = http.createServer(handle);
server.listen(PORT, '0.0.0.0', () => {
  console.log('豆包桥接服务已启动 v2');
  console.log('  本机: http://localhost:' + PORT + '/healthz');
  console.log('  Token: ' + TOKEN);
  console.log('  工作目录: ' + DOUBAO_WORKDIR);
  console.log('  能力: UIA对话全文 / 结果区截图 / inbox文件队列 / UIA后台输入');
  console.log('  安全: /api/send 需 confirmed=true');
});
