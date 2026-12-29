#!/usr/bin/env python3
"""OpenCELST Premium 会员与兑换码管理 CLI（纯标准库）。

用法示例：
  python3 server/manage_pro.py generate --days 30 --count 5 --note "内测赠送"
  python3 server/manage_pro.py list-codes --status unused
  python3 server/manage_pro.py revoke-code Premium-XXXX-XXXX-XXXX
  python3 server/manage_pro.py grant --user Alice --days 30
  python3 server/manage_pro.py grant --user Alice --permanent
  python3 server/manage_pro.py grant --user Alice --clear
  python3 server/manage_pro.py show-user --user ZZY
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Optional

SERVER_DIR = Path(__file__).resolve().parent
ROOT_DIR = SERVER_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from server import auth_core as core  # noqa: E402


def _load_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _resolve_db_path(explicit: Optional[str]) -> Path:
    if explicit:
        return Path(explicit)
    env_file = _load_env_file(SERVER_DIR / ".env")
    auth_db = os.environ.get("AUTH_DB_PATH") or env_file.get("AUTH_DB_PATH")
    if auth_db:
        return Path(auth_db)
    data_dir = os.environ.get("COMMUNITY_DATA_DIR") or env_file.get("COMMUNITY_DATA_DIR")
    if data_dir:
        return Path(data_dir) / "accounts.db"
    return SERVER_DIR / "data" / "accounts.db"


def _open_store(db_path: Path) -> core.AccountStore:
    env_file = _load_env_file(SERVER_DIR / ".env")
    secret = (
        os.environ.get("AUTH_SECRET")
        or env_file.get("AUTH_SECRET")
        or os.environ.get("FEEDBACK_KEY_PEPPER")
        or env_file.get("FEEDBACK_KEY_PEPPER")
        or "oc-auth-local-dev-secret"
    )
    return core.AccountStore(db_path, secret=secret)


def _cmd_generate(store: core.AccountStore, args: argparse.Namespace) -> int:
    codes = store.create_redeem_codes(
        count=args.count,
        duration_days=args.days,
        note=args.note,
    )
    print(f"已生成 {len(codes)} 个 Premium 兑换码（有效期 +{args.days} 天）:")
    for item in codes:
        note_part = f"  [{item['note']}]" if item["note"] else ""
        print(f"  {item['code']}  (hash={item['code_hash_prefix']}){note_part}")
    return 0


def _cmd_list_codes(store: core.AccountStore, args: argparse.Namespace) -> int:
    rows = store.list_redeem_codes(status=args.status, limit=args.limit)
    if not rows:
        print("暂无符合条件的兑换码")
        return 0
    print(f"共 {len(rows)} 条兑换码（筛选：{args.status}）：")
    for r in rows:
        extra = ""
        if r["status"] == "redeemed":
            who = r["redeemed_username"] or r["redeemed_by"] or "-"
            extra = f"  兑换者={who} 时间={core.format_shanghai_time(r['redeemed_at'])}"
        elif r["status"] == "revoked":
            extra = f"  作废时间={core.format_shanghai_time(r['revoked_at'])}"
        note_part = f"  备注={r['note']}" if r["note"] else ""
        print(
            f"  [{r['status']}] {r['code_hint']}  +{r['duration_days']}天  "
            f"hash={r['code_hash_prefix']}{extra}{note_part}"
        )
    return 0


def _cmd_revoke_code(store: core.AccountStore, args: argparse.Namespace) -> int:
    ok = store.revoke_redeem_code(args.code)
    if ok:
        print("已成功作废兑换码")
        return 0
    print("未找到可用的未使用兑换码（可能不存在、已兑换或已作废）", file=sys.stderr)
    return 1


def _format_user_summary(pub: dict) -> str:
    status = pub["pro_status"]
    if status == "permanent":
        pro_desc = "永久 Premium"
    elif status == "active":
        pro_desc = f"限时 Premium（到期：{core.format_shanghai_time(pub['pro_expires_at'])} UTC+8）"
    elif status == "expired":
        pro_desc = f"已到期（原到期：{core.format_shanghai_time(pub['pro_expires_at'])} UTC+8）"
    else:
        pro_desc = "免费版"
    q = pub["quota"]
    ai_desc = "不限" if q["ai_gen_limit"] is None else f"{q['ai_gen_used']}/{q['ai_gen_limit']}"
    exam_desc = "不限" if q["daily_exam_limit"] is None else f"{q['daily_exam_used']}/{q['daily_exam_limit']}"
    return (
        f"用户：{pub['username']} (ID: {pub['user_id']})\n"
        f"邮箱：{pub['email'] or '未绑定'}\n"
        f"邮箱换绑次数：{pub.get('email_change_count', 0)}（剩余免费：{pub.get('email_free_changes_remaining', 0)}，最近解绑：{pub.get('last_unbound_email') or '无'}）\n"
        f"会员状态：{pro_desc}\n"
        f"AI 生卷：{ai_desc}\n"
        f"今日模考（{q['daily_exam_day']}）：{exam_desc}\n"
        f"已生成 AI 卷：{', '.join(q['allowed_ai_paper_ids']) or '无'}"
    )


def _cmd_grant(store: core.AccountStore, args: argparse.Namespace) -> int:
    if not args.clear and not args.permanent and args.days is None:
        print("请至少指定 --days、--permanent 或 --clear 之一", file=sys.stderr)
        return 2
    row = store.set_user_pro(
        identifier=args.user,
        permanent=True if args.permanent else None,
        add_days=args.days,
        clear=bool(args.clear),
    )
    print("已更新用户 Premium 权益：")
    print(_format_user_summary(store.public_user_dict(row)))
    return 0


def _cmd_show_user(store: core.AccountStore, args: argparse.Namespace) -> int:
    row = store.find_user_by_identifier(args.user)
    if not row:
        print(f"未找到用户：{args.user}", file=sys.stderr)
        return 1
    print(_format_user_summary(store.public_user_dict(row)))
    return 0


def _cmd_reset_email_bind(store: core.AccountStore, args: argparse.Namespace) -> int:
    row = store.find_user_by_identifier(args.user)
    if not row:
        print(f"未找到用户：{args.user}", file=sys.stderr)
        return 1
    updated = store.reset_email_bind_quota(str(row["user_id"]), count=args.count)
    print("已重置用户邮箱换绑次数与冷却：")
    print(_format_user_summary(store.public_user_dict(updated)))
    return 0


def _cmd_set_theme(args: argparse.Namespace) -> int:
    import copy
    import json

    from server import featured_theme_core

    has_patch_flags = any(
        [
            args.name is not None,
            args.label is not None,
            args.badge is not None,
            args.id is not None,
            bool(args.disable),
        ]
    )
    target = featured_theme_core.featured_theme_file_path()

    if args.file:
        src = Path(args.file)
        if not src.is_file():
            print(f"未找到主题配置文件：{src}", file=sys.stderr)
            return 1
        raw = json.loads(src.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            print("主题配置 JSON 必须为对象", file=sys.stderr)
            return 1
    elif has_patch_flags:
        raw = None
        if target.is_file():
            try:
                loaded = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    raw = loaded
            except (OSError, ValueError):
                raw = None
        if raw is None:
            raw = copy.deepcopy(featured_theme_core.DEFAULT_FEATURED_THEME)
    else:
        print("请提供 --file，或至少指定 --name / --label / --badge / --id / --disable 之一", file=sys.stderr)
        return 1

    if args.disable:
        raw["active"] = False
    else:
        if args.name is not None:
            raw["name"] = args.name.strip()
            raw["active"] = True
            if args.label is None:
                raw.pop("label", None)
        if args.label is not None:
            cleaned_label = args.label.strip()
            if cleaned_label:
                raw["label"] = cleaned_label
            else:
                raw.pop("label", None)
        if args.badge is not None:
            raw["badge"] = args.badge.strip()
        if args.id is not None:
            raw["id"] = args.id.strip()

    if not args.file and has_patch_flags:
        try:
            raw["version"] = int(raw.get("version") or 1) + 1
        except (TypeError, ValueError):
            raw["version"] = 2

    saved_path = featured_theme_core.save_featured_theme_file(raw)
    print(f"已更新限定主题配置：{saved_path}")
    return 0


def _cmd_show_theme() -> int:
    import json

    from server import featured_theme_core

    theme = featured_theme_core.load_featured_theme()
    print(json.dumps(theme, ensure_ascii=False, indent=2))
    return 0


def _cmd_clear_theme() -> int:
    from server import featured_theme_core

    cleared, target = featured_theme_core.clear_featured_theme_file()
    if cleared:
        print(f"已清除限定主题覆盖文件：{target}")
    else:
        print("当前无限定主题覆盖文件")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="OpenCELST Premium 会员与兑换码管理 CLI")
    parser.add_argument("--db", default=None, help="accounts.db 路径（默认读取 server/.env 或 server/data/accounts.db）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="批量生成 Premium 兑换码")
    p_gen.add_argument("--days", type=int, required=True, help="每个兑换码增加的 Premium 天数（1–3650）")
    p_gen.add_argument("--count", type=int, default=1, help="生成数量（默认 1，最多 500）")
    p_gen.add_argument("--note", default="", help="可选备注")

    p_list = sub.add_parser("list-codes", help="列出兑换码状态")
    p_list.add_argument("--status", choices=["all", "unused", "redeemed", "revoked"], default="all")
    p_list.add_argument("--limit", type=int, default=100)

    p_rev = sub.add_parser("revoke-code", help="作废未使用的兑换码（支持明文码或哈希前缀）")
    p_rev.add_argument("code", help="兑换码明文或至少 8 位哈希前缀")

    p_grant = sub.add_parser("grant", help="手动授予、续期、设为永久或清除用户 Premium")
    p_grant.add_argument("--user", required=True, help="用户名、8 位 ID 或邮箱")
    p_grant.add_argument("--days", type=int, default=None, help="增加 Premium 天数")
    p_grant.add_argument("--permanent", action="store_true", help="设为永久 Premium")
    p_grant.add_argument("--clear", action="store_true", help="清除 Premium 权益")

    p_show = sub.add_parser("show-user", help="查看用户 Premium 状态与配额")
    p_show.add_argument("--user", required=True, help="用户名、8 位 ID 或邮箱")

    p_reset_email = sub.add_parser("reset-email-bind", help="重置用户邮箱换绑次数与周期冷却")
    p_reset_email.add_argument("--user", required=True, help="用户名、8 位 ID 或邮箱")
    p_reset_email.add_argument("--count", type=int, default=0, help="重置后的已换绑次数（默认 0）")

    p_set_theme = sub.add_parser("set-theme", help="更新服务端下发的限定主题 JSON")
    p_set_theme.add_argument("--file", default=None, help="主题 JSON 文件路径（可选，可单独传 --name 等字段做增量修改）")
    p_set_theme.add_argument("--name", default=None, help="更新主题展示后缀（如：春节限定），前端显示为「特色主题•<name>」")
    p_set_theme.add_argument("--label", default=None, help="显式指定前端设置页展示短标签（优先于 name）")
    p_set_theme.add_argument("--badge", default=None, help="更新主题角标文案")
    p_set_theme.add_argument("--id", default=None, help="更新主题 ID")
    p_set_theme.add_argument("--disable", action="store_true", help="下线当前特色主题（active=false）")

    sub.add_parser("show-theme", help="查看当前生效的限定主题配置")
    sub.add_parser("clear-theme", help="移除服务端限定主题覆盖文件")

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "set-theme":
        return _cmd_set_theme(args)
    if args.command == "show-theme":
        return _cmd_show_theme()
    if args.command == "clear-theme":
        return _cmd_clear_theme()
    db_path = _resolve_db_path(args.db)
    store = _open_store(db_path)
    try:
        if args.command == "generate":
            return _cmd_generate(store, args)
        if args.command == "list-codes":
            return _cmd_list_codes(store, args)
        if args.command == "revoke-code":
            return _cmd_revoke_code(store, args)
        if args.command == "grant":
            return _cmd_grant(store, args)
        if args.command == "show-user":
            return _cmd_show_user(store, args)
        if args.command == "reset-email-bind":
            return _cmd_reset_email_bind(store, args)
        return 2
    except core.AuthError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
