"""Tests for server/pro_plans_core.py, server/pro_plans.py, and manage_pro.py plans CLI."""
from __future__ import annotations

import asyncio
import datetime as dt
import importlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from server import manage_pro
from server import pro_plans_core as core


def _load_pro_plans_router():
    stubs: dict[str, object] = {}
    if importlib.util.find_spec("fastapi") is None:
        fa = types.ModuleType("fastapi")

        class _HTTPException(Exception):
            def __init__(self, status_code: int, detail: str = ""):
                super().__init__(detail)
                self.status_code = status_code
                self.detail = detail

        class _APIRouter:
            def __init__(self, *a, **kw):
                pass

            def _dec(self, *a, **kw):
                return lambda fn: fn

            get = post = put = delete = _dec

        fa.APIRouter = _APIRouter
        fa.HTTPException = _HTTPException
        fa.Request = object
        stubs["fastapi"] = fa

        fa_resp = types.ModuleType("fastapi.responses")

        class _JSONResponse:
            def __init__(self, content, status_code=200, headers=None):
                self.content = content
                self.status_code = status_code
                self.headers = dict(headers or {})

        fa_resp.JSONResponse = _JSONResponse
        stubs["fastapi.responses"] = fa_resp

    prev = sys.modules.pop("server.pro_plans", None)
    try:
        with patch.dict(sys.modules, stubs):
            mod = importlib.import_module("server.pro_plans")
        return mod, mod.HTTPException
    finally:
        if prev is not None:
            sys.modules["server.pro_plans"] = prev
        else:
            sys.modules.pop("server.pro_plans", None)


class _StubRequest:
    def __init__(self, body=None, headers=None):
        self._body = body
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}

    async def json(self):
        return self._body


