# 美国洛杉矶 Linux 服务器一键部署 `api.opencelst.cv` 保姆教程

部署好这个超轻量服务后，你在 OpenCELST 网页 / APK / EXE 首页点 **「AI 一键生成新卷」**，15~25 秒就能直接得到一套**带 11 段真人级微软 Neural 配音**的全新广东高考模拟卷！

---

## 第 1 步：Cloudflare 绑子域名（1 分钟）

1. 登录 Cloudflare → 点开 **`opencelst.cv`** → 左侧 **DNS → Records**。
2. 点 **Add record**：
   - **Type**：`A`
   - **Name**：`api`（完整域名即 `api.opencelst.cv`）
   - **IPv4 address**：填你的美国洛杉矶服务器 IP
   - **Proxy status**：先关掉小橙云（**DNS only / 灰色云朵**，方便 Caddy 第一次自动签发 HTTPS 证书；签好后再开也行）。
3. 确保服务器防火墙/云厂商安全组放行 **`80`** 和 **`443`** 端口。

---

## 第 2 步：SSH 连上服务器，一条命令一键装完（2 分钟）

用 SSH 登录你的美国洛杉矶服务器，直接复制粘贴运行：

```bash
git clone https://github.com/Yuan0-o/OpenCELST.git
cd OpenCELST
sudo bash server/deploy.sh api.opencelst.cv
```

脚本会自动完成：
- 安装 `python3`、`ffmpeg`、`caddy`（自动申请并永久续期 `https://api.opencelst.cv` 证书）
- 创建隔离环境并安装 FastAPI + `edge-tts`
- 注册后台开机自启服务 `opencelst-api`

---

## 第 3 步：填入你的大模型 Key（1 分钟）

```bash
nano server/.env
```

按你手头有的 Key 填写到 VPS 的 `server/.env`（**安全铁律：所有真实第三方密钥只放 VPS `server/.env`，客户端安装包/网页绝不内嵌任何真密钥**）：
- **最终架构划分（原 key 不泄露第一，负载第二）**：
  - 当前默认主链路：AI 出题、开放题评分与 AI 助手（Aure）内置通道统一走 **讯飞星火 Spark-X2.6-4B (`spark-x2.6-4b`)**；因该接口使用静态 Bearer Key，`SPARK_API_KEY` 严禁下发客户端。用户填写 BYOK 自定义模型时，客户端直连目标接口（零经由 VPS）。
  - 语音评测/听写：**所有平台讯飞密钥 `XF_KEY_POOL_B64` / `XF_API_KEY` / `XF_API_SECRET` 严格仅存 VPS `server/.env`，绝不打入任何客户端安装包，也不通过 `/api/xf/sign` 下发含 `api_key` 的签名 URL**。平台语音评测/听写统一走 VPS 代理 `POST /api/xf/ise`、`POST /api/xf/iat`（配备 `XF_LIMITER` / `GRADE_OPEN_LIMITER` 有界并发队列 + HTTP 429 `Retry-After` 客户端自动退避重试 + 显式释放 PCM 内存）。仅用户自带 BYOK 密钥可从端侧直连。
  - 无密钥泄漏负载卸载：AI 出卷默认走 VPS 统一单并发队列（零 ffmpeg `VPS_LIGHTWEIGHT_TTS=1`，可选 `POST /api/generate-paper/script` + 端侧 `EdgeTtsClient`）；附件正文在端侧提取并随对话内联发送；原生端 Aure 静默检索在端侧直连 Bing RSS（Web 因 CORS 兜底 VPS）。
  - 存储下载：R2 密钥仅存 VPS，题包/在线题库下载优先 302 跳转至 R2 公开地址或短时 SigV4 预签名 URL（同时提供 `presigned_put_url` 支持无密钥客户端直传）。
