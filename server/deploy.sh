#!/usr/bin/env bash
set -euo pipefail

# OpenCELST 洛杉矶 Linux VPS 一键部署脚本（支持 Ubuntu/Debian 与 CentOS/Rocky/Alma）
# 用法：sudo bash server/deploy.sh [你的API域名，默认 api.opencelst.cv]

API_DOMAIN="${1:-api.opencelst.cv}"
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SERVER_DIR="$APP_DIR/server"
VENV_DIR="$SERVER_DIR/.venv"
SERVICE_NAME="opencelst-api"

echo "=== 1/5 安装系统依赖 (python3, ffmpeg, caddy) ==="
if command -v apt-get >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -y
  apt-get install -y python3 python3-venv python3-pip ffmpeg curl debian-keyring debian-archive-keyring apt-transport-https gnupg
  if ! command -v caddy >/dev/null 2>&1; then
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
    apt-get update -y
    apt-get install -y caddy
  fi
elif command -v dnf >/dev/null 2>&1; then
  dnf install -y python3 python3-pip ffmpeg curl
  dnf install -y 'dnf-command(copr)' && dnf copr enable -y @caddy/caddy && dnf install -y caddy || true
elif command -v yum >/dev/null 2>&1; then
  yum install -y python3 python3-pip ffmpeg curl || true
else
  echo "请手动确认已安装 python3、ffmpeg 与 caddy"
fi

echo "=== 2/5 创建 Python 虚拟环境并安装依赖 ==="
python3 -m venv "$VENV_DIR"
"$VENV_DIR/bin/pip" install --upgrade pip
"$VENV_DIR/bin/pip" install -r "$SERVER_DIR/requirements.txt"

echo "=== 3/5 初始化 .env ==="
if [ -f "$APP_DIR/tools/fetch_resources.py" ]; then
  RES_TOKEN="${OPENCELST_RESOURCES_TOKEN:-}"
  if [ -z "$RES_TOKEN" ] && [ -f "$SERVER_DIR/.env" ]; then
    RES_TOKEN="$(sed -n 's/^[[:space:]]*OPENCELST_RESOURCES_TOKEN[[:space:]]*=[[:space:]]*//p' "$SERVER_DIR/.env" | tail -n1 | sed 's/[[:space:]]*$//; s/^"\(.*\)"$/\1/; s/^'\''\(.*\)'\''$/\1/')"
  fi
  OPENCELST_RESOURCES_TOKEN="$RES_TOKEN" python3 "$APP_DIR/tools/fetch_resources.py" --root "$APP_DIR" --groups server
fi
if [ ! -f "$SERVER_DIR/.env" ]; then
  cp "$SERVER_DIR/.env.example" "$SERVER_DIR/.env"
  echo ">>> 已生成 $SERVER_DIR/.env，请稍后填入 GEMINI_API_KEY 或 LLM_API_KEY / SPARK_API_KEY！"
fi

echo "=== 4/5 注册 systemd 常驻服务 ($SERVICE_NAME) ==="
cat > "/etc/systemd/system/${SERVICE_NAME}.service" <<EOF
[Unit]
Description=OpenCELST AI Paper Generator API
After=network.target

[Service]
Type=simple
WorkingDirectory=$APP_DIR
EnvironmentFile=-$SERVER_DIR/.env
Environment=MALLOC_ARENA_MAX=2
Environment=PYTHONMALLOC=malloc
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=ONLINE_FEED_ENABLED=0
Environment=VPS_LIGHTWEIGHT_TTS=1
Environment=VPS_LOCAL_RELEASE_MIRROR=0
MemoryHigh=380M
ExecStart=$VENV_DIR/bin/uvicorn server.app:app --host 127.0.0.1 --port 8000 --limit-concurrency 64 --timeout-keep-alive 15
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now "$SERVICE_NAME"

echo "=== 5/5 配置 Caddy 自动 HTTPS 反向代理 ($API_DOMAIN -> 127.0.0.1:8000) ==="
if command -v caddy >/dev/null 2>&1; then
  cat > /etc/caddy/Caddyfile <<EOF
$API_DOMAIN {
    encode gzip
    reverse_proxy 127.0.0.1:8000
}
EOF
  systemctl enable --now caddy
  systemctl reload caddy || systemctl restart caddy
fi

echo ""
echo "部署完成！"
echo "下一步："
echo "  1. 编辑 $SERVER_DIR/.env 填入至少一个大模型 Key（推荐 GEMINI_API_KEY）"
echo "  2. 重启服务：sudo systemctl restart $SERVICE_NAME"
echo "  3. 浏览器打开验证：https://$API_DOMAIN/health"