class ProPlansCoreTest(unittest.TestCase):
    def test_default_and_hot_reload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "pro_plans.json"
            store = core.ProPlansStore(path=cfg_path)
            pub = store.get_public()
            self.assertEqual(len(pub["plans"]), 1)
            self.assertEqual(pub["plans"][0]["id"], "exam_2027_season")
            self.assertEqual(pub["plans"][0]["price"], "12")
            self.assertEqual(pub["plans"][0]["validity_label"], "有效期至 2027.3.31")
            self.assertEqual(pub["plans"][0]["description"], "")
            self.assertEqual(len(pub["benefits"]), 3)
            self.assertEqual(len(pub["contacts"]), 3)

            # Direct JSON file edit hot-reloads on next read
            custom = dict(pub)
            custom["plans"] = [
                {
                    "id": "spring_pass",
                    "name": "春季冲刺卡",
                    "currency": "¥",
                    "price": "19.9",
                    "validity_label": "45 天有效期",
                    "duration_days": 45,
                    "billing_cycle": "custom",
                    "recommended": True,
                    "enabled": True,
                    "sort_order": 0,
                }
            ]
            cfg_path.write_text(json.dumps(custom, ensure_ascii=False), encoding="utf-8")
            reloaded = store.get_public()
            self.assertEqual(reloaded["plans"][0]["price"], "19.9")
            self.assertEqual(reloaded["plans"][0]["name"], "春季冲刺卡")

    def test_presets_upsert_delete_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "pro_plans.json"
            store = core.ProPlansStore(path=cfg_path)
            now = dt.datetime(2027, 4, 1, 10, 0, tzinfo=core.SHANGHAI_TZ)

            updated = store.update({"preset": "monthly_yearly"}, now=now)
            self.assertEqual([p["id"] for p in updated["plans"]], ["monthly", "quarterly", "yearly"])
            self.assertIn("月度会员 ¥15 / 30 天有效期", updated["redeem_notice"])
            self.assertIn("年度会员 ¥98 / 365 天有效期", updated["redeem_notice"])
            self.assertEqual(updated["updated_at"], "2027-04-01T10:00:00+08:00")

            # Upsert modifies existing plan price and keeps other fields
            after_price = store.upsert_plan({"id": "monthly", "price": "18", "badge": "尝鲜"}, now=now)
            monthly = [p for p in after_price["plans"] if p["id"] == "monthly"][0]
            self.assertEqual(monthly["price"], "18")
            self.assertEqual(monthly["name"], "月度会员")
            self.assertEqual(monthly["badge"], "尝鲜")
            self.assertIn("月度会员 ¥18", after_price["redeem_notice"])

            # Delete quarterly plan
            after_del = store.delete_plan("quarterly", now=now)
            self.assertEqual([p["id"] for p in after_del["plans"]], ["monthly", "yearly"])

            # Disable yearly -> public only exposes monthly
            store.upsert_plan({"id": "yearly", "enabled": False}, now=now)
            pub = store.get_public()
            self.assertEqual([p["id"] for p in pub["plans"]], ["monthly"])
            self.assertEqual(len(store.get_raw()["plans"]), 2)

            # Cannot disable or delete the last enabled plan
            with self.assertRaises(ValueError):
                store.upsert_plan({"id": "monthly", "enabled": False}, now=now)
            with self.assertRaises(ValueError):
                store.delete_plan("monthly", now=now)

            # Invalid price rejected
            with self.assertRaises(ValueError):
                store.upsert_plan({"id": "monthly", "price": "-5"}, now=now)
            with self.assertRaises(ValueError):
                store.upsert_plan({"id": "monthly", "price": "abc"}, now=now)

            # Reset restores default
            reset_pub = store.reset(now=now)
            self.assertFalse(cfg_path.exists())
            self.assertEqual(reset_pub["plans"][0]["id"], "exam_2027_season")

    def test_selection_mode_actions_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "pro_plans.json"
            store = core.ProPlansStore(path=cfg_path)
            now = dt.datetime(2027, 4, 2, 12, 0, tzinfo=core.SHANGHAI_TZ)

            # 1. Defaults
            pub = store.get_public()
            self.assertEqual(pub["selection_mode"], "display_only")
            self.assertEqual(pub["selection_action"], "redeem")
            self.assertEqual(pub["selection_action_url"], "")
            self.assertEqual(pub["plans_subtitle"], "")
            self.assertEqual(pub["cta_label"], "")
            self.assertEqual(pub["plans"][0]["action_url"], "")

            # 2. Switch via preset + selectable + selection_action + labels + urls
            updated = store.update(
                {
                    "preset": "monthly_yearly",
                    "selectable": True,
                    "selection_action": "url",
                    "selection_action_url": "https://pay.opencelst.cv/default",
                    "plans_subtitle": "选择适合你的方案",
                    "cta_label": "前往开通 {plan} ({price})",
                },
                now=now,
            )
            self.assertEqual(updated["selection_mode"], "selectable")
            self.assertEqual(updated["selection_action"], "url")
            self.assertEqual(updated["selection_action_url"], "https://pay.opencelst.cv/default")
            self.assertEqual(updated["plans_subtitle"], "选择适合你的方案")
            self.assertEqual(updated["cta_label"], "前往开通 {plan} ({price})")
            self.assertNotIn("selectable", updated)

            # Per-plan action_url preserved across unrelated upsert_plan edits and cleared with ""
            with_url = store.upsert_plan(
                {"id": "yearly", "action_url": "https://pay.opencelst.cv/yearly"},
                now=now,
            )
            yearly = [p for p in with_url["plans"] if p["id"] == "yearly"][0]
            self.assertEqual(yearly["action_url"], "https://pay.opencelst.cv/yearly")

            with_badge = store.upsert_plan({"id": "yearly", "badge": "主推"}, now=now)
            yearly = [p for p in with_badge["plans"] if p["id"] == "yearly"][0]
            self.assertEqual(yearly["badge"], "主推")
            self.assertEqual(yearly["action_url"], "https://pay.opencelst.cv/yearly")

            cleared_url = store.upsert_plan({"id": "yearly", "action_url": ""}, now=now)
            yearly = [p for p in cleared_url["plans"] if p["id"] == "yearly"][0]
            self.assertEqual(yearly["action_url"], "")

            # Switch selection_action to contact and redeem, and selectable=False alias
            after_contact = store.update({"selection_action": "contact"}, now=now)
            self.assertEqual(after_contact["selection_action"], "contact")
            after_redeem = store.update({"selection_action": "redeem"}, now=now)
            self.assertEqual(after_redeem["selection_action"], "redeem")
            after_off = store.update({"selectable": False}, now=now)
            self.assertEqual(after_off["selection_mode"], "display_only")

            # Explicit selection_mode wins over selectable alias
            after_mode = store.update(
                {"selection_mode": "selectable", "selectable": False},
                now=now,
            )
            self.assertEqual(after_mode["selection_mode"], "selectable")

            # 3. Preset combined with upsert_plan / delete_plan_id stays clean
            combined = store.update(
                {
                    "preset": "monthly_yearly",
                    "selection_mode": "selectable",
                    "upsert_plan": {
                        "id": "yearly",
                        "name": "年度会员",
                        "price": "88",
                        "validity_label": "365 天有效期",
                        "duration_days": 365,
                        "billing_cycle": "yearly",
                        "action_url": "https://pay.opencelst.cv/vip-year",
                        "recommended": True,
                        "enabled": True,
                        "sort_order": 2,
                    },
                    "delete_plan_id": "quarterly",
                },
                now=now,
            )
            self.assertEqual([p["id"] for p in combined["plans"]], ["monthly", "yearly"])
            self.assertNotIn("upsert_plan", combined)
            self.assertNotIn("delete_plan_id", combined)
            self.assertEqual(combined["plans"][1]["price"], "88")
            self.assertEqual(combined["plans"][1]["action_url"], "https://pay.opencelst.cv/vip-year")

            # 4. Validation errors
            with self.assertRaises(ValueError):
                store.update({"selection_mode": "invalid_mode"}, now=now)
            with self.assertRaises(ValueError):
                store.update({"selection_action": "buy_now"}, now=now)
            with self.assertRaises(ValueError):
                store.update({"selection_action_url": "http://pay.opencelst.cv/insecure"}, now=now)
            with self.assertRaises(ValueError):
                store.update({"selection_action_url": "javascript:alert(1)"}, now=now)
            with self.assertRaises(ValueError):
                store.upsert_plan({"id": "monthly", "action_url": "http://example.com"}, now=now)
            with self.assertRaises(ValueError):
                store.upsert_plan({"id": "monthly", "action_url": "javascript:void(0)"}, now=now)


