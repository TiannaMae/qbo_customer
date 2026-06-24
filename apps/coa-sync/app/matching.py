"""Auto-match client accounts against a master template.

Match record shape:
  {
    "mode": "pending" | "sub" | "ignore",
    "master_id": str,           # for "match" and "sub"
    "custom_number": str,        # for "sub" only
    "confidence": float,         # for auto-suggested
    "reason": str,
  }

Cascade for auto:
  1. Exact account-number match
  2. Exact name match (case- and space-insensitive)
  3. Type + subtype match where the name overlaps
"""
import re
from difflib import SequenceMatcher


def _normalize(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _name_similarity(a: str, b: str) -> float:
    na, nb = _normalize(a), _normalize(b)
    if not na or not nb:
        return 0.0
    if na in nb or nb in na:
        shorter, longer = sorted([na, nb], key=len)
        return 0.8 + 0.2 * (len(shorter) / len(longer))
    return SequenceMatcher(None, na, nb).ratio()


def auto_match(
    client_accounts: list[dict],
    master_accounts: list[dict],
    fuzzy_threshold: float = 0.78,
) -> dict:
    matches: dict[str, dict] = {}
    used_master_ids: set[str] = set()

    by_acctnum = {
        (m.get("number") or "").strip(): m for m in master_accounts if m.get("number")
    }
    for c in client_accounts:
        num = (c.get("AcctNum") or "").strip()
        if not num:
            continue
        m = by_acctnum.get(num)
        if m and m["id"] not in used_master_ids:
            matches[c["Id"]] = {
                "mode": "pending",
                "master_id": m["id"],
                "confidence": 1.0,
                "reason": f"Exact account number ({num})",
            }
            used_master_ids.add(m["id"])

    by_name = {_normalize(m["name"]): m for m in master_accounts}
    for c in client_accounts:
        if c["Id"] in matches:
            continue
        m = by_name.get(_normalize(c.get("Name", "")))
        if m and m["id"] not in used_master_ids:
            matches[c["Id"]] = {
                "mode": "pending",
                "master_id": m["id"],
                "confidence": 0.97,
                "reason": "Exact name match",
            }
            used_master_ids.add(m["id"])

    for c in client_accounts:
        if c["Id"] in matches:
            continue
        c_type = (c.get("AccountType") or "").lower()
        c_sub = (c.get("AccountSubType") or "").lower()
        c_name = c.get("Name", "")

        candidates = [
            m for m in master_accounts
            if m["id"] not in used_master_ids
            and (m.get("type") or "").lower() == c_type
        ]
        if not candidates:
            continue

        scored = []
        for m in candidates:
            score = _name_similarity(c_name, m.get("name", ""))
            if (m.get("subtype") or "").lower() == c_sub:
                score += 0.05
            scored.append((score, m))
        scored.sort(key=lambda x: x[0], reverse=True)

        best_score, best = scored[0]
        if best_score >= fuzzy_threshold:
            matches[c["Id"]] = {
                "mode": "pending",
                "master_id": best["id"],
                "confidence": round(min(best_score, 0.95), 2),
                "reason": f"Type + name similarity ({int(best_score * 100)}%)",
            }
            used_master_ids.add(best["id"])

    return matches


def diff_for_qbo(
    client_accounts: list[dict],
    master_accounts: list[dict],
    matches: dict,
    excluded_masters: set[str] | None = None,
) -> dict:
    """Compute the writes needed.

    Returns {updates, creates, subs, ignored, flattens, unmatched_client, excluded_masters}.
    excluded_masters is a list of master IDs the user has chosen NOT to create
    even if they're unmatched. They're skipped from creates.
    """
    excluded_masters = excluded_masters or set()
    master_by_id = {m["id"]: m for m in master_accounts}
    client_by_id = {c["Id"]: c for c in client_accounts}

    updates: list[dict] = []
    subs: list[dict] = []
    ignored: list[dict] = []
    flattens: list[dict] = []

    for client_id, match in matches.items():
        c = client_by_id.get(client_id)
        if not c:
            continue
        mode = match.get("mode", "match")

        if mode == "ignore":
            ignored.append({"client_id": client_id, "client_name": c["Name"]})
            continue

        if mode == "flatten":
            flattens.append({
                "client_id": client_id,
                "client_name": c["Name"],
                "current_parent": (c.get("ParentRef") or {}).get("name"),
            })
            continue

        if mode == "sub":
            parent = master_by_id.get(match.get("master_id"))
            if not parent:
                continue
            subs.append({
                "client_id": client_id,
                "client_name": c["Name"],
                "parent_master_id": parent["id"],
                "parent_name": parent["name"],
                "parent_number": parent.get("number"),
                "parent_type": parent.get("type"),
                "parent_subtype": parent.get("subtype"),
                "custom_number": match.get("custom_number", ""),
                "current_number": c.get("AcctNum", ""),
            })
            continue

        # 'match' and 'pending' both produce updates — pending is just a
        # visual review state that gets resolved to match when user approves.
        m = master_by_id.get(match.get("master_id"))
        if not m:
            continue
        change = {
            "client_id": client_id,
            "client_name": c["Name"],
            "master_id": m["id"],
            "master_name": m["name"],
            "fields": {},
        }
        if (c.get("AcctNum") or "") != (m.get("number") or ""):
            change["fields"]["AcctNum"] = {"from": c.get("AcctNum"), "to": m.get("number")}
        if c.get("AccountType") != m.get("type"):
            change["fields"]["AccountType"] = {"from": c.get("AccountType"), "to": m.get("type")}
        if c.get("AccountSubType") != m.get("subtype") and m.get("subtype"):
            change["fields"]["AccountSubType"] = {"from": c.get("AccountSubType"), "to": m.get("subtype")}
        if change["fields"]:
            updates.append(change)

    used_master_ids = {
        match.get("master_id")
        for match in matches.values()
        if match.get("mode") in ("match", "pending") and match.get("master_id")
    }
    # Excluded masters never get created, even if unmatched
    creates = [
        m for m in master_accounts
        if m["id"] not in used_master_ids and m["id"] not in excluded_masters
    ]
    excluded_list = [
        {"master_id": m["id"], "master_name": m["name"]}
        for m in master_accounts
        if m["id"] in excluded_masters
    ]

    unmatched_client = [c for c in client_accounts if c["Id"] not in matches]

    return {
        "updates": updates,
        "creates": creates,
        "subs": subs,
        "ignored": ignored,
        "flattens": flattens,
        "excluded_masters": excluded_list,
        "unmatched_client": unmatched_client,
    }
