#!/usr/bin/env python3
"""Unit tests for zero-key direct-to-R2 exercise contribution tokens & endpoint contracts."""
from __future__ import annotations

import ast
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_PY = REPO_ROOT / "server" / "app.py"


def _load_contribute_helpers():
    src = APP_PY.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(APP_PY))
    ns: dict = {
        "Any": object,
        "base64": base64,
        "hashlib": hashlib,
        "hmac": hmac,
        "json": json,
        "os": os,
        "secrets": secrets,
        "time": time,
        "_CONTRIBUTE_FALLBACK_SECRET": b"fallback-test-secret-0123456789ab",
    }
    wanted = {
        "_contribute_signing_secret",
        "_sign_contribute_token",
        "_verify_contribute_token",
    }
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in wanted:
            exec(compile(ast.Module(body=[node], type_ignores=[]), str(APP_PY), "exec"), ns)
    return ns


class ExerciseContributeTests(unittest.TestCase):
    def test_contribute_token_sign_verify_tamper_and_expiry(self) -> None:
        ns = _load_contribute_helpers()
        sign_fn = ns["_sign_contribute_token"]
        verify_fn = ns["_verify_contribute_token"]
        payload = {
            "user_id": "u-123",
            "paper_id": "ai-paper-001",
            "r2_key": "exercises/2026-12-31/ai-paper-001.zip",
            "title": "Test Paper",
            "exp": int(time.time()) + 600,
        }
        with mock.patch.dict(os.environ, {"AUTH_SECRET": "test-auth-secret-xyz"}, clear=False):
            tok = sign_fn(payload)
            decoded = verify_fn(tok)
            self.assertEqual(decoded["user_id"], "u-123")
            self.assertEqual(decoded["r2_key"], "exercises/2026-12-31/ai-paper-001.zip")

            # Tampered signature fails
            body, sig = tok.split(".", 1)
            bad_sig = ("A" if sig[0] != "A" else "B") + sig[1:]
            with self.assertRaisesRegex(ValueError, "signature"):
                verify_fn(f"{body}.{bad_sig}")

            # Expired token fails
            expired_tok = sign_fn({**payload, "exp": int(time.time()) - 5})
            with self.assertRaisesRegex(ValueError, "expired"):
                verify_fn(expired_tok)

            # Secret rotation invalidates old token
            with mock.patch.dict(os.environ, {"AUTH_SECRET": "different-secret"}, clear=False):
                with self.assertRaisesRegex(ValueError, "signature"):
                    verify_fn(tok)

    def test_contribute_routes_and_r2_job_redirect_contract(self) -> None:
        src = APP_PY.read_text(encoding="utf-8")
        # Direct-to-R2 presign & commit endpoints exist and enforce auth + head_object verification
        self.assertIn('@app.post("/api/exercises/contribute/presign")', src)
        self.assertIn('@app.post("/api/exercises/contribute/commit")', src)
        presign_block = src[src.index("def presign_exercise_contribution"):src.index("def commit_exercise_contribution")]
        self.assertIn("auth.require_current_user(request)", presign_block)
        self.assertIn("r2.presigned_put_url(", presign_block)
        self.assertIn("_sign_contribute_token(", presign_block)
        self.assertIn("status_code=503", presign_block)

        commit_block = src[src.index("def commit_exercise_contribution"):src.index('@app.get("/api/papers/online-feed")')]
        self.assertIn("auth.require_current_user(request)", commit_block)
        self.assertIn("_verify_contribute_token(", commit_block)
        self.assertIn("status_code=403", commit_block)
        self.assertIn("r2.head_object(", commit_block)
        self.assertIn("EXERCISE_CATALOG.register_r2_object(", commit_block)

        # Job download redirects to R2 before falling back to FileResponse
        dl_block = src[src.index("def download_generate_paper_job"):src.index("# AI 学习助手 Aure")]
        self.assertIn("RedirectResponse(", dl_block)
        self.assertLess(dl_block.index("RedirectResponse("), dl_block.index("FileResponse("))

        # _publish_generated_paper prunes local ZIP once uploaded to R2
        pub_block = src[src.index("def _publish_generated_paper"):src.index("def _unpublish_generated_paper")]
        self.assertIn("prune_local_on_r2=True", pub_block)

        # /papers/{filename} redirects to R2 before checking local GENERATED_DIR
        paper_fn_block = src[src.index("def get_paper_file("):src.index("def _decode_xf_pcm(")]
        self.assertIn("_r2_redirect_for_filename(filename)", paper_fn_block)
        self.assertLess(paper_fn_block.index("_r2_redirect_for_filename(filename)"), paper_fn_block.index("FileResponse("))


if __name__ == "__main__":
    unittest.main()
