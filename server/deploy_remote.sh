#!/usr/bin/env bash
set -euo pipefail

# Remote VPS deployment script invoked by GitHub Actions after CI is green.
# Performs:
#   A. Backend repo git pull + conditional pip install + service restart + /health check
#   B. Auto-discover webroots & sync Web bundle + landing/download/issue/changelog
#   C. Apply idempotent no-cache headers for Nginx/Caddy & reload

BUNDLE_DIR=""
BUILD_NUMBER=""
SECRETS_FILE=""
BOOTSTRAP_VAULT_FILE=""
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
    --secrets-file)
      SECRETS_FILE="$2"
      shift 2
      ;;
    --bootstrap-vault)
      BOOTSTRAP_VAULT_FILE="$2"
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

  mkdir -p "$REPO_DIR/server/assets"
  if [ -s "$BUNDLE_DIR/server/assets/partA_bgm_default.mp3" ]; then
    install -m 0644 "$BUNDLE_DIR/server/assets/partA_bgm_default.mp3" "$REPO_DIR/server/assets/partA_bgm_default.mp3"
    echo "Synced server/assets/partA_bgm_default.mp3 from deploy bundle."
  elif [ -f "$REPO_DIR/tools/fetch_resources.py" ]; then
    RES_TOKEN="${OPENCELST_RESOURCES_TOKEN:-}"
    if [ -z "$RES_TOKEN" ] && [ -f "$REPO_DIR/server/.env" ]; then
      RES_TOKEN="$(sed -n 's/^[[:space:]]*OPENCELST_RESOURCES_TOKEN[[:space:]]*=[[:space:]]*//p' "$REPO_DIR/server/.env" | tail -n1 | sed 's/[[:space:]]*$//; s/^"\(.*\)"$/\1/; s/^'\''\(.*\)'\''$/\1/')"
    fi
    OPENCELST_RESOURCES_TOKEN="$RES_TOKEN" python3 "$REPO_DIR/tools/fetch_resources.py" --root "$REPO_DIR" --groups server
  fi
  if [ ! -s "$REPO_DIR/server/assets/partA_bgm_default.mp3" ]; then
    echo "ERROR: Missing $REPO_DIR/server/assets/partA_bgm_default.mp3" >&2
    exit 1
  fi

  if [ -s "$BUNDLE_DIR/server/opencelst_native.abi3.so" ]; then
    install -m 0755 "$BUNDLE_DIR/server/opencelst_native.abi3.so" "$REPO_DIR/server/opencelst_native.abi3.so"
    PY_CHECK_BIN="$REPO_DIR/server/.venv/bin/python3"
    if [ ! -x "$PY_CHECK_BIN" ]; then
      PY_CHECK_BIN="python3"
    fi
    if "$PY_CHECK_BIN" -c "import sys; sys.path.insert(0, '$REPO_DIR'); from server import rust_accel; assert rust_accel.HAS_RUST_NATIVE; print('[rust native OK]', rust_accel.rust_health_info())"; then
      echo "Installed verified server/opencelst_native.abi3.so"
    else
      echo "WARN: server/opencelst_native.abi3.so failed to load on this host; falling back to pure Python" >&2
      rm -f "$REPO_DIR/server/opencelst_native.abi3.so"
    fi
  fi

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

  HAS_FEEDBACK_GH_TOKEN=0
  VAULT_TARGET="/etc/opencelst/secrets.env"
  if [ -n "$BOOTSTRAP_VAULT_FILE" ] && [ -s "$BOOTSTRAP_VAULT_FILE" ]; then
    echo "Bootstrapping unified VPS secret vault at ${VAULT_TARGET} (values redacted) ..."
    PY_VAULT_BIN="$REPO_DIR/server/.venv/bin/python3"
    if [ ! -x "$PY_VAULT_BIN" ]; then
      PY_VAULT_BIN="python3"
    fi
    VAULT_SUMMARY="$(cd "$REPO_DIR" && run_priv "$PY_VAULT_BIN" -m server.secret_vault \
      --reorganize \
      --target "$VAULT_TARGET" \
      --legacy-env "$REPO_DIR/server/.env" \
      --bootstrap-file "$BOOTSTRAP_VAULT_FILE")"
    echo "Vault reorganize summary: ${VAULT_SUMMARY}"
    SVC_USER="$(systemctl show -p User --value "$API_SERVICE" 2>/dev/null || true)"
    if [ -n "$SVC_USER" ] && [ "$SVC_USER" != "root" ]; then
      run_priv chown -R "${SVC_USER}" /etc/opencelst
    fi
    run_priv chmod 700 /etc/opencelst
    run_priv chmod 600 "$VAULT_TARGET"
    if echo "$VAULT_SUMMARY" | grep -q '"vault_key_configured": true'; then
      echo "Vault key configured at ${VAULT_TARGET}."
    else
      echo "ERROR: Vault master key missing or too short after bootstrap!" >&2
      exit 1
    fi
    if run_priv grep -q '^GH_TOKEN=.' "$VAULT_TARGET" 2>/dev/null; then
      HAS_FEEDBACK_GH_TOKEN=1
    fi
  elif [ -n "$SECRETS_FILE" ] && [ -s "$SECRETS_FILE" ]; then
    echo "Syncing deploy-managed feedback env keys into server/.env (values redacted) ..."
    SYNC_OUT="$(run_priv python3 - "$REPO_DIR/server/.env" "$REPO_DIR/server/.env.example" "$SECRETS_FILE" <<'PY'
