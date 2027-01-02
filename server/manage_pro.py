#!/usr/bin/env python3
"""OpenCELST Premium 会员与兑换码管理 CLI（纯标准库）。

用法示例：
  python3 server/manage_pro.py generate --days 30 --count 5 --note "内测赠送"
  python3 server/manage_pro.py generate --days 30 --max-uses 10 --note "活动券限10个账号"
  python3 server/manage_pro.py show-code Premium-XXXX-XXXX-XXXX
  python3 server/manage_pro.py set-code-uses Premium-XXXX-XXXX-XXXX --max-uses 20
  python3 server/manage_pro.py list-codes --status unused
  python3 server/manage_pro.py revoke-code Premium-XXXX-XXXX-XXXX
  python3 server/manage_pro.py grant --user Alice --days 30
  python3 server/manage_pro.py grant --user Alice --permanent
  python3 server/manage_pro.py grant --user Alice --clear
  python3 server/manage_pro.py show-user --user ZZY
  python3 server/manage_pro.py spark-policy --restrict
  python3 server/manage_pro.py spark-policy --open
  python3 server/manage_pro.py spark-access --user Alice --on
  python3 server/manage_pro.py spark-access --user Alice --off
  python3 server/manage_pro.py spark-access --user Alice --default
  python3 server/manage_pro.py list-spark-users
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from typing import Optional

SERVER_DIR = Path(__file__).resolve().parent
ROOT_DIR = SERVER_DIR.parent
DEFAULT_VAULT_ENV_PATH = Path("/etc/opencelst/secrets.env")
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from server import auth_core as core  # noqa: E402


def _load_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for raw in content.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _load_runtime_env() -> dict[str, str]:
    merged: dict[str, str] = {}
    merged.update(_load_env_file(DEFAULT_VAULT_ENV_PATH))
    merged.update(_load_env_file(SERVER_DIR / ".env"))
    for k, v in os.environ.items():
        if v:
            merged[k] = v
    return merged


def _resolve_db_path(explicit: Optional[str]) -> Path:
    if explicit:
        return Path(explicit)
    runtime_env = _load_runtime_env()
    auth_db = runtime_env.get("AUTH_DB_PATH")
    if auth_db:
        return Path(auth_db)
    data_dir = runtime_env.get("COMMUNITY_DATA_DIR")
    if data_dir:
        return Path(data_dir) / "accounts.db"
    return SERVER_DIR / "data" / "accounts.db"


def _open_store(db_path: Path) -> core.AccountStore:
    runtime_env = _load_runtime_env()
    secret = (
        runtime_env.get("AUTH_SECRET")
        or runtime_env.get("FEEDBACK_KEY_PEPPER")
        or "oc-auth-local-dev-secret"
    )
    return core.AccountStore(db_path, secret=secret)


def _send_account_email_sync(
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    *,
    env: Optional[dict[str, str]] = None,
) -> bool:
    try:
        from server import mail_router

        return bool(
            asyncio.run(
                mail_router.send_email(
                    to_email,
                    subject,
                    html_body,
                    text_body,
                    sender="noreply",
                    env=env,
                )
            )
        )
    except Exception as exc:  # noqa: BLE001
        print(f"警告：发送通知邮件时出现异常（{type(exc).__name__}）", file=sys.stderr)
        return False


def _cmd_generate(store: core.AccountStore, args: argparse.Namespace) -> int:
    reusable = bool(getattr(args, "reusable", False))
    max_uses = getattr(args, "max_uses", None)
    stackable = not bool(getattr(args, "non_stackable", False))
    codes = store.create_redeem_codes(
        count=args.count,
        duration_days=args.days,
        note=args.note,
        reusable=reusable,
        max_uses=max_uses,
        stackable=stackable,
    )
    stack_label = "可叠加" if stackable else "不可叠加"
    reusable_eff = bool(codes[0]["reusable"]) if codes else reusable
    max_uses_eff = int(codes[0]["max_uses"]) if codes else (0 if max_uses is None else int(max_uses))
    reuse_label = ""
    if reusable_eff:
        cap = "不限总人数" if max_uses_eff <= 0 else f"最多 {max_uses_eff} 人"
        reuse_label = f"，可重复/{cap}/每号限1次"
    print(f"已生成 {len(codes)} 个 Premium 兑换码（有效期 +{args.days} 天，{stack_label}{reuse_label}）:")
    for item in codes:
        note_part = f"  [{item['note']}]" if item["note"] else ""
        print(f"  {item['code']}  (hash={item['code_hash_prefix']}){note_part}")
    return 0


def _format_code_usage(r: dict) -> str:
    used = int(r.get("use_count") or 0)
    max_u = int(r.get("max_uses") or 0)
    if r.get("reusable") and max_u <= 0:
        return f"已用 {used} / 不限"
    rem = r.get("remaining_uses")
    if rem is None:
        rem = max(0, max_u - used)
    return f"已用 {used} / 上限 {max_u}（剩余 {rem}）"


def _cmd_show_code(store: core.AccountStore, args: argparse.Namespace) -> int:
    detail = store.get_redeem_code_detail(args.code, uses_limit=args.limit)
    stack_label = "可叠加" if detail.get("stackable", True) else "不可叠加"
    mode_label = "多账号可重复（每号限1次）" if detail.get("reusable") else "一次性"
    print(
        f"兑换码：{detail['code_hint']}  (hash={detail['code_hash_prefix']})\n"
        f"状态：{detail['status']}  面额：+{detail['duration_days']}天  [{mode_label} / {stack_label}]\n"
        f"使用进度：{_format_code_usage(detail)}"
    )
    if detail.get("note"):
        print(f"备注：{detail['note']}")
    if detail.get("revoked_at"):
        print(f"作废时间：{core.format_shanghai_time(detail['revoked_at'])} UTC+8")
    uses = detail.get("uses") or []
    print(f"兑换记录 ({len(uses)})：")
    if not uses:
        print("  暂无兑换记录")
    else:
        for u in uses:
            who = u.get("username") or u["user_id"]
            em = u.get("email") or "未绑邮箱"
            print(
                f"  - {who} (ID: {u['user_id']})  邮箱={em}  时间={core.format_shanghai_time(u['redeemed_at'])} UTC+8"
            )
    return 0


def _cmd_set_code_uses(store: core.AccountStore, args: argparse.Namespace) -> int:
    updated = store.update_redeem_code_max_uses(args.code, max_uses=args.max_uses)
    mode_label = "多账号可重复（每号限1次）" if updated.get("reusable") else "一次性"
    print(
        f"已更新兑换码最大使用次数：{updated['code_hint']}  (hash={updated['code_hash_prefix']})\n"
        f"状态：{updated['status']}  类型：{mode_label}  使用进度：{_format_code_usage(updated)}"
    )
    return 0


def _cmd_list_codes(store: core.AccountStore, args: argparse.Namespace) -> int:
    rows = store.list_redeem_codes(status=args.status, limit=args.limit)
    if not rows:
        print("暂无符合条件的兑换码")
        return 0
    print(f"共 {len(rows)} 条兑换码（筛选：{args.status}）：")
    for r in rows:
        extra = ""
        if r.get("reusable"):
            cap = "不限" if int(r.get("max_uses") or 0) <= 0 else str(r["max_uses"])
            extra += f"  [可重复 {r.get('use_count', 0)}/{cap}]"
        if not r.get("stackable", True):
            extra += "  [不可叠加]"
        if r["status"] == "redeemed":
            who = r["redeemed_username"] or r["redeemed_by"] or "-"
            extra += f"  兑换者={who} 时间={core.format_shanghai_time(r['redeemed_at'])}"
        elif r["status"] == "revoked":
            extra += f"  作废时间={core.format_shanghai_time(r['revoked_at'])}"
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


def _format_user_summary(pub: dict, *, store: Optional[core.AccountStore] = None) -> str:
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
    spark_enabled = pub.get("builtin_spark_enabled", True)
    spark_override = pub.get("builtin_spark_override")
    if spark_override is True:
        spark_desc = "允许（已单独开启）"
    elif spark_override is False:
        spark_desc = "禁止（已单独关闭）"
    elif spark_enabled:
        spark_desc = "允许（默认开放）"
    else:
        spark_desc = "禁止（全局仅限白名单）"
    extra_lines: list[str] = []
    if store is not None:
        uid = str(pub["user_id"])
        row = store.get_user_row(uid)
        if row is not None:
            ban_desc = (
                f"已封禁（原因：{row['ban_reason'] or '-'}，操作方：{row['banned_by'] or '-'}）"
                if row["banned_at"] is not None
                else "正常"
            )
            wl_desc = "是（免检多 IP / 多设备自动封禁）" if store.is_user_whitelisted(uid) else "否"
            extra_lines.append(f"账号状态：{ban_desc}")
            extra_lines.append(f"用户白名单：{wl_desc}")
    base = (
        f"用户：{pub['username']} (ID: {pub['user_id']})\n"
        f"邮箱：{pub['email'] or '未绑定'}\n"
        f"邮箱换绑次数：{pub.get('email_change_count', 0)}（剩余免费：{pub.get('email_free_changes_remaining', 0)}，最近解绑：{pub.get('last_unbound_email') or '无'}）\n"
        f"会员状态：{pro_desc}\n"
        f"内置 Spark：{spark_desc}\n"
        f"AI 生卷：{ai_desc}\n"
        f"今日模考（{q['daily_exam_day']}）：{exam_desc}\n"
        f"已生成 AI 卷：{', '.join(q['allowed_ai_paper_ids']) or '无'}"
    )
    return base + ("\n" + "\n".join(extra_lines) if extra_lines else "")


def _cmd_grant(store: core.AccountStore, args: argparse.Namespace) -> int:
    if not args.clear and not args.permanent and args.days is None:
        print("请至少指定 --days、--permanent 或 --clear 之一", file=sys.stderr)
        return 2
    row = store.set_user_pro(
        identifier=args.user,
        permanent=True if args.permanent else None,
        add_days=args.days,
        clear=bool(args.clear),
        stack=not bool(getattr(args, "no_stack", False)),
    )
    print("已更新用户 Premium 权益：")
    print(_format_user_summary(store.public_user_dict(row)))
    return 0


def _cmd_show_user(store: core.AccountStore, args: argparse.Namespace) -> int:
    row = store.find_user_by_identifier(args.user)
    if not row:
        print(f"未找到用户：{args.user}", file=sys.stderr)
        return 1
    print(_format_user_summary(store.public_user_dict(row), store=store))
    return 0


def _print_spark_policy_summary(data: dict) -> None:
    mode = "仅限白名单用户可用" if data["restricted"] else "默认全员开放（可单独关闭）"
    print(f"内置 Spark 全局策略：{mode}")
    allowed = data.get("allowed_users") or []
    denied = data.get("denied_users") or []
    print(f"已单独开启（白名单）({len(allowed)})：")
    for u in allowed:
        print(f"  + {u['username']} (ID: {u['user_id']})  邮箱={u['email'] or '未绑'}")
    print(f"已单独关闭（黑名单）({len(denied)})：")
    for u in denied:
        print(f"  - {u['username']} (ID: {u['user_id']})  邮箱={u['email'] or '未绑'}")


def _cmd_spark_policy(store: core.AccountStore, args: argparse.Namespace) -> int:
    if args.restrict:
        store.set_builtin_spark_restricted(True, actor="admin:cli")
    elif args.open:
        store.set_builtin_spark_restricted(False, actor="admin:cli")
    _print_spark_policy_summary(store.list_builtin_spark_overrides(limit=200))
    return 0


def _cmd_spark_access(store: core.AccountStore, args: argparse.Namespace) -> int:
    if args.on:
        enabled: Optional[bool] = True
    elif args.off:
        enabled = False
    else:
        enabled = None
    res = store.set_user_builtin_spark_access(
        identifier=args.user,
        enabled=enabled,
        actor="admin:cli",
    )
    if res["builtin_spark_override"] is True:
        state_desc = "已单独开启"
    elif res["builtin_spark_override"] is False:
        state_desc = "已单独关闭"
    else:
        state_desc = "已恢复跟随全局策略"
    eff = "允许使用" if res["builtin_spark_enabled"] else "禁止使用"
    print(
        f"已更新用户 {res['username']} (ID: {res['user_id']}) 的内置 Spark 权限："
        f"{state_desc}（当前生效：{eff}）"
    )
    return 0


def _cmd_list_spark_users(store: core.AccountStore, args: argparse.Namespace) -> int:
    _print_spark_policy_summary(store.list_builtin_spark_overrides(limit=args.limit))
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


def _cmd_ban(store: core.AccountStore, args: argparse.Namespace) -> int:
    row = store.find_user_by_identifier(args.user)
    if not row:
        print(f"未找到用户：{args.user}", file=sys.stderr)
        return 1
    res = store.ban_user(
        user_id=str(row["user_id"]),
        reason=args.reason,
        actor="admin:cli",
        trigger_ip=args.ip or "",
    )
    bl_msg = "（该 IP 累计封禁满 5 个账号，已自动全站拉黑）" if res["ip_blacklisted"] else ""
    print(f"已封禁用户：{res['username']} (ID: {res['user_id']}) 原因：{res['reason']}{bl_msg}")
    if getattr(args, "no_email", False):
        print("已跳过发送封禁通知邮件（--no-email）")
    elif res.get("already_banned"):
        print("该用户此前已处于封禁状态，跳过发送封禁通知邮件")
    elif not res.get("email"):
        print("该用户未绑定邮箱，跳过发送封禁通知邮件")
    else:
        subject, html_body, text_body = core.render_account_banned_email(
            str(res["username"]),
            str(res["user_id"]),
            reason=str(res["reason"]),
            banned_at=res["banned_at"],
        )
        ok = _send_account_email_sync(
            str(res["email"]),
            subject,
            html_body,
            text_body,
            env=_load_runtime_env(),
        )
        if ok:
            print(f"已自动发送封禁通知邮件至：{res['email']}")
        else:
            print(
                f"警告：账号已封禁，但封禁通知邮件发送失败（收件人：{res['email']}），请检查邮件通道配置",
                file=sys.stderr,
            )
    return 0


def _cmd_unban(store: core.AccountStore, args: argparse.Namespace) -> int:
    row = store.find_user_by_identifier(args.user)
    if not row:
        print(f"未找到用户：{args.user}", file=sys.stderr)
        return 1
    res = store.unban_user(user_id=str(row["user_id"]), actor="admin:cli")
    lifted = f"（已自动解除 {len(res['lifted_ip_hashes'])} 个 IP 拉黑）" if res["lifted_ip_hashes"] else ""
    print(f"已解封用户：{res['username']} (ID: {res['user_id']}){lifted}")
    if getattr(args, "no_email", False):
        print("已跳过发送解封通知邮件（--no-email）")
    elif not res.get("was_banned", True):
        print("该用户当前未处于封禁状态，跳过发送解封通知邮件")
    elif not res.get("email"):
        print("该用户未绑定邮箱，跳过发送解封通知邮件")
    else:
        subject, html_body, text_body = core.render_account_unbanned_email(
            str(res["username"]),
            str(res["user_id"]),
            unbanned_at=res["unbanned_at"],
        )
        ok = _send_account_email_sync(
            str(res["email"]),
            subject,
            html_body,
            text_body,
            env=_load_runtime_env(),
        )
        if ok:
            print(f"已自动发送解封通知邮件至：{res['email']}")
        else:
            print(
                f"警告：账号已解封，但解封通知邮件发送失败（收件人：{res['email']}），请检查邮件通道配置",
                file=sys.stderr,
            )
    return 0


def _cmd_blacklist_ip(store: core.AccountStore, args: argparse.Namespace) -> int:
    res = store.blacklist_ip(args.ip, reason=args.reason)
    wl_note = "（注意：该 IP 当前在白名单中，白名单优先生效，未实际拦截）" if res.get("whitelisted") else ""
    print(f"已拉黑 IP（立即禁止登录、注册与访问官网）：{res['ip_masked'] or res['ip_hash']} (hash={res['ip_hash']}) 原因：{res['reason']}{wl_note}")
    notify_email = str(getattr(args, "notify_email", "") or "").strip()
    if notify_email and not res.get("whitelisted"):
        subject, html_body, text_body = core.render_abuse_blacklisted_email(
            notify_email,
            reason=str(res["reason"]),
            ip_masked=str(res["ip_masked"] or ""),
            ip_blacklisted=True,
            email_blacklisted=False,
            blacklisted_at=res["created_at"],
        )
        ok = _send_account_email_sync(
            notify_email,
            subject,
            html_body,
            text_body,
            env=_load_runtime_env(),
        )
        if ok:
            print(f"已发送拉黑通知邮件至：{notify_email}")
        else:
            print(f"警告：IP 已拉黑，但通知邮件发送失败（收件人：{notify_email}）", file=sys.stderr)
    return 0


def _cmd_unblacklist_ip(store: core.AccountStore, args: argparse.Namespace) -> int:
    ok = store.unblacklist_ip(args.ip)
    if ok:
        print("已从 IP 黑名单移除（已同步清空该 IP 近期注册/注销记录，立即恢复登录、注册与官网访问）")
        return 0
    print("未找到该 IP 黑名单记录", file=sys.stderr)
    return 1


def _cmd_blacklist_email(store: core.AccountStore, args: argparse.Namespace) -> int:
    res = store.blacklist_email(args.email, reason=args.reason)
    wl_note = "（注意：该邮箱当前在白名单中，白名单优先生效，未实际拦截）" if res.get("whitelisted") else ""
    print(f"已拉黑邮箱（禁止注册与绑定）：{res['email_lower']} 原因：{res['reason']}{wl_note}")
    if getattr(args, "send_email", False) and not res.get("whitelisted"):
        subject, html_body, text_body = core.render_abuse_blacklisted_email(
            str(res["email_lower"]),
            reason=str(res["reason"]),
            ip_blacklisted=False,
            email_blacklisted=True,
            blacklisted_at=res["created_at"],
        )
        ok = _send_account_email_sync(
            str(res["email_lower"]),
            subject,
            html_body,
            text_body,
            env=_load_runtime_env(),
        )
        if ok:
            print(f"已发送拉黑通知邮件至：{res['email_lower']}")
        else:
            print(f"警告：邮箱已拉黑，但通知邮件发送失败（收件人：{res['email_lower']}）", file=sys.stderr)
    return 0


def _cmd_unblacklist_email(store: core.AccountStore, args: argparse.Namespace) -> int:
    ok = store.unblacklist_email(args.email)
    if ok:
        print("已从邮箱黑名单移除（已同步清空该邮箱近期注册/注销记录，可重新注册或绑定）")
        return 0
    print("未找到该邮箱黑名单记录", file=sys.stderr)
    return 1


def _cmd_list_bans(store: core.AccountStore, args: argparse.Namespace) -> int:
    data = store.list_bans_and_blacklists(limit=args.limit)
    print(f"=== 封禁用户 ({len(data['banned_users'])}) ===")
    for u in data["banned_users"]:
        print(f"  {u['username']} (ID: {u['user_id']})  邮箱={u['email'] or '未绑'}  原因={u['ban_reason']}  操作方={u['banned_by']}")
    print(f"=== IP 黑名单 ({len(data['ip_blacklist'])}) ===")
    for i in data["ip_blacklist"]:
        print(f"  {i['ip_masked'] or i['ip_hash']} (hash={i['ip_hash']})  封禁数={i['banned_count']}  原因={i['reason']}")
    print(f"=== 邮箱黑名单 ({len(data['email_blacklist'])}) ===")
    for e in data["email_blacklist"]:
        print(f"  {e['email_lower']}  原ID={e['source_user_id'] or '-'}  原因={e['reason']}")
    print(f"=== 邮箱域名黑名单 ({len(data.get('email_domain_blacklist', []))}) ===")
    for d in data.get("email_domain_blacklist", []):
        print(f"  {d['domain']}  原因={d['reason']}")
    print(f"=== ASN 黑名单 ({len(data.get('asn_blacklist', []))}) ===")
    for a in data.get("asn_blacklist", []):
        print(f"  AS{a['asn']}  原因={a['reason']}")
    return 0


def _cmd_whitelist_ip(store: core.AccountStore, args: argparse.Namespace) -> int:
    res = store.whitelist_ip(args.ip, note=args.note)
    print(f"已加入 IP 白名单（免检并自动解除对应黑名单）：{res['ip_masked'] or res['ip_hash']} (hash={res['ip_hash']}) 备注：{res['note']}")
    return 0


def _cmd_unwhitelist_ip(store: core.AccountStore, args: argparse.Namespace) -> int:
    ok = store.unwhitelist_ip(args.ip)
    if ok:
        print("已从 IP 白名单移除")
        return 0
    print("未找到该 IP 白名单记录", file=sys.stderr)
    return 1


def _cmd_whitelist_email(store: core.AccountStore, args: argparse.Namespace) -> int:
    res = store.whitelist_email(args.email, note=args.note)
    print(f"已加入邮箱白名单（免检并自动解除对应黑名单）：{res['email_lower']} 备注：{res['note']}")
    return 0


def _cmd_unwhitelist_email(store: core.AccountStore, args: argparse.Namespace) -> int:
    ok = store.unwhitelist_email(args.email)
    if ok:
        print("已从邮箱白名单移除")
        return 0
    print("未找到该邮箱白名单记录", file=sys.stderr)
    return 1


def _cmd_whitelist_user(store: core.AccountStore, args: argparse.Namespace) -> int:
    res = store.whitelist_user(args.user, note=args.note, unban=bool(getattr(args, "unban", False)))
    extra = "（并已同步解封账号）" if res.get("unbanned") else ""
    print(f"已加入用户白名单（免检多 IP / 多设备限制）{extra}：{res['username']} (ID: {res['user_id']}) 备注：{res['note']}")
    return 0


def _cmd_unwhitelist_user(store: core.AccountStore, args: argparse.Namespace) -> int:
    ok = store.unwhitelist_user(args.user)
    if ok:
        print("已从用户白名单移除")
        return 0
    print("未找到该用户白名单记录", file=sys.stderr)
    return 1


def _cmd_list_whitelist(store: core.AccountStore, args: argparse.Namespace) -> int:
    data = store.list_whitelists(limit=args.limit)
    print(f"=== 用户白名单 ({len(data['whitelisted_users'])}) ===")
    for u in data["whitelisted_users"]:
        print(f"  {u['username'] or '-'} (ID: {u['user_id']})  邮箱={u['email'] or '未绑'}  备注={u['note']}")
    print(f"=== IP 白名单 ({len(data['ip_whitelist'])}) ===")
    for i in data["ip_whitelist"]:
        print(f"  {i['ip_masked'] or i['ip_hash']} (hash={i['ip_hash']})  备注={i['note']}")
    print(f"=== 邮箱白名单 ({len(data['email_whitelist'])}) ===")
    for e in data["email_whitelist"]:
        print(f"  {e['email_lower']}  备注={e['note']}")
    print(f"=== 邮箱域名白名单 ({len(data.get('email_domain_whitelist', []))}) ===")
    for d in data.get("email_domain_whitelist", []):
        print(f"  {d['domain']}  备注={d['note']}")
    print(f"=== ASN 白名单 ({len(data.get('asn_whitelist', []))}) ===")
    for a in data.get("asn_whitelist", []):
        print(f"  AS{a['asn']}  备注={a['note']}")
    return 0


def _cmd_list_users(store: core.AccountStore, args: argparse.Namespace) -> int:
    data = store.list_users(
        query=args.q or "",
        limit=args.limit,
        pro_only=bool(args.pro_only),
        banned_only=bool(args.banned_only),
    )
    print(f"共 {data['total']} 位用户（当前显示 {len(data['users'])}）：")
    for u in data["users"]:
        flags = []
        if u.get("pro_status") in ("permanent", "active"):
            flags.append(f"Pro:{u['pro_status']}")
        if u.get("is_banned"):
            flags.append("已封禁")
        if u.get("is_whitelisted"):
            flags.append("白名单")
        flag_str = f"  [{', '.join(flags)}]" if flags else ""
        print(f"  {u['username']} (ID: {u['user_id']})  邮箱={u['email'] or '未绑'}{flag_str}")
    return 0


def _cmd_revoke_sessions(store: core.AccountStore, args: argparse.Namespace) -> int:
    row = store.find_user_by_identifier(args.user)
    if not row:
        print(f"未找到用户：{args.user}", file=sys.stderr)
        return 1
    count = store.revoke_user_sessions(str(row["user_id"]), reason=args.reason or None)
    print(f"已吊销用户 {row['username']} (ID: {row['user_id']}) 的 {count} 个会话")
    return 0


def _cmd_blacklist_email_domain(store: core.AccountStore, args: argparse.Namespace) -> int:
    res = store.blacklist_email_domain(args.domain, reason=args.reason)
    note = "（注意：该域名当前在白名单中，白名单优先生效）" if res.get("whitelisted") else ""
    print(f"已拉黑邮箱域名：{res['domain']} 原因：{res['reason']}{note}")
    return 0


def _cmd_unblacklist_email_domain(store: core.AccountStore, args: argparse.Namespace) -> int:
    if store.unblacklist_email_domain(args.domain):
        print(f"已从邮箱域名黑名单移除：{args.domain}")
        return 0
    print("未找到该邮箱域名黑名单记录", file=sys.stderr)
    return 1


def _cmd_whitelist_email_domain(store: core.AccountStore, args: argparse.Namespace) -> int:
    res = store.whitelist_email_domain(args.domain, note=args.note)
    print(f"已加入邮箱域名白名单（优先于黑名单与别名/子域名限制）：{res['domain']} 备注：{res['note']}")
    return 0


def _cmd_unwhitelist_email_domain(store: core.AccountStore, args: argparse.Namespace) -> int:
    if store.unwhitelist_email_domain(args.domain):
        print(f"已从邮箱域名白名单移除：{args.domain}")
        return 0
    print("未找到该邮箱域名白名单记录", file=sys.stderr)
    return 1


def _cmd_blacklist_asn(store: core.AccountStore, args: argparse.Namespace) -> int:
    res = store.blacklist_asn(args.asn, reason=args.reason)
    note = "（注意：该 ASN 当前在白名单中，白名单优先生效）" if res.get("whitelisted") else ""
    print(f"已拉黑 ASN：AS{res['asn']} 原因：{res['reason']}{note}")
    return 0


def _cmd_unblacklist_asn(store: core.AccountStore, args: argparse.Namespace) -> int:
    if store.unblacklist_asn(args.asn):
        print(f"已从 ASN 黑名单移除：{args.asn}")
        return 0
    print("未找到该 ASN 黑名单记录", file=sys.stderr)
    return 1


def _cmd_whitelist_asn(store: core.AccountStore, args: argparse.Namespace) -> int:
    res = store.whitelist_asn(args.asn, note=args.note)
    print(f"已加入 ASN 白名单（优先于黑名单）：AS{res['asn']} 备注：{res['note']}")
    return 0


def _cmd_unwhitelist_asn(store: core.AccountStore, args: argparse.Namespace) -> int:
    if store.unwhitelist_asn(args.asn):
        print(f"已从 ASN 白名单移除：{args.asn}")
        return 0
    print("未找到该 ASN 白名单记录", file=sys.stderr)
    return 1


def _cmd_security_policy(store: core.AccountStore, args: argparse.Namespace) -> int:
    import json

    if args.reset:
        policy = store.reset_security_policy(actor="admin:cli")
    else:
        patch: dict = {}
        if args.ip_jump_enabled is not None:
            patch["ip_jump_ban_enabled"] = args.ip_jump_enabled == "on"
        if args.device_share_enabled is not None:
            patch["device_share_ban_enabled"] = args.device_share_enabled == "on"
        if args.ip_jump_limit is not None:
            patch["ip_jump_ban_distinct_buckets"] = args.ip_jump_limit
        if args.ip_daily_limit is not None:
            patch["ip_daily_ban_distinct_buckets"] = args.ip_daily_limit
        if args.device_share_limit is not None:
            patch["device_share_ban_distinct"] = args.device_share_limit
        if args.churn_window_sec is not None:
            patch["account_churn_window_sec"] = args.churn_window_sec
        policy = store.set_security_policy(patch, actor="admin:cli") if patch else store.get_security_policy()
    print(json.dumps(policy, ensure_ascii=False, indent=2))
    return 0


def _cmd_audit_log(store: core.AccountStore, args: argparse.Namespace) -> int:
    logs = store.list_security_audit_logs(
        limit=args.limit,
        action=args.action or "",
        user_id=args.user or "",
    )
    if not logs:
        print("暂无匹配的审计日志")
        return 0
    for item in logs:
        print(
            f"[{core.format_shanghai_time(item['created_at'])}] {item['event_type']}"
            f"  user={item['user_id'] or '-'}  ip={item['ip_hash'] or '-'}  {item['detail']}"
        )
    return 0


def _cmd_purge_orphans(store: core.AccountStore) -> int:
    import json

    assets_dir: Optional[Path] = None
    feedback_dir: Optional[Path] = None
    try:
        from server import assistant_assets as _aa

        assets_dir = _aa.ASSET_STORE.base_dir
    except Exception:
        assets_dir = None
    try:
        from server import community as _cm

        feedback_dir = _cm.FEEDBACK_DIR
    except Exception:
        feedback_dir = None
    counts = store.purge_orphaned_account_data(
        assistant_assets_dir=assets_dir,
        feedback_dir=feedback_dir,
    )
    print(json.dumps(counts, ensure_ascii=False, indent=2))
    return 0


def _cmd_delete_exercise(args: argparse.Namespace) -> int:
    import json

    from server import exercise_catalog, online_bank

    if args.data_dir:
        data_dir = Path(args.data_dir)
        cat = exercise_catalog.ExerciseCatalog(data_dir)
        bank = online_bank.OnlineBankManager(data_dir / "online_bank")
    else:
        cat = exercise_catalog.ExerciseCatalog(
            Path(os.environ.get("EXERCISE_DATA_DIR") or (SERVER_DIR / "data"))
        )
        bank = online_bank.OnlineBankManager(
            Path(os.environ.get("ONLINE_BANK_DIR") or (SERVER_DIR / "data" / "online_bank"))
        )
    cat_res = cat.remove_item(args.id, delete_r2=bool(args.delete_r2), delete_local=True)
    bank_removed = bank.remove_item(args.id)
    if not cat_res["removed"] and not bank_removed:
        print(f"未找到试卷资源：{args.id}", file=sys.stderr)
        return 1
    print(json.dumps({**cat_res, "removed_from_bank": bool(bank_removed)}, ensure_ascii=False))
    return 0


def _cmd_sync_exercises(args: argparse.Namespace) -> int:
    from server import exercise_catalog, online_bank, online_feed

    if args.data_dir:
        data_dir = Path(args.data_dir)
        cat = exercise_catalog.ExerciseCatalog(data_dir)
        bank = online_bank.OnlineBankManager(data_dir / "online_bank")
        feed = online_feed.OnlineFeedManager(data_dir / "online_feed")
    else:
        cat = exercise_catalog.ExerciseCatalog(
            Path(os.environ.get("EXERCISE_DATA_DIR") or (SERVER_DIR / "data"))
        )
        bank = online_bank.OnlineBankManager(
            Path(os.environ.get("ONLINE_BANK_DIR") or (SERVER_DIR / "data" / "online_bank"))
        )
        feed = online_feed.OnlineFeedManager(
            Path(os.environ.get("ONLINE_FEED_DIR") or (SERVER_DIR / "data" / "online_feed"))
        )
    added = cat.sync_from_online_bank_and_feed(bank, feed)
    print(f"已同步在线题库目录，新增 {added} 条")
    return 0


def _cmd_show_cf_ips(args: argparse.Namespace) -> int:
    import json

    from server import cf_optimize

    cfg_path = Path(args.file) if args.file else None
    print(json.dumps(cf_optimize.build_cf_ip_config(config_path=cfg_path), ensure_ascii=False, indent=2))
    return 0


def _cmd_set_cf_ips(args: argparse.Namespace) -> int:
    import json

    from server import cf_optimize

    patch: dict = {}
    if args.enable:
        patch["enabled"] = True
    elif args.disable:
        patch["enabled"] = False
    if args.ips is not None:
        patch["ips"] = args.ips
    if args.domains is not None:
        patch["domains"] = args.domains
    if args.hosts is not None:
        patch["hosts"] = args.hosts
    if args.ttl is not None:
        patch["ttl_sec"] = args.ttl
    if not patch:
        print("请至少指定一个配置项（--enable/--disable/--ips/--domains/--hosts/--ttl）", file=sys.stderr)
        return 1
    cfg_path = Path(args.file) if args.file else None
    try:
        saved = cf_optimize.save_cf_ip_override(patch, config_path=cfg_path)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    print(json.dumps(saved, ensure_ascii=False, indent=2))
    return 0


def _cmd_reset_cf_ips(args: argparse.Namespace) -> int:
    from server import cf_optimize

    cfg_path = Path(args.file) if args.file else None
    cleared = cf_optimize.clear_cf_ip_override(config_path=cfg_path)
    print("已恢复默认 CF 优选 IP 配置" if cleared else "当前无覆盖文件")
    return 0


def _apply_theme_runtime_env() -> None:
    """Sync FEATURED_THEME_FILE from runtime env files when not explicitly set."""
    if os.environ.get("FEATURED_THEME_FILE"):
        return
    runtime_env = _load_runtime_env()
    tf = runtime_env.get("FEATURED_THEME_FILE", "").strip()
    if tf:
        os.environ["FEATURED_THEME_FILE"] = tf


def _parse_effects_arg(raw: str) -> list[str]:
    text = str(raw or "").strip()
    if not text or text.lower() in ("none", "off", "clear"):
        return []
    return [part.strip().lower() for part in text.split(",") if part.strip()]


def _load_json_or_at_file(raw: str, flag_name: str):
    import json

    s = str(raw or "").strip()
    if s.startswith("@"):
        p = Path(s[1:].strip())
        if not p.is_file():
            raise ValueError(f"{flag_name} 指定的文件不存在：{p}")
        s = p.read_text(encoding="utf-8")
    try:
        return json.loads(s)
    except ValueError as exc:
        raise ValueError(f"{flag_name} 不是有效的 JSON：{exc}") from exc


def _cmd_set_theme(args: argparse.Namespace) -> int:
    import json

    from server import featured_theme_core

    _apply_theme_runtime_env()
    patch: dict = {}

    if args.file:
        src = Path(args.file)
        if not src.is_file():
            print(f"未找到主题配置文件：{src}", file=sys.stderr)
            return 1
        loaded = json.loads(src.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            print("主题配置 JSON 必须为对象", file=sys.stderr)
            return 1
        patch.update(loaded)

    has_draw_flags = False
    try:
        if getattr(args, "particle_spec", None) is not None:
            has_draw_flags = True
            raw_ps = args.particle_spec.strip()
            if raw_ps.lower() in ("none", "null", ""):
                patch["particleSpec"] = None
            else:
                obj = _load_json_or_at_file(raw_ps, "--particle-spec")
                if not isinstance(obj, dict):
                    raise ValueError("--particle-spec 必须为 JSON 对象")
                patch["particleSpec"] = obj

        if getattr(args, "particle_layers", None) is not None:
            has_draw_flags = True
            raw_pl = args.particle_layers.strip()
            if raw_pl.lower() in ("none", "null", ""):
                patch["particleLayers"] = None
            else:
                obj = _load_json_or_at_file(raw_pl, "--particle-layers")
                if not isinstance(obj, list):
                    raise ValueError("--particle-layers 必须为 JSON 数组")
                patch["particleLayers"] = obj

        if getattr(args, "custom_canvas", None) is not None:
            has_draw_flags = True
            raw_cc = args.custom_canvas.strip()
            if raw_cc.lower() in ("none", "null", ""):
                patch["customCanvas"] = None
            else:
                obj = _load_json_or_at_file(raw_cc, "--custom-canvas")
                if not isinstance(obj, list):
                    raise ValueError("--custom-canvas 必须为 JSON 数组")
                patch["customCanvas"] = obj

        if getattr(args, "draw_svg", None):
            has_draw_flags = True
            svg_d = args.draw_svg.strip()
            vb_raw = (getattr(args, "draw_viewbox", None) or "-1 -1 2 2").strip()
            vb_parts = [p for p in vb_raw.replace(",", " ").split() if p]
            if len(vb_parts) != 4:
                raise ValueError("--draw-viewbox 需要 4 个数字，如 '0 0 24 24'")
            vb = [float(p) for p in vb_parts]
            colors_raw = (getattr(args, "draw_colors", None) or "#10B981,#34D399").strip()
            colors = [c.strip() for c in colors_raw.split(",") if c.strip()] or ["#10B981", "#34D399"]
            min_s, max_s = 12.0, 22.0
            if getattr(args, "draw_size", None):
                sp = [p.strip() for p in args.draw_size.split(",") if p.strip()]
                if len(sp) == 1:
                    min_s = max_s = float(sp[0])
                elif len(sp) >= 2:
                    min_s, max_s = float(sp[0]), float(sp[1])
                else:
                    raise ValueError("--draw-size 格式为 'min,max'，如 '12,22'")
            spec_obj = dict(patch["particleSpec"]) if isinstance(patch.get("particleSpec"), dict) else {}
            spec_obj.update(
                {
                    "shape": "custom",
                    "colors": colors,
                    "minSize": min_s,
                    "maxSize": max_s,
                    "customDraw": {
                        "viewBox": vb,
                        "commands": [{"type": "path", "d": svg_d, "fill": "$particle"}],
                    },
                }
            )
            patch["particleSpec"] = spec_obj
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    if getattr(args, "preset", None):
        patch["preset"] = args.preset.strip()
    if args.disable:
        patch["active"] = False
    else:
        if args.name is not None:
            patch["name"] = args.name.strip()
            patch["active"] = True
        if args.label is not None:
            patch["label"] = args.label.strip()
        if args.badge is not None:
            patch["badge"] = args.badge.strip()
        if args.id is not None:
            patch["id"] = args.id.strip()
        if getattr(args, "motif", None) is not None:
            patch["motif"] = args.motif.strip()
        if getattr(args, "effects", None) is not None:
            patch["effects"] = _parse_effects_arg(args.effects)

        bg_light = getattr(args, "bg_image_light", None)
        bg_dark = getattr(args, "bg_image_dark", None)
        if bg_light is not None or bg_dark is not None:
            bg_patch = dict(patch["background"]) if isinstance(patch.get("background"), dict) else {}
            if bg_light is not None:
                bg_patch["imageLightUrl"] = bg_light.strip() or None
            if bg_dark is not None:
                bg_patch["imageDarkUrl"] = bg_dark.strip() or None
            if bg_patch.get("imageLightUrl") or bg_patch.get("imageDarkUrl"):
                patch["background"] = bg_patch
            else:
                patch["background"] = None

    if not patch:
        print(
            "请提供 --file、--preset、--draw-svg / --particle-spec / --particle-layers / --custom-canvas，或至少指定 --name / --label / --badge / --id / --motif / --effects / --bg-image-* / --disable 之一",
            file=sys.stderr,
        )
        return 1

    if args.file and not has_draw_flags and not any(
        [
            getattr(args, "preset", None),
            args.name is not None,
            args.label is not None,
            args.badge is not None,
            args.id is not None,
            getattr(args, "motif", None) is not None,
            getattr(args, "effects", None) is not None,
            getattr(args, "bg_image_light", None) is not None,
            getattr(args, "bg_image_dark", None) is not None,
            bool(args.disable),
        ]
    ):
        saved_path = featured_theme_core.save_featured_theme_file(patch)
        print(f"已更新限定主题配置：{saved_path}")
        return 0

    try:
        updated = featured_theme_core.upsert_featured_theme(patch)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    saved_path = featured_theme_core.featured_theme_file_path()
    label = (updated.get("name") if isinstance(updated, dict) else "已下线")
    print(f"已更新限定主题配置（{label}）：{saved_path}")
    return 0


def _cmd_show_draw_schema() -> int:
    import json

    from server import featured_theme_core

    print(json.dumps(featured_theme_core.CUSTOM_DRAW_SCHEMA, ensure_ascii=False, indent=2))
    return 0


def _cmd_show_theme() -> int:
    import json

    from server import featured_theme_core

    _apply_theme_runtime_env()
    theme = featured_theme_core.load_featured_theme()
    print(json.dumps(theme, ensure_ascii=False, indent=2))
    return 0


def _cmd_list_themes() -> int:
    from server import featured_theme_core

    _apply_theme_runtime_env()
    current = featured_theme_core.load_featured_theme()
    current_id = current.get("id") if isinstance(current, dict) else None
    print("=== 可用主题预设（无需跑 CI 即可切换） ===")
    for p in featured_theme_core.list_featured_theme_presets():
        mark = " *当前*" if p["id"] == current_id else ""
        eff = ",".join(p["effects"]) if p["effects"] else "无"
        print(f"  {p['id']}  {p['name']} [{p['badge']}]  effects={eff}{mark}")
    return 0


def _apply_pro_plans_runtime_env() -> None:
    """Sync PRO_PLANS_FILE from runtime env files when not explicitly set."""
    if os.environ.get("PRO_PLANS_FILE"):
        return
    runtime_env = _load_runtime_env()
    pf = runtime_env.get("PRO_PLANS_FILE", "").strip()
    if pf:
        os.environ["PRO_PLANS_FILE"] = pf


def _pro_plans_store(explicit_file: Optional[str] = None):
    from server import pro_plans_core

    _apply_pro_plans_runtime_env()
    return pro_plans_core.ProPlansStore(path=Path(explicit_file) if explicit_file else None)


def _cmd_show_plans(args: argparse.Namespace) -> int:
    import json

    store = _pro_plans_store(getattr(args, "file", None))
    payload = {
        "file": str(store.path),
        "has_override_file": store.path.is_file(),
        "public_config": store.get_public(),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def _cmd_list_plan_presets() -> int:
    from server import pro_plans_core

    print("=== 可用会员套餐预设（实时生效，无需发版或重启后端） ===")
    for preset in pro_plans_core.list_pro_plan_presets():
        summary = " / ".join(
            f"{p['name']} {p['currency']}{p['price']} ({p['validity_label']})"
            for p in preset["plans"]
        )
        print(f"  {preset['id']}  [{preset['plan_count']} 个套餐]  {summary}")
    return 0


def _cmd_set_plans(args: argparse.Namespace) -> int:
    import json

    store = _pro_plans_store(getattr(args, "plans_file", None))
    patch: dict = {}
    if getattr(args, "file", None):
        src = Path(args.file)
        if not src.is_file():
            print(f"未找到套餐配置文件：{src}", file=sys.stderr)
            return 1
        loaded = json.loads(src.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            print("套餐配置 JSON 必须为对象", file=sys.stderr)
            return 1
        patch.update(loaded)
    if getattr(args, "preset", None):
        patch["preset"] = args.preset.strip()
    if getattr(args, "headline", None) is not None:
        patch["headline"] = args.headline.strip()
    if getattr(args, "expired_subtitle", None) is not None:
        patch["expired_subtitle"] = args.expired_subtitle.strip()
    if getattr(args, "letter_title", None) is not None:
        patch["letter_title"] = args.letter_title.strip()
    if getattr(args, "redeem_notice", None) is not None:
        patch["redeem_notice"] = args.redeem_notice.strip()
    if getattr(args, "selection_mode", None) is not None:
        patch["selection_mode"] = args.selection_mode.strip().lower()
    elif getattr(args, "display_only", False):
        patch["selection_mode"] = "display_only"
    elif getattr(args, "selectable", False):
        patch["selection_mode"] = "selectable"
    if getattr(args, "selection_action", None) is not None:
        patch["selection_action"] = args.selection_action.strip().lower()
    if getattr(args, "action_url", None) is not None:
        patch["selection_action_url"] = args.action_url.strip()
    if getattr(args, "plans_subtitle", None) is not None:
        patch["plans_subtitle"] = args.plans_subtitle.strip()
    if getattr(args, "cta_label", None) is not None:
        patch["cta_label"] = args.cta_label.strip()
    if getattr(args, "clear_letter", False):
        patch["letter_title"] = ""
        patch["letter_paragraphs"] = []
    if not patch:
        print("请提供 --preset、--file 或至少一个配置字段", file=sys.stderr)
        return 1
    try:
        updated = store.update(patch)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    print(
        f"已更新会员套餐配置（共 {len(updated['plans'])} 个套餐，"
        f"selection_mode={updated['selection_mode']}，"
        f"selection_action={updated['selection_action']}，"
        f"v{updated['version']}）：{store.path}"
    )
    return 0


def _cmd_upsert_plan(args: argparse.Namespace) -> int:
    store = _pro_plans_store(getattr(args, "plans_file", None))
    plan_data: dict = {"id": args.id.strip()}
    if args.name is not None:
        plan_data["name"] = args.name.strip()
    if args.price is not None:
        plan_data["price"] = args.price.strip()
    if args.currency is not None:
        plan_data["currency"] = args.currency.strip()
    if args.original_price is not None:
        plan_data["original_price"] = args.original_price.strip()
    if args.validity is not None:
        plan_data["validity_label"] = args.validity.strip()
    if args.days is not None:
        plan_data["duration_days"] = args.days
    if args.cycle is not None:
        plan_data["billing_cycle"] = args.cycle.strip().lower()
    if args.badge is not None:
        plan_data["badge"] = args.badge.strip()
    if args.description is not None:
        plan_data["description"] = args.description.strip()
    if getattr(args, "action_url", None) is not None:
        plan_data["action_url"] = args.action_url.strip()
    if args.recommended:
        plan_data["recommended"] = True
    elif args.no_recommended:
        plan_data["recommended"] = False
    if args.enable:
        plan_data["enabled"] = True
    elif args.disable:
        plan_data["enabled"] = False
    if args.sort is not None:
        plan_data["sort_order"] = args.sort
    try:
        updated = store.upsert_plan(plan_data)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    print(f"已保存套餐 {args.id}（当前共 {len(updated['plans'])} 个套餐，v{updated['version']}）：{store.path}")
    return 0


def _cmd_delete_plan(args: argparse.Namespace) -> int:
    store = _pro_plans_store(getattr(args, "plans_file", None))
    try:
        updated = store.delete_plan(args.id)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    print(f"已删除套餐 {args.id}（剩余 {len(updated['plans'])} 个套餐，v{updated['version']}）：{store.path}")
    return 0


def _cmd_reset_plans(args: argparse.Namespace) -> int:
    store = _pro_plans_store(getattr(args, "plans_file", None))
    pub = store.reset()
    print(f"已恢复默认会员套餐配置（共 {len(pub['plans'])} 个套餐）：{store.path}")
    return 0


def _cmd_clear_theme() -> int:
    from server import featured_theme_core

    _apply_theme_runtime_env()
    cleared, target = featured_theme_core.clear_featured_theme_file()
    if cleared:
        print(f"已清除限定主题覆盖文件（客户端将回落为默认深浅色）：{target}")
    else:
        print("当前无限定主题覆盖文件（客户端为默认深浅色）")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="OpenCELST Premium 会员与兑换码管理 CLI")
    parser.add_argument("--db", default=None, help="accounts.db 路径（默认读取 server/.env 或 server/data/accounts.db）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="批量生成 Premium 兑换码")
    p_gen.add_argument("--days", type=int, required=True, help="每个兑换码增加的 Premium 天数（1–3650）")
    p_gen.add_argument("--count", type=int, default=1, help="生成数量（默认 1，最多 500）")
    p_gen.add_argument("--note", default="", help="可选备注")
    p_gen.add_argument("--reusable", action="store_true", help="显式标记为可重复兑换码（默认一次性，每账号限用1次）")
    p_gen.add_argument(
        "--max-uses",
        type=int,
        default=None,
        help="最大可用账号数（1=一次性，0=不限总人数，>=2 自动启用多账号可重复且每号限1次）",
    )
    p_gen.add_argument("--non-stackable", action="store_true", help="显式标记为不可叠加兑换码（默认可叠加，未到期会员不可叠加使用）")

    p_list = sub.add_parser("list-codes", help="列出兑换码状态")
    p_list.add_argument("--status", choices=["all", "unused", "redeemed", "revoked"], default="all")
    p_list.add_argument("--limit", type=int, default=100)

    p_show_code = sub.add_parser("show-code", help="查看单个兑换码的使用进度与兑换账号列表")
    p_show_code.add_argument("code", help="兑换码明文或至少 8 位哈希前缀")
    p_show_code.add_argument("--limit", type=int, default=200, help="最多显示的兑换记录条数（默认 200）")

    p_set_uses = sub.add_parser("set-code-uses", help="修改兑换码最大可用账号数（每号仍限1次）")
    p_set_uses.add_argument("code", help="兑换码明文或至少 8 位哈希前缀")
    p_set_uses.add_argument(
        "--max-uses",
        type=int,
        required=True,
        help="新的最大可用账号数（0=不限总人数，1=一次性，>=2=最多 N 个账号，不可小于已使用次数）",
    )

    p_rev = sub.add_parser("revoke-code", help="作废未使用的兑换码（支持明文码或哈希前缀）")
    p_rev.add_argument("code", help="兑换码明文或至少 8 位哈希前缀")

    p_grant = sub.add_parser("grant", help="手动授予、续期、设为永久或清除用户 Premium")
    p_grant.add_argument("--user", required=True, help="用户名、8 位 ID 或邮箱")
    p_grant.add_argument("--days", type=int, default=None, help="增加 Premium 天数")
    p_grant.add_argument("--no-stack", action="store_true", help="不叠加现有剩余天数，改为从当前时间重新计算")
    p_grant.add_argument("--permanent", action="store_true", help="设为永久 Premium")
    p_grant.add_argument("--clear", action="store_true", help="清除 Premium 权益")

    p_show = sub.add_parser("show-user", help="查看用户 Premium 状态与配额")
    p_show.add_argument("--user", required=True, help="用户名、8 位 ID 或邮箱")

    p_sp = sub.add_parser("spark-policy", help="切换或查看内置 Spark 全局访问策略")
    sp_grp = p_sp.add_mutually_exclusive_group()
    sp_grp.add_argument("--restrict", action="store_true", help="开启仅限白名单用户使用模式")
    sp_grp.add_argument("--open", action="store_true", help="恢复默认全员开放模式")
    sp_grp.add_argument("--show", action="store_true", help="仅查看当前策略与覆盖名单")

    p_sa = sub.add_parser("spark-access", help="为指定用户开启、关闭或重置内置 Spark 使用权限")
    p_sa.add_argument("--user", required=True, help="用户名、8 位 ID 或邮箱")
    sa_grp = p_sa.add_mutually_exclusive_group(required=True)
    sa_grp.add_argument("--on", action="store_true", help="允许该用户使用内置 Spark")
    sa_grp.add_argument("--off", action="store_true", help="禁止该用户使用内置 Spark")
    sa_grp.add_argument("--default", action="store_true", help="恢复跟随全局策略")

    p_lsu = sub.add_parser("list-spark-users", help="列出内置 Spark 策略及已单独开关的用户")
    p_lsu.add_argument("--limit", type=int, default=200)

    p_reset_email = sub.add_parser("reset-email-bind", help="重置用户邮箱换绑次数与周期冷却")
    p_reset_email.add_argument("--user", required=True, help="用户名、8 位 ID 或邮箱")
    p_reset_email.add_argument("--count", type=int, default=0, help="重置后的已换绑次数（默认 0）")

    p_ban = sub.add_parser("ban", help="封禁用户账号并退出全部设备")
    p_ban.add_argument("--user", required=True, help="用户名、8 位 ID 或邮箱")
    p_ban.add_argument("--reason", required=True, help="封禁原因")
    p_ban.add_argument("--ip", default="", help="可选关联违规 IP")
    p_ban.add_argument("--no-email", action="store_true", help="跳过自动发送封禁通知邮件")

    p_unban = sub.add_parser("unban", help="人工审核通过后解封用户")
    p_unban.add_argument("--user", required=True, help="用户名、8 位 ID 或邮箱")
    p_unban.add_argument("--no-email", action="store_true", help="跳过自动发送解封通知邮件")

    p_bl_ip = sub.add_parser("blacklist-ip", help="手动将 IP 加入全站黑名单")
    p_bl_ip.add_argument("--ip", required=True, help="IP 地址")
    p_bl_ip.add_argument("--reason", default="manual_blacklist", help="拉黑原因")
    p_bl_ip.add_argument("--notify-email", default="", help="可选：同时发送拉黑通知邮件至该邮箱")

    p_ubl_ip = sub.add_parser("unblacklist-ip", help="将 IP 移出全站黑名单")
    p_ubl_ip.add_argument("--ip", required=True, help="IP 地址或 ip_hash")

    p_bl_em = sub.add_parser("blacklist-email", help="手动将邮箱加入黑名单")
    p_bl_em.add_argument("--email", required=True, help="邮箱地址")
    p_bl_em.add_argument("--reason", default="manual_blacklist", help="拉黑原因")
    p_bl_em.add_argument("--send-email", action="store_true", help="可选：发送拉黑通知邮件至该邮箱")

    p_ubl_em = sub.add_parser("unblacklist-email", help="将邮箱移出黑名单")
    p_ubl_em.add_argument("--email", required=True, help="邮箱地址")

    p_lb = sub.add_parser("list-bans", help="列出封禁用户、IP 黑名单与邮箱黑名单")
    p_lb.add_argument("--limit", type=int, default=100)

    p_wl_ip = sub.add_parser("whitelist-ip", help="将 IP 加入全站白名单（优先于黑名单并免检自动封禁）")
    p_wl_ip.add_argument("--ip", required=True, help="IP 地址")
    p_wl_ip.add_argument("--note", default="manual_whitelist", help="备注")

    p_uwl_ip = sub.add_parser("unwhitelist-ip", help="将 IP 移出全站白名单")
    p_uwl_ip.add_argument("--ip", required=True, help="IP 地址或 ip_hash")

    p_wl_em = sub.add_parser("whitelist-email", help="将邮箱加入白名单（优先于黑名单并免检自动拉黑）")
    p_wl_em.add_argument("--email", required=True, help="邮箱地址")
    p_wl_em.add_argument("--note", default="manual_whitelist", help="备注")

    p_uwl_em = sub.add_parser("unwhitelist-email", help="将邮箱移出白名单")
    p_uwl_em.add_argument("--email", required=True, help="邮箱地址")

    p_wl_u = sub.add_parser("whitelist-user", help="将用户加入白名单（免检多 IP/多设备自动封禁）")
    p_wl_u.add_argument("--user", required=True, help="用户名、8 位 ID 或邮箱")
    p_wl_u.add_argument("--note", default="manual_whitelist", help="备注")
    p_wl_u.add_argument("--unban", action="store_true", help="若该用户当前处于封禁状态，同时解除封禁")

    p_uwl_u = sub.add_parser("unwhitelist-user", help="将用户移出白名单")
    p_uwl_u.add_argument("--user", required=True, help="用户名、8 位 ID 或邮箱")

    p_lwl = sub.add_parser("list-whitelist", help="列出用户、IP、邮箱、邮箱域名与 ASN 白名单")
    p_lwl.add_argument("--limit", type=int, default=100)

    p_lu = sub.add_parser("list-users", help="查询或搜索用户列表")
    p_lu.add_argument("--q", default="", help="按用户名、8 位 ID 或邮箱模糊搜索")
    p_lu.add_argument("--limit", type=int, default=50)
    p_lu.add_argument("--pro-only", action="store_true", help="仅显示有效 Pro 会员")
    p_lu.add_argument("--banned-only", action="store_true", help="仅显示已封禁账号")

    p_rs = sub.add_parser("revoke-sessions", help="强制吊销指定用户的全部登录会话")
    p_rs.add_argument("--user", required=True, help="用户名、8 位 ID 或邮箱")
    p_rs.add_argument("--reason", default="", help="可选吊销原因")

    p_bl_dom = sub.add_parser("blacklist-email-domain", help="将邮箱域名加入黑名单")
    p_bl_dom.add_argument("--domain", required=True, help="邮箱域名（如 spam.example.com）")
    p_bl_dom.add_argument("--reason", default="manual_blacklist", help="拉黑原因")

    p_ubl_dom = sub.add_parser("unblacklist-email-domain", help="将邮箱域名移出黑名单")
    p_ubl_dom.add_argument("--domain", required=True, help="邮箱域名")

    p_wl_dom = sub.add_parser("whitelist-email-domain", help="将邮箱域名加入白名单（优先于黑名单与别名/子域名限制）")
    p_wl_dom.add_argument("--domain", required=True, help="邮箱域名（如 mail.sysu.edu.cn）")
    p_wl_dom.add_argument("--note", default="manual_whitelist", help="备注")

    p_uwl_dom = sub.add_parser("unwhitelist-email-domain", help="将邮箱域名移出白名单")
    p_uwl_dom.add_argument("--domain", required=True, help="邮箱域名")

    p_bl_asn = sub.add_parser("blacklist-asn", help="将 ASN 加入风控黑名单")
    p_bl_asn.add_argument("--asn", required=True, help="ASN 编号（如 13335 或 AS13335）")
    p_bl_asn.add_argument("--reason", default="manual_blacklist", help="拉黑原因")

    p_ubl_asn = sub.add_parser("unblacklist-asn", help="将 ASN 移出风控黑名单")
    p_ubl_asn.add_argument("--asn", required=True, help="ASN 编号")

    p_wl_asn = sub.add_parser("whitelist-asn", help="将 ASN 加入风控白名单（优先于黑名单）")
    p_wl_asn.add_argument("--asn", required=True, help="ASN 编号（如 13335 或 AS13335）")
    p_wl_asn.add_argument("--note", default="manual_whitelist", help="备注")

    p_uwl_asn = sub.add_parser("unwhitelist-asn", help="将 ASN 移出风控白名单")
    p_uwl_asn.add_argument("--asn", required=True, help="ASN 编号")

    p_spol = sub.add_parser("security-policy", help="查看或热修改安全风控阈值与开关（无需重启）")
    p_spol.add_argument("--show", action="store_true", help="仅查看当前生效策略")
    p_spol.add_argument("--ip-jump-enabled", choices=["on", "off"], default=None)
    p_spol.add_argument("--device-share-enabled", choices=["on", "off"], default=None)
    p_spol.add_argument("--ip-jump-limit", type=int, default=None, help="30 分钟不同网络段封禁阈值（>=2）")
    p_spol.add_argument("--ip-daily-limit", type=int, default=None, help="24 小时不同网络段封禁阈值（>=3）")
    p_spol.add_argument("--device-share-limit", type=int, default=None, help="24 小时不同设备封禁阈值（>=2）")
    p_spol.add_argument("--churn-window-sec", type=int, default=None, help="注册-注销-再注册检测窗口秒数")
    p_spol.add_argument("--reset", action="store_true", help="清除数据库覆盖，恢复环境变量默认值")

    p_aud = sub.add_parser("audit-log", help="查看安全审计日志")
    p_aud.add_argument("--limit", type=int, default=100)
    p_aud.add_argument("--action", default="", help="按事件类型筛选")
    p_aud.add_argument("--user", default="", help="按用户 ID 筛选")

    sub.add_parser("purge-orphans", help="清理已注销账号残留的孤立数据与过期记录")

    p_del_ex = sub.add_parser("delete-exercise", help="删除练习资源站与在线题库中的指定试卷")
    p_del_ex.add_argument("--id", required=True, help="paper_id")
    p_del_ex.add_argument("--delete-r2", action="store_true", help="同时删除 R2 对象")
    p_del_ex.add_argument("--data-dir", default=None, help="server/data 路径覆盖")

    p_sync_ex = sub.add_parser("sync-exercises", help="同步在线题库与每小时流到练习资源站目录")
    p_sync_ex.add_argument("--data-dir", default=None, help="server/data 路径覆盖")

    p_show_cf = sub.add_parser("show-cf-ips", help="查看当前 Cloudflare 优选 IP 配置")
    p_show_cf.add_argument("--file", default=None, help="cf_ips.json 路径覆盖")

    p_set_cf = sub.add_parser("set-cf-ips", help="热修改 Cloudflare 优选 IP 与加速域名配置")
    p_set_cf.add_argument("--file", default=None, help="cf_ips.json 路径覆盖")
    cf_en = p_set_cf.add_mutually_exclusive_group()
    cf_en.add_argument("--enable", action="store_true")
    cf_en.add_argument("--disable", action="store_true")
    p_set_cf.add_argument("--ips", default=None, help="逗号分隔的 Cloudflare IPv4 列表")
    p_set_cf.add_argument("--domains", default=None, help="逗号分隔的优选域名列表")
    p_set_cf.add_argument("--hosts", default=None, help="逗号分隔的加速目标域名列表")
    p_set_cf.add_argument("--ttl", type=int, default=None, help="客户端缓存 TTL（60–86400 秒）")

    p_reset_cf = sub.add_parser("reset-cf-ips", help="清除 CF 优选 IP 覆盖文件，恢复默认")
    p_reset_cf.add_argument("--file", default=None, help="cf_ips.json 路径覆盖")

    p_set_theme = sub.add_parser("set-theme", help="更新服务端下发的限定主题 JSON")
    p_set_theme.add_argument("--preset", default=None, help="切换到内置主题预设（见 list-themes），无需跑 CI")
    p_set_theme.add_argument("--file", default=None, help="主题 JSON 文件路径（可选，可单独传 --name 等字段做增量修改）")
    p_set_theme.add_argument("--name", default=None, help="更新主题展示后缀（如：春节限定），前端显示为「特色主题•<name>」")
    p_set_theme.add_argument("--label", default=None, help="显式指定前端设置页展示短标签（优先于 name）")
    p_set_theme.add_argument("--badge", default=None, help="更新主题角标文案")
    p_set_theme.add_argument("--id", default=None, help="更新主题 ID")
    p_set_theme.add_argument("--motif", default=None, help="更新背景动效 motif（如 winter_snow / sakura_spring / aurora_night）")
    p_set_theme.add_argument("--effects", default=None, help="逗号分隔的背景特效列表（如 snow,stars；传 none 清空）")
    p_set_theme.add_argument("--bg-image-light", default=None, help="浅色模式 HTTPS 背景图 URL（传空字符串清除）")
    p_set_theme.add_argument("--bg-image-dark", default=None, help="深色模式 HTTPS 背景图 URL（传空字符串清除）")
    p_set_theme.add_argument("--particle-spec", default=None, help="粒子配置 JSON 或 @path.json（传 none 清空）")
    p_set_theme.add_argument("--particle-layers", default=None, help="多图层粒子配置 JSON 数组或 @path.json（传 none 清空）")
    p_set_theme.add_argument("--custom-canvas", default=None, help="任意背景矢量场景 JSON 数组或 @path.json（传 none 清空）")
    p_set_theme.add_argument("--draw-svg", default=None, help="快速下发 SVG path d 字符串作为自定义粒子图形")
    p_set_theme.add_argument("--draw-viewbox", default=None, help="--draw-svg 的 viewBox（如 '0 0 24 24'，默认 '-1 -1 2 2'）")
    p_set_theme.add_argument("--draw-colors", default=None, help="--draw-svg 逗号分隔十六进制颜色（默认 '#10B981,#34D399'）")
    p_set_theme.add_argument("--draw-size", default=None, help="--draw-svg 粒子大小 'min,max'（默认 '12,22'）")
    p_set_theme.add_argument("--disable", action="store_true", help="下线当前特色主题（active=false）")

    sub.add_parser("list-themes", help="列出内置可热切换主题预设与当前生效主题")
    sub.add_parser("show-theme", help="查看当前生效的限定主题配置")
    sub.add_parser("show-draw-schema", help="打印后端任意矢量绘制 JSON 协议与内置形状")
    sub.add_parser("clear-theme", help="移除服务端限定主题覆盖文件")

    p_show_plans = sub.add_parser("show-plans", help="查看当前生效的 Pro 会员套餐配置")
    p_show_plans.add_argument("--file", default=None, help="pro_plans.json 路径覆盖")

    sub.add_parser("list-plan-presets", help="列出内置会员套餐预设（如 season_2027 / monthly_yearly）")

    p_set_plans = sub.add_parser("set-plans", help="切换预设或批量更新 Pro 会员套餐配置")
    p_set_plans.add_argument("--plans-file", default=None, help="目标 pro_plans.json 路径覆盖")
    p_set_plans.add_argument("--preset", default=None, help="切换内置预设（season_2027 / monthly_yearly）")
    p_set_plans.add_argument("--file", default=None, help="从 JSON 文件导入配置")
    p_set_plans.add_argument("--headline", default=None, help="页面主标题")
    p_set_plans.add_argument("--expired-subtitle", default=None, help="到期提示副标题")
    p_set_plans.add_argument("--letter-title", default=None, help="信件标题")
    p_set_plans.add_argument("--redeem-notice", default=None, help="兑换弹窗提示文案（传空字符串自动按套餐生成）")
    sm_grp = p_set_plans.add_mutually_exclusive_group()
    sm_grp.add_argument(
        "--selection-mode",
        choices=["display_only", "selectable"],
        default=None,
        help="多套餐选择模式（display_only=仅展示不可选，selectable=可点击选择）",
    )
    sm_grp.add_argument(
        "--display-only",
        action="store_true",
        help="快捷设为仅展示不选择（等同 --selection-mode display_only）",
    )
    sm_grp.add_argument(
        "--selectable",
        action="store_true",
        help="快捷设为开启套餐选择（等同 --selection-mode selectable）",
    )
    p_set_plans.add_argument(
        "--selection-action",
        choices=["redeem", "contact", "url"],
        default=None,
        help="开启选择模式后的主按钮动作（redeem=带入兑换弹窗，contact=联系开通，url=跳转链接）",
    )
    p_set_plans.add_argument(
        "--action-url",
        default=None,
        help="全局跳转 HTTPS 链接（用于 --selection-action url，传空字符串清除）",
    )
    p_set_plans.add_argument(
        "--plans-subtitle",
        default=None,
        help="多套餐区副标题（传空字符串恢复默认）",
    )
    p_set_plans.add_argument(
        "--cta-label",
        default=None,
        help="非会员主按钮自定义文案（支持 {plan}/{price}/{validity}，传空字符串恢复默认）",
    )
    p_set_plans.add_argument("--clear-letter", action="store_true", help="隐藏信件段落区域")

    p_upsert_plan = sub.add_parser("upsert-plan", help="新增或修改单个 Pro 会员套餐（实时推送客户端与 Web）")
    p_upsert_plan.add_argument("--plans-file", default=None, help="目标 pro_plans.json 路径覆盖")
    p_upsert_plan.add_argument("--id", required=True, help="套餐唯一 ID（如 monthly / quarterly / yearly）")
    p_upsert_plan.add_argument("--name", default=None, help="套餐名称（如 月度会员）")
    p_upsert_plan.add_argument("--price", default=None, help="售价（如 15 / 98）")
    p_upsert_plan.add_argument("--currency", default=None, help="货币符号（默认 ¥）")
    p_upsert_plan.add_argument("--original-price", default=None, help="划线原价（传空字符串清除）")
    p_upsert_plan.add_argument("--validity", default=None, help="有效期文案（如 30 天有效期 / 有效期至 2027.3.31）")
    p_upsert_plan.add_argument("--days", type=int, default=None, help="可选有效天数（1–3650）")
    p_upsert_plan.add_argument(
        "--cycle",
        choices=["monthly", "quarterly", "yearly", "season", "lifetime", "custom"],
        default=None,
        help="计费周期类型",
    )
    p_upsert_plan.add_argument("--badge", default=None, help="右上角角标文案（如 最划算 / 省 16%%）")
    p_upsert_plan.add_argument("--description", default=None, help="套餐说明")
    p_upsert_plan.add_argument(
        "--action-url",
        default=None,
        help="该套餐专属跳转 HTTPS 链接（用于 --selection-action url，传空字符串清除）",
    )
    rec_grp = p_upsert_plan.add_mutually_exclusive_group()
    rec_grp.add_argument("--recommended", action="store_true", help="标记为推荐套餐")
    rec_grp.add_argument("--no-recommended", action="store_true", help="取消推荐标记")
    en_grp = p_upsert_plan.add_mutually_exclusive_group()
    en_grp.add_argument("--enable", action="store_true", help="启用套餐")
    en_grp.add_argument("--disable", action="store_true", help="下线套餐")
    p_upsert_plan.add_argument("--sort", type=int, default=None, help="排序权重（越小越靠前）")

    p_del_plan = sub.add_parser("delete-plan", help="删除指定 ID 的 Pro 会员套餐")
    p_del_plan.add_argument("--plans-file", default=None, help="目标 pro_plans.json 路径覆盖")
    p_del_plan.add_argument("--id", required=True, help="要删除的套餐 ID")

    p_reset_plans = sub.add_parser("reset-plans", help="移除覆盖文件，恢复默认会员套餐配置")
    p_reset_plans.add_argument("--plans-file", default=None, help="目标 pro_plans.json 路径覆盖")

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "set-theme":
        return _cmd_set_theme(args)
    if args.command == "list-themes":
        return _cmd_list_themes()
    if args.command == "show-theme":
        return _cmd_show_theme()
    if args.command == "clear-theme":
        return _cmd_clear_theme()
    if args.command == "show-draw-schema":
        return _cmd_show_draw_schema()
    if args.command == "show-plans":
        return _cmd_show_plans(args)
    if args.command == "list-plan-presets":
        return _cmd_list_plan_presets()
    if args.command == "set-plans":
        return _cmd_set_plans(args)
    if args.command == "upsert-plan":
        return _cmd_upsert_plan(args)
    if args.command == "delete-plan":
        return _cmd_delete_plan(args)
    if args.command == "reset-plans":
        return _cmd_reset_plans(args)
    if args.command == "delete-exercise":
        return _cmd_delete_exercise(args)
    if args.command == "sync-exercises":
        return _cmd_sync_exercises(args)
    if args.command == "show-cf-ips":
        return _cmd_show_cf_ips(args)
    if args.command == "set-cf-ips":
        return _cmd_set_cf_ips(args)
    if args.command == "reset-cf-ips":
        return _cmd_reset_cf_ips(args)
    db_path = _resolve_db_path(args.db)
    store = _open_store(db_path)
    try:
        if args.command == "generate":
            return _cmd_generate(store, args)
        if args.command == "list-codes":
            return _cmd_list_codes(store, args)
        if args.command == "show-code":
            return _cmd_show_code(store, args)
        if args.command == "set-code-uses":
            return _cmd_set_code_uses(store, args)
        if args.command == "revoke-code":
            return _cmd_revoke_code(store, args)
        if args.command == "grant":
            return _cmd_grant(store, args)
        if args.command == "show-user":
            return _cmd_show_user(store, args)
        if args.command == "spark-policy":
            return _cmd_spark_policy(store, args)
        if args.command == "spark-access":
            return _cmd_spark_access(store, args)
        if args.command == "list-spark-users":
            return _cmd_list_spark_users(store, args)
        if args.command == "reset-email-bind":
            return _cmd_reset_email_bind(store, args)
        if args.command == "ban":
            return _cmd_ban(store, args)
        if args.command == "unban":
            return _cmd_unban(store, args)
        if args.command == "blacklist-ip":
            return _cmd_blacklist_ip(store, args)
        if args.command == "unblacklist-ip":
            return _cmd_unblacklist_ip(store, args)
        if args.command == "blacklist-email":
            return _cmd_blacklist_email(store, args)
        if args.command == "unblacklist-email":
            return _cmd_unblacklist_email(store, args)
        if args.command == "list-bans":
            return _cmd_list_bans(store, args)
        if args.command == "whitelist-ip":
            return _cmd_whitelist_ip(store, args)
        if args.command == "unwhitelist-ip":
            return _cmd_unwhitelist_ip(store, args)
        if args.command == "whitelist-email":
            return _cmd_whitelist_email(store, args)
        if args.command == "unwhitelist-email":
            return _cmd_unwhitelist_email(store, args)
        if args.command == "whitelist-user":
            return _cmd_whitelist_user(store, args)
        if args.command == "unwhitelist-user":
            return _cmd_unwhitelist_user(store, args)
        if args.command == "list-whitelist":
            return _cmd_list_whitelist(store, args)
        if args.command == "list-users":
            return _cmd_list_users(store, args)
        if args.command == "revoke-sessions":
            return _cmd_revoke_sessions(store, args)
        if args.command == "blacklist-email-domain":
            return _cmd_blacklist_email_domain(store, args)
        if args.command == "unblacklist-email-domain":
            return _cmd_unblacklist_email_domain(store, args)
        if args.command == "whitelist-email-domain":
            return _cmd_whitelist_email_domain(store, args)
        if args.command == "unwhitelist-email-domain":
            return _cmd_unwhitelist_email_domain(store, args)
        if args.command == "blacklist-asn":
            return _cmd_blacklist_asn(store, args)
        if args.command == "unblacklist-asn":
            return _cmd_unblacklist_asn(store, args)
        if args.command == "whitelist-asn":
            return _cmd_whitelist_asn(store, args)
        if args.command == "unwhitelist-asn":
            return _cmd_unwhitelist_asn(store, args)
        if args.command == "security-policy":
            return _cmd_security_policy(store, args)
        if args.command == "audit-log":
            return _cmd_audit_log(store, args)
        if args.command == "purge-orphans":
            return _cmd_purge_orphans(store)
        return 2
    except core.AuthError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
