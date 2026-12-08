# 帮帮豆包 · 项目说明与云主机部署规范

> 本文件给接手本项目的 WorkBuddy / AI 阅读。它说明「这个项目是什么、架构边界在哪、
> 如何用 WorkBuddy 自己的云主机替代 Cloudflare 搭公网服务、如何输出配置」。
> 人类用户通常不需要直接读它。

## 1. 项目一句话

安卓手机远程查看/操控 Windows 电脑上的豆包会话：看对话全文、看截图、浏览下载文件、
下指令。核心操控能力（UIA 读屏、截图、模拟输入）全部在**本机 Windows**，云端只做中转。

## 2. 架构边界（最重要，先读这条）

```
手机 APP
   │  HTTPS（公网，走 WorkBuddy 云主机域名；快、稳定）
   ▼
云端中转站 cloud-relay/          ← 部署在 WorkBuddy 云主机（sites 单端口沙盒）
   │  任务队列：手机请求入队，等本机代理领取，拿到结果后回传
   │  长轮询 /api/agent/poll
   ▼
本机代理 cloud-agent/agent.js    ← 运行在用户的 Windows 电脑，主动向外连云端
   │  HTTP 调 127.0.0.1:8787
   ▼
本机桥接服务 server.js（端口 8787）
   ├─ UIA 读豆包对话全文 / 会话列表 / 切换会话
   ├─ 截豆包窗口图（需交互式桌面会话）
   ├─ 文件浏览/上传/下载（本机目录）
   └─ 真实发送指令（需 confirmed=true 二次确认）
```

**铁律：**
- 云端沙盒是一个隔离的 Linux 容器，只有一个 HTTP 端口，**没有用户的 Windows 桌面**。
  所以它**永远不能**直接读豆包、截图、模拟键盘。任何"把 server.js 原样搬上云"的想法都是错的。
- 正确模型是 **relay（云端）+ agent（本机）**：连接方向是「本机主动连出去」，
  因此不需要公网 IP、不需要端口映射、不受 NAT 影响，这也是能替掉 Cloudflare 隧道的根本原因。
- 云端 relay 暴露的接口与本机 `server.js` **逐字一致**，所以手机 APP 不用改代码、不用重装，
  只需把连接地址改成云主机域名。

## 3. 目录清单

| 路径 | 作用 | 运行位置 |
|---|---|---|
| `server.js` | 本机桥接服务，真正操控豆包，端口 8787 | 本机 Windows |
| `ui_helper.py` / `ui_worker.py` / `uia_*.ps1` | UIA 读屏、截图、输入脚本 | 本机 Windows |
| `tray/tray_app.py` | 本机托盘软件（启动/守护 server.js、配对二维码） | 本机 Windows |
| `app/` | 安卓 APP 源码与打包脚本（v3.1） | 手机 |
| **`cloud-relay/server.js`** | **云端中转站**：模拟 server.js 全部 API，任务队列转发 | **WorkBuddy 云主机** |
| **`cloud-relay/db.js`** | **云数据访问层**：基于 WorkBuddy Cloud SDK 的持久化队列/心跳 | **WorkBuddy 云主机** |
| **`cloud-agent/agent.js`** | **本机云代理**：长轮询领取任务→调本机 8787→回传 | **本机 Windows** |
| `cloud-agent/config.json` | 本机云代理配置（填 relayUrl 等） | 本机 |
| `cloud-agent/启动云代理.vbs` | 双击启动本机云代理（隐藏黑窗+崩溃重启） | 本机 |
| `cloud-agent/停止云代理.vbs` | 停止本机云代理 | 本机 |
| `AGENTS.md` | 本文件 | — |

## 4. 用 WorkBuddy 云主机部署公网服务（标准流程）

前置：本机 8787 服务能正常跑（托盘软件已启动，`curl http://127.0.0.1:8787/healthz` 返回 200）。

### 步骤 1：部署云端中转站

用 WorkBuddy 内置发布工具（`workbuddy_sites_deploy`）部署 `cloud-relay/` 目录：

- `directory`：本项目的 `cloud-relay/` 绝对路径
- `language`：`node`
- `appName`：`帮帮豆包中转站`（≤12 字）
- `userAskedToPublish`：用户本轮明确要求发布/上线时才传 `true`（发布是对外动作，必须当轮确认）

