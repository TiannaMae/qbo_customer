"""QBO COGS & Income Reassigner — Web UI.

FastAPI app that wraps the core modules with a browser interface.
Gets tokens from the QBO Authorization Hub.
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

load_dotenv()

from hub_client import get_token, list_realms as hub_list_realms
from core.accounts import list_cogs_income_accounts
from core.customers import list_customers, build_customer_lookup
from core.pull import pull_transactions
from core.reassign import build_reassignments, apply_reassignments

HUB_URL = os.environ.get("HUB_URL", "http://localhost:8000")
HUB_API_KEY = os.environ["HUB_API_KEY"]
QBO_BASE_URL = os.environ.get("QBO_BASE_URL", "https://sandbox-quickbooks.api.intuit.com")

app = FastAPI(title="QBO Reassigner")

BASE_DIR = Path(__file__).resolve().parent
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")


# --- Pages ---

@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request, "app.html", {
        "app_name": "QBO Reassigner",
        "hub_url": HUB_URL,
    })


@app.get("/customers", response_class=HTMLResponse)
async def customers_page(request: Request):
    return templates.TemplateResponse(request, "customers.html", {
        "app_name": "QBO Reassigner",
        "hub_url": HUB_URL,
    })


# --- API ---

@app.get("/api/realms")
async def api_realms():
    return hub_list_realms(HUB_URL, HUB_API_KEY)


@app.get("/api/accounts/{realm_id}")
async def api_accounts(realm_id: str):
    token = get_token(HUB_URL, HUB_API_KEY, realm_id)
    accounts = list_cogs_income_accounts(token, QBO_BASE_URL, realm_id)
    return accounts


@app.get("/api/customers/{realm_id}")
async def api_customers(realm_id: str):
    token = get_token(HUB_URL, HUB_API_KEY, realm_id)
    customers = list_customers(token, QBO_BASE_URL, realm_id)
    return customers


@app.get("/api/pull/{realm_id}")
async def api_pull(
    realm_id: str,
    types: str = "bill,purchase,journalentry",
    date_from: str | None = None,
    date_to: str | None = None,
    unassigned_only: bool = False,
):
    token = get_token(HUB_URL, HUB_API_KEY, realm_id)

    accounts = list_cogs_income_accounts(token, QBO_BASE_URL, realm_id)
    account_ids = {a["id"] for a in accounts}
    account_map = {a["id"]: a for a in accounts}

    customers = list_customers(token, QBO_BASE_URL, realm_id)
    customer_names = build_customer_lookup(customers)

    entity_types = [t.strip().lower() for t in types.split(",")]

    rows = pull_transactions(
        token, QBO_BASE_URL, realm_id,
        entity_types=entity_types,
        account_ids=account_ids,
        account_map=account_map,
        customer_names=customer_names,
        date_from=date_from or None,
        date_to=date_to or None,
        unassigned_only=unassigned_only,
    )
    return [r.to_dict() for r in rows]


@app.post("/api/preview/{realm_id}")
async def api_preview(realm_id: str, payload: dict):
    token = get_token(HUB_URL, HUB_API_KEY, realm_id)
    ids = payload.get("ids", [])
    to_customer = payload["to_customer"]

    # Get lookups
    accounts = list_cogs_income_accounts(token, QBO_BASE_URL, realm_id)
    account_ids = {a["id"] for a in accounts}
    account_map = {a["id"]: a for a in accounts}
    customers = list_customers(token, QBO_BASE_URL, realm_id)
    customer_names = build_customer_lookup(customers)
    target_name = customer_names.get(to_customer, f"Customer {to_customer}")

    # Determine entity types from keys
    entity_types_needed = set()
    for key in ids:
        entity_types_needed.add(key.split(":")[0])

    all_rows = pull_transactions(
        token, QBO_BASE_URL, realm_id,
        entity_types=list(entity_types_needed),
        account_ids=account_ids,
        account_map=account_map,
        customer_names=customer_names,
    )
    selected = [r for r in all_rows if r.selection_key in set(ids)]

    updates = build_reassignments(
        token, QBO_BASE_URL, realm_id,
        selected, to_customer, target_name,
    )

    return {
        "target_name": target_name,
        "target_id": to_customer,
        "updates": [
            {
                "entity": u["entity"],
                "txn_id": u["body"]["Id"],
                "doc_number": u["body"].get("DocNumber", ""),
                "changes": u["changes"],
            }
            for u in updates
        ],
    }


@app.post("/api/apply/{realm_id}")
async def api_apply(realm_id: str, payload: dict):
    token = get_token(HUB_URL, HUB_API_KEY, realm_id)
    ids = payload.get("ids", [])
    to_customer = payload["to_customer"]

    accounts = list_cogs_income_accounts(token, QBO_BASE_URL, realm_id)
    account_ids = {a["id"] for a in accounts}
    account_map = {a["id"]: a for a in accounts}
    customers = list_customers(token, QBO_BASE_URL, realm_id)
    customer_names = build_customer_lookup(customers)
    target_name = customer_names.get(to_customer, f"Customer {to_customer}")

    entity_types_needed = set()
    for key in ids:
        entity_types_needed.add(key.split(":")[0])

    all_rows = pull_transactions(
        token, QBO_BASE_URL, realm_id,
        entity_types=list(entity_types_needed),
        account_ids=account_ids,
        account_map=account_map,
        customer_names=customer_names,
    )
    selected = [r for r in all_rows if r.selection_key in set(ids)]

    updates = build_reassignments(
        token, QBO_BASE_URL, realm_id,
        selected, to_customer, target_name,
    )

    result = apply_reassignments(token, QBO_BASE_URL, realm_id, updates)
    return result
