# 美国洛杉矶 Linux 服务器一键部署 `api.opencelst.cv` 保姆教程

部署好这个超轻量服务后，你在 OpenCELST 网页 / APK / EXE 首页点 **「AI 一键生成新卷」**，15~25 秒就能直接得到一套**带 11 段真人级英音男女双人配音**的全新广东高考模拟卷！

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

按你手头有的 Key 至少填 1 项（**洛杉矶直连 Google Gemini 速度最快**，支持多填自动容灾切换）：
- `GEMINI_API_KEY=...`（强烈推荐）
- 或 `LLM_BASE_URL=...` + `LLM_API_KEY=...` + `LLM_MODEL=...`（DeepSeek / 智谱 GLM-4-Flash 等）
- 或 `SPARK_API_PASSWORD=...`（讯飞星火 Lite 免费）
- （可选）`ACCESS_TOKEN=你自己设一个口令`（防外人白刷你的出卷接口）

保存退出后重启服务：

```bash
sudo systemctl restart opencelst-api
```

---

## 第 4 步：验证 & 接进 OpenCELST

1. 浏览器打开 **`https://api.opencelst.cv/health`**，看到类似下面内容就彻底成功了：
   ```json
   {"status":"ok","providers":["gemini (gemini-2.5-flash)"],"ffmpeg":true,"generated_papers":0,"auth_required":false}
   ```
2. 接入前端（二选一）：
   - **立刻体验**：打开 OpenCELST 首页 → 点 **「AI 一键生成新卷」** → 点左下角 **「AI 配置」** → 填 `https://api.opencelst.cv`（有口令一并填）保存！
   - **永久内嵌给三端**：进 GitHub 仓库 **Settings → Secrets → Actions**，新增 `AI_API_BASE_URL` = `https://api.opencelst.cv`（以及可选 `AI_API_TOKEN`、`GEMINI_API_KEY`），重跑一次 Actions，网页 / APK / EXE 全部开箱即用！
