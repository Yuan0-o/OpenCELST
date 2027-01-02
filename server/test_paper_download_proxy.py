#!/usr/bin/env python3
"""Unit tests for ?proxy=1 CORS-safe ZIP downloads on /papers/{filename} and job downloads."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent


class PaperDownloadProxyTests(unittest.TestCase):
    def _get_client_and_app(self):
        try:
            from fastapi.testclient import TestClient  # type: ignore
        except Exception:
            self.skipTest("fastapi TestClient not installed")
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        from server import app as server_app  # type: ignore

        return TestClient(server_app.app), server_app

    def test_papers_filename_proxy_from_r2_key_and_url(self) -> None:
        client, server_app = self._get_client_and_app()
        fake_zip = b"PK\x03\x04fake-zip-bytes-for-proxy-test"
        origin = "https://app.opencelst.cv"

        with tempfile.TemporaryDirectory() as td:
            gen_dir = Path(td)
            fake_r2 = mock.MagicMock()
            fake_r2.download_bytes.return_value = fake_zip

            with (
                mock.patch.object(server_app, "GENERATED_DIR", gen_dir),
                mock.patch.object(
                    server_app.EXERCISE_CATALOG,
                    "get_item_raw",
                    return_value={
                        "r2Key": "exercises/2027-01-02/celst-ai-test.zip",
                        "r2Url": "https://download.opencelst.cv/exercises/2027-01-02/celst-ai-test.zip",
                        "sizeBytes": len(fake_zip),
                    },
                ),
                mock.patch.object(server_app.r2_storage, "get_r2_client", return_value=fake_r2),
            ):
                # Without proxy=1: stays 302 redirect to R2
                r_redir = client.get("/papers/celst-ai-test.zip", follow_redirects=False)
                self.assertEqual(r_redir.status_code, 302)
                self.assertIn("download.opencelst.cv", r_redir.headers.get("location", ""))

                # With proxy=1: streams ZIP bytes with CORS headers
                r_proxy = client.get(
                    "/papers/celst-ai-test.zip?proxy=1",
                    headers={"Origin": origin},
                )
                self.assertEqual(r_proxy.status_code, 200)
                self.assertEqual(r_proxy.content, fake_zip)
                self.assertEqual(r_proxy.headers.get("content-type"), "application/zip")
                self.assertEqual(r_proxy.headers.get("access-control-allow-origin"), origin)
                self.assertEqual(r_proxy.headers.get("access-control-allow-credentials"), "true")

                # When r2Key download fails / is empty, falls back to public r2Url
                fake_r2.download_bytes.return_value = None
                fake_http_resp = mock.MagicMock(status_code=200, content=fake_zip)
                with mock.patch.object(server_app.httpx, "get", return_value=fake_http_resp) as m_get:
                    r_url_proxy = client.get(
                        "/papers/celst-ai-test.zip?proxy=1",
                        headers={"Origin": origin},
                    )
                self.assertEqual(r_url_proxy.status_code, 200)
                self.assertEqual(r_url_proxy.content, fake_zip)
                self.assertEqual(r_url_proxy.headers.get("access-control-allow-origin"), origin)
                m_get.assert_called_once()

    def test_papers_filename_proxy_from_local_file(self) -> None:
        client, server_app = self._get_client_and_app()
        fake_zip = b"PK\x03\x04local-zip"
        origin = "https://app.opencelst.cv"
        with tempfile.TemporaryDirectory() as td:
            gen_dir = Path(td)
            (gen_dir / "local-demo.zip").write_bytes(fake_zip)
            with mock.patch.object(server_app, "GENERATED_DIR", gen_dir):
                resp = client.get(
                    "/papers/local-demo.zip?proxy=1",
                    headers={"Origin": origin},
                )
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.content, fake_zip)
                self.assertEqual(resp.headers.get("access-control-allow-origin"), origin)

    def test_job_download_proxy_falls_back_to_r2_url(self) -> None:
        client, server_app = self._get_client_and_app()
        fake_zip = b"PK\x03\x04job-r2-url-zip"
        origin = "https://app.opencelst.cv"
        fake_r2 = mock.MagicMock()
        fake_r2.download_bytes.return_value = None
        fake_http_resp = mock.MagicMock(status_code=200, content=fake_zip)

        with (
            mock.patch.object(server_app, "_check_token", return_value=None),
            mock.patch.object(server_app, "_require_paper_job_owner", return_value=None),
            mock.patch.object(
                server_app.PAPER_JOBS,
                "get_job",
                return_value={
                    "job_id": "job-1",
                    "status": "succeeded",
                    "paper_id": "celst-ai-job-1",
                },
            ),
            mock.patch.object(server_app.PAPER_JOBS, "get_download_info", return_value=None),
            mock.patch.object(
                server_app.EXERCISE_CATALOG,
                "get_item_raw",
                return_value={
                    "r2Key": "exercises/2027-01-02/celst-ai-job-1.zip",
                    "r2Url": "https://download.opencelst.cv/exercises/2027-01-02/celst-ai-job-1.zip",
                    "filename": "celst-ai-job-1.zip",
                },
            ),
            mock.patch.object(server_app.r2_storage, "get_r2_client", return_value=fake_r2),
            mock.patch.object(server_app.httpx, "get", return_value=fake_http_resp),
        ):
            resp = client.get(
                "/api/generate-paper/jobs/job-1/download?proxy=1",
                headers={"Origin": origin},
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.content, fake_zip)
            self.assertEqual(resp.headers.get("content-type"), "application/zip")
            self.assertEqual(resp.headers.get("access-control-allow-origin"), origin)


if __name__ == "__main__":
    unittest.main()
