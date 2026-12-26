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
- （可选）`COVERR_API_KEY=...`（**首选**，免费 Demo 档 50 次/小时，下载后自动回传 `stats/downloads`）
- （可选）`PEXELS_API_KEY=...`（备选空镜库）
- （可选）`PIXABAY_API_KEY=...`（备选空镜库；三者都不填时自动走免 Key 的 Wikimedia Commons 高清实景图动态推拉兜底）
- （可选）`FISH_AUDIO_API_KEY=...`（填入后自动用仓库内置的 `server/assets/partA_voice_ref.mp3` 克隆参考视频同款旁白声线；不填自动用 `edge-tts en-US-AndrewNeural` 温暖美式男声）
- （可选）`PARTA_BGM_ENABLED=1`（默认开启轻柔钢琴背景音乐，设 `0` 可关闭）
- （可选）`ACCESS_TOKEN=你自己设一个口令`（防外人白刷你的出卷接口）

### Part A 纪录片视频合成（声音克隆 + 空镜 + 钢琴轻音乐）

`server/part_a_video.py` 已集成全自动 Part A `58~62 秒` H.264 视频合成，按需在 `server/.env` 中追加：

- **声音克隆（跨卷声音 100% 统一）**：
  - `FISH_AUDIO_API_KEY=...`（已从你上传的参考视频提取纯净男声样本到 `server/assets/partA_voice_ref.mp3`，填入 Key 即可直接复刻声线；留空则自动使用免费微软纪录片男声 `en-US-AndrewNeural`）
  - 或自定义兼容接口：`VOICE_CLONE_API_URL` / `VOICE_CLONE_API_KEY`
- **免费无版权横屏空镜（优先级：Coverr > Pexels > Pixabay > Wikimedia 兜底）**：
  - `COVERR_API_KEY=...`（**首选**，免费 Demo 档 50 次/小时，自动带 `Authorization: Bearer` 请求 `GET /videos?urls=true`，下载完成后自动 `PATCH /videos/<id>/stats/downloads`）
  - 可选备选：`PEXELS_API_KEY=...` / `PIXABAY_API_KEY=...`
  - **全部留空也能直接跑**：自动走免 Key 的 Wikimedia Commons 横屏高清实景图 + 平滑 Ken Burns 运镜，绝不报错。
- **轻柔钢琴 BGM**：默认开启（`PARTA_BGM_ENABLED=1`），使用自带无版权钢琴和弦轨 `server/assets/partA_bgm_default.mp3` 以 `-24dB` 轻柔垫底。

保存退出后重启服务：

```bash
sudo systemctl restart opencelst-api
```

### 可选增强：Part A 纪录片视频 + 声音克隆 + 免费空镜

系统已内置参考视频提取的 19 秒男声干声样本 `server/assets/partA_voice_ref.mp3` 与免版权轻柔钢琴 BGM `server/assets/partA_bgm_default.mp3`，在 `server/.env` 中按需补充以下项即可自动合成 58~62 秒同步字幕 H.264 视频（`GET /videos/{paper_id}_partA.mp4`）：

- **声音克隆（跨卷音色 100% 一致）**：填入 `FISH_AUDIO_API_KEY=...`（默认自动使用 `partA_voice_ref.mp3`）；不填时自动使用 `edge-tts` 美式温暖纪录片男声 `en-US-AndrewNeural`。
- **高清实景空镜**：首选填入 `COVERR_API_KEY=...`（免费 Demo 档 50 次/小时，下载后自动上报 `stats/downloads`）；备选 `PEXELS_API_KEY` / `PIXABAY_API_KEY`；都不填时自动走免 Key 的 Wikimedia Commons 高清实景图平滑运镜兜底。

---

## 第 4 步：验证 & 接进 OpenCELST

1. 浏览器打开 **`https://api.opencelst.cv/health`**，看到类似下面内容就彻底成功了：
   ```json
   {"status":"ok","providers":["gemini (gemini-2.5-flash)"],"ffmpeg":true,"generated_papers":0,"auth_required":false}
   ```
2. 接入前端（永久内嵌给三端，用户开箱即用）：
   - 进 GitHub 仓库 **Settings → Secrets → Actions**，新增 `AI_API_BASE_URL` = `https://api.opencelst.cv`（以及可选 `AI_API_TOKEN`、`GEMINI_API_KEY`），重跑一次 Actions，网页 / APK / EXE 全部自动启用带 Part A 纪录片视频与双人英音的 AI 出卷！
