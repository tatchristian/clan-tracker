"""Automated Roblox Dueling Grounds UI navigator using real-cursor input + OCR."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ocr_extractor import (
    capture_and_ocr,
    close_worker,
    extract_from_visit_screenshot,
    find_text_bbox,
    parse_preview_ocr,
)
from snapshot import CAPTURES_DIR, ensure_dirs, load_clans, load_config
from win_input import (
    clear_and_type,
    ensure_16_9_window,
    find_window,
    focus_window,
    get_client_rect,
    is_window_black,
    move_and_click,
    press_tab,
    restore_window,
)

SESSION_LATEST_FILE = CAPTURES_DIR / "session-latest.json"


def _click_norm(hwnd: int, nx: float, ny: float) -> None:
    left, top, width, height = get_client_rect(hwnd)
    move_and_click(int(left + nx * width), int(top + ny * height))


def _click_bbox(hwnd: int, bbox: tuple[float, float, float, float]) -> None:
    nx, ny, nw, nh = bbox
    _click_norm(hwnd, nx + nw / 2.0, ny + nh / 2.0)


def _capture_and_ocr(
    hwnd: int,
    path: Path | None = None,
    crop_box: tuple[float, float, float, float] | None = None,
) -> dict[str, Any]:
    left, top, width, height = get_client_rect(hwnd)
    if width <= 0 or height <= 0:
        raise RuntimeError(f"Invalid Roblox client dimensions: {width}x{height}")
    return capture_and_ocr(
        left, top, width, height, out_path=path, crop_box=crop_box, scale=1.0
    )


def _find_sidebar_match(
    ocr_data: dict[str, Any], clan_name: str, clan_tag: str
) -> tuple[float, float, float, float] | None:
    """Locate the left-sidebar search result matching both clan name and clan tag."""
    w = max(float(ocr_data.get("width", 1)), 1.0)
    h = max(float(ocr_data.get("height", 1)), 1.0)
    lines = ocr_data.get("lines", [])

    name_needle = clan_name.strip().lower()
    tag_needle = clan_tag.strip().lower()

    sidebar = [
        ln
        for ln in lines
        if (float(ln["x"]) / w) < 0.26 and (float(ln["y"]) / h) >= 0.20
    ]

    name_hits: list[tuple[float, float, float, float]] = []
    tag_hits: list[tuple[float, float]] = []

    for ln in sidebar:
        txt = ln.get("text", "").strip().lower()
        nx = float(ln["x"]) / w
        ny = float(ln["y"]) / h
        nw = float(ln["w"]) / w
        nh = float(ln["h"]) / h
        if name_needle in txt:
            name_hits.append((nx, ny, nw, nh))
        if tag_needle in txt.split() or txt == tag_needle:
            tag_hits.append((nx, ny))

    for nb in name_hits:
        if any(abs(ty - nb[1]) <= 0.06 for _tx, ty in tag_hits):
            return nb
    if name_hits:
        return name_hits[0]
    if tag_hits:
        tx, ty = tag_hits[0]
        return (0.05, max(0.20, ty - 0.02), 0.18, 0.04)

    # Partial word fallback only for distinctive 6+ char words (e.g. 'Veltarion', never 'Team').
    words = [w for w in name_needle.split() if len(w) >= 6]
    if words:
        for ln in sidebar:
            txt = ln.get("text", "").strip().lower()
            if words[0] in txt:
                return (
                    float(ln["x"]) / w,
                    float(ln["y"]) / h,
                    float(ln["w"]) / w,
                    float(ln["h"]) / h,
                )
    return None


def _ensure_roblox_window(config: dict[str, Any]) -> int:
    title_match = str(config.get("window_title_match", "Roblox"))
    hwnd = find_window(title_match)
    if hwnd is not None:
        return hwnd

    place_id = str(config.get("place_id", "")).strip()
    if place_id:
        print(f"Launching Roblox Place ID {place_id}...")
        os.startfile(f"roblox://placeId={place_id}")
        deadline = time.time() + 60
        while time.time() < deadline:
            time.sleep(2.0)
            hwnd = find_window(title_match)
            if hwnd is not None:
                return hwnd
    raise RuntimeError(
        "Roblox window not found. Open Dueling Grounds (or set place_id in data/config.json) and retry."
    )


def _capture_left_half_png(hwnd: int, out_path: Path) -> None:
    """Save the left-half Visit/Clan Space area via warm PowerShell worker (~40ms)."""
    left, top, width, height = get_client_rect(hwnd)
    if width <= 0 or height <= 0:
        raise RuntimeError(f"Invalid Roblox client dimensions: {width}x{height}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    capture_and_ocr(
        left=left,
        top=top,
        width=max(1, int(0.42 * width)),
        height=max(1, int(0.70 * height)),
        out_path=out_path,
        crop_box=(0.0, 0.0, 0.01, 0.01),
        scale=1.0,
    )


def _wait_for_ocr(
    hwnd: int,
    out_path: Path | None,
    predicate: Any,
    timeout_s: float = 10.0,
    poll_s: float = 0.15,
    crop_box: tuple[float, float, float, float] | None = None,
) -> tuple[dict[str, Any] | None, Any]:
    """Poll window screenshots via warm OCR worker until predicate(ocr_data) returns truthy."""
    deadline = time.time() + timeout_s
    last_ocr: dict[str, Any] | None = None
    while time.time() < deadline:
        if is_window_black(hwnd):
            time.sleep(0.15)
            continue
        last_ocr = _capture_and_ocr(hwnd, out_path, crop_box=crop_box)
        match = predicate(last_ocr)
        if match:
            return (last_ocr, match)
        time.sleep(poll_s)
    return (last_ocr, None)


def _is_chat_open(ocr_data: dict[str, Any]) -> bool:
    """True when Roblox's top-left chat overlay is open and covering the clan sidebar."""
    has_summarizes = find_text_bbox(
        ocr_data, "Roblox summarizes", region_box=(0.0, 0.04, 0.45, 0.25)
    )
    has_tabs = find_text_bbox(ocr_data, "Friends", region_box=(0.15, 0.04, 0.35, 0.14)) and find_text_bbox(
        ocr_data, "Global", region_box=(0.05, 0.04, 0.25, 0.14)
    )
    has_prompt = find_text_bbox(ocr_data, "To chat click here", region_box=(0.01, 0.20, 0.35, 0.55))
    return bool(has_summarizes or has_tabs or has_prompt)


