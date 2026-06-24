#!/usr/bin/env python3
"""QBO COGS & Income Transaction Reassigner — CLI.

Gets tokens from the QBO Authorization Hub; never handles OAuth itself.
Core functions receive (token, base_url, realm_id) — portable to any caller.
"""

import argparse
import json
import os
import sys

from dotenv import load_dotenv

load_dotenv()

from hub_client import get_token, list_realms
from core.accounts import list_cogs_income_accounts
from core.customers import list_customers, build_customer_lookup
from core.pull import pull_transactions
from core.reassign import build_reassignments, apply_reassignments

HUB_URL = os.environ.get("HUB_URL", "http://localhost:8000")
HUB_API_KEY = os.environ["HUB_API_KEY"]
QBO_BASE_URL = os.environ.get("QBO_BASE_URL", "https://sandbox-quickbooks.api.intuit.com")


def resolve_realm(args) -> str:
    if args.realm:
        return args.realm
    realms = list_realms(HUB_URL, HUB_API_KEY)
    if not realms:
        print("No realms connected to the hub. Connect one first.", file=sys.stderr)
        sys.exit(1)
    realm_id = realms[0]["realm_id"]
    name = realms[0].get("company_name") or realm_id
    print(f"Using realm: {name} ({realm_id})", file=sys.stderr)
    return realm_id


def get_hub_token(realm_id: str) -> str:
    try:
        return get_token(HUB_URL, HUB_API_KEY, realm_id)
    except Exception as e:
        print(f"Failed to get token from hub: {e}", file=sys.stderr)
        sys.exit(1)


# --- Commands ---

def cmd_list_accounts(args):
    realm_id = resolve_realm(args)
    token = get_hub_token(realm_id)
    accounts = list_cogs_income_accounts(token, QBO_BASE_URL, realm_id)

    if args.json:
        print(json.dumps(accounts, indent=2))
        return

    print(f"\n{'ID':>6}  {'Type':<25}  {'SubType':<25}  Name")
    print("─" * 90)
    for a in sorted(accounts, key=lambda x: (x["type"], x["name"])):
        print(f"{a['id']:>6}  {a['type']:<25}  {a['sub_type']:<25}  {a['name']}")
    print(f"\n{len(accounts)} accounts")


def cmd_list_customers(args):
    realm_id = resolve_realm(args)
    token = get_hub_token(realm_id)
    customers = list_customers(token, QBO_BASE_URL, realm_id)

    if args.json:
        print(json.dumps(customers, indent=2))
        return

    # Build hierarchy display
    top = [c for c in customers if not c["parent_id"]]
    children = {}
    for c in customers:
        if c["parent_id"]:
            children.setdefault(c["parent_id"], []).append(c)

    print(f"\n{'ID':>6}  {'Name':<40}  {'Project':<8}  Active")
    print("─" * 70)
    for c in sorted(top, key=lambda x: x["name"]):
        flag = "✓" if c["is_project"] else ""
        active = "✓" if c["active"] else "✗"
        print(f"{c['id']:>6}  {c['name']:<40}  {flag:<8}  {active}")
        for sub in sorted(children.get(c["id"], []), key=lambda x: x["name"]):
            flag = "✓" if sub["is_project"] else ""
            active = "✓" if sub["active"] else "✗"
            print(f"{sub['id']:>6}    └─ {sub['name']:<36}  {flag:<8}  {active}")

    print(f"\n{len(customers)} customers/projects")


def cmd_pull(args):
    realm_id = resolve_realm(args)
    token = get_hub_token(realm_id)

    # Get accounts + customers for lookups
    accounts = list_cogs_income_accounts(token, QBO_BASE_URL, realm_id)
    account_ids = {a["id"] for a in accounts}
    account_map = {a["id"]: a for a in accounts}

    customers = list_customers(token, QBO_BASE_URL, realm_id)
    customer_names = build_customer_lookup(customers)

    entity_types = [t.strip().lower() for t in args.types.split(",")]

    rows = pull_transactions(
        token, QBO_BASE_URL, realm_id,
        entity_types=entity_types,
        account_ids=account_ids,
        account_map=account_map,
        customer_names=customer_names,
        date_from=args.date_from,
        date_to=args.date_to,
        unassigned_only=args.unassigned_only,
        filter_customer_id=args.customer,
    )

    if args.json:
        print(json.dumps([r.to_dict() for r in rows], indent=2))
        return

    if not rows:
        print("\nNo matching transactions found.")
        return

    print(f"\n{'Key':<30}  {'Date':<12}  {'Doc#':<10}  {'Amount':>10}  {'Account':<25}  {'Customer/Project'}")
    print("─" * 130)
    for r in rows:
        cust = r.current_customer_name or "—"
        print(
            f"{r.selection_key:<30}  {r.date:<12}  {r.doc_number:<10}  "
            f"{r.amount:>10.2f}  {r.account_name:<25}  {cust}"
        )
    print(f"\n{len(rows)} rows")


