#!/usr/bin/env bash
set -euo pipefail

# One-time VPS bootstrap helper for OpenCELST GitHub Actions auto-deploy.
# Usage: sudo bash server/setup_autodeploy.sh

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
KEY_PATH="/root/.ssh/opencelst_deploy_ed25519"
AUTH_KEYS="/root/.ssh/authorized_keys"

if [ "${EUID:-$(id -u)}" -ne 0 ]; then
  echo "Please run as root (e.g. sudo bash server/setup_autodeploy.sh)" >&2
  exit 1
fi

echo "=== 1/4 Ensuring deploy SSH keypair ==="
mkdir -p /root/.ssh
chmod 700 /root/.ssh
if [ ! -f "$KEY_PATH" ]; then
  ssh-keygen -t ed25519 -N "" -C "opencelst-ci-autodeploy" -f "$KEY_PATH"
  echo "Generated new Ed25519 key: $KEY_PATH"
else
  echo "Using existing Ed25519 key: $KEY_PATH"
fi

touch "$AUTH_KEYS"
chmod 600 "$AUTH_KEYS"
PUB_KEY="$(cat "${KEY_PATH}.pub")"
if ! grep -Fqx "$PUB_KEY" "$AUTH_KEYS"; then
  printf '%s\n' "$PUB_KEY" >> "$AUTH_KEYS"
  echo "Added deploy public key to $AUTH_KEYS"
else
  echo "Deploy public key already present in $AUTH_KEYS"
fi

echo "=== 2/4 Applying no-cache headers immediately ==="
python3 "$APP_DIR/server/configure_web_cache_headers.py" --apply

echo "=== 3/4 Discovered webroots ==="
python3 "$APP_DIR/server/configure_web_cache_headers.py" --discover-roots

PUBLIC_IP="$(curl -4 -s --max-time 5 https://ifconfig.me 2>/dev/null || echo '<YOUR_VPS_IP>')"
SSH_PORT="$(sshd -T 2>/dev/null | awk '/^port /{print $2; exit}' || echo '22')"
KNOWN_HOSTS="$(ssh-keyscan -p "${SSH_PORT:-22}" -t ed25519 127.0.0.1 2>/dev/null | sed "s/^127\.0\.0\.1/${PUBLIC_IP}/" || true)"

echo ""
echo "=== 4/4 Add these GitHub Repository Secrets (Settings -> Secrets and variables -> Actions) ==="
echo "  VPS_HOST:        ${PUBLIC_IP}"
echo "  VPS_USER:        root"
echo "  VPS_PORT:        ${SSH_PORT:-22}"
echo "  VPS_APP_REPO_DIR: ${APP_DIR}"
echo ""
echo "  VPS_SSH_KEY (copy entire block below):"
echo "  ------------------------------------------------------------"
cat "$KEY_PATH"
echo "  ------------------------------------------------------------"
if [ -n "$KNOWN_HOSTS" ]; then
  echo ""
  echo "  VPS_SSH_KNOWN_HOSTS (optional, recommended):"
  echo "  ${KNOWN_HOSTS}"
fi
echo ""
echo "  Optional Cloudflare cache purge secrets:"
echo "  CF_API_TOKEN:    <Cloudflare API Token with Zone.Cache Purge>"
echo "  CF_ZONE_ID:      <opencelst.cv Zone ID>"
echo ""
echo "Done! Re-run or push to main to trigger automatic CI/CD deployment."