def _close_chat(hwnd: int) -> None:
    """Click Roblox's top-left chat toggle icon to close the chat overlay."""
    _click_norm(hwnd, 0.073, 0.030)
    time.sleep(0.25)


def _is_playerlist_open(ocr_data: dict[str, Any]) -> bool:
    """True when Roblox's top-right playerlist/friends overlay is covering Explore Clans."""
    has_here = find_text_bbox(ocr_data, "Here", region_box=(0.75, 0.04, 0.95, 0.20))
    has_friends = find_text_bbox(ocr_data, "Friends", region_box=(0.78, 0.04, 0.99, 0.20))
    return bool(has_here and has_friends)


def _close_playerlist(hwnd: int, ocr_data: dict[str, Any]) -> None:
    """Press Tab to close Roblox's top-right playerlist/friends overlay."""
    press_tab()
    time.sleep(0.15)


def _is_visit_loaded(ocr_data: dict[str, Any]) -> bool:
    """True when Visit/Clan Space profile GLORY and Back or Explore Clans are visible."""
    has_glory = find_text_bbox(ocr_data, "GLORY", region_box=(0.01, 0.25, 0.30, 0.55))
    has_back = find_text_bbox(ocr_data, "Back", region_box=(0.01, 0.04, 0.14, 0.13))
    has_explore = find_text_bbox(
        ocr_data, "Explore Clans", region_box=(0.70, 0.30, 0.98, 0.60)
    )
    return bool(has_glory and (has_back or has_explore))


