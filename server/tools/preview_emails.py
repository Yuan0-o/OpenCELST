#!/usr/bin/env python3
"""生成 11 封邮件（注册/绑定/更换/解绑/重置密码/注销账号验证码 + 更换通知/Premium感谢/解绑通知/注销确认/欢迎）× 浅色/深色预览页到 server/generated_mail_preview/。"""
from __future__ import annotations

import argparse
import datetime as _dt
import html as _html
import os
import re
import shutil
import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
SERVER_DIR = TOOLS_DIR.parent
ROOT_DIR = SERVER_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from server import auth_core as ac  # noqa: E402


def _force_dark_html(raw_html: str) -> str:
    """将 @media (prefers-color-scheme: dark) 规则转为强制生效，便于在任意浏览器中静态对比深色模式。"""
    # Wrap dark media block contents unconditionally by changing the media query to `all`
    patched = re.sub(
        r"@media\s*\(\s*prefers-color-scheme\s*:\s*dark\s*\)",
        "@media all",
        raw_html,
    )
    patched = patched.replace(
        '<meta name="color-scheme" content="light dark">',
        '<meta name="color-scheme" content="dark">',
    )
    return patched


def _rewrite_assets_for_local(raw_html: str) -> str:
    base = ac._mail_asset_base()
    for fn in ("logo@2x.png", "noise.png", "founder1.jpg", "founder2.jpg", "copy.html"):
        raw_html = raw_html.replace(f"{base}/{fn}", f"assets/{fn}")
    return raw_html


