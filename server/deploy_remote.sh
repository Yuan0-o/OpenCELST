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
ALLOW_DESTRUCTIVE_BANK_RESET="${ALLOW_DESTRUCTIVE_BANK_RESET:-0}"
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
    --allow-bank-reset)
      ALLOW_DESTRUCTIVE_BANK_RESET=1
      shift 1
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
if not existing.get("MAIL_FROM") or existing.get("MAIL_FROM") == "OpenCELST Support <support@opencelst.cv>":
    updates["MAIL_FROM"] = "OpenCELST <noreply@opencelst.cv>"
for opt_key in (
    "RESEND_API_KEY",
    "BREVO_API_KEY",
    "SMTP2GO_API_KEY",
    "MAILJET_API_KEY",
    "MAILJET_API_SECRET",
    "MAIL_PROVIDER_ORDER",
    "MAIL_ROUTING_MODE",
    "TURNSTILE_SITE_KEY",
    "TURNSTILE_SECRET",
    "R2_ACCOUNT_ID",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "R2_BUCKET",
    "R2_PUBLIC_BASE_URL",
    "R2_RELEASE_ACCOUNT_ID",
    "R2_RELEASE_ACCESS_KEY_ID",
    "R2_RELEASE_SECRET_ACCESS_KEY",
    "R2_RELEASE_BUCKET",
    "R2_RELEASE_PUBLIC_BASE_URL",
    "VIMEO_ACCESS_TOKEN",
    "VIMEO_CLIENT_ID",
    "VIMEO_CLIENT_SECRET",
    "EUROPEANA_API_KEY",
    "PARTA_VIDEO_PROVIDER_ORDER",
):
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
    DROPIN_DIR="/etc/systemd/system/${API_SERVICE}.service.d"
    DROPIN_FILE="${DROPIN_DIR}/10-low-memory.conf"
    run_priv mkdir -p "$DROPIN_DIR"
    TMP_DROPIN="$(mktemp)"
    cat > "$TMP_DROPIN" <<'MEMEOF'
[Service]
Environment=MALLOC_ARENA_MAX=2
Environment=PYTHONMALLOC=malloc
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=ONLINE_FEED_ENABLED=0
Environment=VPS_LIGHTWEIGHT_TTS=1
Environment=VPS_LOCAL_RELEASE_MIRROR=0
MemoryHigh=380M
MEMEOF
    if ! run_priv cmp -s "$TMP_DROPIN" "$DROPIN_FILE" 2>/dev/null; then
      run_priv install -m 0644 "$TMP_DROPIN" "$DROPIN_FILE"
      run_priv systemctl daemon-reload || true
    fi
    rm -f "$TMP_DROPIN"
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

  echo "Verifying local /api/announcement returns 200 with no-store header ..."
  python3 - <<'PY'
import json, urllib.request

with urllib.request.urlopen("http://127.0.0.1:8000/api/announcement", timeout=5) as resp:
    assert resp.status == 200, "announcement status=%s" % resp.status
    cc = (resp.headers.get("Cache-Control") or "").lower()
    assert "no-store" in cc, "announcement missing no-store Cache-Control: %r" % cc
    data = json.loads(resp.read().decode("utf-8"))
assert data.get("ok") is True, "announcement ok!=True: %r" % data
assert "announcement" in data, "announcement key missing: %r" % data
print("[announcement local OK] active=%s" % bool(data.get("announcement")))
PY

  echo "Verifying local /api/pro/plans returns 200 with no-store header ..."
  python3 - <<'PY'
import json, urllib.request

with urllib.request.urlopen("http://127.0.0.1:8000/api/pro/plans", timeout=5) as resp:
    assert resp.status == 200, "pro/plans status=%s" % resp.status
    cc = (resp.headers.get("Cache-Control") or "").lower()
    assert "no-store" in cc, "pro/plans missing no-store Cache-Control: %r" % cc
    data = json.loads(resp.read().decode("utf-8"))
assert data.get("ok") is True, "pro/plans ok!=True: %r" % data
plans = data.get("plans")
assert isinstance(plans, list) and len(plans) >= 1, "pro/plans empty: %r" % data
print("[pro/plans local OK] plans=%d" % len(plans))
PY

  echo "Verifying local /api/network/cf-ips and /health cf_acceleration ..."
  python3 - <<'PY'
import json, urllib.request

with urllib.request.urlopen("http://127.0.0.1:8000/api/network/cf-ips", timeout=5) as resp:
    assert resp.status == 200, "cf-ips status=%s" % resp.status
    data = json.loads(resp.read().decode("utf-8"))
assert data.get("ok") is True, "cf-ips ok!=True: %r" % data
assert data.get("enabled") is True, "cf-ips enabled!=True: %r" % data
ips = data.get("ips") or []
assert isinstance(ips, list) and len(ips) >= 1, "cf-ips missing ips: %r" % data

with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=5) as resp:
    assert resp.status == 200, "health status=%s" % resp.status
    health_data = json.loads(resp.read().decode("utf-8"))
cf_info = health_data.get("cf_acceleration") or {}
assert cf_info.get("enabled") is True, "health cf_acceleration not enabled: %r" % cf_info
print("[cf-ips local OK] count=%d" % len(ips))
PY

  echo "Verifying local /health video resolvers (Vimeo + Europeana) ..."
  python3 - <<'PY'
import json, urllib.request

with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=5) as resp:
    assert resp.status == 200, "health status=%s" % resp.status
    data = json.loads(resp.read().decode("utf-8"))
resolvers = [str(p) for p in (data.get("video_resolvers") or [])]
assert "vimeo" in resolvers and "europeana" in resolvers, f"missing vimeo/europeana in video_resolvers: {resolvers!r}"

from pathlib import Path
has_vimeo_token = False
vimeo_keys = {"VIMEO_ACCESS_TOKEN", "VIMEO_TOKEN", "VIMEO_API_KEY", "VIMEO_ACCESS_TOKENS", "VIMEO_CLIENT_ID"}
for env_path in (Path("/etc/opencelst/secrets.env"), Path("server/.env")):
    if not env_path.is_file():
        continue
    try:
        for raw in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            key = k.strip().removeprefix("export ").strip()
            if (key in vimeo_keys or key.startswith("VIMEO_ACCESS_TOKEN_")) and v.strip().strip('"').strip("'"):
                has_vimeo_token = True
                break
    except OSError:
        continue
    if has_vimeo_token:
        break

stock_src = str(data.get("stock_video_source") or "")
if has_vimeo_token:
    assert "vimeo" in stock_src, f"VIMEO credentials present in env but vimeo missing from stock_video_source: {stock_src!r}"
print(f"[video resolvers local OK] resolvers={resolvers} vimeo_creds_present={has_vimeo_token} source={stock_src!r}")
PY

  echo "Verifying local /health mail priority routing ..."
  python3 - <<'PY'
import json, urllib.request

with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=5) as resp:
    assert resp.status == 200, "health status=%s" % resp.status
    data = json.loads(resp.read().decode("utf-8"))
auth_info = data.get("auth") or {}
mr = auth_info.get("mail_rotation") or {}
mode = mr.get("routing_mode")
active = mr.get("active_providers") or []
providers = auth_info.get("mail_providers") or []
primary = mr.get("primary_provider") or ""
assert mode == "priority", f"unexpected mail routing_mode: {mode!r}"
if "brevo" in active:
    assert providers and providers[0] == "brevo", f"mail_providers[0] != brevo: {providers!r}"
    assert primary == "brevo", f"primary_provider != brevo: {primary!r}"
if "smtp2go" in active:
    assert active[:3] == ["brevo", "resend", "smtp2go"], f"unexpected active order: {active!r}"
    assert providers[:3] == ["brevo", "resend", "smtp2go"], f"unexpected providers order: {providers!r}"
senders = mr.get("senders") or {}
assert senders.get("noreply") == "noreply@opencelst.cv", f"bad noreply sender: {senders!r}"
assert senders.get("hello") == "hello@opencelst.cv", f"bad hello sender: {senders!r}"
assert senders.get("support") == "support@opencelst.cv", f"bad support sender: {senders!r}"
assert senders.get("reply_to") == "support@opencelst.cv", f"bad reply_to: {senders!r}"
print(f"[mail priority OK] mode={mode} primary={primary} providers={providers} senders={senders}")
PY

  echo "Verifying local unauthenticated POST /api/generate-paper/jobs returns 401 ..."
  python3 - <<'PY'
import json, urllib.error, urllib.request

base_url = "http://127.0.0.1:8000"
unauth_req = urllib.request.Request(
    f"{base_url}/api/generate-paper/jobs",
    data=json.dumps({"difficulty": "standard", "section": "part_a"}).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST",
)
try:
    with urllib.request.urlopen(unauth_req, timeout=10) as r:
        raise AssertionError(f"Expected 401 from unauth generate-paper/jobs, got {r.status}")
except urllib.error.HTTPError as he:
    err_body = he.read().decode("utf-8", "replace")
    assert "get_current_user" not in err_body, f"Stale auth.get_current_user error: {err_body}"
    assert he.code == 401, f"Expected 401 from unauth generate-paper/jobs, got {he.code}: {err_body}"
print("[ai-gen unauth OK] POST /api/generate-paper/jobs returned 401")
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
    reason = str(comm.get("feedback_sync_reason") or "")
    print(json.dumps({"ready": ready, "pending": pending, "reason": reason, "webhook": bool(comm.get("feedback_webhook_configured")), "auth": bool(comm.get("feedback_auth_configured"))}))
except Exception as e:
    print(json.dumps({"ready": False, "pending": -1, "reason": type(e).__name__}))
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
        FB_REASON="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("reason",""))' "$FB_STATUS" 2>/dev/null || true)"
        case "$FB_REASON" in
          rate_limited|status=429|status=502|status=503|status=504|TimeoutException|ConnectError)
            echo "WARN: community.feedback_sync_ready=false due to transient GitHub status (${FB_REASON}); continuing deploy (privacy gate remains enforced)."
            ;;
          *)
            echo "ERROR: community.feedback_sync_ready did not become true within 20s (reason=${FB_REASON:-unknown})" >&2
            exit 1
            ;;
        esac
      else
        echo "WARN: feedback_sync_ready=true but pending count not yet 0; continuing to live verification."
      fi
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
echo "  exercise.opencelst.cv  -> ${EXERCISE_ROOT:-<not found>}"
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

# Sync exercise.opencelst.cv static site (served directly from VPS behind Cloudflare proxy)
if [ -f "$BUNDLE_DIR/landing/exercise/index.html" ]; then
  EX_ROOT="${VPS_EXERCISE_ROOT:-${EXERCISE_ROOT:-/var/www/opencelst-exercise}}"
  sync_static_page "$BUNDLE_DIR/landing/exercise/index.html" "$EX_ROOT" "exercise.opencelst.cv"
  run_priv chmod -R a+rX "$EX_ROOT"