def _navigate_to_explore_clans(hwnd: int, probe_path: Path, delay_s: float) -> None:
    """Wait until Dueling Grounds UI is ready, then navigate to Explore Clans."""
    print("Detecting current Dueling Grounds screen...")
    for attempt in range(45):
        ocr_data = _capture_and_ocr(hwnd, probe_path)

        if _is_chat_open(ocr_data):
            _close_chat(hwnd)
            continue

        if _is_playerlist_open(ocr_data):
            _close_playerlist(hwnd, ocr_data)
            continue

        # Already on Explore Clans?
        if find_text_bbox(ocr_data, "Explore Clans", region_box=(0.05, 0.03, 0.30, 0.14)):
            return

        # On a visited clan's profile? Click top-left "< Back" (with fixed fallback if OCR misses "Back")
        back_btn = find_text_bbox(
            ocr_data, "Back", region_box=(0.01, 0.04, 0.14, 0.13)
        )
        on_visit_without_explore = bool(
            find_text_bbox(ocr_data, "GLORY", region_box=(0.01, 0.25, 0.30, 0.55))
            and not find_text_bbox(ocr_data, "Explore Clans", region_box=(0.70, 0.30, 0.98, 0.60))
        )
        if back_btn or on_visit_without_explore:
            if back_btn:
                _click_bbox(hwnd, back_btn)
            else:
                _click_norm(hwnd, 0.07, 0.09)
            last_back_ocr, ready = _wait_for_ocr(
                hwnd,
                probe_path,
                lambda d: find_text_bbox(d, "Explore Clans", region_box=(0.05, 0.03, 0.30, 0.14)),
                timeout_s=5.0,
            )
            if ready:
                return
            # Retry "< Back" if still on Visit page.
            _click_bbox(hwnd, back_btn) if back_btn else _click_norm(hwnd, 0.07, 0.09)
            _, ready = _wait_for_ocr(
                hwnd,
                probe_path,
                lambda d: find_text_bbox(d, "Explore Clans", region_box=(0.05, 0.03, 0.30, 0.14)),
                timeout_s=5.0,
            )
            if ready:
                return
            continue

        # On Clan Space? Click right-panel "Explore Clans" and wait for Explore Clans header
        explore_btn = find_text_bbox(
            ocr_data, "Explore Clans", region_box=(0.70, 0.30, 0.98, 0.60)
        )
        if explore_btn:
            _click_bbox(hwnd, explore_btn)
            _, ready = _wait_for_ocr(
                hwnd,
                probe_path,
                lambda d: find_text_bbox(d, "Explore Clans", region_box=(0.05, 0.03, 0.30, 0.14)),
                timeout_s=10.0,
            )
            if ready:
                return
            continue

        # In Lobby? Click middle of shield icon right above "Clans" text and retry if missed
        clans_btn = find_text_bbox(
            ocr_data, "Clans", region_box=(0.45, 0.80, 0.70, 0.99)
        )
        if clans_btn:
            nx, ny, nw, _nh = clans_btn
            for _ in range(3):
                focus_window(hwnd)
                _click_norm(hwnd, nx + nw / 2.0, max(0.0, ny - 0.045))
                last_lobby, ready = _wait_for_ocr(
                    hwnd,
                    probe_path,
                    lambda d: find_text_bbox(d, "Explore Clans", region_box=(0.70, 0.30, 0.98, 0.60)),
                    timeout_s=3.5,
                )
                if ready:
                    break
                if not (last_lobby and find_text_bbox(last_lobby, "Clans", region_box=(0.45, 0.80, 0.70, 0.99))):
                    break
            continue

        if attempt == 0:
            print("Waiting for Dueling Grounds Lobby or Clan Space (finish login if prompted)...")
        time.sleep(2.0)

    raise RuntimeError("Timed out waiting for Dueling Grounds Lobby/Clan Space UI.")


