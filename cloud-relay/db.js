// ============================================================
// 帮帮豆包 · 云数据中转存储层
// ------------------------------------------------------------
// 用 WorkBuddy 云服务的 Database 模块持久化中转队列与状态，
// 替代原 relay 的进程内存，使服务无状态、可重启、可多实例。
//
// endpoint / publishableKey 来自激活时返回的 publicConfig（见 AGENTS.md）。
// 允许用环境变量覆盖，便于重新部署后域名变化时无需改代码。
//
// 表：
//   relay_jobs  - 指令队列 + 执行结果（持久化）
//   relay_state - agent 心跳等键值状态
// ============================================================
const fs = require('fs');
const path = require('path');
const { createWorkBuddyCloud } = require('@tencent-ai/workbuddy-cloud-sdk');

// 统一配置：cloud-relay/relay.config.json（与 server.js 共用同一份）
let CFG = {};
try {
  CFG = JSON.parse(fs.readFileSync(path.join(__dirname, 'relay.config.json'), 'utf8')) || {};
} catch (e) {
  console.warn('[db] relay.config.json 读取失败，回落到环境变量/默认值:', e.message);
}
const CLOUD = CFG.cloud || {};

// 优先级：环境变量 > relay.config.json > 内置默认（默认值只为本机开箱可用）
const ENDPOINT = process.env.CLOUD_ENDPOINT || CLOUD.endpoint || CFG.relayUrl || '';
const PUBLISHABLE_KEY = process.env.CLOUD_PUBLISHABLE_KEY || CLOUD.publishableKey || '';

if (!CLOUD.publishableKey && !process.env.CLOUD_PUBLISHABLE_KEY) {
  console.warn('[db] 注意：使用内置 publishableKey（属于原开发者的应用）。' +
    '换人部署必须在 relay.config.json 的 cloud.publishableKey 填自己的，否则会连到别人的数据库。');
}

const cloud = createWorkBuddyCloud({
  endpoint: ENDPOINT,
  publishableKey: PUBLISHABLE_KEY,
});

const db = cloud.database;
const JOBS = 'relay_jobs';
const STATE = 'relay_state';

function now() { return Date.now(); }

// SDK 返回 { success, data, error }。出错时抛，让上层给出清晰 5xx。
function unwrap(res, op) {
  if (res && res.error) {
    const e = new Error('[db] ' + op + ' failed: ' + (res.error.message || res.error.code || 'unknown'));
    e.code = res.error.code;
    throw e;
  }
  return res ? res.data : null;
}

// ---- 入队一个任务（手机请求）----
async function createJob(job) {
  const row = Object.assign({ status: 'pending', created_at: now(), updated_at: now() }, job);
  await unwrap(await db.from(JOBS).insert(row), 'createJob');
  return row;
}

// ---- 原子领取一个待处理任务（本机 agent）----
// 单条 SQL 条件更新：WHERE status='pending'，返回更新后的行；空数组表示被别的实例抢走。
async function claimJob() {
  // 先找一个最早待处理的 id
  const data = unwrap(await db.from(JOBS)
    .select('*').eq('status', 'pending').order('created_at', { ascending: true }).limit(1),
    'claimJob.find');
  if (!data || !data.length) return null;
  const id = data[0].id;
  const updated = unwrap(await db.from(JOBS)
    .update({ status: 'claimed', claimed_at: now() })
    .eq('id', id).eq('status', 'pending').select(),
    'claimJob.take');
  return (updated && updated.length) ? updated[0] : null;
}

// ---- 查询单个任务状态（手机长轮询等待结果）----
async function getJob(id) {
  const row = unwrap(await db.from(JOBS).select('*').eq('id', id).maybeSingle(), 'getJob');
  return row || null;
}

// ---- 回传结果，按当前状态条件更新，避免重复回传 ----
// 返回 true 表示本次真正写入（任务仍是 claimed），false 表示已结束/被其它实例处理。
async function finishJob(id, result) {
  const patch = result && result.error
    ? { status: 'error', result_error: String(result.error), updated_at: now() }
    : {
        status: 'done',
        result_status: Number(result && result.status) || 200,
        result_content_type: String(result && result.contentType || 'application/octet-stream'),
        result_body_base64: String(result && result.bodyBase64 || ''),
        updated_at: now(),
      };
  const updated = unwrap(await db.from(JOBS)
    .update(patch).eq('id', id).in('status', ['pending', 'claimed']).select(),
    'finishJob');
  return !!(updated && updated.length);
}

// ---- 超时/取消时删除任务 ----
async function removeJob(id) {
  await unwrap(await db.from(JOBS).delete().eq('id', id), 'removeJob');
}

// ---- 清理所有超时残留（启动时调用；不碰正在处理的 claimed）----
async function purgeExpired(maxAgeMs) {
  const cutoff = now() - maxAgeMs;
  await unwrap(await db.from(JOBS)
    .delete().eq('status', 'pending').lt('created_at', cutoff), 'purgeExpired');
}

// ---- 待处理计数 ----
async function pendingCount() {
  const res = await db.from(JOBS).select('id', { count: 'exact', head: true }).eq('status', 'pending');
  if (res && res.error) return 0;
  return Number(res && res.count) || 0;
}

// ---- agent 心跳 ----
async function touchAgent(agentId) {
  await unwrap(await db.from(STATE).upsert({
    key: 'agent', value: String(now()), updated_at: now(),
  }), 'touchAgent');
}
async function agentLastSeen() {
  const row = unwrap(await db.from(STATE).select('value').eq('key', 'agent').maybeSingle(), 'agentLastSeen');
  return row ? Number(row.value) || 0 : 0;
}

module.exports = {
  createJob, claimJob, getJob, finishJob, removeJob, purgeExpired,
  pendingCount, touchAgent, agentLastSeen,
  // 供故障排查时确认存储可用（不在日志打印敏感数据）
  async health() {
    try {
      await unwrap(await db.from(STATE).select('key').limit(1), 'health');
      return true;
    } catch (_) { return false; }
  },
};
