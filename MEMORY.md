# UDA Dueling Grounds Clan Glory Tracker — Project Memory

## Overview
Local, zero-pip-dependency Windows tool for capturing official Dueling Grounds clan standings (`clan_name`, `clan_tag`, `region`, `glory`, `honor`, `captured_at`, `source`) for selected UDA clans, reviewing/confirming them in a local browser UI, and exporting timestamped JSON/CSV snapshots to hand off to the UDA website.

- Runs 100% locally on `http://127.0.0.1:8765/` (`localhost`).
- Keeps official game fields strictly separate from UDA Banner Points and tournament standings.
- Loosely coupled provider boundary (`ocr_extractor.extract_from_visit_screenshot`) so a future developer-approved Dueling Grounds API endpoint can replace screenshot/OCR input without changing `snapshot.py` or the output format.

## File Map
- `UDA Tracker.bat` — One-click launcher; frees port `8765` if an older server is running and starts `python tracker.py review`.
- `tracker.py` — CLI (`list`, `add`, `remove`, `run`, `review`).
- `navigator.py` — Real-cursor Roblox UI automation (`Lobby -> Clan Space -> Explore Clans -> Search -> Preview -> Visit -> < Back`) with per-clan timing and 3x retry.
- `win_input.py` — DPI-aware `ctypes` Windows helpers (`AttachThreadInput` focus, `SetCursorPos` + `MOUSEEVENTF_MOVE` + `SendInput` clicks, `VkKeyScanW` typing, `press_tab`, `<1ms` `is_window_black` pixel check).
- `ocr_extractor.py` — Screenshot OCR parser, validation flags (`needs_review`), and warm PowerShell worker lifecycle (`close_worker()`).
- `ocr_worker.ps1` — Persistent PowerShell + WinRT `Windows.Media.Ocr` worker with `SetProcessDpiAwareness(2)` and C# `LockBits` `ColorMaskHelper`.
- `ocr.ps1` — Standalone single-shot PowerShell OCR script.
- `review_server.py` — Local HTTP server (`ThreadingHTTPServer`) serving `web/` and `/api/state`, `/api/run`, `/api/run/status`, `/api/ocr`, `/api/clear`, `/api/snapshot`, `/api/clans/*`.
- `web/index.html`, `web/app.js`, `web/styles.css` — Browser review UI (screenshot zoom, `Ctrl+V`/drag-drop/upload fallback, `Confirm All`, `Clear Session`, `☆/★ Personal` clan toggle, delta display, `Save Snapshot` gate).
- `snapshot.py` — Manages `data/clans.json`, `data/config.json`, `snapshots/glory-<ts>.json`, `snapshots/glory-<ts>.csv`, `snapshots/latest.json`, and `glory_delta`.
- `tests/test_tracker.py` — Unit tests (`python -m unittest discover -s tests -v`).

## Key Design Decisions & Solved Quirks
1. **Personal Clan (`is_personal: true`)**: Captured directly from **Clan Space** when opening `Clans`, skipping `Explore Clans` search.
2. **Search Disambiguation**:
   - 3+ letter tags search `tag` first (`tag -> first_word -> name`); 2-letter tags (`VT`, `ZN`) search `first_word` (only if `>= 6` chars, so `"Team"` is skipped in favor of `"Team Zenin"`) -> `name` -> `tag`.
   - Partial-word sidebar matching requires `>= 6` chars so `"Team"` never matches `"Team Germany"`.
3. **Visit Popup & Navigation**:
   - `parse_preview_ocr` requires `exact=True` on `"Visit"` so map clan labels are not clicked.
   - Waits `0.38s` for map pan + `0.12s` settle re-OCR before clicking `Visit`; if `Visit` misses and closes the popup, re-clicks the sidebar row and retries up to 3 full attempts.
   - Visited clan pages exit via `< Back` (with `(0.07, 0.09)` fallback if OCR misses `"Back"`), overlapped with Visit OCR for speed (`~7s` per clan).
4. **Roblox Overlays**:
   - Chat (`Global` + `Friends` or `To chat click here`) is closed via `(0.073, 0.030)` **only** when `_is_chat_open` is true (never toggled blindly).
   - Top-right Playerlist/Friends (`Here` + `Friends`) is closed via `press_tab()`.
   - Black loading screens are skipped in `<1ms` via `is_window_black(hwnd)`.
5. **OCR & Validation**:
   - Visit screenshots are saved as left-half crops `(0.0, 0.0, 0.42, 0.70)`.
   - `clan_tag` always uses the user-configured `expected_tag` (never OCR-guessed).
   - `_names_match` normalizes common OCR glyph splits (`ni -> m`, `rn -> m`, `vv -> w`, `cl -> d`) at `SequenceMatcher >= 0.80` (e.g. `YANIANA` -> `Yamana`).
   - Negative Glory (`-150`) and `,`/`.` thousands separators (`14.633` -> `14633`) are supported; abbreviated values (`14k`) and Preview-vs-Visit Glory mismatches flag `needs_review`.
   - `Honor (%)` uses a `HONOR`-anchored right-side crop (`exact=True`, `region_box=(0.35, 0.30, 0.85, 0.80)`) across scales `(2.0, 1.5, 3.0, 3.0+honor)`, strips `%`/`0/0`/`o/o`, requires `10 <= val <= 100`, and defaults `—` to `0`.
6. **Resource Hygiene**:
   - `ocr_worker.ps1` runs only inside `run_capture_session()` (`try ... finally: close_worker()`) so zero PowerShell background processes remain when idle.

## Commands
```powershell
python -m unittest discover -s tests -v   # Run unit tests
python tracker.py list                   # List configured clans
python tracker.py add "Clan Name" TAG    # Add clan
python tracker.py remove TAG             # Remove clan
python tracker.py run                    # Capture Roblox + open review UI
python tracker.py review                 # Open review UI only
```
