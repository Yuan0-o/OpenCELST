#!/usr/bin/env python3
"""OpenCELST 服务器公告管理 CLI（纯标准库，修改即刻生效无需重启后端）。

用法示例：
  python3 server/manage_announcement.py show
  python3 server/manage_announcement.py set --title "维护通知" --content "今晚 23:00 升级维护" --enable
  python3 server/manage_announcement.py set --starts-at "2026-12-29 12:00:00" --ends-at "2026-12-30 23:59:59"
  python3 server/manage_announcement.py set --republish --enable
  python3 server/manage_announcement.py disable
  python3 server/manage_announcement.py enable
  python3 server/manage_announcement.py clear
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Optional

SERVER_DIR = Path(__file__).resolve().parent
ROOT_DIR = SERVER_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from server import announcement_core as core  # noqa: E402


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


def _resolve_file_path(explicit: Optional[str]) -> Path:
    if explicit:
        return Path(explicit)
    env_file = _load_env_file(SERVER_DIR / ".env")
    val = os.environ.get("ANNOUNCEMENT_FILE") or env_file.get("ANNOUNCEMENT_FILE")
    if val:
        return Path(val)
    return core.DEFAULT_ANNOUNCEMENT_PATH


def _print_state(store: core.AnnouncementStore, rec: dict) -> None:
    now = dt.datetime.now(dt.timezone.utc)
    payload = {
        "file": str(store.path),
        "server_time": core.format_shanghai_iso(now),
        "is_active_now": store.is_active(rec, now=now),
        "announcement": rec,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="OpenCELST 服务器公告管理 CLI")
    parser.add_argument(
        "--file",
        default=None,
        help="announcement.json 路径（默认读取 ANNOUNCEMENT_FILE 或 server/data/announcement.json）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("show", help="查看当前公告配置及生效状态")

    p_set = sub.add_parser("set", help="设置或更新公告")
    p_set.add_argument("--title", default=None, help="公告标题")
    p_set.add_argument("--content", default=None, help="公告正文")
    mode = p_set.add_mutually_exclusive_group()
    mode.add_argument("--enable", action="store_true", help="启用公告")
    mode.add_argument("--disable", action="store_true", help="停用公告")
    p_set.add_argument("--starts-at", default=None, help="开始时间（ISO-8601 或 YYYY-MM-DD HH:MM:SS，默认北京时间）")
    p_set.add_argument("--ends-at", default=None, help="结束时间（ISO-8601 或 YYYY-MM-DD HH:MM:SS，默认北京时间）")
    p_set.add_argument("--clear-starts-at", action="store_true", help="清除开始时间限制")
    p_set.add_argument("--clear-ends-at", action="store_true", help="清除结束时间限制")
    p_set.add_argument("--id", dest="ann_id", default=None, help="显式指定公告 ID")
    p_set.add_argument("--republish", action="store_true", help="生成新 ID 强制所有用户重新弹窗")

    sub.add_parser("enable", help="启用当前公告")
    sub.add_parser("disable", help="停用当前公告")
    sub.add_parser("clear", help="清空并停用当前公告")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    store = core.AnnouncementStore(path=_resolve_file_path(args.file))
    try:
        if args.command == "show":
            _print_state(store, store.get_raw())
            return 0
        if args.command == "set":
            kwargs: dict = {}
            if args.title is not None:
                kwargs["title"] = args.title
            if args.content is not None:
                kwargs["content"] = args.content
            if args.enable:
                kwargs["enabled"] = True
            elif args.disable:
                kwargs["enabled"] = False
            if args.clear_starts_at:
                kwargs["starts_at"] = None
            elif args.starts_at is not None:
                kwargs["starts_at"] = args.starts_at
            if args.clear_ends_at:
                kwargs["ends_at"] = None
            elif args.ends_at is not None:
                kwargs["ends_at"] = args.ends_at
            if args.ann_id is not None:
                kwargs["ann_id"] = args.ann_id
            if args.republish:
                kwargs["republish"] = True
            rec = store.update(**kwargs)
            _print_state(store, rec)
            return 0
        if args.command == "enable":
            _print_state(store, store.update(enabled=True))
            return 0
        if args.command == "disable":
            _print_state(store, store.update(enabled=False))
            return 0
        if args.command == "clear":
            _print_state(store, store.clear())
            return 0
        return 2
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
