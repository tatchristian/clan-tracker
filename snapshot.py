"""Clan roster and timestamped official Glory snapshot storage."""

from __future__ import annotations

import csv
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
SNAPSHOTS_DIR = BASE_DIR / "snapshots"
CAPTURES_DIR = BASE_DIR / "captures"

CLANS_FILE = DATA_DIR / "clans.json"
CONFIG_FILE = DATA_DIR / "config.json"
LATEST_SNAPSHOT_FILE = SNAPSHOTS_DIR / "latest.json"
_FILE_LOCK = threading.RLock()

OFFICIAL_FIELDS = (
    "clan_name",
    "clan_tag",
    "region",
    "glory",
    "honor",
    "captured_at",
    "source",
)


def ensure_dirs() -> None:
    """Ensure required data, snapshots, and captures directories exist."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)


def load_config() -> dict[str, Any]:
    """Load runtime configuration from data/config.json."""
    ensure_dirs()
    if not CONFIG_FILE.exists():
        return {
            "place_id": "",
            "window_title_match": "Roblox",
            "step_delay_ms": 650,
            "search_wait_ms": 1100,
            "visit_load_delay_ms": 1800,
            "review_port": 8765,
        }
    return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))


def load_clans() -> list[dict[str, str]]:
    """Load the selected UDA clan roster."""
    ensure_dirs()
    if not CLANS_FILE.exists():
        return []
    return json.loads(CLANS_FILE.read_text(encoding="utf-8"))


def save_clans(clans: list[dict[str, str]]) -> None:
    """Persist the selected UDA clan roster."""
    with _FILE_LOCK:
        ensure_dirs()
        CLANS_FILE.write_text(json.dumps(clans, indent=2) + "\n", encoding="utf-8")


def add_clan(name: str, tag: str) -> bool:
    """Add a clan by name and tag if tag is not already present."""
    with _FILE_LOCK:
        clans = load_clans()
        norm_tag = tag.strip().upper()
        if any(c["tag"].upper() == norm_tag for c in clans):
            return False
        clans.append({"name": name.strip(), "tag": norm_tag})
        save_clans(clans)
        return True


def remove_clan(tag_or_name: str) -> bool:
    """Remove a clan matching tag (case-insensitive) or exact name."""
    with _FILE_LOCK:
        clans = load_clans()
        needle = tag_or_name.strip().lower()
        remaining = [
            c
            for c in clans
            if c["tag"].lower() != needle and c["name"].lower() != needle
        ]
        if len(remaining) == len(clans):
            return False
        save_clans(remaining)
        return True


def set_personal_clan(tag: str) -> bool:
    """Mark a clan as the user's personal Clan Space clan (toggles off if already set)."""
    with _FILE_LOCK:
        clans = load_clans()
        needle = tag.strip().upper()
        found = False
        for c in clans:
            if c["tag"].upper() == needle:
                c["is_personal"] = not bool(c.get("is_personal", False))
                found = True
            else:
                c["is_personal"] = False
        if found:
            save_clans(clans)
        return found


def load_latest_snapshot() -> dict[str, Any] | None:
    """Load snapshots/latest.json if it exists."""
    if not LATEST_SNAPSHOT_FILE.exists():
        return None
    return json.loads(LATEST_SNAPSHOT_FILE.read_text(encoding="utf-8"))


def compute_deltas(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach glory_delta compared to the previous snapshot."""
    latest = load_latest_snapshot()
    prev_by_tag: dict[str, dict[str, Any]] = {}
    if latest and isinstance(latest.get("clans"), list):
        for item in latest["clans"]:
            tag = str(item.get("clan_tag", "")).upper()
            if tag:
                prev_by_tag[tag] = item

    enriched: list[dict[str, Any]] = []
    for entry in entries:
        item = dict(entry)
        tag = str(item.get("clan_tag", "")).upper()
        prev = prev_by_tag.get(tag)
        if prev and item.get("glory") is not None and prev.get("glory") is not None:
            item["glory_delta"] = int(item["glory"]) - int(prev["glory"])
        else:
            item["glory_delta"] = None
        enriched.append(item)
    return enriched


def sanitize_official_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Keep only official game fields, separate from UDA Banner/tournament data."""
    raw_honor = entry.get("honor")
    honor_val = int(raw_honor) if raw_honor is not None and str(raw_honor).strip() != "" else 0
    return {
        "clan_name": str(entry["clan_name"]).strip(),
        "clan_tag": str(entry["clan_tag"]).strip().upper(),
        "region": str(entry["region"]).strip(),
        "glory": int(entry["glory"]),
        "honor": honor_val,
        "captured_at": str(entry["captured_at"]).strip(),
        "source": str(entry.get("source") or "dueling_grounds_visit_screenshot"),
    }


def save_snapshot(confirmed_entries: list[dict[str, Any]]) -> dict[str, str]:
    """Save an immutable timestamped JSON + CSV snapshot and update latest.json."""
    with _FILE_LOCK:
        ensure_dirs()
        now = datetime.now(timezone.utc)
        stamp = now.strftime("%Y-%m-%dT%H-%M-%SZ")
        clean_clans = [sanitize_official_entry(e) for e in confirmed_entries]

        payload = {
            "schema_version": 1,
            "game": "Dueling Grounds",
            "generated_at": now.isoformat().replace("+00:00", "Z"),
            "clans": clean_clans,
        }

        json_path = SNAPSHOTS_DIR / f"glory-{stamp}.json"
        csv_path = SNAPSHOTS_DIR / f"glory-{stamp}.csv"
        suffix = 2
        while json_path.exists() or csv_path.exists():
            json_path = SNAPSHOTS_DIR / f"glory-{stamp}-{suffix}.json"
            csv_path = SNAPSHOTS_DIR / f"glory-{stamp}-{suffix}.csv"
            suffix += 1

        json_text = json.dumps(payload, indent=2) + "\n"
        json_path.write_text(json_text, encoding="utf-8")
        LATEST_SNAPSHOT_FILE.write_text(json_text, encoding="utf-8")

        with csv_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(OFFICIAL_FIELDS))
            writer.writeheader()
            for row in clean_clans:
                writer.writerow(row)

        return {
            "json_path": str(json_path),
            "csv_path": str(csv_path),
            "latest_path": str(LATEST_SNAPSHOT_FILE),
        }