- 主链路 HTTP 配置：`SPARK_API_KEY=ak-...`（默认 `SPARK_BASE_URL=https://maas-api.cn-huabei-1.xf-yun.com/v2`、`SPARK_MODEL=spark-x2.6-4b`；密钥仅留 VPS secrets / `.env`，严禁明文提交）
- `XF_KEY_POOL_B64=...`（讯飞 ISE/IAT 密钥池 Base64 JSON，严格仅在 VPS `/api/xf/ise`、`/api/xf/iat` 代理中使用；严禁注入 `flutter build --dart-define`）
- （可选，未来扩展多供应商）`LLM_BASE_URL` + `LLM_API_KEY` + `LLM_MODEL`、`LLM_EXTRA_PROVIDERS=deepseek,qwen` + 对应 `<ID>_BASE_URL` / `<ID>_API_KEY` / `<ID>_MODEL`（支持 `<ID>_CAPABILITIES` 与 `<ID>_WEIGHT`），或 `LLM_PROVIDERS_JSON=[...]`；可通过 `LLM_GENERATION_ORDER`（单 AI 出卷）、`LLM_GRADING_ORDER` + `LLM_GRADING_ENSEMBLE=true` + `LLM_GRADING_WEIGHTS`（多 AI 加权评分）、`LLM_ASSISTANT_ORDER`（预留 AI 助手）独立配置，并用 `GET /api/llm/probe?live_ping=true`（需 `X-Access-Token`）在线探测。
- （可选）`PARTA_VOICE=male`（默认微软 Neural 男声 `en-US-AndrewNeural`，最接近参考视频；设为 `female` 可切换备选女声 `en-US-AriaNeural`，也可填完整音色名）
- （可选）`COVERR_API_KEY=...`、`COVERR_API_KEY_2=...`（**首选**，免费 Demo 档 50 次/小时；支持多 Key 轮询及 `COVERR_API_KEYS`，遇限流/鉴权/请求失败自动切下一个并回传 `stats/downloads`）
- （可选）`PIXABAY_API_KEY=...`（备选空镜库；都不填时自动走免 Key 的 Wikimedia Commons 高清实景图动态推拉兜底）
- （可选）`PARTA_BGM_ENABLED=1`（默认开启轻柔钢琴背景音乐，设 `0` 可关闭）
- （可选）`ACCESS_TOKEN=你自己设一个口令`（防外人白刷你的出卷接口）

### Part A 视频抓取与轻量化音频合成（零 VPS 视频存储）

`server/part_a_video.py` 已采用**零 VPS 视频存储、零静态图片拼接**架构（旧端点 `GET /videos/{filename}` 返回 `HTTP 410 Gone`），仅合成约 `58~62 秒` 的纯音频 `media/partA/audio.mp3` 并写入外部视频直链/嵌入地址：

- **固定微软 Neural 旁白（无需声音克隆，跨卷音色 100% 统一）**：
  - 默认男声：`PARTA_VOICE=male` → `en-US-AndrewNeural`。
  - 备选女声：`PARTA_VOICE=female` → `en-US-AriaNeural`。
  - 也可直接填微软 Neural 音色全名（如 `en-GB-RyanNeural`）。
- **多源高清横屏视频轮询与降级（Vimeo / Europeana / Coverr 均衡轮询 → Pexels / Pixabay → Wikimedia Commons）**：
  - `VIMEO_ACCESS_TOKEN` / `VIMEO_CLIENT_ID` + `VIMEO_CLIENT_SECRET`
  - `EUROPEANA_API_KEY`（支持多 Key 轮换）
  - `COVERR_API_KEY`（支持多 Key 轮换）
  - `PEXELS_API_KEY` / `PIXABAY_API_KEY`（备选完整源）
  - **全部留空也能直接跑**：自动走免 Key 的 Wikimedia Commons 横屏高清 WebM/MP4，极端离线时回退 `gradient_fallback` 动态渐变画布。

保存退出后重启服务：

```bash
sudo systemctl restart opencelst-api
```

---

## 第 4 步：验证 & 接进 OpenCELST

1. 浏览器打开 **`https://api.opencelst.cv/health`**，看到类似下面内容就彻底成功了：
   ```json
   {"status":"ok","providers":["spark (spark-x2.6-4b)"],"generation_strategy":"spark(spark-x2.6-4b)","grading_strategy":"spark(spark-x2.6-4b)","assistant_strategy":"spark(spark-x2.6-4b)","ffmpeg":true,"part_a_voice":"edge_tts (en-US-AndrewNeural)","part_a_voice_presets":{"male":"en-US-AndrewNeural","female":"en-US-AriaNeural"},"stock_video_source":"wikimedia_free","generated_papers":0,"auth_required":false}
   ```
2. 接入前端（永久内嵌给三端，用户开箱即用）：
   - 进 GitHub 仓库 **Settings → Secrets → Actions**，新增 `AI_API_BASE_URL` = `https://api.opencelst.cv`（以及可选 `AI_API_TOKEN`），重跑一次 Actions，网页 / APK / EXE 全部自动启用带 Part A 纪录片视频与统一旁白的 AI 出卷！