fi

echo "=== [B2] Sync 48-paper 720p media pack -> /var/www/opencelst-media ==="
MEDIA_RELEASE_TAG="media-2016-2026"
MEDIA_ASSET="opencelst-papers-media-2016-2026.tar.gz"
MEDIA_RELEASE_SHA256="e62f16bcc5d69f6bad13fd0315efc7c13a101071d59a931fbd93223ca2750280"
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

echo "=== [B3] Sync GitHub Release installers (preview + latest) -> /var/www/opencelst-releases ==="
RELEASES_ROOT="${VPS_RELEASES_ROOT:-/var/www/opencelst-releases}"
B3_GH_TOKEN="${GH_TOKEN:-}"
if [ -z "$B3_GH_TOKEN" ] && [ -r /etc/opencelst/secrets.env ]; then
  B3_GH_TOKEN="$(run_priv python3 - <<'PY_TOK'
from pathlib import Path
p = Path("/etc/opencelst/secrets.env")
vals = {}
try:
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.strip()
        if k in ("GH_TOKEN", "GITHUB_TOKEN"):
            vals[k] = v.strip().strip('"').strip("'")
except Exception:
    pass
print(vals.get("GH_TOKEN") or vals.get("GITHUB_TOKEN") or "", end="")
PY_TOK
)"
fi
run_priv mkdir -p "$RELEASES_ROOT"
HAS_R2_RELEASE_CREDS="$(run_priv env REPO_DIR="$REPO_DIR" python3 - <<'PY_HAS_R2'
import os
from pathlib import Path

repo_dir = Path(os.environ.get("REPO_DIR", "/opt/opencelst"))
env = dict(os.environ)
for env_file in (Path("/etc/opencelst/secrets.env"), repo_dir / "server" / ".env"):
    if not env_file.is_file():
        continue
    for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.strip()
        if k.startswith("R2_") and not env.get(k):
            env[k] = v.strip().strip('"').strip("'")
has_r2 = bool(
    (env.get("R2_RELEASE_ACCOUNT_ID") or env.get("R2_ACCOUNT_ID"))
    and (env.get("R2_RELEASE_ACCESS_KEY_ID") or env.get("R2_ACCESS_KEY_ID"))
    and (env.get("R2_RELEASE_SECRET_ACCESS_KEY") or env.get("R2_SECRET_ACCESS_KEY"))
    and (env.get("R2_RELEASE_BUCKET") or env.get("R2_BUCKET"))
)
print("1" if has_r2 else "0", end="")
PY_HAS_R2
)"
if [ "$HAS_R2_RELEASE_CREDS" = "1" ] && [ "${VPS_LOCAL_RELEASE_MIRROR:-0}" != "1" ]; then
  echo "[releases] R2 mirror configured & VPS_LOCAL_RELEASE_MIRROR!=1; syncing straight to R2 without filling VPS disk ..."
  if [ -f "${REPO_DIR}/tools/mirror_release_to_r2.py" ]; then
    run_priv env REPO_DIR="$REPO_DIR" GH_TOKEN="${B3_GH_TOKEN:-}" python3 - <<'PY_R2_ONLY' || echo "[warn] R2 mirror sync skipped/partial"
import os, subprocess, sys
from pathlib import Path

repo_dir = Path(os.environ.get("REPO_DIR", "/opt/opencelst"))
env = dict(os.environ)
for env_file in (Path("/etc/opencelst/secrets.env"), repo_dir / "server" / ".env"):
    if not env_file.is_file():
        continue
    for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.strip()
        if k.startswith(("R2_", "CF_API_TOKEN", "CF_ZONE_ID", "GH_TOKEN")) and not env.get(k):
            env[k] = v.strip().strip('"').strip("'")
cmd = [
    sys.executable,
    str(repo_dir / "tools" / "mirror_release_to_r2.py"),
    "--sync-latest-both",
    "--prune-stale",
    "--purge-cf",
    "--optional",
]
res = subprocess.run(cmd, env=env, check=False)
if res.returncode != 0:
    print(f"[warn] R2 mirror sync exited with code {res.returncode}", flush=True)
PY_R2_ONLY
  fi
  run_priv find "$RELEASES_ROOT" -mindepth 1 -maxdepth 1 -type d -exec rm -rf {} + 2>/dev/null || true
else
  run_priv env RELEASES_ROOT="$RELEASES_ROOT" REPO_DIR="$REPO_DIR" GH_TOKEN="${B3_GH_TOKEN:-}" python3 - <<'PY' || echo "[warn] release mirror pre-sync skipped/partial (on-demand API mirror remains active)"
import hashlib, json, os, re, shutil, sys, urllib.request
from pathlib import Path

root = Path(os.environ.get("RELEASES_ROOT", "/var/www/opencelst-releases"))
repo_dir = Path(os.environ.get("REPO_DIR", "/opt/opencelst"))
repo = "Yuan0-o/OpenCELST"
token = (os.environ.get("GH_TOKEN") or "").strip()
ext_re = re.compile(r"\.(?:apk|ipa|exe|msi|dmg|AppImage|appimage)$")

core = None
if (repo_dir / "server" / "community_core.py").is_file():
    sys.path.insert(0, str(repo_dir))
    try:
        from server import community_core as core  # type: ignore
    except Exception:
        core = None

def _req(url):
    headers = {"User-Agent": "OpenCELST-VPS-Release-Sync/1.0", "Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return urllib.request.Request(url, headers=headers)

def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()

preview_tag_re = re.compile(r"(?:^|[-_.])(?:alpha|beta|rc|pre|preview|dev|canary|nightly|media)(?:[-_.\d]|$)", re.I)
preview_name_re = re.compile(r"(?:\bv?\d+\.\d+\.\d+-(?:alpha|beta|rc|pre|preview|dev)\b|预览版|\bpreview\b)", re.I)

def _has_native_asset(rel: dict) -> bool:
    if core is not None:
        return bool(core._has_native_asset(rel))
    return any(isinstance(a, dict) and ext_re.search(str(a.get("name") or "")) for a in (rel.get("assets") or []))

def _is_stable(rel: dict) -> bool:
    if core is not None:
        return bool(core.is_stable_release(rel))
    if not isinstance(rel, dict) or rel.get("draft") or rel.get("prerelease"):
        return False
    tag = str(rel.get("tag_name") or "").strip()
    name = str(rel.get("name") or "").strip()
    if tag and preview_tag_re.search(tag):
        return False
    if name and preview_name_re.search(name):
        return False
    return True

def _is_preview(rel: dict) -> bool:
    if core is not None:
        return bool(core.is_preview_release(rel))
    if not isinstance(rel, dict) or rel.get("draft") or not _has_native_asset(rel):
        return False
    tag = str(rel.get("tag_name") or "").strip()
    name = str(rel.get("name") or "").strip()
    return bool(rel.get("prerelease") or (tag and preview_tag_re.search(tag)) or (name and preview_name_re.search(name)))

def _fetch_channel_release(channel: str):
    if channel == "preview":
        try:
            with urllib.request.urlopen(_req(f"https://api.github.com/repos/{repo}/releases/tags/preview"), timeout=20) as r:
                cand = json.loads(r.read().decode("utf-8"))
                if _is_preview(cand):
                    return cand
        except Exception:
            pass
        with urllib.request.urlopen(_req(f"https://api.github.com/repos/{repo}/releases?per_page=30"), timeout=20) as r2:
            items = json.loads(r2.read().decode("utf-8"))
        if core is not None:
            picked = core.pick_latest_preview_release(items if isinstance(items, list) else [])
            if picked is not None:
                return dict(picked)
        for cand in items if isinstance(items, list) else []:
            if _is_preview(cand):
                return cand
        raise RuntimeError("no preview release found")
    try:
        with urllib.request.urlopen(_req(f"https://api.github.com/repos/{repo}/releases/latest"), timeout=20) as r:
            cand = json.loads(r.read().decode("utf-8"))
            if _is_stable(cand) and _has_native_asset(cand):
                return cand
    except Exception:
        pass
    with urllib.request.urlopen(_req(f"https://api.github.com/repos/{repo}/releases?per_page=30"), timeout=20) as r2:
        items = json.loads(r2.read().decode("utf-8"))
    if core is not None:
        picked = core.pick_latest_stable_release(items if isinstance(items, list) else [])
        if picked is not None:
            return dict(picked)
    for cand in items if isinstance(items, list) else []:
        if _is_stable(cand) and _has_native_asset(cand):
            return cand
    raise RuntimeError("no stable release found")

keep_tags = set()
channel_ok = {"preview": False, "stable": False}
channel_missing = {"preview": False, "stable": False}
for channel, fallback_tag in (("preview", "preview"), ("stable", "latest")):
    try:
        rel = _fetch_channel_release(channel)
    except Exception as exc:
        if "no preview release found" in str(exc).lower() or "no stable release found" in str(exc).lower():
            channel_missing[channel] = True
            print(f"[info] {channel} release absent on GitHub: {exc}", flush=True)
        else:
            print(f"[warn] fetch {channel} release failed: {exc}", flush=True)
        continue
    tag = str(rel.get("tag_name") or fallback_tag).strip()
    if not tag:
        continue
    tag_dir = root / tag
    tag_dir.mkdir(parents=True, exist_ok=True)
    keep_names = set()
    ok = True
    for asset in rel.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "").strip()
        url = str(asset.get("browser_download_url") or "").strip()
        if not name or not url.startswith("https://") or not ext_re.search(name):
            continue
        keep_names.add(name)
        dest = tag_dir / name
        digest = str(asset.get("digest") or "").strip()
        expected_sha = digest[7:].lower() if digest.lower().startswith("sha256:") else ""
        expected_size = int(asset.get("size") or 0)
        if dest.is_file() and (expected_size <= 0 or dest.stat().st_size == expected_size):
            if not expected_sha or _sha256_file(dest).lower() == expected_sha:
                print(f"[releases OK] {tag}/{name} up-to-date", flush=True)
                continue
        tmp = dest.with_suffix(dest.suffix + ".part")
        try:
            print(f"[releases sync] downloading {tag}/{name} ...", flush=True)
            h = hashlib.sha256()
            with urllib.request.urlopen(_req(url), timeout=180) as resp, tmp.open("wb") as fh:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    h.update(chunk)
                    fh.write(chunk)
            if expected_sha and h.hexdigest().lower() != expected_sha:
                raise RuntimeError(f"SHA-256 mismatch for {tag}/{name}")
            if tmp.stat().st_size <= 0:
                raise RuntimeError(f"empty download for {tag}/{name}")
            os.replace(tmp, dest)
            os.chmod(dest, 0o644)
            print(f"[releases synced] {tag}/{name} ({dest.stat().st_size} bytes)", flush=True)
        except Exception as exc:
            ok = False
            tmp.unlink(missing_ok=True)
            print(f"[warn] sync {tag}/{name} failed: {exc}", flush=True)
    if ok and keep_names:
        channel_ok[channel] = True
        keep_tags.add(tag)
        for existing in list(tag_dir.iterdir()):
            if existing.is_file() and existing.name not in keep_names:
                existing.unlink(missing_ok=True)
                print(f"[releases pruned file] removed stale {tag}/{existing.name}", flush=True)