def _navigate_to_clan_space(hwnd: int, probe_path: Path) -> None:
    """Wait until Dueling Grounds UI is ready, then navigate to personal Clan Space."""
    print("Navigating to personal Clan Space...")
    for attempt in range(45):
        ocr_data = _capture_and_ocr(hwnd, probe_path)

        if _is_chat_open(ocr_data):
            _close_chat(hwnd)
            continue

        if _is_playerlist_open(ocr_data):
            _close_playerlist(hwnd, ocr_data)
            continue

        # Already on Clan Space? (has right-panel Explore Clans + left GLORY)
        if find_text_bbox(ocr_data, "Explore Clans", region_box=(0.70, 0.30, 0.98, 0.60)):
            return

        # On Explore Clans? Click top-left "< Clan Space"
        cs_btn = find_text_bbox(ocr_data, "Clan Space", region_box=(0.01, 0.04, 0.14, 0.13))
        if cs_btn:
            _click_bbox(hwnd, cs_btn)
            _, ready = _wait_for_ocr(
                hwnd,
                probe_path,
                lambda d: find_text_bbox(d, "Explore Clans", region_box=(0.70, 0.30, 0.98, 0.60)),
                timeout_s=10.0,
            )
            if ready:
                return
            continue

        # On visited clan page? Click "< Back"
        back_btn = find_text_bbox(ocr_data, "Back", region_box=(0.01, 0.04, 0.14, 0.13))
        if back_btn:
            _click_bbox(hwnd, back_btn)
            time.sleep(0.6)
            continue

        # In Lobby? Click Clans shield and retry if missed
        clans_btn = find_text_bbox(ocr_data, "Clans", region_box=(0.45, 0.80, 0.70, 0.99))
        if clans_btn:
            nx, ny, nw, _nh = clans_btn
            for _ in range(3):
                focus_window(hwnd)
                _click_norm(hwnd, nx + nw / 2.0, max(0.0, ny - 0.045))
                last_lobby, ready = _wait_for_ocr(
                    hwnd,
                    probe_path,
                    lambda d: find_text_bbox(d, "Explore Clans", region_box=(0.70, 0.30, 0.98, 0.60)),
                    timeout_s=3.5,
                )
                if ready:
                    return
                if not (last_lobby and find_text_bbox(last_lobby, "Clans", region_box=(0.45, 0.80, 0.70, 0.99))):
                    break
            continue

        if attempt == 0:
            print("Waiting for Dueling Grounds Lobby or Clan Space...")
        time.sleep(1.5)

    raise RuntimeError("Timed out waiting for Dueling Grounds Clan Space UI.")


