#!/usr/bin/env python3
"""
Verify your WhatsApp Cloud API setup by sending ONE template message to ONE number.

    python test_send.py +447700900123                                   # hello_world, en_US
    python test_send.py +447700900123 --template summer_offer --lang en_US --param Alice --param 20%
    python test_send.py --check                                         # only check credentials, send nothing

Reads WA_ACCESS_TOKEN, WA_PHONE_NUMBER_ID and WA_BUSINESS_ACCOUNT_ID from .env. Never prints the token.
"""

import argparse
import sys

import wa_api


def main():
    ap = argparse.ArgumentParser(description="Send one WhatsApp template message to test your setup.")
    ap.add_argument("phone", nargs="?", help="Recipient in international format, e.g. +447700900123")
    ap.add_argument("--template", default="hello_world", help="Approved template name (default: hello_world)")
    ap.add_argument("--lang", default="en_US", help="Template language code (default: en_US)")
    ap.add_argument("--param", action="append", default=[], help="Value for {{1}}, {{2}}, ... (repeat in order)")
    ap.add_argument("--check", action="store_true", help="Only check credentials and templates; send nothing")
    args = ap.parse_args()

    missing = wa_api.missing_vars()
    if missing:
        print("Missing in .env: " + ", ".join(missing))
    if not wa_api.is_configured():
        sys.exit("Add WA_ACCESS_TOKEN and WA_PHONE_NUMBER_ID to .env first (see .env.example).")

    # 1) token + phone number ID
    try:
        info = wa_api.phone_info()
        print(f"✓ Phone number: {info.get('display_phone_number')} ({info.get('verified_name')}), "
              f"quality {info.get('quality_rating')}, limit tier {info.get('messaging_limit_tier', '?')}")
    except wa_api.WAError as e:
        sys.exit(f"✗ Token / phone number ID check failed: {e.message}")

    # 2) templates
    if wa_api.can_manage_templates():
        try:
            tpls = wa_api.list_templates()
            approved = [f"{t['name']} ({t['language']})" for t in tpls if t.get("status") == "APPROVED"]
            print(f"✓ Templates: {len(tpls)} total, approved: {', '.join(approved) or 'none yet'}")
            match = [t for t in tpls if t["name"] == args.template and t["language"] == args.lang]
            if args.phone and not match:
                print(f"! Template '{args.template}' ({args.lang}) not found in this account.")
            elif match and match[0].get("status") != "APPROVED":
                print(f"! Template '{args.template}' status is {match[0].get('status')}: it must be APPROVED to send.")
        except wa_api.WAError as e:
            print(f"✗ Template list failed: {e.message}")

    if args.check or not args.phone:
        if not args.phone and not args.check:
            print("\nGive a phone number to send a test message, e.g.  python test_send.py +447700900123")
        return

    # 3) send one message
    to = wa_api.normalize_phone(args.phone)
    if not to:
        sys.exit("✗ Invalid phone number. Use international format with country code, e.g. +44 7700 900123.")
    print(f"→ Sending '{args.template}' ({args.lang}) to +{to} ...")
    status, code, detail = wa_api.send_template(to, args.template, args.lang, args.param)
    if status == "sent":
        print(f"✓ Accepted by WhatsApp (message id {code}). It should arrive within seconds.")
    else:
        sys.exit(f"✗ Failed ({code}): {detail}")


if __name__ == "__main__":
    main()
