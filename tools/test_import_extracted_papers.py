#!/usr/bin/env python3
"""Pure stdlib tests validating the bundled 48 real CELST papers (2016-2026)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "tools"))

import import_extracted_papers as iep  # noqa: E402


class Bundled48PapersTests(unittest.TestCase):
    def test_assets_and_public_papers_identical_and_complete(self) -> None:
        assets_idx_path = ROOT_DIR / "assets" / "papers" / "index.json"
        public_idx_path = ROOT_DIR / "papers" / "index.json"
        self.assertTrue(assets_idx_path.is_file())
        self.assertTrue(public_idx_path.is_file())

        assets_idx = json.loads(assets_idx_path.read_text(encoding="utf-8"))
        public_idx = json.loads(public_idx_path.read_text(encoding="utf-8"))
        self.assertEqual(assets_idx, public_idx)
        self.assertEqual(len(assets_idx), 48)
        self.assertEqual(assets_idx[0]["id"], "2026-A")
        self.assertEqual(assets_idx[-1]["id"], "2016-E")

        years = sorted({int(e["year"]) for e in assets_idx})
        self.assertEqual(years, list(range(2016, 2027)))

        ids = {e["id"] for e in assets_idx}
        for required_new in ("2020-A", "2020-B", "2020-C", "2020-D", "2026-A", "2026-B", "2026-C", "2026-D"):
            self.assertIn(required_new, ids)
        self.assertIn("2018-E", ids)

        for entry in assets_idx:
            pid = entry["id"]
            a_path = ROOT_DIR / "assets" / "papers" / f"{pid}.json"
            p_path = ROOT_DIR / "papers" / "real" / f"{pid}.json"
            self.assertTrue(a_path.is_file(), f"Missing {a_path}")
            self.assertTrue(p_path.is_file(), f"Missing {p_path}")
            self.assertEqual(a_path.read_text(encoding="utf-8"), p_path.read_text(encoding="utf-8"))

            data = json.loads(a_path.read_text(encoding="utf-8"))
            errs = iep.validate_paper_json(data)
            self.assertEqual(errs, [], f"Validation errors for {pid}: {errs}")

    def test_no_bilibili_references_in_bundled_papers(self) -> None:
        for path in sorted((ROOT_DIR / "assets" / "papers").glob("*.json")):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("bilibili", text.lower(), f"Found bilibili in {path.name}")
            self.assertNotIn("sourceBvid", text, f"Found sourceBvid in {path.name}")
            self.assertNotIn("BV1", text, f"Found Bilibili bvid in {path.name}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