def _capture_explored_clan(
    hwnd: int,
    clan: dict[str, Any],
    probe_path: Path,
    run_stamp: str,
    delay_s: float,
) -> dict[str, Any]:
    """Search, open preview, click Visit, and capture a clan with retry on missed UI states."""
    name = clan["name"]
    tag = clan["tag"].upper()
    preview_path = CAPTURES_DIR / f"{tag}-preview-{run_stamp}.png"
    visit_path = CAPTURES_DIR / f"{tag}-{run_stamp}.png"
    last_warning = f"Could not capture '{name} [{tag}]'."
    last_shot = ""

    # 2-letter tags match too many clans; use full name (or distinctive 6+ char first word).
    first_word = name.split()[0] if name.split() else name
    if len(tag) <= 2:
        queries = [first_word, name, tag] if len(first_word) >= 6 else [name, tag]
    else:
        queries = [tag, first_word, name] if len(first_word) >= 6 else [tag, name]

    for attempt in range(3):
        # Attempt 0 assumes we are already on Explore Clans; retry re-verifies screen state.
        if attempt > 0:
            _navigate_to_explore_clans(hwnd, probe_path, delay_s)

        _click_norm(hwnd, 0.13, 0.18)
        time.sleep(0.08)

        query = queries[min(attempt, len(queries) - 1)]
        clear_and_type(query)

        last_ocr, row_bbox = _wait_for_ocr(
            hwnd,
            probe_path,
            lambda d, n=name, t=tag: _find_sidebar_match(d, n, t),
            timeout_s=5.0,
            crop_box=(0.0, 0.18, 0.27, 0.72),
        )
        if not row_bbox:
            # Only close chat if chat is actually detected open (never toggle blindly!).
            if last_ocr and _is_chat_open(last_ocr):
                _close_chat(hwnd)
            last_warning = f"Could not find '{name} [{tag}]' in search results."
            continue

        _click_bbox(hwnd, row_bbox)
        # Wait for map pan animation to settle so Visit popup coordinates don't drift.
        time.sleep(0.38)

        preview_ocr, preview_info = _wait_for_ocr(
            hwnd,
            preview_path,
            lambda d: (
                parse_preview_ocr(d)
                if (parse_preview_ocr(d).get("visit_bbox") or parse_preview_ocr(d).get("is_your_clan"))
                else None
            ),
            timeout_s=6.0,
            crop_box=(0.24, 0.08, 0.72, 0.84),
        )
        if preview_info is None:
            # Retry clicking the sidebar row once in case the first click didn't register.
            _click_bbox(hwnd, row_bbox)
            time.sleep(0.45)
            preview_ocr, preview_info = _wait_for_ocr(
                hwnd,
                preview_path,
                lambda d: (
                    parse_preview_ocr(d)
                    if (parse_preview_ocr(d).get("visit_bbox") or parse_preview_ocr(d).get("is_your_clan"))
                    else None
                ),
                timeout_s=5.0,
                crop_box=(0.24, 0.08, 0.72, 0.84),
            )

        if preview_info is None:
            last_warning = f"Preview popup did not appear for '{name} [{tag}]'."
            last_shot = str(preview_path)
            continue

        if preview_info.get("is_your_clan"):
            clan_space_btn = find_text_bbox(
                preview_ocr, "Clan Space", region_box=(0.01, 0.04, 0.14, 0.13)
            )
            _click_bbox(hwnd, clan_space_btn) if clan_space_btn else _click_norm(hwnd, 0.06, 0.085)
            _, loaded = _wait_for_ocr(
                hwnd,
                visit_path,
                _is_visit_loaded,
                timeout_s=10.0,
                crop_box=(0.0, 0.04, 0.35, 0.52),
            )
            if not loaded:
                last_warning = f"Clan Space did not load for '{name} [{tag}]'."
                continue
            time.sleep(0.12)
            _capture_left_half_png(hwnd, visit_path)
            entry = extract_from_visit_screenshot(
                visit_path, expected_name=name, expected_tag=tag, preview_info=None
            )
            _navigate_to_explore_clans(hwnd, probe_path, delay_s)
            return entry

        # Normal Visit flow: wait 0.12s for popup glitch-jump to settle, re-read Visit bbox, then click.
        time.sleep(0.12)
        settled_ocr = _capture_and_ocr(hwnd, preview_path, crop_box=(0.24, 0.08, 0.72, 0.84))
        settled_info = parse_preview_ocr(settled_ocr)
        visit_bbox = settled_info.get("visit_bbox") or preview_info["visit_bbox"]
        _click_bbox(hwnd, visit_bbox)
        _, loaded = _wait_for_ocr(
            hwnd,
            visit_path,
            _is_visit_loaded,
            timeout_s=6.0,
            crop_box=(0.0, 0.04, 0.35, 0.52),
        )
        if not loaded:
            print(f"Visit page did not open for [{tag}], checking popup...")
            fresh_ocr = _capture_and_ocr(hwnd, preview_path, crop_box=(0.24, 0.08, 0.72, 0.84))
            fresh_info = parse_preview_ocr(fresh_ocr)
            if not fresh_info.get("visit_bbox"):
                # Popup was closed by an off-target click; re-click sidebar row to reopen it.
                _click_bbox(hwnd, row_bbox)
                time.sleep(0.55)
                fresh_ocr, fresh_info = _wait_for_ocr(
                    hwnd,
                    preview_path,
                    lambda d: parse_preview_ocr(d) if parse_preview_ocr(d).get("visit_bbox") else None,
                    timeout_s=5.0,
                    crop_box=(0.24, 0.08, 0.72, 0.84),
                )
            if fresh_info and fresh_info.get("visit_bbox"):
                time.sleep(0.15)
                recheck_ocr = _capture_and_ocr(hwnd, preview_path, crop_box=(0.24, 0.08, 0.72, 0.84))
                recheck_info = parse_preview_ocr(recheck_ocr)
                _click_bbox(hwnd, recheck_info.get("visit_bbox") or fresh_info["visit_bbox"])
                _, loaded = _wait_for_ocr(
                    hwnd,
                    visit_path,
                    _is_visit_loaded,
                    timeout_s=8.0,
                    crop_box=(0.0, 0.04, 0.35, 0.52),
                )
        if not loaded:
            last_warning = f"Visit page did not load for '{name} [{tag}]' (attempt {attempt + 1})."
            last_shot = str(preview_path)
            continue

        time.sleep(0.08)
        _capture_left_half_png(hwnd, visit_path)
        # Click < Back immediately so Roblox fades back while we run OCR on the saved PNG.
        _click_norm(hwnd, 0.07, 0.09)
        entry = extract_from_visit_screenshot(
            visit_path,
            expected_name=name,
            expected_tag=tag,
            preview_info=preview_info,
        )
        _, ready = _wait_for_ocr(
            hwnd,
            probe_path,
            lambda d: find_text_bbox(d, "Explore Clans", region_box=(0.05, 0.03, 0.30, 0.14)),
            timeout_s=3.0,
            crop_box=(0.0, 0.02, 0.32, 0.16),
        )
        if not ready:
            _navigate_to_explore_clans(hwnd, probe_path, delay_s)
        return entry

    return {
        "clan_name": name,
        "clan_tag": tag,
        "region": "",
        "glory": None,
        "regional_rank": None,
        "honor": None,
        "captured_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "source": "dueling_grounds_visit_screenshot",
        "expected_name": name,
        "expected_tag": tag,
        "needs_review": True,
        "warnings": [last_warning],
        "screenshot_path": last_shot,
    }


