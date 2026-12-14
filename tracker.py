"""CLI entrypoint for managing UDA clans, running capture, and opening review UI."""

from __future__ import annotations

import argparse
import sys

from snapshot import add_clan, load_clans, remove_clan


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tracker.py",
        description="UDA Dueling Grounds Clan Glory Snapshot Helper",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="List selected UDA clans in data/clans.json")

    p_add = sub.add_parser("add", help="Add a clan to data/clans.json")
    p_add.add_argument("name", help="Exact clan name (e.g. 'United Dueling Amity')")
    p_add.add_argument("tag", help="Clan tag (e.g. 'UDA')")

    p_rm = sub.add_parser("remove", help="Remove a clan by tag or name")
    p_rm.add_argument("target", help="Clan tag or exact name to remove")

    sub.add_parser("run", help="Capture Visit screenshots via Roblox UI, OCR, and open review")
    sub.add_parser("review", help="Open the browser review UI (manual upload/paste or last run)")

    args = parser.parse_args(argv)

    if args.cmd == "list":
        clans = load_clans()
        if not clans:
            print("No clans configured.")
            return 0
        for idx, c in enumerate(clans, 1):
            print(f"{idx}. {c['name']} [{c['tag']}]")
        return 0

    if args.cmd == "add":
        if add_clan(args.name, args.tag):
            print(f"Added: {args.name} [{args.tag.upper()}]")
            return 0
        print(f"Clan with tag '{args.tag.upper()}' already exists.")
        return 1

    if args.cmd == "remove":
        if remove_clan(args.target):
            print(f"Removed: {args.target}")
            return 0
        print(f"No clan matching '{args.target}' found.")
        return 1

    if args.cmd == "run":
        from navigator import run_capture_session
        from review_server import start_review_server

        session_path = run_capture_session()
        print(f"Captured session: {session_path}")
        start_review_server(open_browser=True)
        return 0

    if args.cmd == "review":
        from review_server import start_review_server

        start_review_server(open_browser=True)
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