if keep_tags and (channel_ok["preview"] or channel_missing["preview"]) and (channel_ok["stable"] or channel_missing["stable"]):
    for child in list(root.iterdir()):
        if child.is_dir() and child.name not in keep_tags:
            shutil.rmtree(child, ignore_errors=True)
            print(f"[releases pruned] removed old tag dir {child.name}", flush=True)
PY
run_priv chmod -R a+rX "$RELEASES_ROOT"

if [ -f "${REPO_DIR}/tools/mirror_release_to_r2.py" ]; then
  run_priv env REPO_DIR="$REPO_DIR" RELEASES_ROOT="$RELEASES_ROOT" GH_TOKEN="${B3_GH_TOKEN:-}" python3 - <<'PY_R2' || echo "[warn] optional R2 mirror sync skipped/partial"
import os, subprocess, sys
from pathlib import Path

repo_dir = Path(os.environ.get("REPO_DIR", "/opt/opencelst"))
env = dict(os.environ)
for env_file in (Path("/etc/opencelst/secrets.env"), repo_dir / "server" / ".env"):
    if not env_file.is_file():
        continue
    for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.strip()
        if k.startswith(("R2_", "CF_API_TOKEN", "CF_ZONE_ID", "GH_TOKEN")) and not env.get(k):
            env[k] = v.strip().strip('"').strip("'")

has_r2 = bool(
    (env.get("R2_RELEASE_ACCOUNT_ID") or env.get("R2_ACCOUNT_ID"))
    and (env.get("R2_RELEASE_ACCESS_KEY_ID") or env.get("R2_ACCESS_KEY_ID"))
    and (env.get("R2_RELEASE_SECRET_ACCESS_KEY") or env.get("R2_SECRET_ACCESS_KEY"))
    and (env.get("R2_RELEASE_BUCKET") or env.get("R2_BUCKET"))
)
if not has_r2:
    print("[r2 mirror] R2 credentials not configured on VPS; skipping R2 sync", flush=True)
    sys.exit(0)

cmd = [
    sys.executable,
    str(repo_dir / "tools" / "mirror_release_to_r2.py"),
    "--sync-latest-both",
    "--local-cache-dir",
    env.get("RELEASES_ROOT", "/var/www/opencelst-releases"),
    "--prune-stale",
    "--purge-cf",
    "--optional",
]
res = subprocess.run(cmd, env=env, check=False)
if res.returncode != 0:
    print(f"[warn] R2 mirror sync exited with code {res.returncode}", flush=True)
PY_R2
fi
fi

echo "=== [C] Configure & reload no-cache headers ==="
run_priv python3 "$CACHE_TOOL" --apply

echo "=== [C1] Ensure Nginx AI paper job routes are not throttled by opencelst_gen ==="
run_priv python3 - <<'PY_NGX_LIMIT'
import subprocess
from pathlib import Path

limit_conf = Path("/etc/nginx/conf.d/opencelst-limit.conf")
api_site = Path("/etc/nginx/sites-available/api.opencelst.cv")
changed = False

desired_limit = """map $http_cf_connecting_ip $opencelst_limit_key {
    default $http_cf_connecting_ip;
    ""      $binary_remote_addr;
}
limit_req_zone $opencelst_limit_key zone=opencelst_gen:10m rate=10r/m;
limit_req_zone $opencelst_limit_key zone=opencelst_jobs:10m rate=30r/s;
limit_req_status 429;
"""
if limit_conf.parent.is_dir() and (
    not limit_conf.is_file()
    or "zone=opencelst_jobs" not in limit_conf.read_text(encoding="utf-8", errors="ignore")
    or "rate=6r/m" in limit_conf.read_text(encoding="utf-8", errors="ignore")
):
    limit_conf.write_text(desired_limit, encoding="utf-8")
    changed = True
    print(f"[nginx-limit] Updated {limit_conf}")

if api_site.is_file():
    src = api_site.read_text(encoding="utf-8", errors="ignore")
    old_block = """    location /api/generate-paper {
        limit_req zone=opencelst_gen burst=3 nodelay;
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_connect_timeout 10s;
        proxy_send_timeout 300s;
        proxy_read_timeout 300s;
    }"""
    new_block = """    location = /api/generate-paper {
        limit_req zone=opencelst_gen burst=5 nodelay;
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_connect_timeout 10s;
        proxy_send_timeout 300s;
        proxy_read_timeout 300s;
    }
    location ^~ /api/generate-paper/jobs {
        limit_req zone=opencelst_jobs burst=60 nodelay;
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_connect_timeout 10s;
        proxy_send_timeout 300s;
        proxy_read_timeout 300s;
    }"""
    if old_block in src:
        api_site.write_text(src.replace(old_block, new_block, 1), encoding="utf-8")
        changed = True
        print(f"[nginx-limit] Split /api/generate-paper and /api/generate-paper/jobs in {api_site}")

if changed:
    subprocess.run(["nginx", "-t"], check=True)
    subprocess.run(["systemctl", "reload", "nginx"], check=True)
    print("[nginx-limit] Reloaded nginx")
else:
    print("[nginx-limit] Already up to date")
PY_NGX_LIMIT