def run_capture_session() -> Path:
    """Run the automated Explore Clans -> Visit capture flow for all clans in data/clans.json."""
    ensure_dirs()
    config = load_config()
    clans = load_clans()
    if not clans:
        raise RuntimeError("No clans configured in data/clans.json. Use 'tracker.py add' first.")

    delay_s = float(config.get("step_delay_ms", 650)) / 1000.0

    hwnd = _ensure_roblox_window(config)
    focus_window(hwnd)
    saved_window_state = ensure_16_9_window(hwnd)
    if saved_window_state is not None:
        print("Ultrawide window detected; temporarily resized Roblox to 16:9 for capture.")

    probe_path = CAPTURES_DIR / "_probe.png"
    results: list[dict[str, Any]] = []
    run_stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")

    try:
        personal_clans = [c for c in clans if c.get("is_personal")]
        other_clans = [c for c in clans if not c.get("is_personal")]

        for clan in personal_clans:
            t0 = time.perf_counter()
            name = clan["name"]
            tag = clan["tag"].upper()
            print(f"Capturing personal clan {name} [{tag}] from Clan Space...")
            _navigate_to_clan_space(hwnd, probe_path)
            visit_path = CAPTURES_DIR / f"{tag}-{run_stamp}.png"
            _capture_left_half_png(hwnd, visit_path)
            entry = extract_from_visit_screenshot(
                visit_path, expected_name=name, expected_tag=tag, preview_info=None
            )
            entry["elapsed_seconds"] = round(time.perf_counter() - t0, 2)
            print(f"Finished {tag} in {entry['elapsed_seconds']}s")
            results.append(entry)

        if other_clans:
            _navigate_to_explore_clans(hwnd, probe_path, delay_s)

        for clan in other_clans:
            t0 = time.perf_counter()
            tag = clan["tag"].upper()
            print(f"Searching {clan['name']} [{tag}]...")
            entry = _capture_explored_clan(hwnd, clan, probe_path, run_stamp, delay_s)
            entry["elapsed_seconds"] = round(time.perf_counter() - t0, 2)
            print(f"Finished {tag} in {entry['elapsed_seconds']}s")
            results.append(entry)
    finally:
        restore_window(hwnd, saved_window_state)
        close_worker()

    session_payload = {
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "entries": results,
    }
    SESSION_LATEST_FILE.write_text(
        json.dumps(session_payload, indent=2) + "\n", encoding="utf-8"
    )
    return SESSION_LATEST_FILE
