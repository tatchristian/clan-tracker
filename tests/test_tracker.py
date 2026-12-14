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


class TestReviewServer(unittest.TestCase):
    def test_snapshot_collision_and_http_routes(self) -> None:
        import base64
        import threading
        import urllib.error
        import urllib.request
        from http.server import ThreadingHTTPServer
        from unittest.mock import patch

        import review_server
        import snapshot

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            orig_snap = snapshot.SNAPSHOTS_DIR
            orig_latest = snapshot.LATEST_SNAPSHOT_FILE
            orig_data = snapshot.DATA_DIR
            orig_clans = snapshot.CLANS_FILE
            orig_caps = snapshot.CAPTURES_DIR
            orig_srv_caps = review_server.CAPTURES_DIR

            snapshot.SNAPSHOTS_DIR = tmp_dir / "snapshots"
            snapshot.LATEST_SNAPSHOT_FILE = snapshot.SNAPSHOTS_DIR / "latest.json"
            snapshot.DATA_DIR = tmp_dir / "data"
            snapshot.CLANS_FILE = snapshot.DATA_DIR / "clans.json"
            snapshot.CAPTURES_DIR = tmp_dir / "captures"
            review_server.CAPTURES_DIR = snapshot.CAPTURES_DIR

            server = ThreadingHTTPServer(("127.0.0.1", 0), review_server.ReviewHandler)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            try:
                base = f"http://127.0.0.1:{port}"

                # 1. Path traversal on GET /captures/ is blocked
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"{base}/captures/../data/clans.json")
                self.assertEqual(ctx.exception.code, 403)

                # 2. /api/snapshot rejects unconfirmed entry
                bad_req = urllib.request.Request(
                    f"{base}/api/snapshot",
                    data=json.dumps({"entries": [{"clan_tag": "UDA", "confirmed": False}]}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx2:
                    urllib.request.urlopen(bad_req)
                self.assertEqual(ctx2.exception.code, 400)

                # 3. /api/ocr sanitizes expected_tag so it cannot write outside CAPTURES_DIR
                tiny_png = base64.b64encode(b"fakepng").decode("ascii")
                ocr_req = urllib.request.Request(
                    f"{base}/api/ocr",
                    data=json.dumps(
                        {
                            "expected_name": "Test Clan",
                            "expected_tag": "../../evil",
                            "image_data_url": f"data:image/png;base64,{tiny_png}",
                        }
                    ).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                fake_entry = {
                    "clan_name": "Test Clan",
                    "clan_tag": "EVIL",
                    "region": "North America",
                    "glory": 100,
                    "honor": 50,
                    "captured_at": "2026-12-07T00:00:00Z",
                }
                with patch.object(review_server, "extract_from_visit_screenshot", return_value=fake_entry), \
                     patch.object(review_server, "close_worker"):
                    with urllib.request.urlopen(ocr_req) as resp:
                        self.assertEqual(resp.status, 200)

                saved_files = list(snapshot.CAPTURES_DIR.glob("*.png"))
                self.assertEqual(len(saved_files), 1)
                self.assertTrue(saved_files[0].name.startswith("EVIL-manual-"))

                # 4. Same-second save_snapshot does not overwrite existing snapshot
                entry = {**fake_entry, "confirmed": True}
                p1 = snapshot.save_snapshot([entry])
                p2 = snapshot.save_snapshot([entry])
                self.assertNotEqual(p1["json_path"], p2["json_path"])
                self.assertTrue(Path(p1["json_path"]).exists())
                self.assertTrue(Path(p2["json_path"]).exists())
            finally:
                server.shutdown()
                server.server_close()
                snapshot.SNAPSHOTS_DIR = orig_snap
                snapshot.LATEST_SNAPSHOT_FILE = orig_latest
                snapshot.DATA_DIR = orig_data
                snapshot.CLANS_FILE = orig_clans
                snapshot.CAPTURES_DIR = orig_caps
                review_server.CAPTURES_DIR = orig_srv_caps


class TestUltrawideResize(unittest.TestCase):
    def test_compute_16_9_rect_and_skip_normal_aspect(self) -> None:
        from unittest.mock import patch

        import win_input

        # 3440x1440 ultrawide work area -> centered ~16:9 box
        x, y, w, h = win_input.compute_16_9_rect((0, 0, 3440, 1400))
        self.assertAlmostEqual(w / h, 16 / 9, places=2)
        self.assertEqual(x, (3440 - w) // 2)
        self.assertEqual(y, (1400 - h) // 2)

        # Normal 1920x1080 window -> returns None (no resize)
        with patch.object(win_input, "get_client_rect", return_value=(0, 0, 1920, 1080)):
            self.assertIsNone(win_input.ensure_16_9_window(12345))


if __name__ == "__main__":
    unittest.main()