class ProPlansApiAndCliTest(unittest.TestCase):
    def test_public_and_admin_endpoints(self) -> None:
        mod, http_exc_cls = _load_pro_plans_router()
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "pro_plans.json"
            store = core.ProPlansStore(path=cfg_path)
            with patch.object(mod, "get_store", return_value=store):
                # Public GET returns 200 + strict no-store headers
                resp = mod.get_public_pro_plans()
                self.assertEqual(resp.status_code, 200)
                self.assertIn("no-store", resp.headers.get("Cache-Control", ""))
                self.assertEqual(resp.headers.get("Cloudflare-CDN-Cache-Control"), "no-store")
                self.assertTrue(resp.content["ok"])
                self.assertEqual(len(resp.content["plans"]), 1)

                # Admin endpoints return 503 without configured token
                clean_env = {
                    k: v
                    for k, v in os.environ.items()
                    if k not in {"PRO_PLANS_ADMIN_TOKEN", "ACCOUNT_ADMIN_TOKEN", "ANNOUNCEMENT_ADMIN_TOKEN", "ADMIN_TOKEN"}
                }
                with patch.dict(os.environ, clean_env, clear=True):
                    with self.assertRaises(http_exc_cls) as ctx503:
                        mod.get_admin_pro_plans(_StubRequest())
                    self.assertEqual(ctx503.exception.status_code, 503)

                # Admin endpoints enforce token check (401 on wrong token)
                with patch.dict(os.environ, {"PRO_PLANS_ADMIN_TOKEN": "top-secret-token"}, clear=False):
                    with self.assertRaises(http_exc_cls) as ctx401:
                        mod.get_admin_pro_plans(_StubRequest(headers={"x-admin-token": "wrong"}))
                    self.assertEqual(ctx401.exception.status_code, 401)

                    admin_get = mod.get_admin_pro_plans(_StubRequest(headers={"x-admin-token": "top-secret-token"}))
                    self.assertEqual(admin_get.status_code, 200)
                    self.assertEqual(len(admin_get.content["presets"]), 2)

                    # Switch to monthly_yearly preset via PUT
                    put_resp = asyncio.run(
                        mod.put_admin_pro_plans(
                            _StubRequest(
                                body={"preset": "monthly_yearly"},
                                headers={"authorization": "Bearer top-secret-token"},
                            )
                        )
                    )
                    self.assertEqual(put_resp.status_code, 200)
                    self.assertEqual(len(put_resp.content["plans"]), 3)

                    # Upsert single plan price via POST
                    post_resp = asyncio.run(
                        mod.post_admin_pro_plans(
                            _StubRequest(
                                body={"upsert_plan": {"id": "yearly", "price": "88", "badge": "限时特惠"}},
                                headers={"x-admin-token": "top-secret-token"},
                            )
                        )
                    )
                    self.assertEqual(post_resp.status_code, 200)

                    # Public endpoint reflects live update immediately
                    pub_after = mod.get_public_pro_plans()
                    yearly = [p for p in pub_after.content["plans"] if p["id"] == "yearly"][0]
                    self.assertEqual(yearly["price"], "88")
                    self.assertEqual(yearly["badge"], "限时特惠")

                    # Update selection mode, action, urls, and labels via PUT
                    sel_put = asyncio.run(
                        mod.put_admin_pro_plans(
                            _StubRequest(
                                body={
                                    "selectable": True,
                                    "selection_action": "url",
                                    "selection_action_url": "https://pay.opencelst.cv",
                                    "plans_subtitle": "挑选你的方案",
                                    "cta_label": "开通 {plan}",
                                },
                                headers={"x-admin-token": "top-secret-token"},
                            )
                        )
                    )
                    self.assertEqual(sel_put.status_code, 200)
                    # Update plan action_url via POST
                    url_post = asyncio.run(
                        mod.post_admin_pro_plans(
                            _StubRequest(
                                body={
                                    "upsert_plan": {
                                        "id": "yearly",
                                        "action_url": "https://pay.opencelst.cv/yearly",
                                    }
                                },
                                headers={"authorization": "Bearer top-secret-token"},
                            )
                        )
                    )
                    self.assertEqual(url_post.status_code, 200)

                    pub_sel = mod.get_public_pro_plans().content["config"]
                    self.assertEqual(pub_sel["selection_mode"], "selectable")
                    self.assertEqual(pub_sel["selection_action"], "url")
                    self.assertEqual(pub_sel["selection_action_url"], "https://pay.opencelst.cv")
                    self.assertEqual(pub_sel["plans_subtitle"], "挑选你的方案")
                    self.assertEqual(pub_sel["cta_label"], "开通 {plan}")
                    yearly_sel = [p for p in pub_sel["plans"] if p["id"] == "yearly"][0]
                    self.assertEqual(yearly_sel["action_url"], "https://pay.opencelst.cv/yearly")

                    # Delete resets back to default
                    del_resp = mod.delete_admin_pro_plans(_StubRequest(headers={"x-admin-token": "top-secret-token"}))
                    self.assertEqual(del_resp.status_code, 200)
                    self.assertTrue(del_resp.content["reset"])
                    pub_reset = mod.get_public_pro_plans()
                    self.assertEqual(pub_reset.content["plans"][0]["id"], "exam_2027_season")
                    self.assertEqual(pub_reset.content["config"]["selection_mode"], "display_only")

    def test_manage_pro_plans_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "pro_plans.json"
            with patch.dict(os.environ, {"PRO_PLANS_FILE": str(cfg_path)}, clear=False):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = manage_pro.main(["list-plan-presets"])
                self.assertEqual(rc, 0)
                self.assertIn("monthly_yearly", buf.getvalue())

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = manage_pro.main(["set-plans", "--preset", "monthly_yearly"])
                self.assertEqual(rc, 0)
                self.assertTrue(cfg_path.is_file())

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = manage_pro.main(
                        ["upsert-plan", "--id", "monthly", "--price", "12", "--days", "30", "--recommended"]
                    )
                self.assertEqual(rc, 0)

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = manage_pro.main(["show-plans"])
                self.assertEqual(rc, 0)
                shown = json.loads(buf.getvalue())
                monthly = [p for p in shown["public_config"]["plans"] if p["id"] == "monthly"][0]
                self.assertEqual(monthly["price"], "12")
                self.assertTrue(monthly["recommended"])

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = manage_pro.main(["delete-plan", "--id", "quarterly"])
                self.assertEqual(rc, 0)

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = manage_pro.main(
                        [
                            "set-plans",
                            "--preset",
                            "monthly_yearly",
                            "--selectable",
                            "--selection-action",
                            "url",
                            "--action-url",
                            "https://pay.opencelst.cv",
                            "--plans-subtitle",
                            "选择适合你的会员方案",
                            "--cta-label",
                            "前往开通 {plan} ({price})",
                        ]
                    )
                self.assertEqual(rc, 0)
                self.assertIn("selection_mode=selectable", buf.getvalue())
                self.assertIn("selection_action=url", buf.getvalue())

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = manage_pro.main(
                        [
                            "upsert-plan",
                            "--id",
                            "yearly",
                            "--action-url",
                            "https://pay.opencelst.cv/yearly",
                        ]
                    )
                self.assertEqual(rc, 0)

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = manage_pro.main(["show-plans"])
                self.assertEqual(rc, 0)
                shown = json.loads(buf.getvalue())["public_config"]
                self.assertEqual(shown["selection_mode"], "selectable")
                self.assertEqual(shown["selection_action"], "url")
                self.assertEqual(shown["selection_action_url"], "https://pay.opencelst.cv")
                self.assertEqual(shown["plans_subtitle"], "选择适合你的会员方案")
                self.assertEqual(shown["cta_label"], "前往开通 {plan} ({price})")
                yearly = [p for p in shown["plans"] if p["id"] == "yearly"][0]
                self.assertEqual(yearly["action_url"], "https://pay.opencelst.cv/yearly")

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = manage_pro.main(["set-plans", "--display-only"])
                self.assertEqual(rc, 0)
                self.assertIn("selection_mode=display_only", buf.getvalue())

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = manage_pro.main(["show-plans"])
                self.assertEqual(rc, 0)
                shown_after = json.loads(buf.getvalue())["public_config"]
                self.assertEqual(shown_after["selection_mode"], "display_only")

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = manage_pro.main(["reset-plans"])
                self.assertEqual(rc, 0)
                self.assertFalse(cfg_path.exists())


if __name__ == "__main__":
    unittest.main()
