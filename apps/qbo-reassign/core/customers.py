"""List customers and projects with hierarchy."""

from .client import query


def list_customers(
    token: str, base_url: str, realm_id: str,
) -> list[dict]:
    raw = query(token, base_url, realm_id, "SELECT * FROM Customer")
    by_id = {}
    results = []
    for c in raw:
        parent_ref = c.get("ParentRef")
        entry = {
            "id": c["Id"],
            "name": c.get("DisplayName") or c.get("CompanyName") or "",
            "fully_qualified_name": c.get("FullyQualifiedName", ""),
            "parent_id": parent_ref["value"] if parent_ref else None,
            "is_project": c.get("IsProject", False),
            "active": c.get("Active", True),
        }
        by_id[c["Id"]] = entry
        results.append(entry)

    # Resolve parent names
    for r in results:
        if r["parent_id"] and r["parent_id"] in by_id:
            r["parent_name"] = by_id[r["parent_id"]]["name"]
        else:
            r["parent_name"] = None

    return results


def build_customer_lookup(customers: list[dict]) -> dict[str, str]:
    """Return {id: display_name} for quick lookup."""
    return {c["id"]: c["fully_qualified_name"] or c["name"] for c in customers}
