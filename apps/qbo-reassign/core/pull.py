"""Pull transactions posting to COGS/Income accounts and normalize to preview rows.

Grain differs by entity type:
  - Bill / Purchase: one row per qualifying LINE (line-level CustomerRef)
  - JournalEntry: one row per qualifying LINE (Entity.EntityRef)
  - Invoice / SalesReceipt / CreditMemo: one row per DOCUMENT (header CustomerRef)
"""

from dataclasses import dataclass, asdict
from typing import Optional

from .client import query


@dataclass
class PreviewRow:
    entity_type: str
    txn_id: str
    line_id: Optional[str]  # None for header-level (sales docs)
    date: str
    doc_number: str
    amount: float
    account_id: str
    account_name: str
    account_type: str
    current_customer_id: Optional[str]
    current_customer_name: Optional[str]

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def selection_key(self) -> str:
        """Unique key for selecting this row for reassignment."""
        if self.line_id:
            return f"{self.entity_type}:{self.txn_id}:{self.line_id}"
        return f"{self.entity_type}:{self.txn_id}"


def pull_transactions(
    token: str,
    base_url: str,
    realm_id: str,
    entity_types: list[str],
    account_ids: set[str],
    account_map: dict[str, dict],
    customer_names: dict[str, str],
    date_from: str | None = None,
    date_to: str | None = None,
    unassigned_only: bool = False,
    filter_customer_id: str | None = None,
) -> list[PreviewRow]:
    """Pull transactions and return normalized preview rows."""
    rows: list[PreviewRow] = []

    for etype in entity_types:
        if etype in ("bill", "purchase"):
            rows.extend(_pull_expense(
                token, base_url, realm_id, etype,
                account_ids, account_map, customer_names,
                date_from, date_to,
            ))
        elif etype == "journalentry":
            rows.extend(_pull_journal_entry(
                token, base_url, realm_id,
                account_ids, account_map, customer_names,
                date_from, date_to,
            ))
        elif etype in ("invoice", "salesreceipt", "creditmemo"):
            rows.extend(_pull_sales_doc(
                token, base_url, realm_id, etype,
                account_ids, account_map, customer_names,
                date_from, date_to,
            ))

    # Apply filters
    if unassigned_only:
        rows = [r for r in rows if not r.current_customer_id]
    if filter_customer_id:
        rows = [r for r in rows if r.current_customer_id == filter_customer_id]

    rows.sort(key=lambda r: (r.entity_type, r.date, r.txn_id))
    return rows


def _build_date_filter(entity_type: str, date_from: str | None, date_to: str | None) -> str:
    """Build WHERE clause for date filtering."""
    # Most entities use TxnDate; some use MetaData.CreateTime
    clauses = []
    if date_from:
        clauses.append(f"TxnDate >= '{date_from}'")
    if date_to:
        clauses.append(f"TxnDate <= '{date_to}'")
    if clauses:
        return " AND ".join(clauses)
    return ""


def _pull_expense(
    token: str, base_url: str, realm_id: str, entity_type: str,
    account_ids: set[str], account_map: dict[str, dict],
    customer_names: dict[str, str],
    date_from: str | None, date_to: str | None,
) -> list[PreviewRow]:
    """Pull Bill or Purchase — one row per qualifying line."""
    date_filter = _build_date_filter(entity_type, date_from, date_to)
    where = f" WHERE {date_filter}" if date_filter else ""
    sql = f"SELECT * FROM {entity_type.capitalize()}{where}"
    txns = query(token, base_url, realm_id, sql)

    rows = []
    for txn in txns:
        txn_id = txn["Id"]
        date = txn.get("TxnDate", "")
        doc_num = txn.get("DocNumber", "")

        for line in txn.get("Line", []):
            detail = line.get("AccountBasedExpenseLineDetail") or line.get("ItemBasedExpenseLineDetail")
            if not detail:
                continue

            acct_ref = detail.get("AccountRef")
            if not acct_ref or acct_ref.get("value") not in account_ids:
                continue

            acct_id = acct_ref["value"]
            acct_info = account_map.get(acct_id, {})
            cust_ref = detail.get("CustomerRef")

            rows.append(PreviewRow(
                entity_type=entity_type,
                txn_id=txn_id,
                line_id=line.get("Id"),
                date=date,
                doc_number=doc_num,
                amount=float(line.get("Amount", 0)),
                account_id=acct_id,
                account_name=acct_info.get("name", acct_ref.get("name", "")),
                account_type=acct_info.get("type", ""),
                current_customer_id=cust_ref["value"] if cust_ref else None,
                current_customer_name=(
                    customer_names.get(cust_ref["value"], cust_ref.get("name", ""))
                    if cust_ref else None
                ),
            ))
    return rows


