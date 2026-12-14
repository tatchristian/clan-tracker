"""Screenshot OCR and Dueling Grounds clan profile parser (loosely coupled provider)."""

from __future__ import annotations

import difflib
import json
import re
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

OCR_WORKER_SCRIPT = Path(__file__).resolve().parent / "ocr_worker.ps1"

_WORKER_LOCK = threading.Lock()
_WORKER_PROC: subprocess.Popen[str] | None = None

ABBREV_GLORY_RE = re.compile(r"^-?\d+(?:\.\d+)?[kK]$")
EXACT_INT_RE = re.compile(r"^-?\d{1,3}(?:[,.]\d{3})+$|^-?\d+$")
RANK_IN_REGION_RE = re.compile(r"#\s*(\d+)\s+in\s+([A-Za-z][A-Za-z\s\-]+)", re.IGNORECASE)
IN_REGION_RE = re.compile(r"\bin\s+([A-Za-z][A-Za-z\s\-]+)", re.IGNORECASE)
HONOR_PCT_RE = re.compile(r"(?<![\d,])(\d{1,3}|\d\s+\d)\s*(?:%|0/0|o/o)", re.IGNORECASE)


def _get_worker() -> subprocess.Popen[str]:
    """Return a warm persistent PowerShell OCR/capture worker process."""
    global _WORKER_PROC
    if _WORKER_PROC is None or _WORKER_PROC.poll() is not None:
        _WORKER_PROC = subprocess.Popen(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(OCR_WORKER_SCRIPT),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    return _WORKER_PROC


def close_worker() -> None:
    """Shut down the PowerShell OCR worker so it uses zero resources when idle."""
    global _WORKER_PROC
    with _WORKER_LOCK:
        if _WORKER_PROC is not None:
            try:
                if _WORKER_PROC.poll() is None and _WORKER_PROC.stdin is not None:
                    _WORKER_PROC.stdin.write("EXIT\n")
                    _WORKER_PROC.stdin.flush()
                _WORKER_PROC.wait(timeout=2)
            except Exception:
                _WORKER_PROC.kill()
            finally:
                _WORKER_PROC = None


def _worker_call(payload: dict[str, Any]) -> dict[str, Any]:
    with _WORKER_LOCK:
        proc = _get_worker()
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(json.dumps(payload) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline().strip()
        if not line:
            return {"width": 0, "height": 0, "lines": []}
        data = json.loads(line, strict=False)
        if "error" in data:
            raise RuntimeError(f"OCR worker error: {data['error']}")
        return data


def capture_and_ocr(
    left: int,
    top: int,
    width: int,
    height: int,
    out_path: Path | None = None,
    crop_box: tuple[float, float, float, float] | None = None,
    scale: float = 1.0,
) -> dict[str, Any]:
    """Capture screen rect and run OCR in a single warm PowerShell call."""
    payload: dict[str, Any] = {
        "cmd": "capture_ocr",
        "left": int(left),
        "top": int(top),
        "width": int(width),
        "height": int(height),
        "out_path": str(out_path) if out_path else "",
        "scale": scale,
    }
    if crop_box is not None:
        payload["crop"] = list(crop_box)
    return _worker_call(payload)


def run_ocr(
    image_path: Path,
    crop_box: tuple[float, float, float, float] | None = None,
    scale: float = 1.0,
    color_filter: str = "",
) -> dict[str, Any]:
    """Run Windows.Media.Ocr via warm PowerShell worker on full or cropped/upscaled image."""
    if not image_path.exists():
        raise FileNotFoundError(f"Screenshot not found: {image_path}")
    payload: dict[str, Any] = {
        "cmd": "ocr_file",
        "path": str(image_path),
        "scale": scale,
        "color_filter": color_filter,
    }
    if crop_box is not None:
        payload["crop"] = list(crop_box)
    return _worker_call(payload)


def _names_match(extracted: str, expected: str) -> bool:
    """True if extracted name matches expected name, allowing minor OCR glyph splits (e.g. M -> NI)."""
    a = extracted.strip().lower()
    b = expected.strip().lower()
    if not a or not b:
        return False
    if a == b:
        return True
    for src, dst in (("ni", "m"), ("rn", "m"), ("vv", "w"), ("cl", "d")):
        a = a.replace(src, dst)
        b = b.replace(src, dst)
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.80
def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _parse_glory_token(token: str) -> tuple[int | None, bool]:
    """Return (int_value, is_abbreviated) for a Glory number token (supports negative)."""
    cleaned = token.strip().replace(" ", "").replace("−", "-").replace("–", "-")
    if ABBREV_GLORY_RE.match(cleaned):
        return (None, True)
    if EXACT_INT_RE.match(cleaned):
        return (int(cleaned.replace(",", "").replace(".", "")), False)
    return (None, False)


def _file_capture_timestamp(image_path: Path) -> str:
    """Return ISO-8601 UTC timestamp from file modification time or current UTC time."""
    if image_path.exists():
        mtime = image_path.stat().st_mtime
        dt = datetime.fromtimestamp(mtime, tz=timezone.utc)
    else:
        dt = datetime.now(timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def find_text_bbox(
    ocr_data: dict[str, Any],
    query: str,
    region_box: tuple[float, float, float, float] | None = None,
    exact: bool = False,
) -> tuple[float, float, float, float] | None:
    """Find normalized (nx, ny, nw, nh) bounding box of a line matching query."""
    w = max(float(ocr_data.get("width", 1)), 1.0)
    h = max(float(ocr_data.get("height", 1)), 1.0)
    needle = query.strip().lower()

    for line in ocr_data.get("lines", []):
        text = _norm(line.get("text", "")).lower()
        nx = float(line["x"]) / w
        ny = float(line["y"]) / h
        nw = float(line["w"]) / w
        nh = float(line["h"]) / h
        if region_box is not None:
            rx0, ry0, rx1, ry1 = region_box
            cx, cy = nx + nw / 2.0, ny + nh / 2.0
            if not (rx0 <= cx <= rx1 and ry0 <= cy <= ry1):
                continue
        if (text == needle) if exact else (needle in text):
            return (nx, ny, nw, nh)
    return None


def parse_preview_ocr(ocr_data: dict[str, Any]) -> dict[str, Any]:
    """Parse Explore Clans preview popup for tag, name, Glory, and Visit/Your-clan button."""
    w = max(float(ocr_data.get("width", 1)), 1.0)
    h = max(float(ocr_data.get("height", 1)), 1.0)
    lines = ocr_data.get("lines", [])

    # Search in central map area (exclude left sidebar x < 0.25 and top tabs y < 0.12).
    center_lines = [
        ln
        for ln in lines
        if (float(ln["x"]) / w) >= 0.25 and (float(ln["y"]) / h) >= 0.10
    ]

    visit_bbox = find_text_bbox(
        ocr_data, "Visit", region_box=(0.24, 0.08, 0.96, 0.92), exact=True
    )
    your_clan_bbox = find_text_bbox(
        ocr_data, "Your clan", region_box=(0.24, 0.08, 0.96, 0.92), exact=True
    )

    preview_glory: int | None = None
    glory_abbreviated = False
    for idx, ln in enumerate(center_lines):
        txt = _norm(ln.get("text", ""))
        if "GLORY" in txt.upper():
            # Check same line and next 2 nearby lines for the number.
            candidates = [txt] + [
                _norm(center_lines[j].get("text", ""))
                for j in range(idx + 1, min(idx + 3, len(center_lines)))
            ]
            for cand in candidates:
                for tok in cand.split():
                    val, is_abbr = _parse_glory_token(tok)
                    if is_abbr:
                        glory_abbreviated = True
                    if val is not None:
                        preview_glory = val
                        break
                if preview_glory is not None:
                    break
            break

    if preview_glory is None and visit_bbox is not None:
        vx, vy, _vw, _vh = visit_bbox
        for ln in center_lines:
            nx = float(ln["x"]) / w
            ny = float(ln["y"]) / h
            if (vy - 0.14) <= ny <= vy and (vx - 0.15) <= nx <= (vx + 0.05):
                for tok in _norm(ln.get("text", "")).split():
                    val, is_abbr = _parse_glory_token(tok)
                    if is_abbr:
                        glory_abbreviated = True
                    if val is not None:
                        preview_glory = val
                        break
            if preview_glory is not None:
                break

    return {
        "preview_glory": preview_glory,
        "preview_abbreviated": glory_abbreviated,
        "visit_bbox": visit_bbox,
        "is_your_clan": your_clan_bbox is not None and visit_bbox is None,
    }


def parse_visit_ocr(
    ocr_data: dict[str, Any],
    expected_name: str,
    expected_tag: str,
    captured_at: str,
    preview_info: dict[str, Any] | None = None,
    is_profile_crop: bool = False,
) -> dict[str, Any]:
    """Extract official clan fields from Visit/Clan Space OCR and flag uncertain results."""
    w = max(float(ocr_data.get("width", 1)), 1.0)
    h = max(float(ocr_data.get("height", 1)), 1.0)
    lines = ocr_data.get("lines", [])

    # Left profile column on full Visit screenshot sits within x < 0.35, y in [0.10, 0.60].
    # When already cropped to the profile box, keep all lines.
    profile_lines = sorted(
        [
            ln
            for ln in lines
            if is_profile_crop
            or ((float(ln["x"]) / w) < 0.35 and 0.10 <= (float(ln["y"]) / h) <= 0.60)
        ],
        key=lambda ln: (float(ln["y"]), float(ln["x"])),
    )

    extracted_tag = expected_tag.strip().upper()
    extracted_region = ""
    extracted_name = ""
    extracted_glory: int | None = None
    extracted_honor: int | None = None
    abbreviated_glory = False
    warnings: list[str] = []

    # 1. Region from "#<rank> in <Region>" or "GLORY ... in <Region>"
    for ln in profile_lines:
        txt = _norm(ln.get("text", ""))
        m = RANK_IN_REGION_RE.search(txt)
        if m:
            extracted_region = _norm(m.group(2)).title()
            break
    if not extracted_region:
        for ln in profile_lines:
            txt = _norm(ln.get("text", ""))
            if "GLORY" in txt.upper():
                m2 = IN_REGION_RE.search(txt)
                if m2:
                    extracted_region = _norm(m2.group(1)).title()
                    break

    # 2. Region fallback from header line if "#rank in Region" was missed
    if not extracted_region:
        for ln in profile_lines:
            txt = _norm(ln.get("text", ""))
            if "#" in txt or "GLORY" in txt.upper() or "HONOR" in txt.upper():
                continue
            parts = txt.split()
            if parts and parts[0].upper() == extracted_tag and len(parts) > 1:
                extracted_region = " ".join(parts[1:]).title()
                break

    # 3. Clan Name: look for expected_name match in profile_lines, or largest line above GLORY.
    glory_y = None
    for ln in profile_lines:
        if "GLORY" in _norm(ln.get("text", "")).upper():
            glory_y = float(ln["y"])
            break

    for ln in profile_lines:
        txt = _norm(ln.get("text", ""))
        if expected_name.lower() in txt.lower():
            extracted_name = expected_name
            break
    if not extracted_name:
        candidates = [
            ln
            for ln in profile_lines
            if (glory_y is None or float(ln["y"]) < glory_y)
            and expected_tag.lower() not in _norm(ln.get("text", "")).lower()
            and "GLORY" not in _norm(ln.get("text", "")).upper()
        ]
        if candidates:
            tallest = max(candidates, key=lambda ln: float(ln.get("h", 0)))
            extracted_name = _norm(tallest.get("text", ""))

    # 4. Exact Glory & optional Honor (%): line(s) near/below "GLORY"
    for ln in profile_lines:
        txt = _norm(ln.get("text", ""))
        if glory_y is not None and float(ln["y"]) < glory_y:
            continue
        # Match Honor % at line level (handles both "95%" and "95 %") before parsing Glory tokens.
        hm = HONOR_PCT_RE.search(txt)
        if hm:
            val_h = int(re.sub(r"\s+", "", hm.group(1)))
            if 0 <= val_h <= 100:
                extracted_honor = val_h
            txt = HONOR_PCT_RE.sub("", txt)
        for tok in txt.split():
            if "%" in tok:
                continue
            if "HONOR" in txt.upper() and not any(ch.isdigit() for ch in tok):
                continue
            val, is_abbr = _parse_glory_token(tok)
            if is_abbr:
                abbreviated_glory = True
            if val is not None and (extracted_glory is None or abs(val) > abs(extracted_glory)):
                extracted_glory = val

    # 5. Validation & review flags (Workflow #6)
    if abbreviated_glory:
        warnings.append("Abbreviated Glory value detected (e.g. '14k'); enter exact Glory.")
    if extracted_glory is None:
        warnings.append("Could not read exact Glory points from Visit screenshot.")
    if not extracted_region:
        warnings.append("Could not read region.")
    if not extracted_name or not _names_match(extracted_name, expected_name):
        warnings.append(
            f"Extracted clan name '{extracted_name or '?'}' does not match '{expected_name}'."
        )
    else:
        extracted_name = expected_name

    if preview_info:
        p_glory = preview_info.get("preview_glory")
        if p_glory is not None and extracted_glory is not None and p_glory != extracted_glory:
            warnings.append(
                f"Preview Glory ({p_glory:,}) disagrees with Visit-page Glory ({extracted_glory:,})."
            )

    return {
        "clan_name": extracted_name or expected_name,
        "clan_tag": extracted_tag,
        "region": extracted_region,
        "glory": extracted_glory,
        "honor": extracted_honor,
        "captured_at": captured_at,
        "source": "dueling_grounds_visit_screenshot",
        "expected_name": expected_name,
        "expected_tag": expected_tag.upper(),
        "needs_review": len(warnings) > 0,
        "warnings": warnings,
    }


def _parse_honor_crop_line(text: str) -> int | None:
    """Extract 0-100 Honor integer from a dedicated Honor crop line, stripping %/0/0 noise."""
    low = text.lower()
    if "from" in low or "opponent" in low or "honor" in low:
        return None
    has_pct = bool(re.search(r"(?:0/0|o/o|%)", text, flags=re.IGNORECASE))
    cleaned = re.sub(r"(?:0/0|o/o|%)", "", text, flags=re.IGNORECASE)
    digits = re.sub(r"[^\d]", "", cleaned)
    if not digits:
        return None
    # Reject single-digit noise (e.g. '—' wreath dash misread as '7%').
    if len(digits) < 2:
        return None
    # Handle wreath-icon '0' prefix merged on the left (e.g. '097' -> 97).
    if len(digits) == 3 and digits.startswith("0"):
        digits = digits[1:]
    val = int(digits)
    return val if 10 <= val <= 100 else None


def extract_from_visit_screenshot(
    image_path: Path,
    expected_name: str,
    expected_tag: str,
    preview_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Public provider entrypoint: OCR Visit screenshot (cropped+upscaled) and return standing."""
    # Support both full 16:9 captures and left-half (0.42x0.70) captures.
    probe_ocr = run_ocr(image_path, crop_box=(0.0, 0.0, 1.0, 1.0), scale=1.0)
    w = max(float(probe_ocr.get("width", 1)), 1.0)
    h = max(float(probe_ocr.get("height", 1)), 1.0)
    is_left_half = w < h * 1.4

    if is_left_half:
        profile_box = (0.02, 0.30, 0.80, 0.50)
        honor_box = (0.44, 0.62, 0.32, 0.14)
    else:
        profile_box = (0.01, 0.22, 0.34, 0.34)
        honor_box = (0.185, 0.435, 0.14, 0.09)

    cropped_ocr = run_ocr(image_path, crop_box=profile_box, scale=2.0)
    captured_at = _file_capture_timestamp(image_path)
    result = parse_visit_ocr(
        ocr_data=cropped_ocr,
        expected_name=expected_name,
        expected_tag=expected_tag,
        captured_at=captured_at,
        preview_info=preview_info,
        is_profile_crop=True,
    )
    if result.get("glory") is None:
        # Fallback for manually uploaded pre-cropped screenshots.
        full_ocr = run_ocr(image_path, scale=2.0)
        result = parse_visit_ocr(
            ocr_data=full_ocr,
            expected_name=expected_name,
            expected_tag=expected_tag,
            captured_at=captured_at,
            preview_info=preview_info,
            is_profile_crop=True,
        )

    # Dedicated 3x tight Glory crop if Glory was missed OR disagrees with Preview Glory.
    p_glory = preview_info.get("preview_glory") if preview_info else None
    if result.get("glory") is None or (p_glory is not None and result.get("glory") != p_glory):
        glory_boxes: list[tuple[float, float, float, float]] = []
        glory_label = find_text_bbox(cropped_ocr, "GLORY")
        if glory_label is not None:
            gx, gy, _gw, _gh = glory_label
            if is_left_half:
                glory_boxes.append((max(0.0, gx + 0.04), gy + 0.02, 0.36, 0.14))
            else:
                glory_boxes.append((max(0.0, gx + 0.02), gy + 0.015, 0.18, 0.09))
        glory_boxes.append((0.08, 0.56, 0.36, 0.16) if is_left_half else profile_box)

        for gbox in glory_boxes:
            glory_ocr = run_ocr(image_path, crop_box=gbox, scale=3.0)
            for ln in glory_ocr.get("lines", []):
                for tok in _norm(ln.get("text", "")).split():
                    val, _is_abbr = _parse_glory_token(tok)
                    if val is not None and (
                        result["glory"] is None
                        or (p_glory is not None and val == p_glory)
                        or abs(val) > abs(result["glory"])
                    ):
                        result["glory"] = val
            if p_glory is not None and result.get("glory") == p_glory:
                break

        if result.get("glory") is not None:
            result["warnings"] = [
                w
                for w in result["warnings"]
                if "Could not read exact Glory points" not in w
                and not (p_glory is not None and result["glory"] == p_glory and "Preview Glory" in w)
            ]
            result["needs_review"] = len(result["warnings"]) > 0

    # Dedicated Honor crop anchored below "HONOR" label: try 2x raw first, then 3x color-mask.
    if result.get("honor") is None:
        honor_boxes: list[tuple[float, float, float, float]] = []
        honor_label = find_text_bbox(
            cropped_ocr, "HONOR", region_box=(0.35, 0.30, 0.85, 0.80), exact=True
        )
        if honor_label is not None:
            hx, hy, _hw, _hh = honor_label
            if is_left_half:
                honor_boxes.append((max(0.0, hx + 0.05), max(0.0, hy + 0.03), 0.18, 0.08))
                honor_boxes.append((max(0.0, hx - 0.01), max(0.0, hy - 0.01), 0.30, 0.16))
            else:
                honor_boxes.append((max(0.0, hx + 0.02), max(0.0, hy + 0.015), 0.09, 0.05))
                honor_boxes.append((max(0.0, hx - 0.005), max(0.0, hy - 0.005), 0.15, 0.10))
        honor_boxes.append(honor_box)
        if is_left_half:
            honor_boxes.append((0.44, 0.52, 0.32, 0.14))

        for hbox in honor_boxes:
            for scale_val, c_filter in ((2.0, ""), (1.5, ""), (3.0, ""), (3.0, "honor")):
                honor_ocr = run_ocr(image_path, crop_box=hbox, scale=scale_val, color_filter=c_filter)
                for ln in honor_ocr.get("lines", []):
                    val_h = _parse_honor_crop_line(_norm(ln.get("text", "")))
                    if val_h is not None:
                        result["honor"] = val_h
                        break
                if result.get("honor") is not None:
                    break
            if result.get("honor") is not None:
                break

    if result.get("honor") is None:
        result["honor"] = 0

    result["screenshot_path"] = str(image_path)
    return result
