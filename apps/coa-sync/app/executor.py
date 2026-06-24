"""Multi-pass execution for COA sync writes.

Why multi-pass:
  QBO enforces three constraints that interact badly when you try to do
  everything in one round of writes:
    - Account numbers (AcctNum) must be unique among active accounts
    - Sub-accounts can only nest one level deep
    - You can't change the parent of an account that itself has children

  So if you're trying to renumber, retype, or re-parent a bunch of accounts
  at once, you have to do it in the right order:
    Pass 0 — detach grandchildren whose parent is about to be modified
    Pass 1 — flatten any sub-account we're about to touch (becomes top-level)
    Pass 2 — clear AcctNums on involved accounts AND on uninvolved accounts
             holding a number we're about to assign elsewhere
    Pass 3 — create new accounts (parents first, then children)
    Pass 4 — apply direct field updates (type, subtype, name, number)
    Pass 5 — re-establish sub-account relationships

  Bank-typed accounts are exempted from structural changes because they're
  tied to active bank feeds; breaking that linkage is destructive and not
  the kind of "fix" anyone wants from a COA tool.

  Every write refreshes our local SyncToken cache so the next write to the
  same account uses the current token, not a stale one.
"""
from typing import Any
import httpx

from . import qbo


# Account types we won't restructure. Direct updates to name only are still ok
# but parent re-assignment, type change, and renumbering are skipped.
PROTECTED_TYPES = {"Bank"}


class Executor:
    """Holds the live state for a single sync run."""

    def __init__(self, realm_id: str, http: httpx.AsyncClient):
        self.realm_id = realm_id
        self.http = http
        self.tokens: dict[str, str] = {}    # account_id -> latest SyncToken
        self.live: dict[str, dict] = {}     # account_id -> latest normalized account
        self.results: dict[str, list] = {
            "updated": [], "created": [], "subbed": [],
            "detached": [], "flattened": [], "cleared": [],
            "errors": [], "skipped": [],
        }

    async def prepare(self) -> None:
        """Pull fresh COA state into our caches."""
        accounts = await qbo.fetch_chart_of_accounts(self.realm_id, client=self.http)
        for a in accounts:
            self.tokens[a["Id"]] = a["SyncToken"]
            self.live[a["Id"]] = a

    def is_protected(self, account_id: str) -> bool:
        a = self.live.get(account_id)
        return bool(a and a.get("AccountType") in PROTECTED_TYPES)

    async def patch(self, account_id: str, fields: dict, *, log_as: str = "updated") -> tuple[bool, Any]:
        """Sparse update with the latest SyncToken. Refreshes cache on success."""
        token = self.tokens.get(account_id)
        if token is None:
            self.results["errors"].append({
                "name": (self.live.get(account_id) or {}).get("Name", account_id),
                "error": "Account not in current snapshot",
            })
            return False, "missing-token"

        payload = {"Id": account_id, "SyncToken": token, **fields}
        try:
            updated = await qbo.update_account(self.realm_id, payload, client=self.http)
            new_token = updated.get("SyncToken", token)
            self.tokens[account_id] = new_token
            normalized = qbo.normalize_account(updated)
            self.live[account_id] = normalized
            if log_as in self.results:
                self.results[log_as].append({"id": account_id, "name": normalized.get("Name", "")})
            return True, updated
        except httpx.HTTPStatusError as e:
            self.results["errors"].append({
                "name": (self.live.get(account_id) or {}).get("Name", account_id),
                "error": str(e),
            })
            return False, e

    async def create(self, payload: dict) -> tuple[bool, dict | str]:
        try:
            created = await qbo.create_account(self.realm_id, payload, client=self.http)
            normalized = qbo.normalize_account(created)
            new_id = normalized.get("Id")
            if new_id:
                self.tokens[new_id] = normalized["SyncToken"]
                self.live[new_id] = normalized
                self.results["created"].append({"id": new_id, "name": normalized.get("Name", "")})
            return True, normalized
        except httpx.HTTPStatusError as e:
            self.results["errors"].append({
                "name": payload.get("Name", "?"), "error": str(e),
            })
            return False, str(e)

    # -------- The passes ------------------------------------------------

    async def pass_detach_grandchildren(self, parent_ids: set[str]) -> None:
        """Any account whose ParentRef is in `parent_ids` gets flattened."""
        for acct_id, a in list(self.live.items()):
            if acct_id in parent_ids:
                continue
            if self.is_protected(acct_id):
                continue
            parent_ref = a.get("ParentRef") or {}
            current_parent_id = parent_ref.get("value") if isinstance(parent_ref, dict) else None
            if current_parent_id in parent_ids:
                ok, _ = await self.patch(acct_id, {"SubAccount": False}, log_as="detached")
                if not ok:
                    # Already logged in patch
                    pass

    async def pass_flatten(self, account_ids: set[str]) -> None:
        """Force the given accounts to top-level (SubAccount=false)."""
        for acct_id in account_ids:
            if self.is_protected(acct_id):
                continue
            a = self.live.get(acct_id)
            if not a or not a.get("SubAccount"):
                continue
            await self.patch(acct_id, {"SubAccount": False}, log_as="flattened")

    async def pass_clear_numbers(self, target_numbers: set[str], involved_ids: set[str]) -> None:
        """Free up account numbers we're about to assign.

        Two things to do:
          1. Clear AcctNum on every involved account (we'll set it again later).
          2. Clear AcctNum on any uninvolved account that's currently holding
             one of the numbers we want to assign — otherwise QBO rejects the
             write with "duplicate account number".
        """
        for acct_id in involved_ids:
            if self.is_protected(acct_id):
                continue
            a = self.live.get(acct_id)
            if not a or not (a.get("AcctNum") or "").strip():
                continue
            await self.patch(acct_id, {"AcctNum": ""}, log_as="cleared")

        if target_numbers:
            for acct_id, a in list(self.live.items()):
                if acct_id in involved_ids:
                    continue
                if self.is_protected(acct_id):
                    continue
                num = (a.get("AcctNum") or "").strip()
                if num and num in target_numbers:
                    await self.patch(acct_id, {"AcctNum": ""}, log_as="cleared")