---

## 附：问题反馈 / 更新日志（app.opencelst.cv/issue · opencelst.cv/changelog）

后端已内置在 `server/community.py`（路由 `/api/community/*`），随 `app.py` 一起启动，无需另起服务。

| 接口 | 说明 |
|------|------|
| `GET /api/community/changelog` | 更新日志（公开仓库 main 的 feat/fix/perf 提交，星火改写成中文，按 commit 永久缓存在 `server/data/changelog-zh.json`） |
| `GET /api/community/config` | 前端读取 Turnstile site key 等公开配置 |
| `POST /api/community/feedback` | 提交私密反馈，返回 `工单号 + 查看密钥` |
| `GET /api/community/feedback/{工单号}` | 头部 `X-Feedback-Key`，只能看自己的那一条 |
| `POST /api/community/feedback/{工单号}/reply` | 提交者补充说明 |
| `POST /api/community/webhook` | GitHub webhook（可选） |

**隐私设计**：网站上没有任何列出反馈的接口；公开仓库的 issue 无法设为私密，所以反馈只同步到一个 **private** 仓库（`FEEDBACK_REPO`），服务端每 10 分钟核验 `private=true`，不是私有仓库就拒绝同步、只存在 VPS 本地。联系方式只存在 VPS 的 `server/data/feedback/*.json`（权限 600），不会写进任何 issue。你在私有仓库 issue 下的回复，只有登录对应账号的提交者本人能在 App 内或 `app.opencelst.cv/issue` 看到。

**上线步骤**：

1. 在 GitHub 新建私有仓库（例如 `Yuan0-o/OpenCELST-feedback`）。
2. 生成 fine-grained PAT：Repository access 只选这个私有仓库（再加上 `OpenCELST` 只读也可），权限 *Issues: Read and write*、*Metadata: Read-only*。或者建一个 GitHub App（权限相同）并安装到该仓库。
3. 在 `server/.env` 填 `FEEDBACK_REPO`、`GH_TOKEN`（或 `GH_APP_*`）、`FEEDBACK_KEY_PEPPER`（`python3 -c "import secrets;print(secrets.token_urlsafe(32))"`）。星火 `SPARK_API_KEY` 已经有了，更新日志改写直接生效。
4. （建议）Cloudflare → Turnstile 新建站点，域名填 `app.opencelst.cv`，把 site key / secret 填进 `TURNSTILE_SITE_KEY` / `TURNSTILE_SECRET`。
5. 在仓库目录执行 `git pull && server/.venv/bin/pip install -r server/requirements.txt && sudo systemctl restart opencelst-api`，然后 `curl https://api.opencelst.cv/api/community/changelog | head -c 300` 验证。
6. 维护者通知：私有仓库的新 issue 会按 GitHub 默认设置给仓库所有者发邮件 / App 推送，不需要另配。

---

## 附：内置 Spark 按用户开关权限

默认处于**开放模式**（`restricted=false`），所有账号均可使用内置 Spark-X2.6-4B。如需改为仅给特定用户开放（实时生效，无需重启）：

### CLI（`server/manage_pro.py`）
```bash
# 查看当前策略与已单独配置的白名单/黑名单用户
python3 server/manage_pro.py spark-policy --show
python3 server/manage_pro.py list-spark-users

# 切换全局策略：开启仅白名单模式 / 恢复默认全员开放
python3 server/manage_pro.py spark-policy --restrict
python3 server/manage_pro.py spark-policy --open

# 针对单个用户随时开启 / 关闭 / 恢复跟随全局策略（支持用户名、8 位 ID 或邮箱）
python3 server/manage_pro.py spark-access --user Alice --on
python3 server/manage_pro.py spark-access --user Alice --off
python3 server/manage_pro.py spark-access --user Alice --default
```

### 管理 API（需配置 `ACCOUNT_ADMIN_TOKEN` / `ADMIN_TOKEN`，请求头 `X-Admin-Token`）
- `GET /api/admin/spark/policy`：查看当前策略与覆盖名单
- `PUT` / `POST /api/admin/spark/policy`：JSON `{"restricted": true}` 或 `{"restricted": false}`
- `POST` / `PUT /api/admin/account/spark-access`：JSON `{"user": "Alice", "enabled": true}`（`false` 禁用，`null` 恢复默认）

