#!/usr/bin/env python3
"""
Bulk WhatsApp sender using the official WhatsApp Business Cloud API (Meta).

- Sends an approved *template* message to every opted-in contact in a CSV.
- Skips anyone who opted out, duplicates, and numbers already sent in a previous run.
- Throttles sends and backs off on rate-limit errors.
- Stops the whole run if Meta reports a spam / quality limit, so your
  number's quality rating is protected.

Usage:
    python send_bulk.py contacts.csv --dry-run      # preview, sends nothing
    python send_bulk.py contacts.csv                # real send
"""

import argparse
import csv
import os
import re
import sys
import time
from datetime import datetime, timezone

import wa_api
from wa_api import normalize_phone

TEMPLATE_NAME = os.getenv("WA_TEMPLATE_NAME", "hello_world")
TEMPLATE_LANG = os.getenv("WA_TEMPLATE_LANG", "en_US")

RESULTS_FILE = "results.csv"
OPTOUT_FILE = "optouts.txt"


def load_optouts() -> set:
    if not os.path.exists(OPTOUT_FILE):
        return set()
    with open(OPTOUT_FILE) as f:
        return {normalize_phone(line) for line in f if line.strip()}


def load_already_sent() -> set:
    if not os.path.exists(RESULTS_FILE):
        return set()
    with open(RESULTS_FILE, newline="") as f:
        return {row["phone"] for row in csv.DictReader(f) if row.get("status") == "sent"}


def is_opted_in(value: str) -> bool:
    return (value or "").strip().lower() in {"yes", "y", "true", "1"}


def row_params(row: dict) -> list:
    # Template body variables come from columns var1, var2, ... (in order).
    var_cols = sorted((k for k in row if k and re.fullmatch(r"var\d+", k)),
                      key=lambda k: int(k[3:]))
    return [row[k] for k in var_cols if row[k]]


def send(phone: str, row: dict):
    return wa_api.send_template(phone, TEMPLATE_NAME, TEMPLATE_LANG, row_params(row))


def append_result(phone, name, status, detail):
    new = not os.path.exists(RESULTS_FILE)
    with open(RESULTS_FILE, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["timestamp", "phone", "name", "status", "detail"])
        w.writerow([datetime.now(timezone.utc).isoformat(), phone, name, status, detail])


def main():
    ap = argparse.ArgumentParser(description="Send a WhatsApp template to a contact list.")
    ap.add_argument("csv_file", help="CSV with columns: phone,name,opted_in[,var1,var2,...]")
    ap.add_argument("--dry-run", action="store_true", help="Show what would be sent; send nothing.")
    ap.add_argument("--rate", type=float, default=5.0,
                    help="Messages per second (default 5; Cloud API allows up to ~80).")
    ap.add_argument("--limit", type=int, default=0,
                    help="Max messages this run (0 = no limit). Use to stay under your daily tier.")
    args = ap.parse_args()

    if not args.dry_run and not wa_api.is_configured():
        sys.exit("Missing WA_ACCESS_TOKEN or WA_PHONE_NUMBER_ID. Copy .env.example to .env and fill it in.")

    optouts = load_optouts()
    already = load_already_sent()
    seen = set()
    delay = 1.0 / args.rate if args.rate > 0 else 0

    counts = {"sent": 0, "failed": 0, "skipped": 0}

    with open(args.csv_file, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    print(f"Template: {TEMPLATE_NAME} ({TEMPLATE_LANG}) | contacts in file: {len(rows)}"
          f"{' | DRY RUN' if args.dry_run else ''}\n")

    for row in rows:
        phone = normalize_phone(row.get("phone", ""))
        name = (row.get("name") or "").strip()

        reason = None
        if len(phone) < 8:
            reason = "invalid phone"
        elif not is_opted_in(row.get("opted_in", "")):
            reason = "not opted in"
        elif phone in optouts:
            reason = "opted out"
        elif phone in seen:
            reason = "duplicate"
        elif phone in already:
            reason = "already sent"
        seen.add(phone)

        if reason:
            counts["skipped"] += 1
            print(f"-  skip {phone or '(blank)'}: {reason}")
            continue

        if args.limit and counts["sent"] >= args.limit:
            print(f"\nReached --limit {args.limit}. Run again later to continue (sent numbers are remembered).")
            break

        if args.dry_run:
            counts["sent"] += 1
            print(f"✓  would send to {phone} {name}")
            continue

        status, code, detail = send(phone, row)
        if status == "stop":
            append_result(phone, name, "failed", f"{code}: {detail}")
            print(f"\n✗  STOPPING: {detail}")
            print("   Pause sending, check your number's quality rating in WhatsApp Manager,"
                  " and review who you're messaging and your template content.")
            counts["failed"] += 1
            break

        append_result(phone, name, status, code if status == "sent" else f"{code}: {detail}")
        counts[status] += 1
        print(f"{'✓' if status == 'sent' else '✗'}  {phone} {name} -> {status}"
              f"{'' if status == 'sent' else f' ({code}: {detail})'}")
        time.sleep(delay)

    print(f"\nDone. sent={counts['sent']} failed={counts['failed']} skipped={counts['skipped']}")
    if not args.dry_run:
        print(f"Log: {RESULTS_FILE}")


if __name__ == "__main__":
    main()