# ---- Mode 1 orchestrator -------------------------------------------------

async def execute_template_match(
    realm_id: str,
    matches: dict,                   # client_id -> { mode, master_id, custom_number?, ... }
    master_accounts: list[dict],     # template account list
    diff: dict,                      # output of matching.diff_for_qbo
) -> dict:
    """Apply a Mode 1 (template match) sync to QBO."""
    async with httpx.AsyncClient(timeout=90.0) as http:
        ex = Executor(realm_id, http)
        await ex.prepare()

        # Map master_id -> qbo account id (existing or to-be-created).
        # Treat 'pending' (auto-suggested, not yet user-approved) the same
        # as 'match' for execution — the user has confirmed by hitting Apply.
        master_to_qbo: dict[str, str] = {}
        for cid, m in matches.items():
            if m.get("mode") in ("match", "pending") and m.get("master_id"):
                master_to_qbo[m["master_id"]] = cid

        # Set of client account ids we'll be touching
        involved_ids: set[str] = set()
        for u in diff.get("updates", []):
            involved_ids.add(u["client_id"])
        for s in diff.get("subs", []):
            involved_ids.add(s["client_id"])
        for f in diff.get("flattens", []):
            involved_ids.add(f["client_id"])

        # Account numbers we plan to assign (so we know what to free up)
        target_numbers: set[str] = set()
        for u in diff.get("updates", []):
            if "AcctNum" in u.get("fields", {}):
                tn = (u["fields"]["AcctNum"]["to"] or "").strip()
                if tn:
                    target_numbers.add(tn)
        for c in diff.get("creates", []):
            tn = (c.get("number") or "").strip()
            if tn:
                target_numbers.add(tn)
        for s in diff.get("subs", []):
            tn = (s.get("custom_number") or "").strip()
            if tn:
                target_numbers.add(tn)

        # ---- Passes ----
        # Pass 0: detach grandchildren of any parent we're about to touch
        await ex.pass_detach_grandchildren(parent_ids=involved_ids)

        # Pass 1: flatten any involved account currently a sub-account
        await ex.pass_flatten(account_ids=involved_ids)

        # Pass 2: free up account numbers
        await ex.pass_clear_numbers(target_numbers=target_numbers, involved_ids=involved_ids)

        # Pass 3: create new master accounts
        for m in diff.get("creates", []):
            payload: dict = {
                "Name": m["name"],
                "AccountType": m.get("type"),
            }
            if m.get("number"):
                payload["AcctNum"] = m["number"]
            if m.get("subtype"):
                payload["AccountSubType"] = m["subtype"]
            ok, result = await ex.create(payload)
            if ok and isinstance(result, dict):
                master_to_qbo[m["id"]] = result.get("Id")

        # Pass 4: direct updates (matched mode → set fields from master)
        for u in diff.get("updates", []):
            cid = u["client_id"]
            if ex.is_protected(cid):
                # Don't restructure bank accounts
                ex.results["skipped"].append({"id": cid, "name": u["client_name"], "reason": "Bank account — protected"})
                continue
            fields: dict = {}
            for field, edit in u.get("fields", {}).items():
                fields[field] = edit["to"] or ""
            # QBO requires Name on sparse updates even if not changing
            existing = ex.live.get(cid)
            if existing and "Name" not in fields:
                fields["Name"] = existing.get("Name", "")
            await ex.patch(cid, fields, log_as="updated")

        # Pass 5: re-establish sub-account relationships
        for s in diff.get("subs", []):
            cid = s["client_id"]
            if ex.is_protected(cid):
                ex.results["skipped"].append({"id": cid, "name": s["client_name"], "reason": "Bank account — protected"})
                continue
            parent_qbo_id = master_to_qbo.get(s["parent_master_id"])
            if not parent_qbo_id:
                ex.results["errors"].append({
                    "name": s["client_name"],
                    "error": f"Parent '{s['parent_name']}' could not be resolved in QBO",
                })
                continue
            existing = ex.live.get(cid) or {}
            fields = {
                "Name": existing.get("Name", s["client_name"]),
                "SubAccount": True,
                "ParentRef": {"value": parent_qbo_id},
                "AcctNum": s.get("custom_number", "") or "",
            }
            if s.get("parent_type"):
                fields["AccountType"] = s["parent_type"]
            if s.get("parent_subtype"):
                fields["AccountSubType"] = s["parent_subtype"]
            ok, _ = await ex.patch(cid, fields, log_as="subbed")

        return ex.results