if [ -n "${LANDING_ROOT:-}" ]; then
  echo "=== [C2] Landing subpath diagnostics ==="
  ls -ld "${LANDING_ROOT}" "${LANDING_ROOT}/download" "${LANDING_ROOT}/download/index.html" 2>&1 || true
  grep -nE "^\s*(server_name|root|location|include|deny|allow|try_files|autoindex)" /etc/nginx/sites-enabled/*landing* /etc/nginx/sites-available/*landing* /etc/nginx/snippets/opencelst-nocache-static.conf 2>/dev/null || true
fi

PY_AIGEN_BIN="$REPO_DIR/server/.venv/bin/python3"
if [ ! -x "$PY_AIGEN_BIN" ]; then
  PY_AIGEN_BIN="python3"
fi
AIGEN_SVC_USER="$(systemctl show -p User --value "$API_SERVICE" 2>/dev/null || true)"
run_as_api_user() {
  if [ -n "$AIGEN_SVC_USER" ] && [ "$AIGEN_SVC_USER" != "root" ] && [ "$(id -un 2>/dev/null || true)" != "$AIGEN_SVC_USER" ] && sudo -n -u "$AIGEN_SVC_USER" true 2>/dev/null; then
    sudo -n -u "$AIGEN_SVC_USER" "$@"
  else
    run_priv "$@"
  fi
}

echo "=== [D0] Seed & Verify Online Question Bank (20 full + 60 module ZIPs) ==="
(
  cd "${REPO_DIR}"
  mkdir -p "${REPO_DIR}/server/data/online_bank" "${REPO_DIR}/server/generated_papers"
  TARGET_OWNER="${AIGEN_SVC_USER:-${SVC_USER:-}}"
  if [ -n "${TARGET_OWNER}" ] && [ "${TARGET_OWNER}" != "root" ] && id "${TARGET_OWNER}" >/dev/null 2>&1; then
    run_priv chown -R "${TARGET_OWNER}:${TARGET_OWNER}" "${REPO_DIR}/server/data" "${REPO_DIR}/server/generated_papers" 2>/dev/null || true
  fi

  run_r2_rearrange_if_needed() {
    local REARRANGE_STAMP="${REPO_DIR}/server/data/.r2_partb_rearrange_v1.json"
    if [ ! -f "${REARRANGE_STAMP}" ] && [ -f "${REPO_DIR}/tools/rearrange_r2_papers.py" ]; then
      echo "[r2-rearrange] Running one-shot rearrangement of local + R2 exercise ZIPs to canonical Part B spec ..."
      run_priv env REPO_DIR="$REPO_DIR" PY_AIGEN_BIN="$PY_AIGEN_BIN" REARRANGE_STAMP="$REARRANGE_STAMP" python3 - <<'PY_RR'
import datetime as _dt, json, os, subprocess, sys
from pathlib import Path

repo_dir = Path(os.environ["REPO_DIR"])
py_bin = os.environ["PY_AIGEN_BIN"]
stamp_path = Path(os.environ["REARRANGE_STAMP"])
env = dict(os.environ)
for env_file in (Path("/etc/opencelst/secrets.env"), repo_dir / "server" / ".env"):
    if not env_file.is_file():
        continue
    for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.strip().removeprefix("export ").strip()
        if k in (
            "R2_ACCOUNT_ID",
            "R2_ACCESS_KEY_ID",
            "R2_SECRET_ACCESS_KEY",
            "R2_BUCKET",
            "R2_PUBLIC_BASE_URL",
            "CF_API_TOKEN",
            "CI_CF_API_TOKEN",
            "CF_ZONE_ID",
            "CI_CF_ZONE_ID",
        ) and not env.get(k):
            env[k] = v.strip().strip('"').strip("'")

cmd = [
    py_bin,
    str(repo_dir / "tools" / "rearrange_r2_papers.py"),
    "--apply",
    "--purge-cf",
    "--data-dir",
    str(repo_dir / "server" / "data"),
    "--generated-dir",
    str(repo_dir / "server" / "generated_papers"),
]
res = subprocess.run(cmd, env=env, check=False)
if res.returncode != 0:
    raise SystemExit(f"rearrange_r2_papers.py exited with code {res.returncode}")

payload = {
    "version": 1,
    "completed_at": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
}
stamp_path.parent.mkdir(parents=True, exist_ok=True)
tmp = stamp_path.with_suffix(".json.tmp")
tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
os.chmod(tmp, 0o644)
os.replace(tmp, stamp_path)
print(f"[r2-rearrange OK] {json.dumps(payload, ensure_ascii=False)}", flush=True)
PY_RR
      if [ -n "${TARGET_OWNER}" ] && [ "${TARGET_OWNER}" != "root" ] && id "${TARGET_OWNER}" >/dev/null 2>&1; then
        run_priv chown -R "${TARGET_OWNER}:${TARGET_OWNER}" "${REPO_DIR}/server/data" "${REPO_DIR}/server/generated_papers" 2>/dev/null || true
      fi
    fi
  }

  RESET_STAMP="${REPO_DIR}/server/data/.online_bank_reset_v3.json"
  if [ ! -f "${RESET_STAMP}" ] && [ "${ALLOW_DESTRUCTIVE_BANK_RESET}" = "1" ]; then
    BACKUP_DIR="${ONLINE_BANK_BACKUP_DIR:-${REPO_DIR}/server/data/backups/online-bank-reset-$(date -u +%Y%m%dT%H%M%SZ)}"
    mkdir -p "${REPO_DIR}/server/data/backups"
    if [ -n "${TARGET_OWNER}" ] && [ "${TARGET_OWNER}" != "root" ] && id "${TARGET_OWNER}" >/dev/null 2>&1; then
      run_priv chown -R "${TARGET_OWNER}:${TARGET_OWNER}" "${REPO_DIR}/server/data/backups" 2>/dev/null || true
    fi
    echo "[online-bank reset] Step 1/3: Creating verified snapshot of local data + R2 exercises/ at ${BACKUP_DIR} ..."
    run_as_api_user "${PY_AIGEN_BIN}" "${REPO_DIR}/tools/purge_r2_exercises.py" \
      --backup-only \
      --backup-dir "${BACKUP_DIR}" \
      --allow-unconfigured \
      --data-dir "${REPO_DIR}/server/data" \
      --generated-dir "${REPO_DIR}/server/generated_papers"
    test -s "${BACKUP_DIR}/backup_manifest.json"

    echo "[online-bank reset] Step 2/3: Running guarded purge of old exercises + rebuild of 80 latest-format ZIPs ..."
    if ! (
      run_as_api_user "${PY_AIGEN_BIN}" "${REPO_DIR}/tools/purge_r2_exercises.py" \
        --apply \
        --allow-unconfigured \
        --also-purge-local-online-data \
        --data-dir "${REPO_DIR}/server/data" \
        --generated-dir "${REPO_DIR}/server/generated_papers" \
      && run_as_api_user "${PY_AIGEN_BIN}" "${REPO_DIR}/tools/seed_online_bank.py" \
        --out-dir "${REPO_DIR}/server/data/online_bank" \
        --force \
        --concurrency 2 \
        --sync-catalog \
        --prune-local-after-r2 \
        --catalog-dir "${REPO_DIR}/server/data" \
      && run_as_api_user "${PY_AIGEN_BIN}" - "${REPO_DIR}/server/data" <<'PY_VERIFY_80'
import json, sys
from pathlib import Path

data_dir = Path(sys.argv[1])
expected_ids = set()
for i in range(1, 21):
    base = f"bank-{i:03d}"
    expected_ids.add(base)
    for sec in ("part_a", "part_b", "part_c"):
        expected_ids.add(f"{base}-{sec}")

for rel in ("online_bank/manifest.json", "exercise_catalog.json"):
    p = data_dir / rel
    assert p.is_file(), f"Missing {p}"
    raw = json.loads(p.read_text(encoding="utf-8"))
    ids = {str(x.get("id") or "") for x in (raw.get("items") or []) if isinstance(x, dict)}
    missing = sorted(expected_ids - ids)
    assert not missing, f"{rel} missing {len(missing)} bank IDs: {missing[:10]}"
print(f"[online-bank reset verify OK] all {len(expected_ids)} bank IDs present in manifest & catalog", flush=True)
PY_VERIFY_80
    ); then
      echo "[online-bank reset] ERROR: Purge/rebuild/verify failed! Rolling back from ${BACKUP_DIR} ..." >&2
      run_as_api_user "${PY_AIGEN_BIN}" "${REPO_DIR}/tools/purge_r2_exercises.py" \
        --restore-from "${BACKUP_DIR}" \
        --allow-unconfigured \
        --data-dir "${REPO_DIR}/server/data" \
        --generated-dir "${REPO_DIR}/server/generated_papers"
      exit 1
    fi

    echo "[online-bank reset] Step 3/3: Recording completion stamp (snapshot retained at ${BACKUP_DIR}) ..."
    run_as_api_user "${PY_AIGEN_BIN}" - "${RESET_STAMP}" "${REPO_DIR}/server/data" "${BACKUP_DIR}" <<'PY_STAMP'
import datetime as _dt, json, os, sys
from pathlib import Path

stamp_path = Path(sys.argv[1])
data_dir = Path(sys.argv[2])
backup_dir = sys.argv[3]
cat_path = data_dir / "exercise_catalog.json"
r2_count = 0
local_count = 0
total = 0
if cat_path.is_file():
    raw = json.loads(cat_path.read_text(encoding="utf-8"))
    items = raw.get("items") or []
    total = len(items)
    r2_count = sum(1 for x in items if isinstance(x, dict) and str(x.get("r2Key") or "").strip())
    local_count = total - r2_count
payload = {
    "version": 3,
    "completed_at": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "backup_dir": backup_dir,
    "total_catalog_items": total,
    "r2_count": r2_count,
    "local_count": local_count,
}
stamp_path.parent.mkdir(parents=True, exist_ok=True)
tmp = stamp_path.with_suffix(".json.tmp")
tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
os.chmod(tmp, 0o644)
os.replace(tmp, stamp_path)
print(f"[online-bank reset OK] {json.dumps(payload, ensure_ascii=False)}", flush=True)
PY_STAMP
  else
    if [ ! -f "${RESET_STAMP}" ]; then
      echo "[online-bank reset] Skipping destructive purge/rebuild during routine deploy (set ALLOW_DESTRUCTIVE_BANK_RESET=1 or pass --allow-bank-reset to run with verified backup & rollback)."
    fi
    run_r2_rearrange_if_needed
    run_as_api_user "${PY_AIGEN_BIN}" "${REPO_DIR}/tools/seed_online_bank.py" \
      --out-dir "${REPO_DIR}/server/data/online_bank" \
      --concurrency 2 \
      --sync-catalog \
      --prune-local-after-r2 \
      --catalog-dir "${REPO_DIR}/server/data" || echo "[warn] seed_online_bank returned non-zero (continuing)"
  fi

  if [ -n "${TARGET_OWNER}" ] && [ "${TARGET_OWNER}" != "root" ] && id "${TARGET_OWNER}" >/dev/null 2>&1; then
    run_priv chown -R "${TARGET_OWNER}:${TARGET_OWNER}" "${REPO_DIR}/server/data/online_bank" 2>/dev/null || true
  fi

  run_r2_rearrange_if_needed

  python3 - <<'PY'
import io, json, urllib.request, zipfile
base = "http://127.0.0.1:8000"

# Verify real paper audio proxy serves partB (not mistaking 'a' in 'partb' for partA)
try:
    with urllib.request.urlopen(f"{base}/api/media/paper-audio/2023-A/partB", timeout=30) as r:
        partb_bytes = r.read()
        assert r.status == 200, f"paper-audio 2023-A/partB HTTP {r.status}"
        assert len(partb_bytes) > 100 * 1024, f"paper-audio 2023-A/partB too small: {len(partb_bytes)} B"
    print(f"[paper-audio OK] 2023-A/partB size={len(partb_bytes)}", flush=True)
except Exception as exc:
    raise AssertionError(f"paper-audio 2023-A/partB check failed: {exc}") from exc

expected_prefixes = {
    "full": {f"bank-{i:03d}" for i in range(1, 21)},
    "part_a": {f"bank-{i:03d}-part_a" for i in range(1, 21)},
    "part_b": {f"bank-{i:03d}-part_b" for i in range(1, 21)},
    "part_c": {f"bank-{i:03d}-part_c" for i in range(1, 21)},
}
for kind in ("full", "part_a", "part_b", "part_c"):
    with urllib.request.urlopen(f"{base}/api/papers/online-bank?kind={kind}&shuffle=0&limit=50", timeout=10) as r:
        d = json.loads(r.read())
    items = d.get("items") or []
    ids = {str(x.get("id") or "") for x in items}
    missing = sorted(expected_prefixes[kind] - ids)
    print(f"[online-bank] kind={kind} count={len(items)} missing={missing}", flush=True)
    assert len(items) >= 20, f"online-bank kind={kind} expected >=20 items, got {len(items)}"
    assert not missing, f"online-bank kind={kind} missing expected bank IDs: {missing}"

all_items = []
page = 1
while True:
    with urllib.request.urlopen(f"{base}/api/exercises?page={page}&page_size=60", timeout=10) as r:
        ex = json.loads(r.read())
    all_items.extend(it for grp in (ex.get("groups") or []) for it in (grp.get("items") or []))
    if page >= int(ex.get("totalPages") or 1):
        break
    page += 1
sec_counts = {s: sum(1 for it in all_items if str(it.get("section") or "") == s) for s in ("all", "part_a", "part_b", "part_c")}
r2_count = sum(1 for it in all_items if str(it.get("storage") or "") == "r2")
local_count = sum(1 for it in all_items if str(it.get("storage") or "") == "local")
stale_old = [str(it.get("id") or "") for it in all_items if str(it.get("id") or "").startswith("online-2026-12-29-")]
print(f"[exercises verify] total={len(all_items)} sections={sec_counts} r2={r2_count} local={local_count} stale_old={len(stale_old)}", flush=True)
for sec, cnt in sec_counts.items():
    assert cnt >= 20, f"/api/exercises section={sec} expected >=20 items, got {cnt}"
assert not stale_old, f"stale online-2026-12-29-* items still present: {stale_old[:10]}"

# Sample-verify canonical Part B spec inside live R2 ZIPs (1 bank + 1 non-bank AI ZIP if present)
sample_ids = ["bank-001"]
ai_sample = next((str(it.get("id")) for it in all_items if not str(it.get("id") or "").startswith(("bank-", "ci-verify-")) and str(it.get("section") or "") in ("all", "part_b")), None)
if ai_sample:
    sample_ids.append(ai_sample)
for sid in sample_ids:
    req = urllib.request.Request(f"{base}/api/exercises/{sid}/download", headers={"User-Agent": "OpenCELST-Deploy-Verify/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        zdata = r.read()
    with zipfile.ZipFile(io.BytesIO(zdata), "r") as z:
        m = json.loads(z.read("manifest.json").decode("utf-8"))
    flow = m.get("flow") or {}
    assert flow.get("partBReplyPlayCount") == 2 and flow.get("partBReplyGapMs") in (2000, 5000), f"{sid} bad reply flow: {flow}"
    assert flow.get("partBAnsPlayCount") == 2 and flow.get("partBAnsGapMs") in (2000, 5000), f"{sid} bad ans flow: {flow}"
    pb = m.get("partB") or {}
    for q in pb.get("threeQuestions") or []:
        assert q.get("replyPlayCount") == 2 and q.get("replyGapMs") in (2000, 5000), f"{sid} bad 3Q item: {q}"
    for a in pb.get("fiveAnswers") or []:
        assert a.get("questionPlayCount") == 2 and a.get("questionGapMs") in (2000, 5000) and a.get("includesLeadIn") is False, f"{sid} bad 5A item: {a}"
    print(f"[r2-zip verify OK] {sid} size={len(zdata)}", flush=True)
PY
)

echo "=== [D] Live AI paper generation verification (part_a/part_b/part_c/full) ==="

echo "Running non-destructive in-memory mail failover self-check ..."
(cd "$REPO_DIR" && run_as_api_user "$PY_AIGEN_BIN" - "$REPO_DIR" <<'PY'
import os
import sys
import time
from pathlib import Path

repo_dir = Path(sys.argv[1]).resolve()
if str(repo_dir) not in sys.path:
    sys.path.insert(0, str(repo_dir))

from server import secret_vault
secret_vault.load_runtime_env()
from server import mail_router

env = os.environ
ts = time.time()
r = mail_router.MailRouter(state_path=None)
configured = r.configured_providers(env)
if "brevo" in configured and "resend" in configured:
    for i in range(3):
        cands = r._select_candidates(env=env, now=ts)
        assert cands[:2] == ["brevo", "resend"], f"priority check #{i} failed: {cands!r}"

    # Simulate Brevo local daily quota full
    r_local = mail_router.MailRouter(state_path=None)
    daily_limit, _ = r_local._limits("brevo", env)
    with r_local._lock:
        st = r_local._ensure_state_locked("brevo", ts)
        st["day_count"] = max(1, daily_limit) if daily_limit > 0 else 1
    if daily_limit > 0:
        cands_local = r_local._select_candidates(env=env, now=ts)
        assert cands_local and cands_local[0] == "resend", f"local quota failover failed: {cands_local!r}"

    # Simulate Brevo remote 402 not_enough_credits
    r_remote = mail_router.MailRouter(state_path=None)
    kind, until_ts = mail_router.classify_http_failure(
        402, '{"code":"not_enough_credits","message":"Not enough credits"}', None, env=env, now=ts
    )
    r_remote._record_failure("brevo", kind, until_ts, status_code=402, now=ts)
    cands_remote = r_remote._select_candidates(env=env, now=ts)
    assert cands_remote and cands_remote[0] == "resend", f"remote 402 failover failed: {cands_remote!r}"

    # Simulate Brevo 503 transient failure -> Resend moves to front, Brevo moves behind in Tier 2
    r_503 = mail_router.MailRouter(state_path=None)
    kind, until_ts = mail_router.classify_http_failure(503, "service unavailable", None, env=env, now=ts)
    r_503._record_failure("brevo", kind, until_ts, status_code=503, now=ts)
    cands_503 = r_503._select_candidates(env=env, now=ts)
    assert cands_503 and cands_503[0] == "resend", f"503 failover failed: {cands_503!r}"
    assert "brevo" in cands_503 and cands_503.index("brevo") > cands_503.index("resend"), f"503 tier order wrong: {cands_503!r}"

if {"brevo", "resend", "smtp2go"} <= set(configured):
    r_3 = mail_router.MailRouter(state_path=None)
    cands_3 = r_3._select_candidates(env=env, now=ts)
    assert cands_3[:3] == ["brevo", "resend", "smtp2go"], f"3-tier priority check failed: {cands_3!r}"

    # Simulate Brevo remote 402 + Resend 503 transient -> SMTP2GO moves to front
    r_3_fail = mail_router.MailRouter(state_path=None)
    k1, u1 = mail_router.classify_http_failure(
        402, '{"code":"not_enough_credits","message":"Not enough credits"}', None, env=env, now=ts
    )
    r_3_fail._record_failure("brevo", k1, u1, status_code=402, now=ts)
    k2, u2 = mail_router.classify_http_failure(503, "service unavailable", None, env=env, now=ts)
    r_3_fail._record_failure("resend", k2, u2, status_code=503, now=ts)
    cands_3_fail = r_3_fail._select_candidates(env=env, now=ts)
    assert cands_3_fail and cands_3_fail[0] == "smtp2go", f"3-tier remote failover to smtp2go failed: {cands_3_fail!r}"

    # Simulate Brevo local daily full + Resend local daily full -> SMTP2GO moves to front
    r_3_local = mail_router.MailRouter(state_path=None)
    b_limit, _ = r_3_local._limits("brevo", env)
    rs_limit, _ = r_3_local._limits("resend", env)
    with r_3_local._lock:
        b_st = r_3_local._ensure_state_locked("brevo", ts)
        b_st["day_count"] = max(1, b_limit) if b_limit > 0 else 1
        rs_st = r_3_local._ensure_state_locked("resend", ts)
        rs_st["day_count"] = max(1, rs_limit) if rs_limit > 0 else 1
    if b_limit > 0 and rs_limit > 0:
        cands_3_local = r_3_local._select_candidates(env=env, now=ts)
        assert cands_3_local and cands_3_local[0] == "smtp2go", f"3-tier local quota failover to smtp2go failed: {cands_3_local!r}"

print("[mail failover self-check OK]")
PY
)
echo "Running three-mailbox Cloudflare routing, provider sync & one-shot smoke-test ..."
(cd "$REPO_DIR" && run_as_api_user "$PY_AIGEN_BIN" - "$REPO_DIR" <<'PY'
import asyncio
import json
import logging
import os
import sys
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="[mail-ops log] %(levelname)s %(message)s")

repo_dir = Path(sys.argv[1]).resolve()
if str(repo_dir) not in sys.path:
    sys.path.insert(0, str(repo_dir))

from server import secret_vault
secret_vault.load_runtime_env()
from server.tools import mail_ops

# Read full vault env directly so CI_CF_API_TOKEN / CI_CF_ZONE_ID are available to mail_ops
# (load_runtime_env intentionally omits CI_* keys from the API runtime process environment).
env = mail_ops.load_env()

# 1. Cloudflare Email Routing (noreply@ -> drop; support@/hello@ -> 3 recipients via Worker when permitted)
try:
    cf_res = mail_ops.setup_cloudflare_routing(env)
    print("[mail-ops cloudflare] " + json.dumps(cf_res, ensure_ascii=False), flush=True)
except Exception as exc:
    print(f"[mail-ops cloudflare] WARN exception={type(exc).__name__}: {exc}", flush=True)

# 2. SMTP2GO DNS & domain verification (when SMTP2GO_API_KEY is configured)
if (env.get("SMTP2GO_API_KEY") or "").strip():
    try:
        dns_res = mail_ops.setup_smtp2go_dns(env)
        print("[mail-ops smtp2go-dns] " + json.dumps(dns_res, ensure_ascii=False), flush=True)
    except Exception as exc:
        print(f"[mail-ops smtp2go-dns] WARN exception={type(exc).__name__}: {exc}", flush=True)

# 3. Provider sync (Resend domain check + Brevo 3-sender registration + optional SMTP2GO)
pv_res = {}
try:
    pv_res = mail_ops.setup_providers(env)
    print("[mail-ops providers] " + json.dumps(pv_res, ensure_ascii=False), flush=True)
except Exception as exc:
    print(f"[mail-ops providers] WARN exception={type(exc).__name__}: {exc}", flush=True)
s2g_info = pv_res.get("smtp2go") or {}
s2g_status = str(s2g_info.get("status") or "")
if (env.get("SMTP2GO_API_KEY") or "").strip():
    if s2g_status.startswith("view_domain_http_"):
        print(f"[mail-ops providers] WARN SMTP2GO domain check skipped ({s2g_status}); verifying via live send", flush=True)
    else:
        assert s2g_info.get("verified") is True, f"SMTP2GO domain verification failed: {s2g_info!r}"

# 4. One-shot 3-mailbox real smoke-test (stamp prevents spamming on future deploys)
stamp_path = repo_dir / "server" / "data" / ".mail_three_mailbox_smoke_v1.json"
if stamp_path.is_file():
    print("[mail-ops smoke-test] already verified (stamp present)", flush=True)
else:
    sm_res = asyncio.run(mail_ops.run_smoke_test("yuan47578@gmail.com", env=env))
    print("[mail-ops smoke-test] " + json.dumps(sm_res, ensure_ascii=False), flush=True)
    assert sm_res.get("ok") is True, f"three-mailbox smoke-test failed: {sm_res!r}"
    stamp_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_stamp = stamp_path.with_suffix(".json.tmp")
    tmp_stamp.write_text(json.dumps(sm_res, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp_stamp, 0o644)
    os.replace(tmp_stamp, stamp_path)

# 5. One-shot live 3-tier failover test (Brevo -> Resend -> SMTP2GO + direct SMTP2GO)
failover_stamp = repo_dir / "server" / "data" / ".mail_failover_3tier_v1.json"
if (
    (env.get("BREVO_API_KEY") or "").strip()
    and (env.get("RESEND_API_KEY") or "").strip()
    and (env.get("SMTP2GO_API_KEY") or "").strip()
):
    if failover_stamp.is_file():
        print("[mail-ops failover-3tier] already verified (stamp present)", flush=True)
    else:
        ft_res = asyncio.run(
            mail_ops.run_failover_test("yuan47578@gmail.com", env=env, full_chain=True)
        )
        print("[mail-ops failover-3tier] " + json.dumps(ft_res, ensure_ascii=False), flush=True)
        assert ft_res.get("ok") is True, f"3-tier mail failover test failed: {ft_res!r}"
        failover_stamp.parent.mkdir(parents=True, exist_ok=True)
        tmp_ft = failover_stamp.with_suffix(".json.tmp")
        tmp_ft.write_text(json.dumps(ft_res, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(tmp_ft, 0o644)
        os.replace(tmp_ft, failover_stamp)
PY
)
(cd "$REPO_DIR" && run_as_api_user "$PY_AIGEN_BIN" - "$REPO_DIR" <<'PY'
import json
import os
import secrets
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

repo_dir = Path(sys.argv[1]).resolve()
if str(repo_dir) not in sys.path:
    sys.path.insert(0, str(repo_dir))
tools_dir = repo_dir / "tools"
if str(tools_dir) not in sys.path:
    sys.path.insert(0, str(tools_dir))

from server import secret_vault
secret_vault.load_runtime_env()

import validate_pack
from server import auth
from server import llm_failover
from server import paper_job_store
from server import xf_proxy

def _netloc(raw_url: str) -> str:
    val = str(raw_url or "").strip()
    if not val:
        return ""
    try:
        return urllib.parse.urlparse(val).netloc
    except Exception:
        return ""

env = os.environ
import re as _re
def _is_hex32(val: str) -> bool:
    return bool(_re.fullmatch(r"[0-9a-f]{32}", val or ""))

raw_xf_key = str(env.get("XF_API_KEY") or env.get("XF_APIKEY") or "").strip()
raw_xf_secret = str(env.get("XF_API_SECRET") or env.get("XF_APISECRET") or "").strip()
_, _, raw_xf_pair_auto_swapped = xf_proxy.normalize_xf_key_pair(raw_xf_key, raw_xf_secret)
spark_key = str(env.get("SPARK_API_KEY", "") or "").strip()
spark_key_clean = llm_failover.normalize_bearer_token(spark_key)
xf_creds = xf_proxy.resolve_xf_credentials(env)
chain = llm_failover.resolve_provider_chain(env, order_env_key="LLM_GENERATION_ORDER")
diag = {
    "has_SPARK_APP_ID": bool(str(env.get("SPARK_APP_ID", "") or "").strip()),
    "has_SPARK_APPID": bool(str(env.get("SPARK_APPID", "") or "").strip()),
    "has_SPARK_API_KEY": bool(spark_key_clean),
    "spark_key_is_ak": spark_key_clean.lower().startswith("ak-"),
    "has_XF_APP_ID": bool(str(env.get("XF_APP_ID", "") or "").strip()),
    "has_XF_APPID": bool(str(env.get("XF_APPID", "") or "").strip()),
    "has_XF_API_KEY": bool(raw_xf_key),
    "has_XF_API_SECRET": bool(raw_xf_secret),
    "raw_xf_key_len": len(raw_xf_key),
    "raw_xf_key_is_hex32": _is_hex32(raw_xf_key),
    "raw_xf_key_has_colon": ":" in raw_xf_key,
    "raw_xf_key_has_space": any(ch.isspace() for ch in raw_xf_key),
    "raw_xf_secret_len": len(raw_xf_secret),
    "raw_xf_secret_is_hex32": _is_hex32(raw_xf_secret),
    "raw_xf_secret_has_colon": ":" in raw_xf_secret,
    "raw_xf_secret_has_space": any(ch.isspace() for ch in raw_xf_secret),
    "raw_xf_pair_auto_swapped": raw_xf_pair_auto_swapped,
    "xf_cred_shapes": [
        {
            "name": c.name,
            "app_id_len": len(c.app_id),
            "key_len": len(c.api_key),
            "key_is_hex32": _is_hex32(c.api_key),
            "secret_len": len(c.api_secret),
            "secret_is_hex32": _is_hex32(c.api_secret),
            "standard_shape": not xf_proxy._looks_like_malformed_32_xf_pair(c),
            "key_equals_secret": c.api_key == c.api_secret,
        }
        for c in xf_creds
    ],
    "has_XF_KEY_POOL_B64": bool(str(env.get("XF_KEY_POOL_B64", "") or "").strip()),
    "has_LLM_API_KEY": bool(str(env.get("LLM_API_KEY", "") or "").strip()),
    "xf_spark_env_keys": sorted(
        k
        for k, v in env.items()
        if (k.startswith("XF_") or k.startswith("SPARK_") or k.startswith("IFLYTEK_"))
        and str(v or "").strip()
    ),
    "spark_model": str(env.get("SPARK_MODEL", "") or "").strip(),
    "spark_base_host": _netloc(env.get("SPARK_BASE_URL", "")),
    "xf_cred_count": len(xf_creds),
    "llm_base_host": _netloc(env.get("LLM_BASE_URL", "")),
    "resolved_chain": [
        [
            {
                "name": s.name,
                "kind": s.kind,
                "model": s.model,
                "host": _netloc(s.base_url),
            }
            for s in grp
        ]
        for grp in chain
    ],
}
print("[ai-gen llm diag] " + json.dumps(diag, ensure_ascii=False), flush=True)

base_url = "http://127.0.0.1:8000"

# Live generation for part_a, part_b, part_c, and full with ephemeral Pro user + full cleanup
store = auth.get_store()
tmp_user = f"ci_aigen_{secrets.token_hex(4)}"
tmp_pw = f"{secrets.token_urlsafe(16)}Aa1!"
row = store.register_user(username=tmp_user, password=tmp_pw)
uid = str(row["user_id"])
created_paper_ids = []
gen_dir = repo_dir / "server" / "generated_papers"

def _req_json(method: str, url: str, token: str, payload=None, timeout: float = 30.0):
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as he:
        body = he.read().decode("utf-8", "replace")
        raise RuntimeError(f"{method} {url} HTTP {he.code}: {body[:500]}")

def _cleanup_generated(paper_ids):
    id_set = set(paper_ids or [])
    try:
        from server import exercise_catalog as _ex_cat
        cat = _ex_cat.ExerciseCatalog(repo_dir / "server" / "data")
        cat_path = repo_dir / "server" / "data" / "exercise_catalog.json"
        if cat_path.is_file():
            try:
                raw_cat = json.loads(cat_path.read_text(encoding="utf-8"))
                for x in (raw_cat.get("items") or []):
                    cid = str(x.get("id") or "") if isinstance(x, dict) else ""
                    if cid.startswith("ci-verify-"):
                        id_set.add(cid)
            except Exception:
                pass
        for pid in id_set:
            cat.unregister_paper(pid)
    except Exception as exc:
        print(f"[warn] cleanup exercise_catalog failed: {exc}", flush=True)
    if not id_set:
        return
    for pid in id_set:
        zp = gen_dir / f"{pid}.zip"
        try:
            zp.unlink(missing_ok=True)
        except OSError:
            pass
    idx_path = gen_dir / "index.json"
    if idx_path.is_file():
        try:
            items = json.loads(idx_path.read_text(encoding="utf-8"))
            if isinstance(items, list):
                kept = [e for e in items if not (isinstance(e, dict) and e.get("id") in id_set)]
                if len(kept) != len(items):
                    tmp_idx = gen_dir / f".index.json.cleanup.{os.getpid()}"
                    tmp_idx.write_text(json.dumps(kept, ensure_ascii=False, indent=2), encoding="utf-8")
                    os.replace(tmp_idx, idx_path)
        except Exception as exc:
            print(f"[warn] cleanup index.json failed: {exc}", flush=True)

try:
    store.set_user_pro(identifier=uid, add_days=1)
    store.set_user_builtin_spark_access(identifier=uid, enabled=True, actor="ci:verify")
    token = store.create_session(uid, ttl_sec=1800)

    # Live end-to-end scoring verification: /api/xf/ise -> /api/xf/iat -> /api/grade-open
    import asyncio as _asyncio
    import base64 as _base64
    import subprocess as _subprocess
    import xml.etree.ElementTree as _ET
    import edge_tts as _edge_tts

    ref_text = (
        "Good morning, everyone. Today is a bright and sunny day, and I really enjoy "
        "reading English stories in the quiet library. Practicing aloud every morning "
        "helps us speak clearly, smoothly, and with great confidence."
    )
    paper_2026a_path = repo_dir / "assets" / "papers" / "2026-A.json"
    parta_text = ""
    partc_text = ""
    partc_hint_zh = ""
    partc_key_points = []
    if paper_2026a_path.is_file():
        _p26 = json.loads(paper_2026a_path.read_text(encoding="utf-8"))
        parta_text = str((_p26.get("partA") or {}).get("text") or "").strip()
        _p26_c = _p26.get("partC") or {}
        partc_text = str(_p26_c.get("storyTranscript") or "").strip()
        partc_hint_zh = str(_p26_c.get("storyHintZh") or "").strip()
        partc_key_points = [str(kp) for kp in (_p26_c.get("keyPoints") or []) if str(kp).strip()]

    def _prepare_media_pcm(local_path: Path, remote_url: str, dest_pcm: Path, duration_sec: float) -> bool:
        src = local_path if local_path.is_file() else None
        if src is None:
            tmp_src = dest_pcm.with_suffix(".media")
            try:
                _req = urllib.request.Request(remote_url, headers={"User-Agent": "OpenCELST-VPS-Verify/1.0"})
                with urllib.request.urlopen(_req, timeout=30) as _resp:
                    tmp_src.write_bytes(_resp.read())
                src = tmp_src
            except Exception as _exc:
                print(f"[xf-ise skip] media fetch failed ({remote_url}): {_exc}", flush=True)
                return False
        _subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-i", str(src),
                "-ss", "0", "-t", str(duration_sec),
                "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le",
                str(dest_pcm),
            ],
            check=True,
        )
        return dest_pcm.is_file() and dest_pcm.stat().st_size >= 32000

    pcm_b64 = ""
    iat_pcm_b64 = ""
    iat_is_full_partc = False
    grade_task_type = "Part B 回答"
    grade_full_score = 2.0
    grade_prompt = ""
    grade_key_points = []
    grade_ref_answer = ""
    passed_ise = False
    last_ise_err = ""
    with tempfile.TemporaryDirectory(prefix="ci-xf-verify-") as xf_td:
        xf_dir = Path(xf_td)
        ise_candidates = []
        if parta_text:
            ise_candidates.append({
                "label": "2026-A Part A",
                "kind": "media",
                "category": "read_chapter",
                "text": parta_text,
                "local": Path("/var/www/opencelst-media/papers/2026-A/partA.mp4"),
                "url": "https://api.opencelst.cv/media/papers/2026-A/partA.mp4",
                "duration": 68.58,
                "prompt": "What was Mars like billions of years ago and where does water still exist there today?",
                "key_points": ["warmer with a watery surface", "polar ice caps"],
            })
        if partc_text:
            ise_candidates.append({
                "label": "2026-A Part C",
                "kind": "media",
                "category": "read_chapter",
                "text": partc_text,
                "local": Path("/var/www/opencelst-media/papers/2026-A/partC.m4a"),
                "url": "https://api.opencelst.cv/media/papers/2026-A/partC.m4a",
                "duration": 109.02,
                "prompt": "What did Tom enjoy doing in his spare time and how did he become famous?",
                "key_points": ["writing songs", "Mary sang his song and won a contest"],
            })
        ise_candidates.append({
            "label": "TTS en-US-JennyNeural (read_sentence)",
            "kind": "tts",
            "category": "read_sentence",
            "text": ref_text,
            "voice": "en-US-JennyNeural",
            "rate": "-10%",
            "prompt": "How is the weather today and what do you enjoy doing?",
            "key_points": ["bright and sunny day", "reading English stories"],
        })

        for cand in ise_candidates:
            pcm_path = xf_dir / f"sample-{len(ise_candidates)}-{cand['category']}-{cand['kind']}.pcm"
            if cand["kind"] == "media":
                if not _prepare_media_pcm(cand["local"], cand["url"], pcm_path, cand["duration"]):
                    continue
            else:
                mp3_path = xf_dir / "sample-tts.mp3"

                async def _synth_sample(_v=cand["voice"], _r=cand["rate"], _mp3=mp3_path) -> None:
                    last_exc = None
                    for _ in range(3):
                        try:
                            comm = _edge_tts.Communicate(ref_text, _v, rate=_r)
                            await _asyncio.wait_for(comm.save(str(_mp3)), timeout=20.0)
                            if _mp3.is_file() and _mp3.stat().st_size > 1000:
                                return
                        except Exception as exc:
                            last_exc = exc
                    raise RuntimeError(f"edge_tts sample synthesis failed ({_v}): {last_exc}")

                _asyncio.run(_synth_sample())
                _subprocess.run(
                    [
                        "ffmpeg", "-y", "-loglevel", "error",
                        "-i", str(mp3_path),
                        "-af", "adelay=300|300,apad=pad_dur=0.3",
                        "-ac", "1", "-ar", "16000", "-f", "s16le",
                        str(pcm_path),
                    ],
                    check=True,
                )

            pcm_bytes = pcm_path.read_bytes()
            assert len(pcm_bytes) >= 32000, f"sample PCM too short ({cand['label']}): {len(pcm_bytes)} bytes"
            cand_b64 = _base64.b64encode(pcm_bytes).decode("ascii")

            st_ise, ise_res = _req_json(
                "POST",
                f"{base_url}/api/xf/ise",
                token,
                payload={"text": cand["text"], "category": cand["category"], "pcm_b64": cand_b64},
                timeout=65.0,
            )
            assert st_ise == 200, f"xf-ise expected 200, got {st_ise}: {ise_res}"
            xml_str = str(ise_res.get("xml") or "").strip()
            assert xml_str, f"xf-ise returned empty xml: {ise_res}"
            xml_root = _ET.fromstring(xml_str)
            eval_node = None
            for root_cand in list(xml_root.iter("rec_paper")) + [xml_root]:
                for tag_name in ("read_chapter", "read_sentence"):
                    for el in root_cand.iter(tag_name):
                        if (
                            el.get("total_score") is not None
                            or el.get("accuracy_score") is not None
                            or el.get("is_rejected") is not None
                        ):
                            eval_node = el
                            break
                    if eval_node is not None:
                        break
                if eval_node is not None:
                    break
            assert eval_node is not None, f"xf-ise XML missing scored node: {xml_str[:800]}"
            is_rejected = str(eval_node.get("is_rejected") or "").strip().lower()
            except_info = str(eval_node.get("except_info") or "").strip()
            total_score = float(eval_node.get("total_score") or 0.0)
            accuracy_score = float(eval_node.get("accuracy_score") or 0.0)
            fluency_score = float(eval_node.get("fluency_score") or 0.0)
            integrity_score = float(eval_node.get("integrity_score") or 0.0)
            if is_rejected == "true" or except_info not in ("", "0") or total_score <= 0.0:
                last_ise_err = (
                    f"label={cand['label']} is_rejected={is_rejected} except_info={except_info} "
                    f"total_score={total_score} xml={xml_str[:2500]}"
                )
                print(f"[xf-ise warn] {last_ise_err}; trying next candidate", flush=True)
                continue
            pcm_b64 = cand_b64
            iat_pcm_b64 = _base64.b64encode(pcm_bytes[: 45 * 32000]).decode("ascii")
            grade_prompt = cand["prompt"]
            grade_key_points = cand["key_points"]
            grade_ref_answer = cand["text"]
            passed_ise = True
            print(
                f"[xf-ise verify OK] label={cand['label']} total_score={total_score} accuracy={accuracy_score} "
                f"fluency={fluency_score} integrity={integrity_score} xml_len={len(xml_str)}",
                flush=True,
            )
            break
        assert passed_ise, f"xf-ise rejected sample on all candidates: {last_ise_err}"

        # Always verify full ~109s 2026-A Part C multi-segment IAT when media is reachable
        if partc_text:
            partc_pcm_path = xf_dir / "partc-full-verify.pcm"
            if _prepare_media_pcm(
                Path("/var/www/opencelst-media/papers/2026-A/partC.m4a"),
                "https://api.opencelst.cv/media/papers/2026-A/partC.m4a",
                partc_pcm_path,
                109.02,
            ):
                partc_pcm_bytes = partc_pcm_path.read_bytes()
                assert len(partc_pcm_bytes) > 55 * 32000, f"Part C PCM too short for multi-segment IAT: {len(partc_pcm_bytes)}"
                iat_pcm_b64 = _base64.b64encode(partc_pcm_bytes).decode("ascii")
                iat_is_full_partc = True
                grade_task_type = "故事复述"
                grade_full_score = 24.0
                grade_prompt = partc_hint_zh or "What did Tom enjoy doing in his spare time and how did he become famous?"
                grade_key_points = partc_key_points or ["writing songs", "Mary sang his song and won a contest"]
                grade_ref_answer = partc_text

    st_iat, iat_res = _req_json(
        "POST",
        f"{base_url}/api/xf/iat",
        token,
        payload={"pcm_b64": iat_pcm_b64 or pcm_b64},
        timeout=120.0,
    )
    assert st_iat == 200, f"xf-iat expected 200, got {st_iat}: {iat_res}"
    transcript = str(iat_res.get("transcript") or "").strip()
    min_iat_words = 30 if iat_is_full_partc else 3
    assert len(_re.findall(r"[A-Za-z]+", transcript)) >= min_iat_words, f"xf-iat transcript too short: {transcript!r}"
    print(f"[xf-iat verify OK] full_partc={iat_is_full_partc} words={len(_re.findall(r'[A-Za-z]+', transcript))} transcript={transcript!r}", flush=True)

    st_grade, grade_res = _req_json(
        "POST",
        f"{base_url}/api/grade-open",
        token,
        payload={
            "task_type": grade_task_type,
            "prompt": grade_prompt,
            "student_transcript": transcript,
            "key_points": grade_key_points,
            "full_score": grade_full_score,
            "reference_answer": grade_ref_answer,
        },
        timeout=45.0,
    )
    assert st_grade == 200, f"grade-open expected 200, got {st_grade}: {grade_res}"
    grade_score = float(grade_res.get("score") or 0.0)
    grade_provider = str(grade_res.get("provider") or "").strip()
    assert grade_score > 0.0, f"grade-open score={grade_score} (expected > 0): {grade_res}"
    assert grade_provider, f"grade-open missing provider: {grade_res}"
    print(f"[grade-open verify OK] score={grade_score}/{grade_full_score} provider={grade_provider}", flush=True)

    # Live Aure attachment end-to-end verification (upload -> GET 200 -> chat SSE -> DELETE -> GET 404)
    aure_uploaded_ids = []
    try:
        def _aure_upload(fname: str, mime: str, raw_bytes: bytes) -> dict:
            up_req = urllib.request.Request(
                f"{base_url}/api/assistant/attachments/upload",
                data=raw_bytes,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/octet-stream",
                    "X-File-Name": urllib.parse.quote(fname),
                    "X-Mime-Type": mime,
                },
                method="POST",
            )
            with urllib.request.urlopen(up_req, timeout=30.0) as up_resp:
                assert up_resp.status == 200, f"aure upload {fname} status={up_resp.status}"
                payload = json.loads(up_resp.read().decode("utf-8"))
            assert payload.get("ok") is True, f"aure upload {fname} ok!=True: {payload}"
            att = payload.get("attachment") or {}
            aid = str(att.get("id") or "")
            assert aid.startswith("ast_"), f"aure upload {fname} bad id: {aid!r}"
            assert att.get("url") == f"/api/assistant/attachments/{aid}", f"aure upload {fname} bad url: {att!r}"
            aure_uploaded_ids.append(aid)
            return att

        def _aure_get(aid: str) -> bytes:
            get_req = urllib.request.Request(
                f"{base_url}/api/assistant/attachments/{aid}",
                headers={"Authorization": f"Bearer {token}"},
                method="GET",
            )
            with urllib.request.urlopen(get_req, timeout=20.0) as get_resp:
                assert get_resp.status == 200, f"aure get {aid} status={get_resp.status}"
                return get_resp.read()

        def _aure_chat_sse(prompt_text: str, att_ids: list) -> str:
            chat_req = urllib.request.Request(
                f"{base_url}/api/assistant/chat",
                data=json.dumps(
                    {
                        "messages": [
                            {"role": "user", "content": prompt_text, "attachments": att_ids}
                        ],
                        "request_id": f"ci_aure_{secrets.token_hex(6)}",
                    }
                ).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                },
                method="POST",
            )
            parts = []
            with urllib.request.urlopen(chat_req, timeout=90.0) as c_resp:
                assert c_resp.status == 200, f"aure chat status={c_resp.status}"
                for raw_line in c_resp:
                    line = raw_line.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str:
                        continue
                    ev = json.loads(data_str)
                    if ev.get("error"):
                        raise AssertionError(f"aure chat SSE error: {ev['error']}")
                    if ev.get("delta"):
                        parts.append(str(ev["delta"]))
                    if ev.get("done") is True:
                        break
            reply = "".join(parts).strip()
            assert reply, "aure chat returned empty reply"
            return reply

        aure_code = f"AURE_CODE_{secrets.token_hex(4).upper()}"
        txt_bytes = f"Verification token: {aure_code}\n".encode("utf-8")
        txt_att = _aure_upload("aure_verify.txt", "text/plain", txt_bytes)
        txt_id = str(txt_att["id"])
        assert _aure_get(txt_id) == txt_bytes, "aure txt GET bytes mismatch"

        png_1x1 = _base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        img_att = _aure_upload("aure_verify.png", "image/png", png_1x1)
        img_id = str(img_att["id"])
        assert img_att.get("isImage") is True, f"aure png isImage!=True: {img_att}"
        assert _aure_get(img_id) == png_1x1, "aure png GET bytes mismatch"

        txt_reply = _aure_chat_sse("请直接原样回复附件里的验证码，不要添加其他内容。", [txt_id])
        assert aure_code in txt_reply, f"aure txt reply missing {aure_code}: {txt_reply[:240]!r}"
        print(f"[aure-att txt verify OK] code={aure_code} reply_len={len(txt_reply)}", flush=True)

        img_reply = _aure_chat_sse("请描述这张图片里的内容", [img_id])
        print(f"[aure-att image reply] {img_reply[:180]!r}", flush=True)
    finally:
        for aid in aure_uploaded_ids:
            try:
                del_req = urllib.request.Request(
                    f"{base_url}/api/assistant/attachments/{aid}",
                    headers={"Authorization": f"Bearer {token}"},
                    method="DELETE",
                )
                with urllib.request.urlopen(del_req, timeout=15.0) as del_resp:
                    assert del_resp.status == 200, f"aure delete {aid} status={del_resp.status}"
                try:
                    urllib.request.urlopen(
                        urllib.request.Request(
                            f"{base_url}/api/assistant/attachments/{aid}",
                            headers={"Authorization": f"Bearer {token}"},
                            method="GET",
                        ),
                        timeout=15.0,
                    )
                    raise AssertionError(f"aure deleted attachment {aid} still accessible")
                except urllib.error.HTTPError as he:
                    assert he.code == 404, f"aure deleted attachment {aid} expected 404, got {he.code}"
            except Exception as exc:
                raise RuntimeError(f"aure attachment cleanup/verify failed for {aid}: {exc}")

    for section in ("part_a", "part_b", "part_c", "full"):
        t0 = time.monotonic()
        paper_id = f"ci-verify-{section}-{secrets.token_hex(4)}"
        created_paper_ids.append(paper_id)
        expected_step_keys = [k for k, _, _ in paper_job_store.SECTION_JOB_STEPS[section]]

        st, created = _req_json(
            "POST",
            f"{base_url}/api/generate-paper/jobs",
            token,
            payload={
                "paper_id": paper_id,
                "difficulty": "standard",
                "section": section,
                "client_id": f"ci-verify-{uid}",
            },
            timeout=30.0,
        )
        assert st == 202, f"{section}: expected 202, got {st}: {created}"
        job_id = str(created.get("job_id") or "").strip()
        assert job_id, f"{section}: missing job_id: {created}"
        actual_keys = [str(s.get("key") or "") for s in (created.get("steps") or [])]
        assert actual_keys == expected_step_keys, (
            f"{section}: steps mismatch: got {actual_keys}, expected {expected_step_keys}"
        )

        wait_sec = 360.0 if section == "full" else 240.0
        deadline = time.monotonic() + wait_sec
        final_snap = None
        last_snap = {}
        while time.monotonic() < deadline:
            _, snap = _req_json("GET", f"{base_url}/api/generate-paper/jobs/{job_id}", token, timeout=15.0)
            last_snap = snap
            status = str(snap.get("status") or "").lower()
            if status == "succeeded":
                final_snap = snap
                break
            if status in ("failed", "cancelled"):
                raise AssertionError(f"{section}: job {job_id} ended with {status}: {snap.get('error') or snap}")
            time.sleep(2.0)

        if final_snap is None:
            try:
                _req_json("POST", f"{base_url}/api/generate-paper/jobs/{job_id}/cancel", token, timeout=10.0)
            except Exception:
                pass
            raise TimeoutError(
                f"{section}: job {job_id} timed out after {int(wait_sec)}s "
                f"(last_progress={last_snap.get('progress')} step={last_snap.get('current_step')} msg={last_snap.get('message')})"
            )

        dl_req = urllib.request.Request(
            f"{base_url}/api/generate-paper/jobs/{job_id}/download",
            headers={
                "Authorization": f"Bearer {token}",
                "User-Agent": "OpenCELST-Deploy-Verify/1.0",
            },
            method="GET",
        )
        with urllib.request.urlopen(dl_req, timeout=60.0) as dl_resp:
            assert dl_resp.status == 200, f"{section}: download status {dl_resp.status}"
            zip_bytes = dl_resp.read()

        with tempfile.TemporaryDirectory(prefix=f"ci-aigen-{section}-") as td:
            tmp_zip = Path(td) / f"{paper_id}.zip"
            tmp_zip.write_bytes(zip_bytes)
            errs = validate_pack.validate(str(tmp_zip))
            assert not errs, f"{section}: validate_pack failed: {errs}"
            with zipfile.ZipFile(tmp_zip, "r") as zf:
                names = set(zf.namelist())
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                m_sec = str(manifest.get("section") or "full").strip().lower()
                assert m_sec == section, f"{section}: manifest.section={m_sec!r}"
                mp3s = sorted(n for n in names if n.endswith(".mp3"))
                if section == "part_a":
                    assert mp3s == ["media/partA/audio.mp3"], f"part_a unexpected mp3s: {mp3s}"
                elif section == "part_b":
                    expected_b = sorted(
                        ["media/partB/dialogue.mp3"]
                        + [f"media/partB/reply{i}.mp3" for i in range(1, 4)]
                        + [f"media/partB/question{i}.mp3" for i in range(1, 6)]
                    )
                    assert mp3s == expected_b, f"part_b unexpected mp3s: {mp3s}"
                elif section == "part_c":
                    assert mp3s == ["media/partC/story.mp3"], f"part_c unexpected mp3s: {mp3s}"
                else:
                    assert any(n.startswith("media/partA/") for n in mp3s), f"full missing partA: {mp3s}"
                    assert any(n.startswith("media/partB/") for n in mp3s), f"full missing partB: {mp3s}"
                    assert any(n.startswith("media/partC/") for n in mp3s), f"full missing partC: {mp3s}"
                if section in ("full", "part_a"):
                    pa = manifest.get("partA") or {}
                    vurl = str(pa.get("videoUrl") or "").strip()
                    vs = pa.get("videoSource") or {}
                    assert vurl.startswith("https://download.opencelst.cv/videos/part_a/"), f"{section}: videoUrl not R2 self-hosted: {vurl!r}"
                    assert vs.get("provider") == "r2", f"{section}: videoSource.provider != r2: {vs!r}"
                    vclips = vs.get("clips") or []
                    assert vclips and all(str(c.get("url") or "").startswith("https://download.opencelst.cv/videos/part_a/") for c in vclips), f"{section}: non-R2 clip url in {vclips!r}"
                    vreq = urllib.request.Request(vurl, method="HEAD", headers={"User-Agent": "OpenCELST-Deploy-Verify/1.0"})
                    with urllib.request.urlopen(vreq, timeout=20.0) as vresp:
                        assert vresp.status == 200 and "video/mp4" in vresp.headers.get("Content-Type", "").lower(), f"{section}: bad video HEAD {vresp.status} {vresp.headers.get('Content-Type')}"
        elapsed = time.monotonic() - t0
        print(f"[ai-gen verify OK] section={section} paper_id={paper_id} files={len(mp3s)} elapsed={elapsed:.1f}s", flush=True)
finally:
    _cleanup_generated(created_paper_ids)
    try:
        store.delete_account(user_id=uid, password=tmp_pw)
    except Exception as exc:
        print(f"[warn] cleanup temp user failed: {exc}", flush=True)
PY
)

echo "=== Verify China Release Mirror Endpoints ==="
RELEASES_ROOT="${VPS_RELEASES_ROOT:-/var/www/opencelst-releases}" python3 - <<'PY'
import json, os, re, urllib.request
from pathlib import Path

preview_tag_re = re.compile(r"(?:^|[-_.])(?:alpha|beta|rc|pre|preview|dev|canary|nightly|media)(?:[-_.\d]|$)", re.I)
resolved = {}
for ch in ("preview", "stable"):
    url = f"https://api.opencelst.cv/api/community/release?channel={ch}&force=1"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "OpenCELST-Deploy-Verify/1.0"}), timeout=20) as r:
        data = json.loads(r.read().decode("utf-8"))
    assert data.get("ok") is True, f"{ch}: ok != True"
    tag = str(data.get("tag_name") or "").strip()
    assert tag, f"{ch}: empty tag_name"
    if ch == "stable":
        assert not preview_tag_re.search(tag), f"stable tag looks like prerelease: {tag!r}"
    resolved[ch] = tag
    assets = data.get("assets") or {}
    assert assets, f"{ch}: empty assets"
    for plat, asset_url in assets.items():
        assert "github.com/" not in asset_url, f"{ch}/{plat}: expected China mirror URL, got {asset_url}"
    sample_url = next(iter(assets.values()))
    req = urllib.request.Request(sample_url, method="HEAD", headers={"User-Agent": "OpenCELST-Deploy-Verify/1.0"})
    with urllib.request.urlopen(req, timeout=20) as hr:
        assert hr.status in (200, 302), f"{ch}: mirror HEAD returned {hr.status} for {sample_url}"
    print(f"[release mirror OK] channel={ch} tag={tag} sample={sample_url}", flush=True)

root = Path(os.environ.get("RELEASES_ROOT", "/var/www/opencelst-releases"))
if root.is_dir():
    allowed = {resolved["stable"], resolved["preview"]}
    disk_tags = sorted(c.name for c in root.iterdir() if c.is_dir())
    stale = [t for t in disk_tags if t not in allowed]
    assert not stale, f"stale release dirs remain in {root}: {stale} (allowed={sorted(allowed)})"
    print(f"[release retention OK] disk_tags={disk_tags} allowed={sorted(allowed)}", flush=True)
PY

echo "=== Purge Orphaned Account Data & Check VPS Memory Health ==="
(
  cd "${REPO_DIR}"
  run_as_api_user "${PY_AIGEN_BIN}" - "${REPO_DIR}" <<'PY_HYGIENE'
import json, sys
from pathlib import Path

repo_dir = Path(sys.argv[1])
sys.path.insert(0, str(repo_dir))
from server import auth_core

data_dir = repo_dir / "server" / "data"
db_path = data_dir / "accounts.db"
if db_path.is_file():
    store = auth_core.AccountStore(db_path=db_path, avatar_dir=data_dir / "avatars")
    summary = store.purge_orphaned_account_data(
        assistant_assets_dir=data_dir / "assistant_assets",
        feedback_dir=data_dir / "feedback",
    )
    print(f"[orphan cleanup OK] {json.dumps(summary, ensure_ascii=False)}", flush=True)
else:
    print("[orphan cleanup] accounts.db not present; skipping", flush=True)
PY_HYGIENE
)
if command -v free >/dev/null 2>&1; then
  echo "--- VPS Memory (free -m) ---"
  free -m || true
fi
if command -v systemctl >/dev/null 2>&1; then
  API_MEM_BYTES="$(systemctl show -p MemoryCurrent --value "$API_SERVICE" 2>/dev/null || true)"
  API_MAIN_PID="$(systemctl show -p MainPID --value "$API_SERVICE" 2>/dev/null || true)"
  API_RSS_KB=""
  if [ -n "$API_MAIN_PID" ] && [ "$API_MAIN_PID" != "0" ] && [ -r "/proc/${API_MAIN_PID}/status" ]; then
    API_RSS_KB="$(awk '/^VmRSS:/ {print $2}' "/proc/${API_MAIN_PID}/status" 2>/dev/null || true)"
  fi
  python3 - "$API_SERVICE" "$API_MEM_BYTES" "$API_RSS_KB" <<'PY_MEM'
import sys

svc, mem_raw, rss_raw = sys.argv[1], sys.argv[2].strip(), sys.argv[3].strip()
parts = [f"service={svc}"]
rss_mib = None
if mem_raw.isdigit():
    parts.append(f"MemoryCurrent={int(mem_raw) / (1024 * 1024):.1f}MiB")
if rss_raw.isdigit():
    rss_mib = int(rss_raw) / 1024.0
    parts.append(f"VmRSS={rss_mib:.1f}MiB")
print("[vps memory] " + " ".join(parts), flush=True)
if rss_mib is not None and rss_mib > 380.0:
    print(f"[warn] {svc} VmRSS {rss_mib:.1f}MiB exceeds MemoryHigh=380M", file=sys.stderr, flush=True)
PY_MEM
fi

echo "=== Deploy Complete ==="
echo "  commit:       ${DEPLOYED_SHA}"
echo "  build_number: ${BUILD_NUMBER}"
echo "  api_service:  ${API_SERVICE} (healthy)"
echo "  app_web_root: ${APP_WEB_ROOT}"
