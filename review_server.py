"""Local HTTP server for reviewing, editing, confirming, and saving Glory snapshots."""

from __future__ import annotations

import base64
import json
import mimetypes
import re
import threading
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from ocr_extractor import close_worker, extract_from_visit_screenshot
from snapshot import (
    BASE_DIR,
    CAPTURES_DIR,
    add_clan,
    compute_deltas,
    ensure_dirs,
    load_clans,
    load_config,
    load_latest_snapshot,
    remove_clan,
    save_snapshot,
    set_personal_clan,
)

WEB_DIR = BASE_DIR / "web"
SESSION_LATEST_FILE = CAPTURES_DIR / "session-latest.json"

_CAPTURE_LOCK = threading.Lock()
_CAPTURE_STATE: dict[str, Any] = {
    "running": False,
    "status": "idle",
    "error": "",
}


def _run_capture_worker() -> None:
    try:
        from navigator import run_capture_session

        run_capture_session()
        with _CAPTURE_LOCK:
            _CAPTURE_STATE["running"] = False
            _CAPTURE_STATE["status"] = "done"
            _CAPTURE_STATE["error"] = ""
    except Exception as exc:
        with _CAPTURE_LOCK:
            _CAPTURE_STATE["running"] = False
            _CAPTURE_STATE["status"] = "error"
            _CAPTURE_STATE["error"] = str(exc)


def _load_session_entries() -> list[dict[str, Any]]:
    clans = load_clans()
    by_tag: dict[str, dict[str, Any]] = {}
    if SESSION_LATEST_FILE.exists():
        data = json.loads(SESSION_LATEST_FILE.read_text(encoding="utf-8"))
        for entry in data.get("entries", []):
            tag = str(entry.get("expected_tag") or entry.get("clan_tag") or "").upper()
            if tag:
                by_tag[tag] = entry

    entries: list[dict[str, Any]] = []
    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    for clan in clans:
        tag = clan["tag"].upper()
        if tag in by_tag:
            entries.append(by_tag[tag])
        else:
            entries.append(
                {
                    "clan_name": clan["name"],
                    "clan_tag": tag,
                    "region": "",
                    "glory": None,
                    "regional_rank": None,
                    "captured_at": now_iso,
                    "source": "manual_screenshot",
                    "expected_name": clan["name"],
                    "expected_tag": tag,
                    "needs_review": True,
                    "warnings": ["No screenshot captured yet. Paste or upload a Visit screenshot."],
                    "screenshot_path": "",
                }
            )
    return compute_deltas(entries)