---

## 附：Premium 兑换券多账号次数配置与管理

每张兑换券均可单独设置最多可被多少个不同账号使用（**同一账号永久仅限使用 1 次**）。达到上限后，后续新账号兑换会返回 `该兑换券已被使用`；已兑换过的账号再次尝试会返回 `你已使用过该兑换码，每个账号仅可兑换一次`。

### CLI（`server/manage_pro.py`）
```bash
# 生成一张可被 10 个不同账号使用的 30 天兑换券（传 --max-uses >= 2 或 0 自动启用多账号模式）
python3 server/manage_pro.py generate --days 30 --max-uses 10 --note "活动券"

# 查看兑换券列表、单券使用进度与已兑换账号列表（支持明文码或哈希前缀）
python3 server/manage_pro.py list-codes --status all
python3 server/manage_pro.py show-code Premium-XXXX-XXXX-XXXX

# 动态调整已有兑换券的最大可用账号数（0=不限，1=一次性，>=2=最多 N 个账号，不可小于已用次数）
python3 server/manage_pro.py set-code-uses Premium-XXXX-XXXX-XXXX --max-uses 20

# 作废未满额/未使用的兑换券
python3 server/manage_pro.py revoke-code Premium-XXXX-XXXX-XXXX
```

### 管理 API（需配置 `ACCOUNT_ADMIN_TOKEN` / `ADMIN_TOKEN`，请求头 `X-Admin-Token`）
- `GET /api/admin/pro/codes?status=all&limit=100`：列出兑换券及使用进度（`use_count` / `max_uses` / `remaining_uses`）
- `POST /api/admin/pro/codes`：JSON `{"days": 30, "count": 1, "max_uses": 10, "stackable": true, "note": "活动券"}`
- `POST /api/admin/pro/codes/detail`：JSON `{"code": "Premium-XXXX-XXXX-XXXX", "limit": 200}` 查看单券详情与已兑换账号列表
- `PUT` / `POST /api/admin/pro/codes/max-uses`：JSON `{"code": "Premium-XXXX-XXXX-XXXX", "max_uses": 20}` 动态调整最大可用账号数
- `POST /api/admin/pro/codes/revoke`：JSON `{"code": "Premium-XXXX-XXXX-XXXX"}` 作废兑换券

---

## 附：恶意注册注销循环防御与全站黑名单管理

系统自动记录账号生命周期事件（`account_lifecycle_events`），在时间窗 `ACCOUNT_CHURN_WINDOW_SEC`（默认 `86400` 秒 / 24 小时）内，若同一 IP 或同一归一化邮箱出现 **注册 → 注销 → 再次注册** 行为：
- 自动将当前 IP 加入 `ip_blacklist`，立即禁止**登录、注册、API 与官网（`opencelst.cv`、`app.opencelst.cv`、`exercise.opencelst.cv`）**访问。
- 自动将相关邮箱（新提交及历史注销邮箱）加入 `email_blacklist`，不再允许用于注册或绑定。
- 自动发送安全通知邮件至相关邮箱（附申诉邮箱 `support@opencelst.cv`，并限流防轰炸）。
- SQLite `PRAGMA data_version` 自动失效缓存，CLI/API 增删黑名单后**下一次请求立即生效**，无需重启服务。

### CLI（`server/manage_pro.py`）
```bash
# 查看当前封禁用户、IP 黑名单与邮箱黑名单
python3 server/manage_pro.py list-bans

# 手动拉入 / 拉出 IP 黑名单（立即作用于登录、注册、API 与官网）
python3 server/manage_pro.py blacklist-ip --ip 203.0.113.10 --reason "恶意刷号" --notify-email user@example.com
python3 server/manage_pro.py unblacklist-ip --ip 203.0.113.10

# 手动拉入 / 拉出邮箱黑名单
python3 server/manage_pro.py blacklist-email --email bad@example.com --reason "恶意注销重注" --send-email
python3 server/manage_pro.py unblacklist-email --email bad@example.com
```

