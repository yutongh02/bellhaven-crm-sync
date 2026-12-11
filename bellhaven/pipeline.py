"""Daily pipeline: scrape -> fetch CRM -> match -> upsert proposals.

Read-only against the CRM. Run with:  python -m bellhaven.pipeline
"""
from __future__ import annotations

import argparse
import json
import sys

from . import config, matcher, scraper, store
from .crm import CRM


def run(dry_run: bool = False) -> dict:
    con = store.connect()
    locations = scraper.scrape()
    about_text = scraper.scrape_about()
    crm = CRM()
    accounts, contacts = crm.list_accounts(), crm.list_contacts()
    run_id = store.start_run(con, len(locations), len(accounts))

    # Safety valve
    prev = store.last_successful_run(con)
    floor = max(config.MIN_LOCATIONS_ABSOLUTE,
                int((prev["n_locations"] if prev else 0) * config.MIN_LOCATIONS_RATIO))
    if len(locations) < floor:
        msg = f"ABORTED: scraped {len(locations)} locations, expected >= {floor}. Not generating proposals."
        store.finish_run(con, run_id, "aborted", msg)
        print(msg, file=sys.stderr)
        return {"run_id": run_id, "status": "aborted", "message": msg}

    result = matcher.build(locations, accounts, contacts, about_text)
    proposals = [p.to_dict() for p in result["proposals"]]
    if dry_run:
        store.finish_run(con, run_id, "dry_run", f"{len(proposals)} proposals (not saved)")
        return {"run_id": run_id, "status": "dry_run", "proposals": proposals, "findings": result["findings"]}

    store.save_findings(con, run_id, result["findings"])
    counts = store.upsert_proposals(con, run_id, proposals)
    store.finish_run(con, run_id, "ok", f"{len(proposals)} proposals generated", **counts)
    summary = {"run_id": run_id, "status": "ok", "locations": len(locations),
               "accounts": len(accounts), "proposals_generated": len(proposals), **counts}
    print(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="match but do not save proposals")
    args = ap.parse_args()
    out = run(dry_run=args.dry_run)
    sys.exit(0 if out["status"] in ("ok", "dry_run") else 1)
