# 帮帮豆包（一起帮版）

> 当前发行版：**一起帮版 v3.6**（基于 v3.3 云主机版）。开发基线保留为 tag `v3.3-baseline` 与分支 `backup/v3.3-baseline`，可随时回退。

用安卓手机远程查看、并操控**电脑上正在运行的豆包**——看对话全文、翻产物文件、直接发指令。

**一起帮版**新增多设备协同：多台手机可以同时连到同一台电脑，电脑端把「连接手机」卡片完全折叠后，腾出的空间会列出所有在线设备；把文件拖到某个设备图标就只发给那台设备，手机之间也能互传，且支持一次选多个文件。

底层仍是**云主机版**架构：不依赖本机 Cloudflare 隧道，改走常驻云端中转站（WorkBuddy 云主机 + 云数据库），电脑换网络、换 IP、断线重连都不用重新配对，地址永久固定。

---

## 它是怎么跑的

```
  ┌─────────────┐      公网 HTTPS        ┌──────────────────┐
  │  安卓 APP   │ ─────────────────────> │  云端中转站       │
  │ （单页应用） │ <───────────────────── │ cloud-relay      │
  └─────────────┘        轮询取结果       └────────┬─────────┘
                                                   │ 任务队列
                                                   │ （云数据库）
                                          ┌────────▼─────────┐
                                          │  本机云代理       │
                                          │ cloud-agent      │
                                          └────────┬─────────┘
                                                   │ 127.0.0.1
                                          ┌────────▼─────────┐
                                          │  本机桥接服务     │
                                          │ server.js :8787  │
                                          └────────┬─────────┘
                                    ┌──────────────┼──────────────┐
                              UI Automation    文件系统        UIA 输入
                              （读对话全文）  （产物/互传）  （把指令打进豆包）
                                          ┌────────▼─────────┐
                                          │  豆包桌面版       │
                                          └──────────────────┘
```

手机从不直连你的电脑。所有请求先进中转站的队列，本机代理长轮询取走执行，结果再回写队列——所以电脑在 NAT/防火墙后面、没有公网 IP 也能用。

---

## 功能

| 能力 | 说明 |
|---|---|
| **对话全文** | 用 Windows UI Automation 直接读豆包窗口文字，可复制、可搜索，比截图清楚得多 |
| **下指令** | 指令写进本机 `inbox.json`，豆包定时任务读取执行；也可以 UIA 直接输入（需二次确认） |
| **产物文件** | 浏览/下载豆包工作目录里的结果文件 |
| **互传文件夹** | 手机上传、电脑取用，双向 |
| **窗口截图** | 只读截取豆包窗口 |
| **一键开关** | 托盘主界面一个大按钮，同时起停桥接服务 + 云代理 |
| **开机自启** | 写注册表 Run 键，开机即托管 |
| **窗口尺寸记忆** | 拉多大下次就多大 |
| **WiFi 自动切换** | 手机与电脑同一个 WiFi 时自动走局域网直连（快、省流量），离开 WiFi 自动回落云主机 |
| **多设备互传** | 多台手机同时在线；电脑端折叠连接卡片后显示设备图标，拖文件到图标即定向发送；手机端可互发、支持多选 |

---

## 一起帮版：设备与互传

电脑端点一下「连接手机 · 一起帮版」标题条（或托盘右键「折叠连接卡片」），原来的连接信息卡片会完全收起成一行，腾出的空间铺成设备图标网格，实时显示当前在线的手机：

<p align="center">
  <img src="docs/screenshots/06-devices-collapsed.png" width="360" alt="托盘折叠后显示在线设备图标">
</p>

- **设备身份**：APP 首次启动生成持久 `deviceId`，自动上报手机机型作为设备名，可在「连接设置 → 我的设备 → 改名」里改。
- **在线判定**：APP 每 10 秒（WiFi）/ 20 秒（云主机）发一次 `hello` 心跳；服务端 30 秒没收到就算离线。托盘走本机 8787 每 5 秒拉一次列表，只有列表变化才重绘。
- **拖到图标**：从 Windows 资源管理器把文件拖到某个设备图标上，就只发给那台设备（拖到「这台电脑」= 存进 transfer 目录）；拖到空白处仍是原来的「放进 transfer/auto，所有手机自动收」。点图标也能弹多选文件对话框，作为拖放失效时的兜底。
- **手机互传**：APP「互传」页选择目标设备 → 一次选多个文件 → 发送；对方**自动接收**，不用点「收下」。
- **手机接收目录（固定）**：电脑拖过来 / 其他手机发来的文件，一律自动下载到 **「手机存储 / Download / helpdoubao /」**（真实路径如 `/storage/emulated/0/Download/helpdoubao/`）。APP「我收到的文件」卡片顶部直接显示该路径，点「打开」可跳到系统下载页定位；下载完成的通知栏提示里也写明了目录。若自动下载失败，列表里仍保留「收下」按钮可手动重试。
- **链路限制**：WiFi 直连单文件上限 200MB；走云主机时请求体要经云数据库 base64 中转且有 55 秒超时，因此手机互传单文件限制 **1MB**，APP 会提示「请连 WiFi 再发大文件」。电脑托盘拖文件走本机，不受此限。
- **收件箱**：文件先落在电脑的 `transfer/inbox/<deviceId>/` 待手机取走，手机自动下载并确认后即删除；24 小时自动清理。托盘、APP、云主机两条链路用的是同一套 `/api/device/*`，不用分别部署。