### 管理 API（需配置 `ACCOUNT_ADMIN_TOKEN` / `ADMIN_TOKEN`，请求头 `X-Admin-Token`）
- `GET /api/admin/blacklist?limit=100`：查看封禁用户、IP 黑名单与邮箱黑名单
- `POST /api/admin/blacklist/ip`：JSON `{"ip": "203.0.113.10", "reason": "恶意刷号", "notify_email": ""}`
- `DELETE /api/admin/blacklist/ip` 或 `POST /api/admin/blacklist/ip/remove`：JSON `{"ip": "203.0.113.10"}`
- `POST /api/admin/blacklist/email`：JSON `{"email": "bad@example.com", "reason": "恶意注销重注", "send_email": false}`
- `DELETE /api/admin/blacklist/email` 或 `POST /api/admin/blacklist/email/remove`：JSON `{"email": "bad@example.com"}`

### 白名单与宽松「一人一号」防御（白名单优先级高于黑名单，随时可移入/移出）
系统以宽松阈值保障正常用户免受误封（可通过环境变量调整）：
- 30 分钟内 ≤ 4 个不同 `/24`(IPv4) 或 `/48`(IPv6) 网络段正常，第 5 个自动封禁（`IP_JUMP_BAN_DISTINCT_BUCKETS`）
- 24 小时内 ≤ 7 个不同网络段正常，第 8 个自动封禁（`IP_DAILY_BAN_DISTINCT_BUCKETS`）
- 24 小时内 ≤ 4 台不同设备（忽略软件/浏览器版本号）正常，第 5 台自动封禁（`DEVICE_SHARE_BAN_DISTINCT`）

```bash
# 查看白名单
python3 server/manage_pro.py list-whitelist

# 拉入 / 拉出 IP、邮箱、用户白名单（立即生效，无需重启）
python3 server/manage_pro.py whitelist-ip --ip 203.0.113.10 --note "校园网出口"
python3 server/manage_pro.py unwhitelist-ip --ip 203.0.113.10
python3 server/manage_pro.py whitelist-email --email friend@example.com --note "核实本人"
python3 server/manage_pro.py unwhitelist-email --email friend@example.com
python3 server/manage_pro.py whitelist-user --user 12345678 --note "多设备学习"
python3 server/manage_pro.py unwhitelist-user --user 12345678
```

- `GET /api/admin/whitelist?limit=100`
- `POST /api/admin/whitelist/ip` / `DELETE /api/admin/whitelist/ip` / `POST /api/admin/whitelist/ip/remove`
- `POST /api/admin/whitelist/email` / `DELETE /api/admin/whitelist/email` / `POST /api/admin/whitelist/email/remove`
- `POST /api/admin/whitelist/user` / `DELETE /api/admin/whitelist/user` / `POST /api/admin/whitelist/user/remove`

---

## 附：Premium 会员套餐与选择模式热配置

多套餐卡片支持在不发版、不重启后端的情况下实时切换「**仅展示不选择**」（默认 `display_only`）与「**可点击选择**」（`selectable`），并可配置选中后的主按钮动作（`redeem` / `contact` / `url`）。配置默认位于 `server/data/pro_plans.json`（部署时自动保留）。

### CLI（`server/manage_pro.py`）
```bash
# 查看当前线上生效套餐与选择模式
python3 server/manage_pro.py show-plans
python3 server/manage_pro.py list-plan-presets

# 仅展示不选择（默认：无单选圆圈、不可点击、弹窗汇总全部套餐）
python3 server/manage_pro.py set-plans --display-only

# 开启可点击选择，并设置主按钮动作：
# 1) redeem：带入兑换弹窗（显示「当前选择：…」）
python3 server/manage_pro.py set-plans --preset monthly_yearly --selectable --selection-action redeem
# 2) contact：主按钮打开联系开发者面板并置顶可一键复制的所选方案（下方保留兑换码入口）
python3 server/manage_pro.py set-plans --selectable --selection-action contact
# 3) url：主按钮打开 HTTPS 链接（优先读取套餐级 action_url，其次全局 selection_action_url）
python3 server/manage_pro.py set-plans --selectable --selection-action url --action-url "https://pay.opencelst.cv"
python3 server/manage_pro.py upsert-plan --id yearly --action-url "https://pay.opencelst.cv/yearly"

# 自定义副标题与主按钮文案（支持 {plan} / {price} / {validity}，传空字符串恢复默认）
python3 server/manage_pro.py set-plans --plans-subtitle "选择适合你的会员方案" --cta-label "联系开通 {plan} ({price})"

# 恢复默认方案与仅展示模式
python3 server/manage_pro.py reset-plans
```

