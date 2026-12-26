#!/usr/bin/env bash
set -euo pipefail

# Remote VPS deployment script invoked by GitHub Actions after CI is green.
# Performs:
#   A. Backend repo git pull + conditional pip install + service restart + /health check
#   B. Auto-discover webroots & sync Web bundle + landing/download/issue/changelog
#   C. Apply idempotent no-cache headers for Nginx/Caddy & reload

BUNDLE_DIR=""
BUILD_NUMBER=""
API_SERVICE="${VPS_API_SERVICE:-opencelst-api}"

while [ $# -gt 0 ]; do
  case "$1" in
    --bundle-dir)
      BUNDLE_DIR="$2"
      shift 2
      ;;
    --build-number)
      BUILD_NUMBER="$2"
      shift 2
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

if [ -z "$BUNDLE_DIR" ] || [ ! -d "$BUNDLE_DIR" ]; then
  echo "ERROR: Valid --bundle-dir is required (got '$BUNDLE_DIR')" >&2
  exit 1
fi
if [ -z "$BUILD_NUMBER" ]; then
  echo "ERROR: --build-number is required" >&2
  exit 1
fi

run_priv() {
  if [ "${EUID:-$(id -u)}" -eq 0 ]; then
    "$@"
  else
    sudo -n "$@"
  fi
}

echo "=== [A] Backend git pull & restart (${API_SERVICE}) ==="
REPO_DIR="${VPS_APP_REPO_DIR:-}"
if [ -z "$REPO_DIR" ] && command -v systemctl >/dev/null 2>&1; then
  WD="$(systemctl show -p WorkingDirectory --value "$API_SERVICE" 2>/dev/null || true)"
  if [ -n "$WD" ] && [ -d "$WD/.git" ]; then
    REPO_DIR="$WD"
  fi
fi
if [ -z "$REPO_DIR" ]; then
  for candidate in /root/OpenCELST /opt/OpenCELST /srv/OpenCELST "$HOME/OpenCELST"; do
    if [ -d "$candidate/.git" ]; then
      REPO_DIR="$candidate"
      break
    fi
  done
fi

DEPLOYED_SHA="unknown"
if [ -n "$REPO_DIR" ] && [ -d "$REPO_DIR/.git" ]; then
  echo "Updating backend repo at $REPO_DIR ..."
  # Preserve gitignored files (server/.env, server/.venv/, server/data/, server/generated_papers/)
  git -C "$REPO_DIR" fetch origin main
  git -C "$REPO_DIR" reset --hard origin/main
  DEPLOYED_SHA="$(git -C "$REPO_DIR" rev-parse --short HEAD)"

  REQ_FILE="$REPO_DIR/server/requirements.txt"
  VENV_DIR="$REPO_DIR/server/.venv"
  REQ_STAMP="$VENV_DIR/.requirements.sha256"
  if [ -f "$REQ_FILE" ] && [ -x "$VENV_DIR/bin/pip" ]; then
    NEW_HASH="$(sha256sum "$REQ_FILE" | awk '{print $1}')"
    OLD_HASH="$(cat "$REQ_STAMP" 2>/dev/null || true)"
    if [ "$NEW_HASH" != "$OLD_HASH" ]; then
      echo "requirements.txt changed; updating Python venv packages ..."
      "$VENV_DIR/bin/pip" install --quiet -r "$REQ_FILE"
      printf '%s\n' "$NEW_HASH" > "$REQ_STAMP"
    else
      echo "requirements.txt unchanged; skipping pip install."
    fi
  fi

  if command -v systemctl >/dev/null 2>&1; then
    run_priv systemctl restart "$API_SERVICE"
  else
    echo "WARN: systemctl not found; skipping restart of $API_SERVICE"
  fi

  HEALTH_OK=0
  for i in $(seq 1 20); do
    BODY="$(curl -sS --max-time 3 -w '\n%{http_code}' http://127.0.0.1:8000/health 2>/dev/null || true)"
    CODE="$(echo "$BODY" | tail -n1)"
    if [ "$CODE" = "200" ] && echo "$BODY" | grep -q '"status":"ok"'; then
      HEALTH_OK=1
      echo "Backend health OK (attempt $i): $(echo "$BODY" | head -n -1)"
      break
    fi
    sleep 1
  done
  if [ "$HEALTH_OK" -ne 1 ]; then
    echo "ERROR: Backend /health did not return status=ok within 20s" >&2
    exit 1
  fi
else
  echo "ERROR: Could not locate OpenCELST backend git repo (set VPS_APP_REPO_DIR)." >&2
  exit 1
fi

echo "=== [B] Discover webroots & sync Web bundle + static sites ==="
CACHE_TOOL="$BUNDLE_DIR/server/configure_web_cache_headers.py"
eval "$(python3 "$CACHE_TOOL" --discover-roots)"

echo "Resolved webroots:"
echo "  app.opencelst.cv       -> ${APP_WEB_ROOT:-<not found>}"
echo "  opencelst.cv           -> ${LANDING_ROOT:-<not found>}"
echo "  download.opencelst.cv  -> ${DOWNLOAD_ROOT:-<not found>}"
echo "  issue.opencelst.cv     -> ${ISSUE_ROOT:-<not found>}"
echo "  changelog.opencelst.cv -> ${CHANGELOG_ROOT:-<not found>}"