服务端只改 `server.js` 就能让两条链路同时生效：`cloud-relay` 会把 `/api/*` 转成任务，`cloud-agent` 转发到本机 8787，结果原路回写。两端都补了 `OPTIONS` 预检响应，避免 WebView 跨域请求被拦。

---

## 界面预览

安卓端实机截图（点击图片查看原图）。手机端共五个页签：**对话 / 下指令 / 截图 / 互传 / 文件**；一起帮版在「互传」页里增加了设备选择与多选发送。

<table>
  <tr>
    <td align="center"><b>对话 · 会话与消息</b><br><img src="docs/screenshots/01-chat-messages.jpg" width="250" alt="对话页：会话列表与消息"><br>切换会话、读全文、复制全文</td>
    <td align="center"><b>对话 · 字号与展开</b><br><img src="docs/screenshots/02-chat-fontsize.jpg" width="250" alt="对话页：字号切换"><br>小字 / 标准 / 大字三档</td>
  </tr>
  <tr>
    <td align="center"><b>下指令</b><br><img src="docs/screenshots/03-command.jpg" width="250" alt="下指令页：文件队列与直接输入"><br>文件队列（写入 inbox.json）或直接输入</td>
    <td align="center"><b>截图</b><br><img src="docs/screenshots/04-screenshot.jpg" width="250" alt="截图页：豆包窗口截图"><br>整窗 / 仅结果区，点图全屏放大</td>
  </tr>
  <tr>
    <td align="center"><b>互传</b><br><img src="docs/screenshots/05-transfer.jpg" width="250" alt="互传页：双向传文件"><br>电脑 → 手机取文件、手机 → 电脑上传</td>
    <td>每张截图顶部的「连接设置」会实时显示当前链路：<br><code>WiFi 直连 · 192.168.x.x:8787</code><br>或云主机中转。勾选「自动切换」后，离开 WiFi 自动回落云主机，回到同一 WiFi 又自动切回直连，不用手动改地址。</td>
  </tr>
</table>

> 截图里出现的是本机局域网 IP 与中转站域名，仅作演示；**配对链接（含 <code>sharecode</code> / token）请勿公开**。

---

## 三步跑起来

### 1. 配中转站

复制模板，填上**你自己的**地址和令牌：

```bash
cp cloud-relay/relay.config.example.json cloud-relay/relay.config.json
```

```json
{
  "relayUrl": "https://YOUR-RELAY.app.workbuddy.host",
  "sharecode": "YOUR-SHARECODE",
  "userToken": "YOUR-USER-TOKEN",
  "agentToken": "YOUR-AGENT-TOKEN",
  "localToken": "YOUR-USER-TOKEN",
  "cloud": {
    "endpoint": "https://YOUR-RELAY.app.workbuddy.host",
    "publishableKey": "wbpk_你的应用ID_你的密钥"
  }
}
```

这个文件被四个地方读：`cloud-relay`、`cloud-agent`、`server.js`、`tray/tray_app.py`。**只改这一处**，全局生效。

> 中转站怎么来的？见下一节。

### 2. 启动

双击根目录的 `启动帮帮豆包.vbs`。

它会拉起托盘 → 托盘自动守护桥接服务（8787）和云代理。托盘第一次找不到程序目录会弹一次选框，之后记住。

### 3. 配对手机

托盘界面点「显示配对二维码」，用 APP 扫。二维码里是完整链接（域名 + `?sharecode=`），APP 会自动拆出地址和口令。

### 4. 让 WiFi 直连生效（只需做一次）

手机和电脑在同一个 WiFi 下时，可以不走云端、直连电脑的 8787 端口，快很多。前提是 Windows 防火墙放行：

- 托盘卡片最后一行会显示 `局域网 192.168.x.x:8787 ｜ 已放行` 或 `未放行，点此行放行`
- 点那一行（或托盘右键菜单「放行局域网端口」）→ 在弹出的 UAC 里点「是」

规则只在**专用网络 + 本子网**放行，不会把 8787 暴露到公网。手动等价命令：