import os, re, secrets, sys
from pathlib import Path

env_path = Path(sys.argv[1])
example_path = Path(sys.argv[2])
secrets_path = Path(sys.argv[3])

incoming = {}
for raw in secrets_path.read_text(encoding="utf-8").splitlines():
    line = raw.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    incoming[k.strip()] = v.strip()

if env_path.exists():
    lines = env_path.read_text(encoding="utf-8").splitlines()
elif example_path.exists():
    lines = example_path.read_text(encoding="utf-8").splitlines()
else:
    lines = []

existing = {}
for line in lines:
    m = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$", line)
    if m:
        existing[m.group(1)] = m.group(2).strip().strip('"').strip("'")

updates = {}
has_fb_tok = False
if incoming.get("FEEDBACK_GH_TOKEN"):
    updates["GH_TOKEN"] = incoming["FEEDBACK_GH_TOKEN"]
    has_fb_tok = True
if incoming.get("GH_WEBHOOK_SECRET"):
    updates["GH_WEBHOOK_SECRET"] = incoming["GH_WEBHOOK_SECRET"]
if incoming.get("FEEDBACK_REPO"):
    updates["FEEDBACK_REPO"] = incoming["FEEDBACK_REPO"]
elif not existing.get("FEEDBACK_REPO"):
    updates["FEEDBACK_REPO"] = "Yuan0-o/OpenCELST-feedback"
if not existing.get("FEEDBACK_KEY_PEPPER"):
    updates["FEEDBACK_KEY_PEPPER"] = secrets.token_urlsafe(32)
if not existing.get("AUTH_SECRET"):
    updates["AUTH_SECRET"] = secrets.token_urlsafe(32)
if not existing.get("AUTH_COOKIE_DOMAIN"):
    updates["AUTH_COOKIE_DOMAIN"] = ".opencelst.cv"
if not existing.get("MAIL_FROM"):
    updates["MAIL_FROM"] = "OpenCELST Support <support@opencelst.cv>"
for opt_key in ("RESEND_API_KEY", "BREVO_API_KEY", "MAILJET_API_KEY", "MAILJET_API_SECRET", "TURNSTILE_SITE_KEY", "TURNSTILE_SECRET"):
    if incoming.get(opt_key):
        updates[opt_key] = incoming[opt_key]

