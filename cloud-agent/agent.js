// ============================================================
// 帮帮豆包 · 本机云代理 (cloud agent)
// ------------------------------------------------------------
// 在你的 Windows 电脑上运行。它主动连到云端中转站，长轮询领取任务，
// 在本机调用原来的桥接服务(127.0.0.1:8787)执行真正的豆包操控，
// 再把结果回传云端。因为连接是"本机主动向外发起"，所以不需要公网 IP、
// 不需要 Cloudflare 隧道，也不怕 NAT/防火墙。
//
// 依赖：Node.js（本机跑 server.js 的那个）。零第三方依赖。
//
// 配置（环境变量，或用同目录 config.json）：
//   RELAY_URL          云端中转站域名，例如 https://xxx.workbuddy.link
//   RELAY_AGENT_TOKEN  与云端 BRIDGE_AGENT_TOKEN 一致，默认取自 relay.config.json
//   LOCAL_PORT         本机桥接服务端口，默认 8787
//   LOCAL_TOKEN        本机桥接服务令牌，默认取自 relay.config.json
// ============================================================
const http = require('http');
const https = require('https');
const fs = require('fs');
const path = require('path');

// ---- 读取配置：统一配置 relay.config.json 为准，本目录 config.json 只补本机项 ----
const SHARED_CFG = path.join(__dirname, '..', 'cloud-relay', 'relay.config.json');
let sharedCfg = {};
let ownCfg = {};
try {
  if (fs.existsSync(SHARED_CFG)) sharedCfg = JSON.parse(fs.readFileSync(SHARED_CFG, 'utf8')) || {};
} catch (e) {
  console.error('[agent] relay.config.json 读取失败:', e.message);
}
try {
  const p = path.join(__dirname, 'config.json');
  if (fs.existsSync(p)) ownCfg = JSON.parse(fs.readFileSync(p, 'utf8')) || {};
} catch (e) {
  console.error('[agent] config.json 读取失败:', e.message);
}
// 统一配置覆盖本机配置（containing relayUrl / sharecode / 两个令牌）；
// 本机配置里只有 localPort 这类本机项会保留下来。
const fileCfg = Object.assign({}, ownCfg, sharedCfg);

let RELAY_URL = (process.env.RELAY_URL || fileCfg.relayUrl || '').replace(/\/+$/, '');
const AGENT_TOKEN = process.env.RELAY_AGENT_TOKEN || fileCfg.agentToken || '';
const LOCAL_PORT = Number(process.env.LOCAL_PORT || fileCfg.localPort || 8787);
const LOCAL_TOKEN = process.env.LOCAL_TOKEN || fileCfg.localToken || '';

if (!RELAY_URL) {
  console.error('[agent] 缺少 RELAY_URL：请在 config.json 填 relayUrl，或设置环境变量 RELAY_URL');
  process.exit(2);
}

// WorkBuddy 分享链接带 ?sharecode=XXXX，网关强制每次请求都带。
// 从 relayUrl 中解析出 sharecode 并从基础 URL 剥离，之后每个请求自动拼回。
let SHARECODE = process.env.SHARECODE || fileCfg.sharecode || '';
{
  const m = RELAY_URL.match(/[?&]sharecode=([^&\s]+)/i);
  if (m) { SHARECODE = decodeURIComponent(m[1]); RELAY_URL = RELAY_URL.replace(/[?#].*$/, '').replace(/\/+$/, ''); }
}
function shareQuery() { return SHARECODE ? ('&sharecode=' + encodeURIComponent(SHARECODE)) : ''; }

const POLL_MS = 20000;       // 长轮询超时，须与云端 POLL_TIMEOUT_MS 匹配
const RETRY_MS = 3000;
const AGENT_ID = 'pc-' + require('os').hostname();

function log(...a) { console.log('[agent]', ...a); }

function requestRaw(target, options, bodyBuf) {
  return new Promise((resolve, reject) => {
    let lib = http;
    if (/^https:/i.test(target)) lib = https;
    let req;
    try {
      req = lib.request(target, options, (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => resolve({
          status: res.statusCode || 200,
          contentType: res.headers['content-type'] || '',
          body: Buffer.concat(chunks),
        }));
      });
    } catch (e) { return reject(e); }
    req.on('timeout', () => { try { req.destroy(new Error('timeout')); } catch (_) {} });
    req.on('error', reject);
    req.setTimeout(70000);
    if (bodyBuf && bodyBuf.length) req.write(bodyBuf);
    req.end();
  });
}

// 调云端：返回 JSON
async function cloudJSON(apiPath, method, bodyObj) {
  const sep = apiPath.indexOf('?') >= 0 ? '&' : '?';
  const target = RELAY_URL + apiPath + sep + 'token=' + encodeURIComponent(AGENT_TOKEN) + shareQuery();
  const headers = {};
  let buf = null;
  if (bodyObj !== undefined) {
    buf = Buffer.from(JSON.stringify(bodyObj), 'utf8');
    headers['content-type'] = 'application/json; charset=utf-8';
    headers['content-length'] = buf.length;
  }
  const r = await requestRaw(target, { method: method || 'GET', headers }, buf);
  try { return JSON.parse(r.body.toString('utf8')); }
  catch (_) { return { ok: false, error: 'cloud returned non-json', status: r.status }; }
}

// 调本机 8787：原样转发 method/path/query/body/header，返回 {status, contentType, body}
async function localCall(job) {
  const query = job.query ? ('?' + job.query + '&token=' + encodeURIComponent(LOCAL_TOKEN))
                          : ('?token=' + encodeURIComponent(LOCAL_TOKEN));
  const target = 'http://127.0.0.1:' + LOCAL_PORT + job.path + query;
  const headers = Object.assign({}, {
    'x-token': LOCAL_TOKEN,
    'connection': 'close',
  });
  if (job.contentType) headers['content-type'] = job.contentType;
  const bodyBuf = Buffer.from(job.bodyBase64 || '', 'base64');
  if (bodyBuf.length) headers['content-length'] = bodyBuf.length;
  return await requestRaw(target, { method: job.method || 'GET', headers }, bodyBuf);
}

async function main() {
  log('启动，云端 =', RELAY_URL, '| 本机端口 =', LOCAL_PORT);
  log('代理标识 =', AGENT_ID);
  let failStreak = 0;

  while (true) {
    try {
      // 心跳：告诉云端"本机在线"
      await cloudJSON('/api/agent/hello', 'POST', { id: AGENT_ID });

      // 长轮询领取一个任务
      const r = await cloudJSON('/api/agent/poll', 'GET');
      if (!r || r.ok === false) throw new Error((r && r.error) || 'poll failed');

      if (!r.job) { failStreak = 0; continue; }

      const job = r.job;
      let result;
      try {
        const local = await localCall(job);
        result = {
          id: job.id,
          status: local.status,
          contentType: local.contentType,
          bodyBase64: local.body.toString('base64'),
        };
        log('完成', job.method, job.path, '->', local.status,
            '(' + Math.round(local.body.length / 1024) + ' KB)');
      } catch (le) {
        log('本机执行失败:', job.path, le.message);
        result = { id: job.id, error: 'local failed: ' + le.message };
      }
      try {
        await cloudJSON('/api/agent/result', 'POST', result);
      } catch (re) {
        log('结果回传失败:', re.message);
      }
      failStreak = 0;
    } catch (e) {
      failStreak++;
      log('连接异常(' + failStreak + '):', e.message, '->', RETRY_MS + 'ms 后重试');
      await new Promise((r) => setTimeout(r, RETRY_MS));
    }
  }
}

main();