```
netsh advfirewall firewall add rule name="BangBangDoubao LAN 8787" ^
  dir=in action=allow protocol=TCP localport=8787 profile=private remoteip=localsubnet
```

**切换逻辑**（APP 侧「自动切换」默认开启）：

- 同一 WiFi：连上 1 秒内切到 `http://<电脑IP>:8787`，链路行显示「WiFi 直连 · 192.168.x.x」
- 离开 WiFi：连续两次心跳不通就回落云主机，并在下一次操作时自动重试
- 局域网 IP 变了（DHCP）：云主机可用时会重新问一次 `/api/localip` 并逐个探活
- 手动兜底：「重新探测网络」按钮立即做一次优选

---

## 部署中转站（给别人用也是这一步）

`一键部署.md` 里有一段完整的指令，直接整段复制给 WorkBuddy 就能跑完：

1. 新建应用 → 拿到 `endpoint` 和 `publishableKey`
2. 在云库建 `relay_jobs`、`relay_state` 两张表
3. 回填 `relay.config.json` 的 6 个值
4. 部署 `cloud-relay`
5. 平台分配域名和 `sharecode`
6. 本机起托盘，扫码

每个人**必须有自己的应用和自己的一套令牌**。共用一套会出现「两台电脑抢同一个任务队列」，手机上说的话可能被另一台电脑的豆包执行。

---

## 目录结构

```
doubao-bridge/
├── server.js                 本机桥接服务（Node 零依赖，:8787）
├── uia_messages.ps1          读豆包对话全文（UI Automation）
├── uia_helper.ps1            只读 probe / 输入
├── ui_helper.py              截图 / 窗口操作
├── 启动帮帮豆包.vbs           一键启动器（路径自适应）
├── 一键部署.md                可粘贴给 WorkBuddy 的部署指令
│
├── tray/                     桌面托盘（tkinter 自绘，单文件）
│   ├── tray_app.py
│   ├── icon.ico / icon.png
│   └── make_icon.py
│
├── app/                      安卓 APP（WebView 单页，无框架）
│   ├── assets/index.html
│   ├── assets/logo.png
│   ├── AndroidManifest.xml
│   └── build.ps1             离线打包（aapt2 + javac + d8 + apksigner）
│
├── docs/screenshots/         README 里的界面截图（6 张，含折叠态设备视图）
│
├── cloud-relay/              云端中转站（部署到 WorkBuddy 云主机）
│   ├── server.js
│   ├── db.js
│   └── relay.config.example.json
│
├── cloud-agent/              本机云代理（长轮询取任务）
│   ├── agent.js
│   ├── config.example.json
│   └── 启动云代理.vbs / 停止云代理.vbs
│
└── brand/                    LOGO 源文件与裁切版
```

---

## 安全须知

这套设计的信任边界很朴素：**配对链接就是钥匙**。

链接里带着 `sharecode` 和 `userToken`。谁拿到这条链接（或扫了那个二维码），就能读你电脑上的豆包对话、列目录、下载文件、让豆包在你的电脑上干活。

所以：

- 二维码和配对链接**不要发群、不要贴公开页面**
- `relay.config.json` 已在 `.gitignore` 里，别手动提交
- 令牌建议 20 位以上随机串，别用示例里的默认值
- 云端 `publishableKey` 是连数据库的凭据，泄漏等于数据库被人读写
- 接口都要求 token；UIA 直接输入需要二次确认；文件访问被限制在指定目录内
- 一起帮版的设备列表、收件箱同样受 token 保护；设备名只是显示用，不能拿别人的 `deviceId` 取走他的文件（下载接口会校验归属）

---

## 已知限制

- **只在 Windows 上跑**：对话读取依赖 UI Automation，豆包窗口最小化到托盘时读不到，需要先显示窗口。
- **豆包必须是桌面版且已登录**，界面结构变化可能导致解析失效。
- **一套中转站服务一台电脑**，但**可以多台手机同时连**（一起帮版）；不同人各用一套中转站仍要各自部署。
- **云主机链路下手机互传单文件 ≤ 1MB**：请求体要经云数据库 base64 中转、55 秒超时；WiFi 直连与电脑托盘拖放不受此限。
- **设备在线状态是心跳推断的**：30 秒无心跳判离线，手机锁屏 / 杀后台后图标会短暂残留再消失。
- **APK 未随仓库发布**：请按 `app/build.ps1` 自己构建。v3.4 起 APK 不内置任何地址或 sharecode，配对信息全部由扫码 / 手动填地址写入。
- 截图需要交互式桌面会话，以服务方式后台运行时可能失败，此时用「对话全文」。

---

## 许可

个人自用项目，未附许可协议。使用前请自行评估风险，尤其是密钥管理与数据边界。
