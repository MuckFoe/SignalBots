"""Spec 015: operator CLI for page reading (FR10, FR13).

Run in the container:
    docker compose exec rentals python reading_admin.py log [--site S] [--days N]
    docker compose exec rentals python reading_admin.py status
    docker compose exec rentals python reading_admin.py resume <site>

All times print in Europe/Berlin.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta, timezone
from typing import TextIO
from zoneinfo import ZoneInfo

import page_tiers

BERLIN = ZoneInfo("Europe/Berlin")
UTC = timezone.utc


def _berlin(iso: str | None) -> str:
    if not iso:
        return "-"
    moment = datetime.fromisoformat(iso)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(BERLIN).strftime("%Y-%m-%d %H:%M")


def _listing_names(storage) -> dict[int, str]:
    with storage._connect() as conn:
        rows = conn.execute("SELECT id, label FROM listings").fetchall()
    return {int(row["id"]): row["label"] for row in rows}


def _stay(row) -> str:
    if not row["check_in"]:
        return "-"
    if row["nights"] is None:
        return row["check_in"]
    return f"{row['check_in']}, {row['nights']} nights"


def cmd_log(storage, now: datetime, out: TextIO, site: str | None, days: int | None) -> int:
    since = now - timedelta(days=days) if days is not None else None
    rows = storage.list_reads(site=site, since=since)
    if not rows:
        print("No checks recorded.", file=out)
        return 0
    names = _listing_names(storage)
    for row in rows:
        listing_id = row["listing_id"]
        if listing_id is None:
            listing = "-"
        else:
            listing = names.get(int(listing_id), f"#{listing_id} (removed)")
        tier = "-" if row["tier"] is None else str(row["tier"])
        parts = [
            _berlin(row["at"]), row["site"], listing, _stay(row), f"tier {tier}", row["outcome"],
        ]
        if row["not_before"]:
            parts.append(f"not before {_berlin(row['not_before'])}")
        if row["on_demand"]:
            parts.append("(asked in chat)")
        print("  ".join(parts), file=out)
    return 0


def _known_sites(storage) -> list[str]:
    with storage._connect() as conn:
        rows = conn.execute("SELECT site FROM site_state UNION SELECT DISTINCT site FROM reads").fetchall()
    return sorted(row["site"] for row in rows)


def cmd_status(storage, now: datetime, out: TextIO) -> int:
    sites = _known_sites(storage)
    if not sites:
        print("No sites recorded.", file=out)
        return 0
    today = now.astimezone(BERLIN).date()
    for site in sites:
        state = storage.get_site_state(site)
        until = state.get("tier3_until")
        if until and datetime.fromisoformat(until) > now:
            tier = f"tier 3 (last resort) until {_berlin(until)}"
        else:
            tier = "tier 2 (ordinary)"
        loads = ", ".join(
            f"tier {t}: {storage.count_loads(site, t, today)}"
            for t in (page_tiers.TIER_ORDINARY, page_tiers.TIER_LAST_RESORT)
        )
        parts = [site, tier, f"loads today {loads}"]
        if state.get("stopped_day") == today.isoformat():
            parts.append("stopped for today")
        if state.get("paused_at"):
            note = f" ({state['paused_note']})" if state.get("paused_note") else ""
            parts.append(f"PAUSED since {_berlin(state['paused_at'])}{note}")
        print("  ".join(parts), file=out)
    return 0


def cmd_resume(storage, now: datetime, out: TextIO, site: str) -> int:
    page_tiers.resume(storage, site, now)
    print(f"{site}: resumed, the next check uses the ordinary browser.", file=out)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="reading_admin.py", description="Page reading: record, site states, pauses.")
    sub = parser.add_subparsers(dest="command", required=True)
    log = sub.add_parser("log", help="one line per check")
    log.add_argument("--site")
    log.add_argument("--days", type=int)
    sub.add_parser("status", help="tier, loads today, stopped or paused, per site")
    resume = sub.add_parser("resume", help="lift a pause")
    resume.add_argument("site")
    return parser


def main(argv: list[str] | None = None, storage=None, now: datetime | None = None, out: TextIO = sys.stdout) -> int:
    args = _parser().parse_args(argv)
    if storage is None:
        from storage import Storage

        storage = Storage(os.getenv("DATABASE_PATH", "rentals.db").strip())
    now = now or datetime.now(UTC)
    if args.command == "log":
        return cmd_log(storage, now, out, args.site, args.days)
    if args.command == "status":
        return cmd_status(storage, now, out)
    return cmd_resume(storage, now, out, args.site)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
