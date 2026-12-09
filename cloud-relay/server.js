// ============================================================
// 帮帮豆包 · 云端中转站 (cloud relay)
// ------------------------------------------------------------
// 部署在 WorkBuddy 云主机(sites 沙盒)：单端口 HTTP 服务。
//
// 职责边界（重要）：
//   云端【不能】操控豆包——UIA 读屏、截图、模拟输入都依赖本机 Windows 桌面。
//   云端【只做】消息中转：把手机请求排成任务(jobs)，等本机代理来领取并执行，
//   再把结果原样回传给手机。对手机 APP 来说，接口与原来的 server.js 完全一致，
//   只要把连接地址换成这个云服务的域名即可，无需重装 APP。
//
// 【云服务接入】
//   任务队列与 agent 心跳持久化在 WorkBuddy 云数据库（见 db.js），
//   沙盒重启不丢排队中的指令，可多实例运行。应用层 token 仍是真正门禁。
//
// 环境变量：
//   PORT                    监听端口（sites 沙盒自动注入）
//   BRIDGE_TOKEN            用户令牌，默认取自 relay.config.json
//   BRIDGE_AGENT_TOKEN      本机代理令牌，默认取自 relay.config.json
//   JOB_TIMEOUT_MS          单个任务等待上限，默认 55000（须小于沙盒反代超时）
//   CLOUD_ENDPOINT          覆写云数据库 endpoint（一般无需）
//   CLOUD_PUBLISHABLE_KEY   覆写云服务 publishableKey（一般无需）
// ============================================================
const http = require('http');
const fs = require('fs');
const path = require('path');
const db = require('./db');

const PORT = Number(process.env.PORT || 3000);

// 统一配置：cloud-relay/relay.config.json（db.js 也读同一份）
let CFG = {};
try {
  CFG = JSON.parse(fs.readFileSync(path.join(__dirname, 'relay.config.json'), 'utf8')) || {};
} catch (e) {
  console.warn('[doubao-relay] relay.config.json 读取失败，回落默认值:', e.message);
}

const USER_TOKEN = process.env.BRIDGE_TOKEN || CFG.userToken || '';
const AGENT_TOKEN = process.env.BRIDGE_AGENT_TOKEN || CFG.agentToken || '';
const JOB_TIMEOUT_MS = Number(process.env.JOB_TIMEOUT_MS || CFG.jobTimeoutMs || 55000);
const POLL_TIMEOUT_MS = 18000;
const AGENT_ALIVE_MS = 30000;
const RESULT_TICK_MS = 150;   // 等待结果的查库间隔

function now() { return Date.now(); }
function b64(buf) { return Buffer.from(buf).toString('base64'); }

function sendJSON(res, code, data, extra) {
  const body = Buffer.from(JSON.stringify(data), 'utf8');
  res.writeHead(code, Object.assign({
    'content-type': 'application/json; charset=utf-8',
    'content-length': body.length,
    'access-control-allow-origin': '*',
    'cache-control': 'no-store',
  }, extra || {}));
  res.end(body);
}
function sendRaw(res, code, buf, contentType) {
  res.writeHead(code, {
    'content-type': contentType || 'application/octet-stream',
    'content-length': buf.length,
    'access-control-allow-origin': '*',
    'cache-control': 'no-store',
  });
  res.end(buf);
}

function readRaw(req, maxBytes) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let total = 0;
    req.on('data', (c) => {
      total += c.length;
      if (total > (maxBytes || 25 * 1024 * 1024)) {
        reject(new Error('body too large'));
        try { req.destroy(); } catch (_) {}
        return;
      }
      chunks.push(c);
    });
    req.on('end', () => resolve(Buffer.concat(chunks)));
    req.on('error', reject);
  });
}

function authorized(req, url, expected) {
  const q = url.searchParams.get('token');
  const h = req.headers['x-token'];
  const auth = req.headers.authorization || '';
  const bearer = auth.startsWith('Bearer ') ? auth.slice(7) : '';
  return (q || h || bearer) === expected;
}