### 管理 API（需 `PRO_PLANS_ADMIN_TOKEN` / `ACCOUNT_ADMIN_TOKEN` / `ANNOUNCEMENT_ADMIN_TOKEN` / `ADMIN_TOKEN`，请求头 `X-Admin-Token`）
- `GET /api/pro/plans`：公开读取（`no-store` 不缓存）
- `GET /api/admin/pro/plans`：查看完整配置与内置预设
- `PUT` / `POST /api/admin/pro/plans`：更新配置（支持 `selection_mode`、`selectable` 布尔简写、`selection_action`、`selection_action_url`、`plans_subtitle`、`cta_label`、`upsert_plan`、`delete_plan_id`、`preset`）
- `DELETE /api/admin/pro/plans`：移除覆盖文件并恢复默认配置

---

## CI 全绿自动部署（GitHub Actions -> VPS）

推送 `main` 后，只有前 7 个构建/测试/发布 Job **全部绿灯**，第 8 个 Job `8. Auto-Deploy to VPS (App + API + Sites)` 才会自动执行：
1. 同步最新版 `OpenCELST-Web-Bundle` 到 `app.opencelst.cv` 站点根目录（带防缓存戳与 `version.json` 校验）。
2. 在 VPS 后端仓库执行 `git fetch origin main && git reset --hard origin/main`（保留 `server/.env`、`.venv`、`data/`、`generated_papers/`），按 `requirements.txt` 哈希增量更新依赖，重启 `opencelst-api` 并等待 `/health` 返回 `status: ok`。
3. 同步双域名架构站点：`landing/index.html` → `opencelst.cv`、`landing/download.html` → `opencelst.cv/download`、`landing/changelog/index.html` → `opencelst.cv/changelog`、`landing/license/index.html` → `opencelst.cv/license`；`landing/login/index.html`、`landing/signup/index.html`、`landing/issue/index.html` → `app.opencelst.cv/{login,signup,issue}`；旧子域名自动 301 重定向至新路径。
4. 自动幂等配置 Nginx/Caddy 防缓存响应头（对 `index.html`、`flutter_service_worker.js`、`flutter_bootstrap.js`、`flutter.js`、`version.json`、`manifest.json`、`papers/index.json` 设置 `no-store, no-cache, must-revalidate`，对 `main.dart.js` 设置 `no-cache, must-revalidate`），校验失败自动回滚。
5. 若配置了 `CF_API_TOKEN` + `CF_ZONE_ID`，自动刷新 Cloudflare 边缘缓存；最后对全部线上入口做 HTTP 200 / `build_number` / `Cache-Control` 实测校验。

### 一次性开启步骤

1. 在 VPS 上运行一键初始化脚本（自动生成部署密钥、加入 `authorized_keys` 并立即应用防缓存响应头）：
   ```bash
   sudo bash server/setup_autodeploy.sh
   ```
2. 按脚本输出把密钥填入 GitHub 仓库 **Settings → Secrets and variables → Actions**：

| Secret 名 | 必填 | 说明 |
|---|---|---|
| `VPS_HOST` | ✅ | VPS 公网 IP 或域名 |
| `VPS_SSH_KEY` | ✅ | `setup_autodeploy.sh` 生成的 Ed25519 私钥全文 |
| `OPENCELST_RESOURCES_TOKEN` | ✅ | 私有资源仓库 `Yuan0-o/OpenCELST-resources` 只读 Token（Contents: Read-only），供 CI 7 个 Job 拉取外部资源 |
| `VPS_USER` | 可选 | SSH 用户名（默认 `root`） |
| `VPS_PORT` | 可选 | SSH 端口（默认 `22`） |
| `VPS_SSH_KNOWN_HOSTS` | 可选 | `ssh-keyscan` 固定主机指纹（推荐） |
| `VPS_APP_REPO_DIR` | 可选 | 后端 git 仓库路径（默认自动从 systemd `WorkingDirectory` 探测） |
| `VPS_API_SERVICE` | 可选 | systemd 服务名（默认 `opencelst-api`） |
| `VPS_APP_WEB_ROOT` / `VPS_LANDING_ROOT` / `VPS_DOWNLOAD_ROOT` / `VPS_ISSUE_ROOT` / `VPS_CHANGELOG_ROOT` / `VPS_LICENSE_ROOT` | 可选 | 各站点根目录（默认自动从 Nginx/Caddy 配置探测） |
| `CF_API_TOKEN` / `CF_ZONE_ID` | 可选 | 自动清理 Cloudflare 边缘缓存（需 `Zone.Cache Purge` 权限） |
| `FEEDBACK_GH_TOKEN` / `GH_WEBHOOK_SECRET` / `FEEDBACK_REPO` | 可选 | 自动安全同步到 VPS `server/.env`（分别写入 `GH_TOKEN` / `GH_WEBHOOK_SECRET` / `FEEDBACK_REPO`，不会覆盖已有 `FEEDBACK_KEY_PEPPER`） |

