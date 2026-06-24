"""List COGS and Income accounts."""

from .client import query


def list_cogs_income_accounts(
    token: str, base_url: str, realm_id: str,
) -> list[dict]:
    sql = (
        "SELECT * FROM Account "
        "WHERE AccountType IN ('Income', 'Other Income', 'Cost of Goods Sold')"
    )
    raw = query(token, base_url, realm_id, sql)
    return [
        {
            "id": a["Id"],
            "name": a.get("Name", ""),
            "fully_qualified_name": a.get("FullyQualifiedName", a.get("Name", "")),
            "type": a.get("AccountType", ""),
            "sub_type": a.get("AccountSubType", ""),
            "active": a.get("Active", True),
        }
        for a in raw
    ]