// 去掉 URL 里的 token 参数，避免把云端令牌透传给本机
function stripToken(query) {
  if (!query) return '';
  return query.split('&').filter((kv) => !/^token=/.test(kv)).join('&');
}

function publicJob(j) {
  return {
    id: j.id, method: j.method, path: j.path, query: j.query,
    contentType: j.content_type, bodyBase64: j.body_base64, createdAt: j.created_at,
  };
}

// ---- agent 长轮询唤醒：内存里挂起的 poll，被"新任务入队"事件唤醒 ----
let waitPoll = null;   // { timer, resolve }
function wakePoll() {
  if (waitPoll) {
    clearTimeout(waitPoll.timer);
    const resolve = waitPoll.resolve;
    waitPoll = null;
    resolve();   // 唤醒后 poll 处理会去 DB 原子领取
  }
}

// ---- 创建一个任务，并等待本机代理回传结果 ----
async function dispatch(req, res, url, rawBody) {
  const id = 'j' + now().toString(36) + Math.random().toString(36).slice(2, 8);
  const job = {
    id,
    method: req.method || 'GET',
    path: url.pathname,
    query: stripToken(url.search ? url.search.replace(/^\?/, '') : ''),
    content_type: req.headers['content-type'] || '',
    body_base64: b64(rawBody),
    created_at: now(),
    status: 'pending',
  };

  try {
    await db.createJob(job);
  } catch (e) {
    return sendJSON(res, 503, { error: 'db_unavailable', detail: e.message });
  }
  wakePoll();   // 通知挂起的 agent 来领任务

  const deadline = now() + JOB_TIMEOUT_MS;
  let gone = false;
  const cleanup = async () => { if (!gone) { gone = true; try { await db.removeJob(id); } catch (_) {} } };

  const tick = async () => {
    if (res.writableEnded) return;
    try {
      const cur = await db.getJob(id);
      if (cur && cur.status === 'done') {
        await cleanup();
        return sendRaw(res, Number(cur.result_status) || 200,
          Buffer.from(cur.result_body_base64 || '', 'base64'),
          cur.result_content_type || 'application/octet-stream');
      }
      if (cur && cur.status === 'error') {
        await cleanup();
        return sendJSON(res, 502, { error: 'agent_error', detail: String(cur.result_error || '') });
      }
    } catch (e) {
      // 查库瞬时失败不致命，继续重试到超时
    }
    if (now() >= deadline) {
      await cleanup();
      let online = false;
      try { online = (now() - (await db.agentLastSeen())) < AGENT_ALIVE_MS; } catch (_) {}
      return sendJSON(res, 504, {
        error: 'agent_timeout',
        hint: '本机代理未响应。请确认电脑上「云主机代理」正在运行，且本机桥接服务 8787 已启动。',
        agentOnline: online,
      });
    }
    setTimeout(tick, RESULT_TICK_MS);
  };
  setTimeout(tick, RESULT_TICK_MS);
}