out_lines = []
seen = set()
for line in lines:
    m = re.match(r"^(\s*(?:export\s+)?)([A-Za-z_][A-Za-z0-9_]*)(\s*=.*)$", line)
    if m and m.group(2) in updates:
        key = m.group(2)
        if key not in seen:
            out_lines.append(f"{key}={updates[key]}")
            seen.add(key)
    else:
        out_lines.append(line)

for key, val in updates.items():
    if key not in seen:
        out_lines.append(f"{key}={val}")

env_path.parent.mkdir(parents=True, exist_ok=True)
tmp = env_path.with_suffix(".env.tmp")
fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as fh:
    fh.write("\n".join(out_lines).rstrip("\n") + "\n")
os.chmod(tmp, 0o600)
os.replace(tmp, env_path)

print("KEYS=" + ",".join(sorted(updates.keys())))
print("HAS_FEEDBACK_GH_TOKEN=" + ("1" if has_fb_tok else "0"))
PY
)"
    echo "$(echo "$SYNC_OUT" | grep '^KEYS=' || true)"
    if echo "$SYNC_OUT" | grep -q '^HAS_FEEDBACK_GH_TOKEN=1$'; then
      HAS_FEEDBACK_GH_TOKEN=1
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

  if [ -n "$BOOTSTRAP_VAULT_FILE" ] && [ -s "$BOOTSTRAP_VAULT_FILE" ]; then
    echo "Verifying unified secret vault is active on /health ..."
    echo "$BODY" | head -n -1 | python3 -c '
import json, sys
data = json.load(sys.stdin)
sv = data.get("secret_vault") or {}
assert sv.get("enabled") is True, f"secret_vault not enabled: {sv!r}"
providers = data.get("providers") or []
assert any("spark" in str(p).lower() for p in providers), f"spark provider missing: {providers!r}"
en = sv.get("enabled")
oidc = sv.get("oidc_required")
print(f"[vault health OK] enabled={en} oidc_required={oidc} providers={providers}")
'
    if [ -f "$REPO_DIR/server/.env" ]; then
      run_priv rm -f "$REPO_DIR/server/.env"
      echo "Removed legacy $REPO_DIR/server/.env after verified migration to /etc/opencelst/secrets.env."
    fi
  fi

  echo "Verifying local /api/auth/captcha (light & dark) returns 200 with valid PNG ..."
  python3 - <<'PY'
import base64, json, urllib.request

png_magic = b"\x89PNG\r\n\x1a\n"
for theme in ("light", "dark"):
    url = "http://127.0.0.1:8000/api/auth/captcha?theme=" + theme
    with urllib.request.urlopen(url, timeout=5) as resp:
        assert resp.status == 200, "captcha %s status=%s" % (theme, resp.status)
        data = json.loads(resp.read().decode("utf-8"))
    assert data.get("ok") is True, "captcha %s ok!=True" % theme
    assert str(data.get("captcha_token") or "").strip(), "captcha %s empty token" % theme
    assert data.get("length") == 4, "captcha %s length=%r" % (theme, data.get("length"))
    data_url = str(data.get("image_data_url") or "")
    assert data_url.startswith("data:image/png;base64,"), "captcha %s bad image_data_url" % theme
    raw_png = base64.b64decode(str(data.get("image_b64") or ""))
    assert raw_png[:8] == png_magic, "captcha %s invalid PNG magic" % theme
print("[captcha local OK] light & dark returned 200 with valid PNG")
PY

  if [ "$HAS_FEEDBACK_GH_TOKEN" -eq 1 ]; then
    echo "Waiting for community feedback sync readiness & pending sweep ..."
    FB_READY=0
    FB_STATUS=""
    for i in $(seq 1 20); do
      FB_STATUS="$(python3 - <<'PY'
import json, urllib.request
try:
    with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=6) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    comm = data.get("community") or {}
    ready = bool(comm.get("feedback_sync_ready"))
    pending = int(comm.get("feedback_pending_count", -1))
    print(json.dumps({"ready": ready, "pending": pending, "webhook": bool(comm.get("feedback_webhook_configured")), "auth": bool(comm.get("feedback_auth_configured"))}))