`cloud-relay/` 是 Node 单端口服务，监听 `process.env.PORT` 并绑定 `0.0.0.0`，
符合发布沙盒要求。它依赖 `@tencent-ai/workbuddy-cloud-sdk`（package.json 已声明，
沙盒会自动 `npm install`）。部署成功后得到分享链接，形如 `https://xxxx.workbuddy.link`，
这就是新的**公网地址**（记为 `RELAY_URL`）。

> 如需改令牌，用环境变量 `BRIDGE_TOKEN`（用户令牌，须与 APP 一致，默认 `YOUR-USER-TOKEN`）
> 和 `BRIDGE_AGENT_TOKEN`（本机代理令牌，默认 `YOUR-AGENT-TOKEN`），一般保持默认即可。

### 步骤 2：配置本机云代理

把 `cloud-agent/config.json` 的 `relayUrl` 改成步骤 1 得到的 `RELAY_URL`，
其余保持默认（除非步骤 1 改过令牌）：

```json
{
  "relayUrl": "<RELAY_URL>",
  "agentToken": "YOUR-AGENT-TOKEN",
  "localPort": 8787,
  "localToken": "YOUR-USER-TOKEN"
}
```

双击 `cloud-agent/启动云代理.vbs` 启动（无黑窗、崩溃自动重启）。
确认云端 `/healthz` 返回 `"agentOnline": true` 即表示本机代理已连上。

### 步骤 3：手机 APP 改地址

打开 APP → 连接设置 → 把地址改成 `RELAY_URL`，令牌保持 `YOUR-USER-TOKEN`。
APP 无需重装（云端接口与原来完全一致）。

**关于 WorkBuddy 分享链接的 sharecode（重要）**：WorkBuddy 发布的 HTTP 服务会在链接上带
`?sharecode=XXXX`，网关层强制要求每个请求都带它，否则返回"链接不完整"。APP 已内置支持：
把**完整链接原样粘贴**进地址栏（形如 `https://xxx.app.workbuddy.host/?sharecode=XXXX`），
APP 会自动拆出 `sharecode` 并在后续每个请求中带上；令牌可从 `?token=` 一并解析。
局域网版不受影响——没有 sharecode 时生成的 URL 与旧版完全一致。

当前已部署实例：`https://YOUR-RELAY.app.workbuddy.host/?sharecode=YOUR-SHARECODE`
（若重新发布，以工具返回的新链接为准）。

### 步骤 4：验证

```bash
# 云端健康（agentOnline 应为 true）
curl <RELAY_URL>/healthz
# 经云端读本机状态（应返回本机 workdir/transferDir 等真实数据）
curl "<RELAY_URL>/api/status?token=YOUR-USER-TOKEN"
# 无令牌访问应 401
curl -o /dev/null -w "%{http_code}" <RELAY_URL>/api/status
```

## 5. 部署完成后必须「输出配置」

部署成功后，向用户输出一份可直接抄用的配置摘要（这是硬性交付要求）：

```
公网地址（APP 填这个，含 sharecode）：https://xxxx.app.workbuddy.host/?sharecode=XXXX
用户令牌（APP 用）：YOUR-USER-TOKEN
代理令牌（本机用）：YOUR-AGENT-TOKEN
本机代理配置：cloud-agent/config.json（relayUrl 填不带 sharecode 的域名部分）
手机 APP：连接设置 → 地址栏粘贴上面完整链接，APP 会自动识别 sharecode；令牌不变
管理入口：设置—数据管理—应用（可查看/下线已发布应用）
```

本机 agent 的 `relayUrl` 可以**直接填带 sharecode 的完整链接**（如当前已部署实例），
`agent.js` 会自动解析出 sharecode、从基础 URL 剥离，并在每个 `/api/agent/*` 请求里拼回，
从而穿过网关。也可在 config.json 单独写 `sharecode` 字段，或用环境变量 `SHARECODE`。

**已验证的端到端链路（2026-12-08）**：本机 agent 连上云端后，`/api/agent/status` 显示
`agentOnline:true`；经云端访问 `/api/status`、`/api/upload` 等接口均正确穿透到本机 8787，
文件落到本机 transfer 目录，无 token 请求被 401 拒绝。云端 `/healthz` 由平台网关应答
`"Pod alive"`（非 relay 自身响应），属正常现象，不影响业务接口。