def generate_previews(out_dir: Path, *, local_assets: bool = True) -> list[dict[str, str]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    if local_assets:
        assets_dir = out_dir / "assets"
        assets_dir.mkdir(parents=True, exist_ok=True)
        mail_src_dir = ROOT_DIR / "landing" / "mail"
        for fn in ("logo@2x.png", "noise.png", "founder1.jpg", "founder2.jpg", "copy.html"):
            src = mail_src_dir / fn
            if src.is_file():
                shutil.copy2(src, assets_dir / fn)

    fixed_ts = int(_dt.datetime(2026, 12, 25, 13, 21, tzinfo=_dt.timezone.utc).timestamp())

    samples: list[tuple[str, str, tuple[str, str, str]]] = [
        (
            "verification_bind_signup",
            "验证码 · 注册账号 (bind_signup)",
            ac.render_verification_email(
                "694572",
                nickname="Yuan123abc",
                purpose="bind_signup",
                email="yuan@example.com",
                ip="162.120.201.60",
                device="Web · iOS · Safari",
                location="CN, Shantou, Guangdong",
                request_ts=fixed_ts,
            ),
        ),
        (
            "verification_bind_account",
            "验证码 · 绑定邮箱 (bind_account)",
            ac.render_verification_email(
                "694572",
                nickname="Yuan123abc",
                purpose="bind_account",
                email="yuan@example.com",
                user_id="10002026",
                ip="162.120.201.60",
                device="Android 客户端",
                location="JP",
                request_ts=fixed_ts,
            ),
        ),
        (
            "verification_change_email",
            "验证码 · 更换邮箱 (change_email)",
            ac.render_verification_email(
                "694572",
                nickname="Yuan123abc",
                purpose="change_email",
                email="new-yuan@example.com",
                user_id="10002026",
                ip="162.120.201.60",
                device="Android 客户端",
                location="CN, Shantou, Guangdong",
                request_ts=fixed_ts,
            ),
        ),
        (
            "email_changed",
            "绑定邮箱已更新通知 (email_changed)",
            ac.render_email_changed_email(
                "Yuan123abc",
                "10002026",
                "new-yuan@example.com",
                changed_ts=fixed_ts,
            ),
        ),
        (
            "premium_thank_you",
            "OpenCELST Premium 感谢邮件",
            ac.render_premium_thank_you_email(
                "Yuan123abc",
                "10002026",
                duration_days=90,
                expires_at=fixed_ts + 90 * 86400,
            ),
        ),
        (
            "verification_unbind_email",
            "验证码 · 解绑邮箱 (unbind_email)",
            ac.render_verification_email(
                "694572",
                nickname="Yuan123abc",
                purpose="unbind_email",
                email="yuan@example.com",
                user_id="10002026",
                ip="162.120.201.60",
                device="iOS 客户端",
                location="CN, Shantou, Guangdong",
                request_ts=fixed_ts,
            ),
        ),
        (
            "email_unbound",
            "邮箱解绑安全通知 (email_unbound)",
            ac.render_email_unbound_email(
                "Yuan123abc",
                "10002026",
                "yuan@example.com",
                unbound_ts=fixed_ts,
            ),
        ),
        (
            "verification_reset_password",
            "验证码 · 重置密码 (reset_password)",
            ac.render_verification_email(
                "694572",
                nickname="Yuan123abc",
                purpose="reset_password",
                email="yuan@example.com",
                user_id="10002026",
                ip="162.120.201.60",
                device="Windows 客户端",
                location="CN, Guangzhou, Guangdong",
                request_ts=fixed_ts,
            ),
        ),
        (
            "password_changed",
            "登录密码已修改通知 (password_changed)",
            ac.render_password_changed_email(
                "Yuan123abc",
                "10002026",
                method="change",
                ip="162.120.201.60",
                device="MacOS 客户端",
                location="CN, Shantou, Guangdong",
                changed_ts=fixed_ts,
            ),
        ),
        (
            "password_reset_done",
            "登录密码已重置通知 (password_reset_done)",
            ac.render_password_changed_email(
                "Yuan123abc",
                "10002026",
                method="reset",
                ip="162.120.201.60",
                device="Windows 客户端",
                location="CN, Guangzhou, Guangdong",
                changed_ts=fixed_ts,
            ),
        ),
        (
            "verification_delete_account",
            "验证码 · 注销账号 (delete_account)",
            ac.render_verification_email(
                "694572",
                nickname="Yuan123abc",
                purpose="delete_account",
                email="yuan@example.com",
                user_id="10002026",
                ip="162.120.201.60",
                device="iOS 客户端",
                location="CN, Shantou, Guangdong",
                request_ts=fixed_ts,
            ),
        ),
        (
            "account_deleted",
            "账号注销确认邮件 (account_deleted)",
            ac.render_account_deleted_email(
                "Yuan123abc",
                "10002026",
                "yuan@example.com",
                deleted_ts=fixed_ts,
            ),
        ),
        (
            "verification_email_login",
            "验证码 · 邮箱登录 (email_login)",
            ac.render_verification_email(
                "482910",
                nickname="Yuan123abc",
                purpose="email_login",
                email="yuan@example.com",
                user_id="10002026",
                ip="162.120.201.60",
                device="iOS 客户端",
                location="CN, Shantou, Guangdong",
                request_ts=fixed_ts,
            ),
        ),
        (
            "invite_reward_inviter",
            "好友邀请奖励 · 邀请人 (invite_reward)",
            ac.render_invite_reward_email(
                "Yuan123abc",
                "10002026",
                role="inviter",
                partner_nickname="Alice",
                reward_days=7,
                voucher_code="Premium-K7M4-Q9W2-X8N5",
                invite_code="INV-A7K9-M2P4",
            ),
        ),
        (
            "invite_reward_invitee",
            "好友邀请奖励 · 受邀人 (invite_reward)",
            ac.render_invite_reward_email(
                "Alice",
                "10002088",
                role="invitee",
                partner_nickname="Yuan123abc",
                reward_days=7,
                voucher_code="Premium-P3R6-T8V4-Y2H9",
                invite_code="INV-A7K9-M2P4",
            ),
        ),
        (
            "account_banned",
            "账号封禁安全通知 (account_banned)",
            ac.render_account_banned_email(
                "Yuan123abc",
                "10002026",
                reason="30 分钟内检测到 4 个不同网络环境频繁切换，疑似多人共享账号",
                banned_at=fixed_ts,
            ),
        ),
        (
            "account_unbanned",
            "账号解封恢复通知 (account_unbanned)",
            ac.render_account_unbanned_email(
                "Yuan123abc",
                "10002026",
                unbanned_at=fixed_ts,
            ),
        ),
        (
            "welcome",
            "欢迎邮件 (welcome)",
            ac.render_welcome_email("ZZY", "12345678"),
        ),
    ]

    manifest: list[dict[str, str]] = []
    cards_html: list[str] = []

    for slug, title, (subject, html_body, text_body) in samples:
        size_kb = len(html_body.encode("utf-8")) / 1024.0
        light_html = _rewrite_assets_for_local(html_body) if local_assets else html_body
        dark_html = _force_dark_html(light_html)

        light_name = f"{slug}.light.html"
        dark_name = f"{slug}.dark.html"
        txt_name = f"{slug}.txt"

        (out_dir / light_name).write_text(light_html, encoding="utf-8")
        (out_dir / dark_name).write_text(dark_html, encoding="utf-8")
        (out_dir / txt_name).write_text(text_body, encoding="utf-8")

        manifest.append(
            {
                "slug": slug,
                "title": title,
                "subject": subject,
                "light": light_name,
                "dark": dark_name,
                "text": txt_name,
                "kb": f"{size_kb:.1f} KB",
            }
        )

        cards_html.append(
            f"""
            <section class="group">
              <div class="group-head">
                <div>
                  <h2>{_html.escape(title)}</h2>
                  <p class="meta">主题：<code>{_html.escape(subject)}</code> &middot; HTML 体积：<strong>{size_kb:.1f} KB</strong> &middot; <a href="{txt_name}" target="_blank">纯文本版</a></p>
                </div>
              </div>
              <div class="pair">
                <div class="pane">
                  <div class="pane-label">Light · <a href="{light_name}" target="_blank">单独打开</a></div>
                  <iframe src="{light_name}" loading="lazy"></iframe>
                </div>
                <div class="pane dark">
                  <div class="pane-label">Dark · <a href="{dark_name}" target="_blank">单独打开</a></div>
                  <iframe src="{dark_name}" loading="lazy"></iframe>
                </div>
              </div>
            </section>
            """
        )

    index_html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>OpenCELST 邮件预览（浅色 / 深色）</title>
<style>
  * {{ box-sizing: border-box; -webkit-tap-highlight-color: transparent !important; outline: none !important; }}
  body {{ margin: 0; padding: 28px 24px 64px; background: #F2F2F7; color: #000; font-family: -apple-system, BlinkMacSystemFont, 'SF Pro Text', 'PingFang SC', sans-serif; }}
  h1 {{ margin: 0 0 6px; font-size: 26px; letter-spacing: -0.02em; }}
  .sub {{ margin: 0 0 28px; color: #6E6E73; font-size: 14px; }}
  .group {{ margin: 0 0 36px; }}
  .group-head h2 {{ margin: 0 0 4px; font-size: 18px; }}
  .meta {{ margin: 0 0 12px; color: #6E6E73; font-size: 13px; }}
  .meta code {{ background: rgba(0,0,0,0.06); padding: 2px 6px; border-radius: 6px; color: #000; }}
  .pair {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); gap: 18px; }}
  .pane {{ background: #FFF; border: 1px solid rgba(60,60,67,0.12); border-radius: 18px; overflow: hidden; }}
  .pane.dark {{ background: #1C1C1E; color: #FFF; border-color: rgba(255,255,255,0.12); }}
  .pane-label {{ padding: 10px 16px; font-size: 12px; font-weight: 600; border-bottom: 1px solid rgba(60,60,67,0.12); }}
  .pane.dark .pane-label {{ border-bottom-color: rgba(255,255,255,0.12); }}
  a {{ color: #007AFF; text-decoration: none; }}
  iframe {{ display: block; width: 100%; height: 960px; border: 0; }}
</style>
</head>
<body>
  <h1>OpenCELST 邮件视觉预览</h1>
  <p class="sub">共 8 封邮件（5 种验证码 + 解绑通知 + 注销确认 + 欢迎邮件）× 浅色 / 深色对比。可通过环境变量 <code>MAIL_CODE_IN_SUBJECT=0</code> 测试保守主题。</p>
  {"".join(cards_html)}
</body>
</html>"""
    (out_dir / "index.html").write_text(index_html, encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate OpenCELST HTML/text email previews.")
    parser.add_argument(
        "--out",
        type=Path,
        default=SERVER_DIR / "generated_mail_preview",
        help="Output directory (default: server/generated_mail_preview)",
    )
    parser.add_argument(
        "--remote-assets",
        action="store_true",
        help="Keep remote https://opencelst.cv/mail/ URLs instead of local assets/",
    )
    args = parser.parse_args(argv)
    items = generate_previews(args.out, local_assets=not args.remote_assets)
    for item in items:
        print(f"[preview] {item['slug']:28s} | {item['kb']:>8s} | {item['subject']}")
    print(f"Preview dashboard: {args.out / 'index.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
