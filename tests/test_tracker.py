"""Unit tests for OCR parser, validation flags, clan roster, and snapshot export."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

import ocr_extractor
import snapshot


class TestOcrParser(unittest.TestCase):
    def _mock_visit_ocr(self, lines: list[dict]) -> dict:
        return {"width": 1920, "height": 1080, "lines": lines}

    def test_valid_visit_extraction(self) -> None:
        ocr_data = self._mock_visit_ocr(
            [
                {"text": "UDA NORTH AMERICA", "x": 60, "y": 260, "w": 220, "h": 24},
                {"text": "United Dueling Amity", "x": 60, "y": 300, "w": 360, "h": 42},
                {"text": "GLORY #43 in North America", "x": 60, "y": 400, "w": 320, "h": 24},
                {"text": "1,610 98%", "x": 120, "y": 450, "w": 200, "h": 40},
            ]
        )
        res = ocr_extractor.parse_visit_ocr(
            ocr_data,
            expected_name="United Dueling Amity",
            expected_tag="UDA",
            captured_at="2026-12-07T10:00:00Z",
            preview_info={"preview_glory": 1610},
        )
        self.assertFalse(res["needs_review"])
        self.assertEqual(res["clan_name"], "United Dueling Amity")
        self.assertEqual(res["clan_tag"], "UDA")
        self.assertEqual(res["region"], "North America")
        self.assertEqual(res["glory"], 1610)
        self.assertEqual(res["honor"], 98)

    def test_flags_preview_disagreement_and_abbreviated_glory(self) -> None:
        ocr_data = self._mock_visit_ocr(
            [
                {"text": "UDA NORTH AMERICA", "x": 60, "y": 260, "w": 220, "h": 24},
                {"text": "United Dueling Amity", "x": 60, "y": 300, "w": 360, "h": 42},
                {"text": "GLORY #43 in North America", "x": 60, "y": 400, "w": 320, "h": 24},
                {"text": "14k", "x": 120, "y": 450, "w": 100, "h": 40},
            ]
        )
        res = ocr_extractor.parse_visit_ocr(
            ocr_data,
            expected_name="United Dueling Amity",
            expected_tag="UDA",
            captured_at="2026-12-07T10:00:00Z",
            preview_info={"preview_glory": 14000},
        )
        self.assertTrue(res["needs_review"])
        self.assertIsNone(res["glory"])
        self.assertTrue(any("Abbreviated" in w for w in res["warnings"]))

    def test_flags_name_mismatch_and_preview_glory_conflict(self) -> None:
        ocr_data = self._mock_visit_ocr(
            [
                {"text": "URM NORTH AMERICA", "x": 60, "y": 260, "w": 220, "h": 24},
                {"text": "United Republic Man", "x": 60, "y": 300, "w": 360, "h": 42},
                {"text": "GLORY #10 in North America", "x": 60, "y": 400, "w": 320, "h": 24},
                {"text": "2,000", "x": 120, "y": 450, "w": 120, "h": 40},
            ]
        )
        res = ocr_extractor.parse_visit_ocr(
            ocr_data,
            expected_name="United Dueling Amity",
            expected_tag="UDA",
            captured_at="2026-12-07T10:00:00Z",
            preview_info={"preview_glory": 1610},
        )
        self.assertTrue(res["needs_review"])
        self.assertGreaterEqual(len(res["warnings"]), 2)

    def test_negative_glory_extraction(self) -> None:
        ocr_data = self._mock_visit_ocr(
            [
                {"text": "UDA NORTH AMERICA", "x": 60, "y": 260, "w": 220, "h": 24},
                {"text": "United Dueling Amity", "x": 60, "y": 300, "w": 360, "h": 42},
                {"text": "GLORY in North America", "x": 60, "y": 400, "w": 320, "h": 24},
                {"text": "-150", "x": 120, "y": 450, "w": 120, "h": 40},
            ]
        )
        res = ocr_extractor.parse_visit_ocr(
            ocr_data,
            expected_name="United Dueling Amity",
            expected_tag="UDA",
            captured_at="2026-12-07T10:00:00Z",
        )
        self.assertFalse(res["needs_review"])
        self.assertEqual(res["glory"], -150)


class TestSnapshotStorage(unittest.TestCase):
    def test_save_snapshot_outputs_json_csv_and_deltas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            orig_snap = snapshot.SNAPSHOTS_DIR
            orig_latest = snapshot.LATEST_SNAPSHOT_FILE
            orig_data = snapshot.DATA_DIR
            orig_clans = snapshot.CLANS_FILE
            try:
                snapshot.DATA_DIR = tmp_path / "data"
                snapshot.CLANS_FILE = snapshot.DATA_DIR / "clans.json"
                snapshot.SNAPSHOTS_DIR = tmp_path / "snapshots"
                snapshot.LATEST_SNAPSHOT_FILE = snapshot.SNAPSHOTS_DIR / "latest.json"

                snapshot.save_clans([])
                self.assertTrue(snapshot.add_clan("United Dueling Amity", "uda"))
                self.assertFalse(snapshot.add_clan("Duplicate", "UDA"))
                self.assertEqual(len(snapshot.load_clans()), 1)

                paths = snapshot.save_snapshot(
                    [
                        {
                            "clan_name": "United Dueling Amity",
                            "clan_tag": "UDA",
                            "region": "North America",
                            "glory": 1610,
                            "honor": 95,
                            "captured_at": "2026-12-07T10:00:00Z",
                            "banner_points": 999,  # Must be stripped!
                        }
                    ]
                )

                latest_data = json.loads(Path(paths["latest_path"]).read_text(encoding="utf-8"))
                self.assertEqual(latest_data["clans"][0]["glory"], 1610)
                self.assertNotIn("banner_points", latest_data["clans"][0])

                with Path(paths["csv_path"]).open("r", encoding="utf-8") as fh:
                    rows = list(csv.DictReader(fh))
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["clan_tag"], "UDA")

                deltas = snapshot.compute_deltas(
                    [{"clan_tag": "UDA", "glory": 1650}]
                )
                self.assertEqual(deltas[0]["glory_delta"], 40)
            finally:
                snapshot.SNAPSHOTS_DIR = orig_snap
                snapshot.LATEST_SNAPSHOT_FILE = orig_latest
                snapshot.DATA_DIR = orig_data
                snapshot.CLANS_FILE = orig_clans


class TestNavigatorHelpers(unittest.TestCase):
    def test_chat_summarizes_and_sidebar_match(self) -> None:
        import navigator

        self.assertTrue(
            navigator._is_chat_open(
                {
                    "width": 1000,
                    "height": 1000,
                    "lines": [
                        {
                            "text": "Roblox summarizes messages from players of all ages.",
                            "x": 20,
                            "y": 120,
                            "w": 300,
                            "h": 30,
                        }
                    ],
                }
            )
        )

        sidebar_ocr = {
            "width": 1000,
            "height": 1000,
            "lines": [
                {"text": "Team Germany", "x": 40, "y": 260, "w": 150, "h": 25},
                {"text": "GER", "x": 40, "y": 290, "w": 60, "h": 20},
            ],
        }
        # 'Team' (< 6 chars) must NOT match 'Team Germany'
        self.assertIsNone(navigator._find_sidebar_match(sidebar_ocr, "Team Zenin", "ZN"))


if __name__ == "__main__":
    unittest.main()