// ============ 请求入口 ============
async function handle(req, res) {
  let url;
  try { url = new URL(req.url, 'http://x'); }
  catch (_) { return sendJSON(res, 400, { error: 'bad url' }); }
  const p = url.pathname;

  // CORS 预检：直接回 204，不进任务队列、不要求 token（预检头里没有业务 token）。
  // 否则手机 WebView 跨域调 /api/* 会卡在预检，表现为「设备列表不可用」之类。
  if (req.method === 'OPTIONS') {
    res.writeHead(204, {
      'access-control-allow-origin': '*',
      'access-control-allow-methods': 'GET, POST, OPTIONS',
      'access-control-allow-headers': 'Content-Type, X-Token, Authorization, X-Bbd-Link',
      'access-control-max-age': '86400',
    });
    return res.end();
  }

  // 健康检查：云端直接回答，保证 APP 在本机短暂离线时也能连上
  if (p === '/healthz') {
    let online = false;
    try { online = (now() - (await db.agentLastSeen())) < AGENT_ALIVE_MS; } catch (_) {}
    return sendJSON(res, 200, {
      ok: true, service: 'doubao-relay', v: 2, time: now(),
      agentOnline: online,
    });
  }

  // ---- 本机代理专用接口 ----
  if (p.startsWith('/api/agent/')) {
    if (!authorized(req, url, AGENT_TOKEN)) {
      return sendJSON(res, 401, { error: 'agent unauthorized' });
    }
    try { await db.touchAgent('pc'); } catch (_) {}

    if (p === '/api/agent/hello' && req.method === 'POST') {
      return sendJSON(res, 200, { ok: true, time: now() });
    }
    if (p === '/api/agent/poll') {
      let claimed;
      try { claimed = await db.claimJob(); } catch (e) {
        return sendJSON(res, 503, { error: 'db_unavailable', detail: e.message });
      }
      if (claimed) return sendJSON(res, 200, { ok: true, job: publicJob(claimed) });
      // 无任务：长轮询等待被 wakePoll 唤醒或超时
      return new Promise((resolve) => {
        let done = false;
        const finish = async () => {
          if (done) return;
          done = true;
          if (waitPoll) { clearTimeout(waitPoll.timer); waitPoll = null; }
          let j = null;
          try { j = await db.claimJob(); } catch (_) {}
          resolve(sendJSON(res, 200, { ok: true, job: j ? publicJob(j) : null }));
        };
        const timer = setTimeout(finish, POLL_TIMEOUT_MS);
        waitPoll = { timer, resolve: finish };
      });
    }
    if (p === '/api/agent/result' && req.method === 'POST') {
      let body;
      try { body = JSON.parse((await readRaw(req, 30 * 1024 * 1024)).toString('utf8')); }
      catch (e) { return sendJSON(res, 400, { error: 'invalid json' }); }
      if (!body || !body.id) return sendJSON(res, 200, { ok: true, ignored: true });
      try {
        const accepted = await db.finishJob(body.id, body);
        return sendJSON(res, 200, { ok: true, ignored: !accepted });
      } catch (e) {
        return sendJSON(res, 503, { error: 'db_unavailable', detail: e.message });
      }
    }
    if (p === '/api/agent/status') {
      let online = false, pending = 0;
      try {
        online = (now() - (await db.agentLastSeen())) < AGENT_ALIVE_MS;
        pending = await db.pendingCount();
      } catch (_) {}
      return sendJSON(res, 200, { ok: true, agentOnline: online, pending, time: now() });
    }
    return sendJSON(res, 404, { error: 'not found' });
  }

  // ---- 手机/外部业务接口：走 token 校验后转为任务 ----
  if (!authorized(req, url, USER_TOKEN)) {
    return sendJSON(res, 401, { error: 'unauthorized', hint: '带 ?token= 或 X-Token 头' });
  }

  if (!(p.startsWith('/api/') || p === '/apk')) {
    return sendJSON(res, 404, { error: 'not found', path: p });
  }

  let raw;
  try { raw = await readRaw(req); }
  catch (e) { return sendJSON(res, 413, { error: String(e.message || e) }); }
  return dispatch(req, res, url, raw);
}

const server = http.createServer((req, res) => {
  Promise.resolve(handle(req, res)).catch((e) => {
    try { sendJSON(res, 500, { error: String(e && e.message || e) }); } catch (_) {}
  });
});

server.listen(PORT, '0.0.0.0', async () => {
  console.log('[doubao-relay] listening on 0.0.0.0:' + PORT);
  console.log('[doubao-relay] storage = WorkBuddy Cloud Database');
  console.log('[doubao-relay] user token = ' + USER_TOKEN);
  console.log('[doubao-relay] agent token = ' + AGENT_TOKEN);
  // 启动时清理 10 分钟前遗留的 pending 任务（不碰正在处理的 claimed）
  try { await db.purgeExpired(10 * 60 * 1000); console.log('[doubao-relay] expired jobs purged'); }
  catch (e) { console.log('[doubao-relay] purge skipped:', e.message); }
});