注意：发布成功后按发布工具要求，提示用户到 **设置—数据管理—应用** 管理该应用。

## 5.5 云服务接入（持久化队列，已启用）

中转站的**指令队列与 agent 心跳已接入 WorkBuddy 云数据库**，不再是进程内存。
这样沙盒重启、多实例、agent 短暂离线都不会丢排队中的指令。

- **应用/环境**：`wbapp_0a00eVMno4CaKByIA33IK8`（帮帮豆包中转站），
  `resourceId=wbcs_iymRNl3v0AE3oH717cHlQF`，`endpoint` 与公网域名相同。
- **SDK**：`@tencent-ai/workbuddy-cloud-sdk`（Node 服务端 CJS 形式），
  在 `cloud-relay/db.js` 里用 publicConfig 的 `endpoint` + `publishableKey` 初始化一次。
- **表**（`public` schema，RLS 开启，GRANT + POLICY 均放行 anon/authenticated；
  真正门禁是应用层 token）：
  - `relay_jobs(id TEXT PK, method, path, query, content_type, body_base64, status,
    result_status, result_body_base64, result_content_type, result_error, created_at BIGINT,
    claimed_at, updated_at BIGINT)` —— status 流转 `pending → claimed → done/error`，
    结果回传后由请求方清理；启动时清 10 分钟前的 pending 残留。
  - `relay_state(key TEXT PK, value TEXT, updated_at BIGINT)` —— agent 心跳等。
- **数据流**：手机请求 → `createJob` 入队 → 短轮询(150ms)查库等结果；
  agent `poll` → `claimJob` 原子领取(`WHERE status='pending'`) → 调本机 8787 →
  `result` → `finishJob` 写回库。心跳走 `touchAgent`/`agentLastSeen`。
- **API 契约不变**：`server.js` 对外接口与改造前逐字一致，手机 APP 和本机 agent 都无需改动。

若未来重新激活/迁移环境导致 `endpoint`/`publishableKey` 变化，改 `db.js` 顶部两个常量
（或用环境变量 `CLOUD_ENDPOINT`/`CLOUD_PUBLISHABLE_KEY` 覆盖）后重新部署即可。
建表/RLS 操作走内置数据库管理工具（`workbuddy_cloudservice_db_*`），不要在应用代码里跑 DDL。

## 6. 令牌与安全

- 用户令牌默认 `YOUR-USER-TOKEN`，与历史 APP 配对口令一致，不能随意改（改了 APP 要同步）。
- 代理令牌 `BRIDGE_AGENT_TOKEN` 只有本机代理知道，用于防止陌生人冒充本机领取任务。
- 真实发送指令仍需 `confirmed=true` 二次确认，云端不改变这一安全语义。
- 不要把公网地址+令牌发到公开渠道。

## 7. 已知限制与排错

- **截图报 `worker exited`**：本机无交互式桌面会话时的已知限制，与中转层无关；
  优先用「对话全文」（UIA）功能。直连 8787 与经云端会报同样错误即为佐证。
- **任务超时**：默认 `JOB_TIMEOUT_MS=55000`。若沙盒反代超时更短，调小它；
  若本机慢操作不够用，调大它（但须小于反代超时）。
- **本机代理离线**：`/healthz` 的 `agentOnline` 变 false，业务请求会 504 `agent_timeout`。
  检查本机 8787 与云代理是否在运行。
- **云数据库连接失败**：relay 返回 503 `db_unavailable`。检查 `cloud-relay/db.js` 里的
  `CLOUD_ENDPOINT`/`CLOUD_PUBLISHABLE_KEY`（默认来自 publicConfig），以及云服务是否仍有效。
- **不要用 CF 隧道与云主机同时连**：两者都是公网入口，选其一即可，避免混淆。

## 8. 与旧方案的关系

旧的 `config.yml` + `cloudflared.exe` 是 Cloudflare 隧道方案（慢/不稳定），本云主机方案用于替代它。
两者可并存于仓库，但部署时只启用一套：走云主机时无需运行 cloudflared。