class ReviewHandler(BaseHTTPRequestHandler):
    """Serves the review web UI and JSON API endpoints."""

    def log_message(self, format: str, *args: Any) -> None:
        # Keep terminal quiet during interactive review.
        pass

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def _serve_file(self, path: Path) -> None:
        if not path.exists() or not path.is_file():
            self.send_error(404, "Not found")
            return
        mime, _ = mimetypes.guess_type(str(path))
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        req_path = parsed.path

        if req_path == "/api/run/status":
            with _CAPTURE_LOCK:
                self._send_json(200, dict(_CAPTURE_STATE))
            return

        if req_path == "/api/state":
            self._send_json(
                200,
                {
                    "clans": load_clans(),
                    "entries": _load_session_entries(),
                    "latest_snapshot": load_latest_snapshot(),
                },
            )
            return

        if req_path.startswith("/captures/"):
            rel = unquote(req_path[len("/captures/"):])
            target = (CAPTURES_DIR / rel).resolve()
            if CAPTURES_DIR.resolve() not in target.parents:
                self.send_error(403, "Forbidden")
                return
            self._serve_file(target)
            return

        if req_path == "/" or req_path == "/index.html":
            self._serve_file(WEB_DIR / "index.html")
            return

        static_target = (WEB_DIR / req_path.lstrip("/")).resolve()
        if WEB_DIR.resolve() in static_target.parents:
            self._serve_file(static_target)
            return

        self.send_error(404, "Not found")

    def do_POST(self) -> None:
        try:
            self._handle_post()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(400, {"error": f"Invalid JSON request: {exc}"})

    def _handle_post(self) -> None:
        parsed = urlparse(self.path)
        req_path = parsed.path

        if req_path == "/api/run":
            with _CAPTURE_LOCK:
                if _CAPTURE_STATE["running"]:
                    self._send_json(409, {"error": "Auto-capture is already running."})
                    return
                _CAPTURE_STATE["running"] = True
                _CAPTURE_STATE["status"] = "running"
                _CAPTURE_STATE["error"] = ""
            threading.Thread(target=_run_capture_worker, daemon=True).start()
            self._send_json(202, {"ok": True, "status": "running"})
            return

        if req_path == "/api/clans/add":
            body = self._read_json_body()
            name = str(body.get("name", "")).strip()
            tag = str(body.get("tag", "")).strip().upper()
            if not name or not tag:
                self._send_json(400, {"error": "Both name and tag are required."})
                return
            ok = add_clan(name, tag)
            self._send_json(200 if ok else 409, {"ok": ok, "clans": load_clans()})
            return

        if req_path == "/api/clans/remove":
            body = self._read_json_body()
            target = str(body.get("target", "")).strip()
            ok = remove_clan(target)
            self._send_json(200 if ok else 404, {"ok": ok, "clans": load_clans()})
            return

        if req_path == "/api/clans/personal":
            body = self._read_json_body()
            tag = str(body.get("tag", "")).strip()
            ok = set_personal_clan(tag)
            self._send_json(200 if ok else 404, {"ok": ok, "clans": load_clans()})
            return

        if req_path == "/api/clear":
            ensure_dirs()
            for item in CAPTURES_DIR.iterdir():
                if item.is_file():
                    item.unlink(missing_ok=True)
            self._send_json(200, {"ok": True})
            return

        if req_path == "/api/ocr":
            ensure_dirs()
            body = self._read_json_body()
            expected_name = str(body.get("expected_name", "")).strip()
            expected_tag = str(body.get("expected_tag", "")).strip().upper()
            data_url = str(body.get("image_data_url", ""))
            if "," not in data_url:
                self._send_json(400, {"error": "Invalid image_data_url."})
                return
            _, b64 = data_url.split(",", 1)
            raw_bytes = base64.b64decode(b64)
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
            safe_tag = re.sub(r"[^A-Z0-9_-]", "", expected_tag) or "CLAN"
            out_path = CAPTURES_DIR / f"{safe_tag}-manual-{stamp}.png"
            out_path.write_bytes(raw_bytes)

            try:
                entry = extract_from_visit_screenshot(
                    out_path,
                    expected_name=expected_name,
                    expected_tag=expected_tag,
                    preview_info=None,
                )
            finally:
                close_worker()
            enriched = compute_deltas([entry])[0]
            self._send_json(200, {"entry": enriched})
            return

        if req_path == "/api/snapshot":
            body = self._read_json_body()
            entries = body.get("entries", [])
            if not isinstance(entries, list) or not entries:
                self._send_json(400, {"error": "At least one confirmed clan is required."})
                return
            for e in entries:
                if not e.get("confirmed"):
                    self._send_json(
                        400,
                        {"error": f"Clan '{e.get('clan_tag')}' is not explicitly confirmed."},
                    )
                    return
                for req_field in ("clan_name", "clan_tag", "region", "glory", "captured_at"):
                    val = e.get(req_field)
                    if val is None or str(val).strip() == "":
                        self._send_json(
                            400,
                            {"error": f"Missing '{req_field}' for '{e.get('clan_tag')}'."},
                        )
                        return

            paths = save_snapshot(entries)
            self._send_json(200, {"ok": True, "paths": paths})
            return

        self.send_error(404, "Not found")


def start_review_server(open_browser: bool = True) -> None:
    """Start the local HTTP review server."""
    ensure_dirs()
    config = load_config()
    port = int(config.get("review_port", 8765))
    server = ThreadingHTTPServer(("127.0.0.1", port), ReviewHandler)
    url = f"http://127.0.0.1:{port}/"
    print(f"Review UI running at {url} (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nReview server stopped.")
    finally:
        close_worker()
        server.server_close()
