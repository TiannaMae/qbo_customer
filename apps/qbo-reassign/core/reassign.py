"""Build updated entities and batch-write reassignments.

Reads each transaction fresh (for current SyncToken), modifies the right
field, and writes back via batch. Uses full-entity update (not sparse)
for transactions, as sparse update of line arrays is error-prone.
"""

from .client import read, batch_update
from .pull import PreviewRow


def build_reassignments(
    token: str,
    base_url: str,
    realm_id: str,
    selections: list[PreviewRow],
    target_customer_id: str,
    target_customer_name: str,
) -> list[dict]:
    """Re-read selected transactions and build updated entities.

    Returns list of {"entity": str, "body": dict, "changes": list[str]}
    ready for batch_update().
    """
    # Group selections by (entity_type, txn_id) so we read each txn once
    by_txn: dict[tuple[str, str], list[PreviewRow]] = {}
    for sel in selections:
        key = (sel.entity_type, sel.txn_id)
        by_txn.setdefault(key, []).append(sel)

    updates = []
    for (entity_type, txn_id), rows in by_txn.items():
        entity_name = _entity_api_name(entity_type)
        txn = read(token, base_url, realm_id, entity_name, txn_id)

        changes = []

        if entity_type in ("invoice", "salesreceipt", "creditmemo"):
            # Header-level reassignment
            old_cust = txn.get("CustomerRef", {}).get("value", "—")
            txn["CustomerRef"] = {"value": target_customer_id, "name": target_customer_name}
            changes.append(f"Header CustomerRef: {old_cust} → {target_customer_id}")

        elif entity_type in ("bill", "purchase"):
            # Line-level reassignment
            line_ids = {r.line_id for r in rows}
            for line in txn.get("Line", []):
                if line.get("Id") not in line_ids:
                    continue
                detail = line.get("AccountBasedExpenseLineDetail") or line.get("ItemBasedExpenseLineDetail")
                if not detail:
                    continue
                old = detail.get("CustomerRef", {}).get("value", "—")
                detail["CustomerRef"] = {"value": target_customer_id, "name": target_customer_name}
                changes.append(f"Line {line['Id']}: CustomerRef {old} → {target_customer_id}")

        elif entity_type == "journalentry":
            # Line-level Entity.EntityRef reassignment
            line_ids = {r.line_id for r in rows}
            for line in txn.get("Line", []):
                if line.get("Id") not in line_ids:
                    continue
                detail = line.get("JournalEntryLineDetail")
                if not detail:
                    continue
                old_entity = detail.get("Entity")
                old_id = old_entity.get("EntityRef", {}).get("value", "—") if old_entity else "—"
                detail["Entity"] = {
                    "Type": "Customer",
                    "EntityRef": {"value": target_customer_id, "name": target_customer_name},
                }
                changes.append(f"Line {line['Id']}: Entity {old_id} → {target_customer_id}")

        updates.append({
            "entity": entity_name,
            "body": txn,
            "changes": changes,
        })

    return updates


def apply_reassignments(
    token: str,
    base_url: str,
    realm_id: str,
    updates: list[dict],
) -> dict:
    """Write updates via batch endpoint and return summary."""
    if not updates:
        return {"applied": 0, "failed": 0, "results": []}

    results = batch_update(token, base_url, realm_id, updates)

    applied = sum(1 for r in results if r["ok"])
    failed = sum(1 for r in results if not r["ok"])

    return {
        "applied": applied,
        "failed": failed,
        "results": results,
    }


def _entity_api_name(entity_type: str) -> str:
    """Map our entity type names to QBO API entity names."""
    return {
        "bill": "bill",
        "purchase": "purchase",
        "journalentry": "journalentry",
        "invoice": "invoice",
        "salesreceipt": "salesreceipt",
        "creditmemo": "creditmemo",
    }[entity_type]