except Exception as e:
    print(json.dumps({"ready": False, "pending": -1, "err": type(e).__name__}))
PY
)"
      if echo "$FB_STATUS" | grep -q '"ready": true' && echo "$FB_STATUS" | grep -q '"pending": 0'; then
        FB_READY=1
        echo "Feedback sync ready & pending drained (attempt $i): $FB_STATUS"
        break
      fi
      sleep 1
    done
    if [ "$FB_READY" -ne 1 ]; then
      echo "Last community feedback status: $FB_STATUS"
      if ! echo "$FB_STATUS" | grep -q '"ready": true'; then
        echo "ERROR: community.feedback_sync_ready did not become true within 20s" >&2
        exit 1
      fi
      echo "WARN: feedback_sync_ready=true but pending count not yet 0; continuing to live verification."
    fi
  fi
else
  echo "ERROR: Could not locate OpenCELST backend git repo (set VPS_APP_REPO_DIR)." >&2
  exit 1
fi

echo "=== [B] Discover webroots & sync Web bundle + static sites ==="
umask 022
CACHE_TOOL="$BUNDLE_DIR/server/configure_web_cache_headers.py"
eval "$(python3 "$CACHE_TOOL" --discover-roots)"

echo "Resolved webroots:"
echo "  app.opencelst.cv       -> ${APP_WEB_ROOT:-<not found>}"
echo "  opencelst.cv           -> ${LANDING_ROOT:-<not found>}"
echo "  [legacy] download      -> ${DOWNLOAD_ROOT:-<not found>}"
echo "  [legacy] issue         -> ${ISSUE_ROOT:-<not found>}"
echo "  [legacy] changelog     -> ${CHANGELOG_ROOT:-<not found>}"
echo "  [legacy] license       -> ${LICENSE_ROOT:-<not found>}"
echo "  [legacy] login         -> ${LOGIN_ROOT:-<not found>}"
echo "  [legacy] signup        -> ${SIGNUP_ROOT:-<not found>}"

if [ -z "${APP_WEB_ROOT:-}" ]; then
  echo "ERROR: Could not discover webroot for app.opencelst.cv (set VPS_APP_WEB_ROOT)." >&2
  exit 1
fi
if [ -z "${LANDING_ROOT:-}" ]; then
  echo "WARN: Could not discover webroot for opencelst.cv (set VPS_LANDING_ROOT)." >&2
fi

# Stage app subpaths (/login, /signup, /issue) into $BUNDLE_DIR/web/ before rsync --delete
for sub in login signup issue; do
  src_page="$BUNDLE_DIR/landing/${sub}/index.html"
  if [ -f "$src_page" ]; then
    mkdir -p "$BUNDLE_DIR/web/${sub}"
    install -m 0644 "$src_page" "$BUNDLE_DIR/web/${sub}/index.html"
    echo "Staged app.opencelst.cv/${sub} into web bundle."
  else
    echo "WARN: Missing source file $src_page for app.opencelst.cv/${sub}"
  fi
done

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
  run_priv install -d -m 0755 "$target_dir"
  run_priv chmod 0755 "$target_dir"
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

sync_legacy_redirect() {
  local target_dir="$1"
  local dest_url="$2"
  local label="$3"
  if [ -z "$target_dir" ]; then
    return 0
  fi
  if [ "$target_dir" = "${LANDING_ROOT:-}" ] || [ "$target_dir" = "${APP_WEB_ROOT:-}" ]; then
    echo "WARN: Skipping legacy redirect stub for ${label} (shares canonical root ${target_dir})"
    return 0
  fi
  run_priv install -d -m 0755 "$target_dir"
  run_priv chmod 0755 "$target_dir"
  local tmp_file="${target_dir}/.index.html.tmp.$$"
  run_priv python3 - "$tmp_file" "$dest_url" <<'PY'
import html, json, sys
from pathlib import Path
out = Path(sys.argv[1])
dest = sys.argv[2]
esc_url = html.escape(dest, quote=True)
js_url = json.dumps(dest)
out.write_text(
    "<!DOCTYPE html>\n"
    '<html lang="zh-CN">\n<head>\n<meta charset="UTF-8">\n'
    f'<meta http-equiv="refresh" content="0;url={esc_url}">\n'
    f'<link rel="canonical" href="{esc_url}">\n'
    "<title>Redirecting…</title>\n"
    f"<script>location.replace({js_url}+location.search+location.hash);</script>\n"
    "</head>\n"
    f'<body><p>已迁移至 <a href="{esc_url}">{esc_url}</a></p></body>\n</html>\n',
    encoding="utf-8",
)
PY
  run_priv chmod 0644 "$tmp_file"
  run_priv mv -f "$tmp_file" "${target_dir}/index.html"
  echo "Wrote legacy redirect stub ${label} -> ${dest_url}"
}