def cmd_preview(args):
    realm_id = resolve_realm(args)
    token = get_hub_token(realm_id)

    if not args.ids:
        print("--ids is required", file=sys.stderr)
        sys.exit(1)
    if not args.to_customer:
        print("--to-customer is required", file=sys.stderr)
        sys.exit(1)

    # Get lookups
    accounts = list_cogs_income_accounts(token, QBO_BASE_URL, realm_id)
    account_ids = {a["id"] for a in accounts}
    account_map = {a["id"]: a for a in accounts}
    customers = list_customers(token, QBO_BASE_URL, realm_id)
    customer_names = build_customer_lookup(customers)

    target_name = customer_names.get(args.to_customer, f"Customer {args.to_customer}")

    # Parse selection keys and pull those transactions
    selection_keys = set(args.ids.split(","))

    # Determine entity types from selection keys
    entity_types_needed = set()
    for key in selection_keys:
        parts = key.split(":")
        entity_types_needed.add(parts[0])

    all_rows = pull_transactions(
        token, QBO_BASE_URL, realm_id,
        entity_types=list(entity_types_needed),
        account_ids=account_ids,
        account_map=account_map,
        customer_names=customer_names,
    )

    selected = [r for r in all_rows if r.selection_key in selection_keys]

    if not selected:
        print("No matching rows found for the given IDs.", file=sys.stderr)
        sys.exit(1)

    # Build reassignment preview
    updates = build_reassignments(
        token, QBO_BASE_URL, realm_id,
        selected, args.to_customer, target_name,
    )

    if args.json:
        print(json.dumps([
            {"entity": u["entity"], "txn_id": u["body"]["Id"], "changes": u["changes"]}
            for u in updates
        ], indent=2))
        return

    print(f"\n{'Transaction':<30}  Changes")
    print("─" * 80)
    for u in updates:
        txn_label = f"{u['entity']} #{u['body'].get('DocNumber', u['body']['Id'])}"
        for i, change in enumerate(u["changes"]):
            prefix = txn_label if i == 0 else ""
            print(f"{prefix:<30}  {change}")

    print(f"\n{len(updates)} transaction(s) would be updated")
    print(f"Target: {target_name} ({args.to_customer})")

    if args.apply:
        print("\nApplying changes...")
        result = apply_reassignments(token, QBO_BASE_URL, realm_id, updates)
        print(f"\nDone: {result['applied']} succeeded, {result['failed']} failed")
        for r in result["results"]:
            if not r["ok"]:
                print(f"  FAILED [{r['bId']}]: {r['error']}")
    else:
        print("\nDry run — no changes written. Add --apply to write.")


def main():
    parser = argparse.ArgumentParser(
        description="QBO COGS & Income Transaction Reassigner"
    )
    parser.add_argument("--realm", help="Realm ID (default: first from hub)")
    parser.add_argument("--json", action="store_true", help="JSON output")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list-accounts", help="List COGS and Income accounts")
    sub.add_parser("list-customers", help="List customers and projects")

    pull_p = sub.add_parser("pull", help="Pull transactions posting to COGS/Income")
    pull_p.add_argument("--types", default="bill,purchase,journalentry",
                        help="Comma-separated entity types (default: bill,purchase,journalentry)")
    pull_p.add_argument("--from", dest="date_from", help="Start date (YYYY-MM-DD)")
    pull_p.add_argument("--to", dest="date_to", help="End date (YYYY-MM-DD)")
    pull_p.add_argument("--unassigned-only", action="store_true",
                        help="Only show lines with no customer/project")
    pull_p.add_argument("--customer", help="Filter by current customer ID")

    preview_p = sub.add_parser("preview", help="Preview or apply reassignment")
    preview_p.add_argument("--ids", required=True,
                           help="Comma-separated selection keys from pull output")
    preview_p.add_argument("--to-customer", required=True,
                           help="Target customer/project ID")
    preview_p.add_argument("--apply", action="store_true",
                           help="Actually write changes (default: dry run)")

    args = parser.parse_args()

    if args.command == "list-accounts":
        cmd_list_accounts(args)
    elif args.command == "list-customers":
        cmd_list_customers(args)
    elif args.command == "pull":
        cmd_pull(args)
    elif args.command == "preview":
        cmd_preview(args)


if __name__ == "__main__":
    main()