# ---- Mode 2 orchestrator -------------------------------------------------

async def execute_direct_edits(
    realm_id: str,
    edits: dict,   # account_id -> { AcctNum?, Name?, AccountType?, AccountSubType?, SubAccount?, ParentRef? }
) -> dict:
    """Apply a Mode 2 (direct edit) save to QBO."""
    async with httpx.AsyncClient(timeout=90.0) as http:
        ex = Executor(realm_id, http)
        await ex.prepare()

        involved_ids: set[str] = set(edits.keys())
        target_numbers: set[str] = set()
        for aid, fields in edits.items():
            if "AcctNum" in fields:
                tn = (fields["AcctNum"] or "").strip()
                if tn:
                    target_numbers.add(tn)

        # Free up numbers if needed (no detach/flatten in Mode 2 since we're
        # not changing parent relationships)
        await ex.pass_clear_numbers(target_numbers=target_numbers, involved_ids=involved_ids)

        # Apply each edit
        for aid, fields in edits.items():
            existing = ex.live.get(aid)
            if not existing:
                ex.results["errors"].append({"name": aid, "error": "Account not found in current snapshot"})
                continue
            # Bank protection: refuse type/subtype/parent changes on protected accounts
            if ex.is_protected(aid):
                clean = {k: v for k, v in fields.items() if k not in ("AccountType", "AccountSubType", "SubAccount", "ParentRef")}
                if not clean:
                    ex.results["skipped"].append({"id": aid, "name": existing.get("Name"), "reason": "Bank account — type/parent changes blocked"})
                    continue
                fields = clean
            # Build the payload, normalizing parent fields:
            #   - SubAccount=False with ParentRef=None means "make top-level"
            #   - SubAccount=True with ParentRef={value: id} means "make sub of id"
            payload = {}
            for k, v in fields.items():
                if k == "ParentRef":
                    if v is None:
                        # Don't include ParentRef when removing — QBO clears it
                        # automatically when SubAccount flips to False
                        continue
                    payload[k] = v
                else:
                    payload[k] = v
            # QBO requires Name on sparse updates
            if "Name" not in payload:
                payload["Name"] = existing.get("Name", "")
            await ex.patch(aid, payload, log_as="updated")

        return ex.results