### 在线题库迁移保护、备份与回滚

- **日常代码部署默认不执行破坏性重置**：`server/deploy_remote.sh` 默认 `ALLOW_DESTRUCTIVE_BANK_RESET=0`，即使不存在 `.online_bank_reset_v3.json`，普通部署也不会清空旧题库或自定义资源，仅执行增量校准与同步。
- **独立生成并校验完整快照（本地数据 + R2 `exercises/`）**，备份清单 `backup_manifest.json` 会记录所有文件的 SHA-256，并显式盘点自定义/非托管资源（`custom_r2_keys` / `custom_local_files` / `custom_catalog_ids`）：
  ```bash
  server/.venv/bin/python3 tools/purge_r2_exercises.py \
    --backup-only \
    --backup-dir server/data/backups/manual-$(date -u +%Y%m%dT%H%M%SZ) \
    --data-dir server/data \
    --generated-dir server/generated_papers
  ```
- **显式执行受保护的题库重置迁移（先备份、失败自动回滚、快照保留）**：
  传入 `--allow-bank-reset` 或设置环境变量 `ALLOW_DESTRUCTIVE_BANK_RESET=1`（可选 `ONLINE_BANK_BACKUP_DIR` 指定备份目录）。脚本会先创建并校验 `backup_manifest.json`（备份失败立即中止、零删除）；清理、重建 80 个 ZIP 或 80 题完整性校验任一步骤失败时，自动调用 `--restore-from` 回滚本地与 R2 资源；迁移成功后仍保留快照目录以便核对或找回自定义资源。
- **手动从快照恢复**：
  ```bash
  server/.venv/bin/python3 tools/purge_r2_exercises.py \
    --restore-from server/data/backups/<backup-dir> \
    --data-dir server/data \
    --generated-dir server/generated_papers
  ```
  （恢复前会严格校验所有文件大小与 SHA-256，校验失败直接中止而不改动线上数据；如需保留迁移后新增的额外文件，可附加 `--keep-extra-on-restore`。）

---

## 发件人邮件头像（BIMI / DMARC / SPF / Gmail）配置清单

`https://opencelst.cv/mail/bimi-logo.svg` 与 `https://opencelst.cv/mail/support-avatar.png` 已随站点部署，但要在各邮箱客户端准确显示发件人 LOGO，需在 **Cloudflare DNS** 完成以下三项修复：

1. **合并重复的 SPF 记录（消除 RFC 7208 PermError）**：
   目前 `opencelst.cv` 存在两条 `v=spf1` TXT 记录，请删掉多余一条，只保留唯一一条：
   `v=spf1 include:_spf.mx.cloudflare.net include:spf.mailjet.com ~all`
2. **升级 DMARC 策略（BIMI 强制前置条件，当前 `p=none` 会拦截所有客户端拉取 LOGO）**：
   将 `_dmarc.opencelst.cv` TXT 改为：
   `v=DMARC1; p=quarantine; pct=100; rua=mailto:rua@dmarc.brevo.com`
3. **添加 BIMI DNS 记录**：
   新增 TXT 记录 `default._bimi.opencelst.cv`：
   `v=BIMI1; l=https://opencelst.cv/mail/bimi-logo.svg;`
4. **Gmail 免费头像方案**（Gmail 对 BIMI 要求付费 VMC 证书，不读取自声明 BIMI 或 Gravatar）：
   使用 `support@opencelst.cv` 选择 **「使用我现有的电子邮件地址」** 注册一个免费 Google 账号，并将头像上传为 `https://opencelst.cv/mail/support-avatar.png`（512×512 PNG）。
5. **QQ 邮箱 / 网易邮箱**：两者不支持 BIMI，需在腾讯企业邮/QQ 邮箱开放平台或网易邮箱大师提交品牌头像认证。Gravatar（`support@opencelst.cv`）已生效。