if [ -z "${APP_WEB_ROOT:-}" ]; then
  echo "ERROR: Could not discover webroot for app.opencelst.cv (set VPS_APP_WEB_ROOT)." >&2
  exit 1
fi

run_priv mkdir -p "$APP_WEB_ROOT"
if command -v rsync >/dev/null 2>&1; then
  run_priv rsync -a --delete --delay-updates "$BUNDLE_DIR/web/" "$APP_WEB_ROOT/"
else
  APP_PARENT="$(dirname "$APP_WEB_ROOT")"
  STAGE_DIR="$(mktemp -d "${APP_PARENT}/.opencelst-web-stage-XXXXXX")"
  OLD_DIR="${APP_PARENT}/.opencelst-web-old-$$"
  cleanup_stage() { rm -rf "$STAGE_DIR" 2>/dev/null || true; }
  trap cleanup_stage EXIT
  run_priv cp -a "$BUNDLE_DIR/web/." "$STAGE_DIR/"
  run_priv chmod -R a+rX "$STAGE_DIR"
  run_priv rm -rf "$OLD_DIR"
  run_priv mv "$APP_WEB_ROOT" "$OLD_DIR"
  run_priv mv "$STAGE_DIR" "$APP_WEB_ROOT"
  run_priv rm -rf "$OLD_DIR"
  trap - EXIT
fi
run_priv chmod -R a+rX "$APP_WEB_ROOT"

python3 - "$APP_WEB_ROOT/version.json" "$BUILD_NUMBER" <<'PY'
import json, sys
from pathlib import Path
ver_path = Path(sys.argv[1])
expected = str(sys.argv[2])
data = json.loads(ver_path.read_text(encoding="utf-8"))
actual = str(data.get("build_number", ""))
if actual != expected:
    raise SystemExit(f"version.json build_number mismatch: expected {expected}, got {actual}")
print(f"Verified app version.json build_number={actual}")
PY

sync_static_page() {
  local src="$1"
  local target_dir="$2"
  local label="$3"
  if [ -z "$target_dir" ]; then
    echo "WARN: Skipping ${label} (webroot not discovered)"
    return 0
  fi
  if [ ! -f "$src" ]; then
    echo "WARN: Missing source file $src for ${label}"
    return 0
  fi
  run_priv mkdir -p "$target_dir"
  local tmp_file="${target_dir}/.index.html.tmp.$$"
  run_priv install -m 0644 "$src" "$tmp_file"
  run_priv mv -f "$tmp_file" "${target_dir}/index.html"
  if [ -f "$BUNDLE_DIR/landing/_headers" ]; then
    local tmp_hdr="${target_dir}/._headers.tmp.$$"
    run_priv install -m 0644 "$BUNDLE_DIR/landing/_headers" "$tmp_hdr"
    run_priv mv -f "$tmp_hdr" "${target_dir}/_headers"
  fi
  echo "Synced ${label} -> ${target_dir}/index.html"
}

sync_static_page "$BUNDLE_DIR/landing/index.html" "${LANDING_ROOT:-}" "opencelst.cv"
sync_static_page "$BUNDLE_DIR/landing/download.html" "${DOWNLOAD_ROOT:-}" "download.opencelst.cv"
sync_static_page "$BUNDLE_DIR/landing/issue/index.html" "${ISSUE_ROOT:-}" "issue.opencelst.cv"
sync_static_page "$BUNDLE_DIR/landing/changelog/index.html" "${CHANGELOG_ROOT:-}" "changelog.opencelst.cv"

echo "=== [C] Configure & reload no-cache headers ==="
run_priv python3 "$CACHE_TOOL" --apply

echo "=== [D] Verify local origin no-cache headers ==="
for path in /index.html /flutter_service_worker.js; do
  HDRS="$(curl -skS --max-time 5 --resolve app.opencelst.cv:443:127.0.0.1 -D - -o /dev/null "https://app.opencelst.cv${path}" 2>/dev/null || true)"
  STATUS="$(printf '%s\n' "$HDRS" | awk 'toupper($1) ~ /^HTTP\// {code=$2} END {print code}')"
  if [ "$STATUS" != "200" ]; then
    HDRS="$(curl -sS --max-time 5 -H "Host: app.opencelst.cv" -D - -o /dev/null "http://127.0.0.1${path}" 2>/dev/null || true)"
    STATUS="$(printf '%s\n' "$HDRS" | awk 'toupper($1) ~ /^HTTP\// {code=$2} END {print code}')"
  fi
  if [ "$STATUS" = "200" ]; then
    CC_LINE="$(printf '%s\n' "$HDRS" | tr -d '\r' | grep -i '^cache-control:' | tail -n1 || true)"
    if ! printf '%s\n' "$CC_LINE" | grep -iqE 'no-cache|no-store'; then
      echo "ERROR: Local origin missing no-cache/no-store for ${path}" >&2
      printf '%s\n' "$HDRS" >&2
      exit 1
    fi
    echo "Origin no-cache OK: ${path} (${CC_LINE})"
  else
    echo "NOTICE: Local origin probe for ${path} did not return HTTP 200 (status='${STATUS:-none}'); skipping local header check."
  fi
done

echo "=== Deploy Complete ==="
echo "  commit:       ${DEPLOYED_SHA}"
echo "  build_number: ${BUILD_NUMBER}"
echo "  api_service:  ${API_SERVICE} (healthy)"
echo "  app_web_root: ${APP_WEB_ROOT}"