if [ -n "${LANDING_ROOT:-}" ]; then
  sync_static_page "$BUNDLE_DIR/landing/index.html" "${LANDING_ROOT}" "opencelst.cv"
  sync_static_page "$BUNDLE_DIR/landing/download.html" "${LANDING_ROOT}/download" "opencelst.cv/download"
  sync_static_page "$BUNDLE_DIR/landing/changelog/index.html" "${LANDING_ROOT}/changelog" "opencelst.cv/changelog"
  sync_static_page "$BUNDLE_DIR/landing/license/index.html" "${LANDING_ROOT}/license" "opencelst.cv/license"
  if [ -d "$BUNDLE_DIR/landing/mail" ]; then
    run_priv install -d -m 0755 "${LANDING_ROOT}/mail"
    for mail_asset in "$BUNDLE_DIR/landing/mail"/*; do
      [ -f "$mail_asset" ] || continue
      mail_name="$(basename "$mail_asset")"
      tmp_mail="${LANDING_ROOT}/mail/.${mail_name}.tmp.$$"
      run_priv install -m 0644 "$mail_asset" "$tmp_mail"
      run_priv mv -f "$tmp_mail" "${LANDING_ROOT}/mail/${mail_name}"
    done
    echo "Synced opencelst.cv/mail -> ${LANDING_ROOT}/mail/"
  fi
  run_priv chmod -R a+rX "${LANDING_ROOT}"
  grep -q "MIT License" "${LANDING_ROOT}/license/index.html" || {
    echo "ERROR: ${LANDING_ROOT}/license/index.html missing 'MIT License'" >&2
    exit 1
  }
fi

sync_legacy_redirect "${DOWNLOAD_ROOT:-}" "https://opencelst.cv/download" "download.opencelst.cv"
sync_legacy_redirect "${CHANGELOG_ROOT:-}" "https://opencelst.cv/changelog" "changelog.opencelst.cv"
sync_legacy_redirect "${LICENSE_ROOT:-}" "https://opencelst.cv/license" "license.opencelst.cv"
sync_legacy_redirect "${ISSUE_ROOT:-}" "https://app.opencelst.cv/issue" "issue.opencelst.cv"
sync_legacy_redirect "${LOGIN_ROOT:-}" "https://app.opencelst.cv/login" "login.opencelst.cv"
sync_legacy_redirect "${SIGNUP_ROOT:-}" "https://app.opencelst.cv/signup" "signup.opencelst.cv"

echo "=== [B2] Sync 48-paper 720p media pack -> /var/www/opencelst-media ==="
MEDIA_RELEASE_TAG="media-2016-2026"
MEDIA_ASSET="opencelst-papers-media-2016-2026.tar.gz"
MEDIA_RELEASE_SHA256="2556ae0dbf1fa6f99aa4b4415268081c35e4e4a33700cb2c7721770667758744"
MEDIA_ROOT="${VPS_MEDIA_ROOT:-/var/www/opencelst-media}"
MEDIA_STAMP="${MEDIA_ROOT}/.media-release.sha256"

if [ "$(cat "$MEDIA_STAMP" 2>/dev/null || true)" = "$MEDIA_RELEASE_SHA256" ] \
  && [ -f "$MEDIA_ROOT/papers/2026-A/partA.mp4" ] \
  && [ -f "$MEDIA_ROOT/papers/2018-E/partA.mp4" ]; then
  echo "Media pack already synced (${MEDIA_RELEASE_TAG}, sha256=${MEDIA_RELEASE_SHA256:0:12}...); skipping download."
else
  MEDIA_URL="https://github.com/Yuan0-o/OpenCELST/releases/download/${MEDIA_RELEASE_TAG}/${MEDIA_ASSET}"
  MEDIA_TMP_TAR="$(mktemp /tmp/opencelst-media-XXXXXX.tar.gz)"
  MEDIA_STAGE_DIR="$(mktemp -d /tmp/opencelst-media-stage-XXXXXX)"
  cleanup_media_tmp() { rm -rf "$MEDIA_TMP_TAR" "$MEDIA_STAGE_DIR" 2>/dev/null || true; }
  trap cleanup_media_tmp EXIT
  echo "Downloading ${MEDIA_URL} ..."
  curl -fsSL --retry 3 --retry-delay 5 -o "$MEDIA_TMP_TAR" "$MEDIA_URL"
  ACTUAL_MEDIA_SHA="$(sha256sum "$MEDIA_TMP_TAR" | awk '{print $1}')"
  if [ "$ACTUAL_MEDIA_SHA" != "$MEDIA_RELEASE_SHA256" ]; then
    echo "ERROR: Media pack SHA-256 mismatch: expected ${MEDIA_RELEASE_SHA256}, got ${ACTUAL_MEDIA_SHA}" >&2
    exit 1
  fi
  tar -xzf "$MEDIA_TMP_TAR" -C "$MEDIA_STAGE_DIR"
  if [ ! -f "$MEDIA_STAGE_DIR/papers/2026-A/partA.mp4" ] || [ ! -f "$MEDIA_STAGE_DIR/papers/2018-E/partA.mp4" ]; then
    echo "ERROR: Extracted media pack missing expected papers/2026-A/partA.mp4 or papers/2018-E/partA.mp4" >&2
    exit 1
  fi
  run_priv mkdir -p "$MEDIA_ROOT"
  if command -v rsync >/dev/null 2>&1; then
    run_priv rsync -a --delete --delay-updates "$MEDIA_STAGE_DIR/" "$MEDIA_ROOT/"
  else
    run_priv rm -rf "$MEDIA_ROOT/papers" "$MEDIA_ROOT/media_manifest.json"
    run_priv cp -a "$MEDIA_STAGE_DIR/." "$MEDIA_ROOT/"
  fi
  run_priv chmod -R a+rX "$MEDIA_ROOT"
  printf '%s\n' "$MEDIA_RELEASE_SHA256" | run_priv tee "$MEDIA_STAMP" >/dev/null
  cleanup_media_tmp
  trap - EXIT
  echo "Media pack synced to ${MEDIA_ROOT} (${MEDIA_RELEASE_TAG})."
fi

echo "=== [C] Configure & reload no-cache headers ==="
run_priv python3 "$CACHE_TOOL" --apply

if [ -n "${LANDING_ROOT:-}" ]; then
  echo "=== [C2] Landing subpath diagnostics ==="
  ls -ld "${LANDING_ROOT}" "${LANDING_ROOT}/download" "${LANDING_ROOT}/download/index.html" 2>&1 || true
  grep -nE "^\s*(server_name|root|location|include|deny|allow|try_files|autoindex)" /etc/nginx/sites-enabled/*landing* /etc/nginx/sites-available/*landing* /etc/nginx/snippets/opencelst-nocache-static.conf 2>/dev/null || true
fi

echo "=== Deploy Complete ==="
echo "  commit:       ${DEPLOYED_SHA}"
echo "  build_number: ${BUILD_NUMBER}"
echo "  api_service:  ${API_SERVICE} (healthy)"
echo "  app_web_root: ${APP_WEB_ROOT}"