def _pull_journal_entry(
    token: str, base_url: str, realm_id: str,
    account_ids: set[str], account_map: dict[str, dict],
    customer_names: dict[str, str],
    date_from: str | None, date_to: str | None,
) -> list[PreviewRow]:
    """Pull JournalEntry — one row per qualifying line."""
    date_filter = _build_date_filter("journalentry", date_from, date_to)
    where = f" WHERE {date_filter}" if date_filter else ""
    sql = f"SELECT * FROM JournalEntry{where}"
    txns = query(token, base_url, realm_id, sql)

    rows = []
    for txn in txns:
        txn_id = txn["Id"]
        date = txn.get("TxnDate", "")
        doc_num = txn.get("DocNumber", "")

        for line in txn.get("Line", []):
            detail = line.get("JournalEntryLineDetail")
            if not detail:
                continue

            acct_ref = detail.get("AccountRef")
            if not acct_ref or acct_ref.get("value") not in account_ids:
                continue

            acct_id = acct_ref["value"]
            acct_info = account_map.get(acct_id, {})
            entity = detail.get("Entity")
            entity_ref = entity.get("EntityRef") if entity else None

            rows.append(PreviewRow(
                entity_type="journalentry",
                txn_id=txn_id,
                line_id=line.get("Id"),
                date=date,
                doc_number=doc_num,
                amount=float(line.get("Amount", 0)),
                account_id=acct_id,
                account_name=acct_info.get("name", acct_ref.get("name", "")),
                account_type=acct_info.get("type", ""),
                current_customer_id=entity_ref["value"] if entity_ref else None,
                current_customer_name=(
                    customer_names.get(entity_ref["value"], entity_ref.get("name", ""))
                    if entity_ref else None
                ),
            ))
    return rows


def _pull_sales_doc(
    token: str, base_url: str, realm_id: str, entity_type: str,
    account_ids: set[str], account_map: dict[str, dict],
    customer_names: dict[str, str],
    date_from: str | None, date_to: str | None,
) -> list[PreviewRow]:
    """Pull Invoice/SalesReceipt/CreditMemo — one row per document (header CustomerRef)."""
    date_filter = _build_date_filter(entity_type, date_from, date_to)
    where = f" WHERE {date_filter}" if date_filter else ""
    entity_name = {"invoice": "Invoice", "salesreceipt": "SalesReceipt", "creditmemo": "CreditMemo"}[entity_type]
    sql = f"SELECT * FROM {entity_name}{where}"
    txns = query(token, base_url, realm_id, sql)

    rows = []
    for txn in txns:
        # Check if any line posts to a COGS/Income account
        has_qualifying_line = False
        qualifying_accounts = []
        for line in txn.get("Line", []):
            detail = line.get("SalesItemLineDetail") or line.get("ItemBasedExpenseLineDetail")
            if not detail:
                continue
            # Sales docs: the income account is often implicit via the Item.
            # We check ItemAccountRef or the line's account.
            item_acct = detail.get("ItemAccountRef")
            if item_acct and item_acct.get("value") in account_ids:
                has_qualifying_line = True
                qualifying_accounts.append(item_acct["value"])

        if not has_qualifying_line:
            continue

        cust_ref = txn.get("CustomerRef")
        # Use first qualifying account for display
        acct_id = qualifying_accounts[0] if qualifying_accounts else ""
        acct_info = account_map.get(acct_id, {})

        rows.append(PreviewRow(
            entity_type=entity_type,
            txn_id=txn["Id"],
            line_id=None,
            date=txn.get("TxnDate", ""),
            doc_number=txn.get("DocNumber", ""),
            amount=float(txn.get("TotalAmt", 0)),
            account_id=acct_id,
            account_name=acct_info.get("name", ""),
            account_type=acct_info.get("type", ""),
            current_customer_id=cust_ref["value"] if cust_ref else None,
            current_customer_name=(
                customer_names.get(cust_ref["value"], cust_ref.get("name", ""))
                if cust_ref else None
            ),
        ))
    return rows
