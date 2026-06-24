"""FastAPI entry point and route definitions."""
import csv
import io
import json
import uuid
from pathlib import Path

from fastapi import FastAPI, Request, UploadFile, File, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import qbo, matching, db, validators, executor
from .config import get_settings

settings = get_settings()
db.init_db()

app = FastAPI(title=settings.app_name)

BASE_DIR = Path(__file__).resolve().parent
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")


def render(name: str, request: Request, **ctx) -> HTMLResponse:
    ctx.setdefault("app_name", settings.app_name)
    return templates.TemplateResponse(request, name, ctx)


# --- Pages -----------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    connections = await qbo.list_hub_realms()
    template = db.get_active_template()
    templates_list = db.list_templates()
    return render(
        "home.html", request,
        connections=connections,
        active_template=template,
        templates_list=templates_list,
        hub_url=settings.hub_url,
    )


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request, realm: str | None = None):
    connections = await qbo.list_hub_realms()
    if not connections:
        return RedirectResponse(settings.hub_url, status_code=303)
    if not realm:
        realm = connections[0]["realm_id"]
    active_template = db.get_active_template()
    return render(
        "dashboard.html", request,
        connections=connections, selected_realm=realm,
        active_template=active_template,
    )


# --- Templates ------------------------------------------------------------

@app.post("/templates/upload")
async def upload_template(name: str = Form(...), file: UploadFile = File(...)):
    contents = await file.read()
    text = contents.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    accounts: list[dict] = []
    for row in reader:
        norm = {k.strip().lower(): (v or "").strip() for k, v in row.items()}
        accounts.append({
            "id": str(uuid.uuid4()),
            "number": norm.get("number") or norm.get("acctnum") or "",
            "name": norm.get("name") or "",
            "type": norm.get("type") or norm.get("accounttype") or "",
            "subtype": norm.get("subtype") or norm.get("accountsubtype") or "",
            "parent": norm.get("parent") or "",
        })
    if not accounts:
        raise HTTPException(400, "Template file appears to be empty")
    db.save_template(name, accounts)
    return RedirectResponse("/", status_code=303)


# --- Mode 1: template-match sync ------------------------------------------

@app.get("/sync/{realm_id}", response_class=HTMLResponse)
async def sync_page(request: Request, realm_id: str):
    template = db.get_active_template()
    if not template:
        return render(
            "error.html", request,
            message="No master template uploaded yet. Upload one from the home page.",
        )

    # Get company name from hub realms list
    realms = await qbo.list_hub_realms()
    realm_info = next((r for r in realms if r["realm_id"] == realm_id), None)
    if not realm_info:
        return render("error.html", request, message=f"Realm {realm_id} not connected. Connect it via the hub first.")

    client_accounts = await qbo.fetch_chart_of_accounts(realm_id)
    matches = matching.auto_match(client_accounts, template["accounts"])

    return render(
        "sync.html", request,
        company_name=realm_info.get("company_name") or realm_id,
        realm_id=realm_id, template=template,
        client_accounts=client_accounts, matches=matches,
        valid_types=validators.ALL_TYPES,
        client_accounts_json=json.dumps(client_accounts),
        master_accounts_json=json.dumps(template["accounts"]),
        matches_json=json.dumps(matches),
        valid_subtypes_json=json.dumps({t: sorted(s) for t, s in validators.VALID_SUBTYPES.items()}),
    )


def _build_dryrun_view(client_accounts: list[dict], master_accounts: list[dict],
                       matches: dict, master_by_id: dict, tb_by_id: dict,
                       excluded_masters: set[str] | None = None) -> dict:
    """Compute before/after rows and balance-by-type totals.

    Balances come from the Trial Balance (authoritative source), falling
    back to CurrentBalance from the Account entity if not present in TB.
    excluded_masters: master IDs the user marked to skip (won't appear as
    new accounts in the after-view).
    """
    excluded_masters = excluded_masters or set()
    def bal_for(acct_id: str, fallback: float) -> float:
        v = tb_by_id.get(acct_id)
        return v if v is not None else fallback

    before = []
    for a in client_accounts:
        before.append({
            "id": a["Id"],
            "number": a.get("AcctNum") or "",
            "name": a["Name"],
            "type": a.get("AccountType") or "",
            "subtype": a.get("AccountSubType") or "",
            "balance": bal_for(a["Id"], a.get("CurrentBalance") or 0),
            "active": a.get("Active", True),
        })

    after = []
    for a in client_accounts:
        match = matches.get(a["Id"]) or {}
        mode = match.get("mode", "untouched")
        bal = bal_for(a["Id"], a.get("CurrentBalance") or 0)

        if mode == "ignore":
            after.append({
                "id": a["Id"], "number": a.get("AcctNum") or "", "name": a["Name"],
                "type": a.get("AccountType") or "", "subtype": a.get("AccountSubType") or "",
                "balance": bal, "change_type": "ignored",
            })
        elif mode == "sub":
            parent = master_by_id.get(match.get("master_id")) or {}
            after.append({
                "id": a["Id"], "number": match.get("custom_number") or "",
                "name": a["Name"],
                "type": parent.get("type") or a.get("AccountType") or "",
                "subtype": parent.get("subtype") or a.get("AccountSubType") or "",
                "balance": bal, "change_type": "sub",
                "parent_name": parent.get("name"),
            })
        elif mode == "match":
            m = master_by_id.get(match.get("master_id")) or {}
            new_number = m.get("number") or a.get("AcctNum") or ""
            new_type = m.get("type") or a.get("AccountType") or ""
            new_sub = m.get("subtype") or a.get("AccountSubType") or ""
            changed = (
                new_number != (a.get("AcctNum") or "")
                or new_type != (a.get("AccountType") or "")
                or (m.get("subtype") and new_sub != (a.get("AccountSubType") or ""))
            )
            after.append({
                "id": a["Id"], "number": new_number, "name": a["Name"],
                "type": new_type, "subtype": new_sub,
                "balance": bal,
                "change_type": "updated" if changed else "unchanged",
            })
        else:
            after.append({
                "id": a["Id"], "number": a.get("AcctNum") or "", "name": a["Name"],
                "type": a.get("AccountType") or "", "subtype": a.get("AccountSubType") or "",
                "balance": bal, "change_type": "unchanged",
            })

    matched_master_ids = {
        m.get("master_id") for m in matches.values()
        if m.get("mode") in ("match", "pending") and m.get("master_id")
    }
    for m in master_accounts:
        if m["id"] in matched_master_ids:
            continue
        if m["id"] in excluded_masters:
            continue
        after.append({
            "id": f"NEW_{m['id']}",
            "number": m.get("number") or "",
            "name": m["name"],
            "type": m.get("type") or "",
            "subtype": m.get("subtype") or "",
            "balance": 0, "change_type": "new",
        })

    def sum_by_type(rows):
        out: dict[str, float] = {}
        for r in rows:
            t = r["type"] or "Other"
            out[t] = round(out.get(t, 0) + (r["balance"] or 0), 2)
        return out

    before_total = round(sum(r["balance"] or 0 for r in before), 2)
    after_total = round(sum(r["balance"] or 0 for r in after), 2)

    return {
        "before": before, "after": after,
        "before_totals": sum_by_type(before),
        "after_totals": sum_by_type(after),
        "before_grand_total": before_total,
        "after_grand_total": after_total,
        "balance_unchanged": abs(before_total - after_total) < 0.005,
    }


@app.post("/sync/{realm_id}/dry-run")
async def sync_dry_run(realm_id: str, payload: dict):
    template = db.get_active_template()
    if not template:
        raise HTTPException(400, "No active template")

    matches = payload.get("matches", {})
    excluded_masters = set(payload.get("excluded_masters", []))

    # Fetch live COA + trial balance in parallel
    import asyncio
    import httpx
    async with httpx.AsyncClient(timeout=60.0) as http:
        client_accounts, trial_balance = await asyncio.gather(
            qbo.fetch_chart_of_accounts(realm_id, client=http),
            qbo.fetch_trial_balance(realm_id, client=http),
        )

    diff = matching.diff_for_qbo(client_accounts, template["accounts"], matches, excluded_masters)
    validation = validators.validate_changes(diff)
    master_by_id = {m["id"]: m for m in template["accounts"]}
    view = _build_dryrun_view(client_accounts, template["accounts"], matches, master_by_id, trial_balance["by_id"], excluded_masters)

    return JSONResponse({
        **view,
        "summary": {
            "updates": len(diff["updates"]),
            "creates": len(diff["creates"]),
            "subs": len(diff["subs"]),
            "flattens": len(diff["flattens"]),
            "ignored": len(diff["ignored"]),
            "excluded": len(diff["excluded_masters"]),
            "untouched": sum(1 for r in view["after"] if r["change_type"] == "unchanged"),
        },
        "validation": validation,
        "trial_balance_as_of": trial_balance["as_of"],
        "tb_totals": trial_balance["totals"],
    })


@app.post("/sync/{realm_id}/execute")
async def sync_execute(realm_id: str, payload: dict):
    template = db.get_active_template()
    if not template:
        raise HTTPException(400, "No active template")

    matches = payload.get("matches", {})
    excluded_masters = set(payload.get("excluded_masters", []))

    # Snapshot current COA before any writes
    snapshot_accounts = await qbo.fetch_chart_of_accounts(realm_id)
    snap_id = db.create_snapshot(
        realm_id, snapshot_accounts,
        label=f"Pre-execute: {template['name']}",
        mode="template_match",
    )

    diff = matching.diff_for_qbo(snapshot_accounts, template["accounts"], matches, excluded_masters)
    results = await executor.execute_template_match(
        realm_id, matches, template["accounts"], diff,
    )

    db.save_sync_run(
        realm_id=realm_id, mode="template_match",
        snapshot_id=snap_id, summary=results, template_id=template["id"],
    )
    return JSONResponse({"snapshot_id": snap_id, **results})


# --- Mode 2: direct edit --------------------------------------------------

@app.get("/edit/{realm_id}", response_class=HTMLResponse)
async def edit_page(request: Request, realm_id: str):
    realms = await qbo.list_hub_realms()
    realm_info = next((r for r in realms if r["realm_id"] == realm_id), None)
    if not realm_info:
        return render("error.html", request, message=f"Realm {realm_id} not connected. Connect it via the hub first.")

    client_accounts = await qbo.fetch_chart_of_accounts(realm_id)
    return render(
        "edit.html", request,
        company_name=realm_info.get("company_name") or realm_id,
        realm_id=realm_id, client_accounts=client_accounts,
        valid_types=validators.ALL_TYPES,
        client_accounts_json=json.dumps(client_accounts),
        valid_subtypes_json=json.dumps({t: sorted(s) for t, s in validators.VALID_SUBTYPES.items()}),
    )


@app.post("/edit/{realm_id}/dry-run")
async def edit_dry_run(realm_id: str, payload: dict):
    edits = payload.get("edits", {})

    import asyncio
    import httpx
    async with httpx.AsyncClient(timeout=60.0) as http:
        client_accounts, trial_balance = await asyncio.gather(
            qbo.fetch_chart_of_accounts(realm_id, client=http),
            qbo.fetch_trial_balance(realm_id, client=http),
        )

    tb_by_id = trial_balance["by_id"]
    def bal(a):
        v = tb_by_id.get(a["Id"])
        return v if v is not None else (a.get("CurrentBalance") or 0)

    before = [{
        "id": a["Id"], "number": a.get("AcctNum") or "", "name": a["Name"],
        "type": a.get("AccountType") or "", "subtype": a.get("AccountSubType") or "",
        "balance": bal(a),
    } for a in client_accounts]

    after = []
    update_count = 0
    val_warnings, val_errors = [], []
    seen_numbers: dict[str, str] = {}

    for a in client_accounts:
        edit = edits.get(a["Id"])
        if not edit:
            after.append({
                "id": a["Id"], "number": a.get("AcctNum") or "", "name": a["Name"],
                "type": a.get("AccountType") or "", "subtype": a.get("AccountSubType") or "",
                "balance": bal(a), "change_type": "unchanged",
            })
            num = (a.get("AcctNum") or "").strip()
            if num:
                seen_numbers[num] = a["Name"]
            continue

        new_num = edit.get("AcctNum") if "AcctNum" in edit else (a.get("AcctNum") or "")
        new_name = edit.get("Name") if "Name" in edit else a["Name"]
        new_type = edit.get("AccountType") if "AccountType" in edit else (a.get("AccountType") or "")
        new_sub = edit.get("AccountSubType") if "AccountSubType" in edit else (a.get("AccountSubType") or "")
        new_subaccount = edit.get("SubAccount") if "SubAccount" in edit else a.get("SubAccount", False)
        old_parent_id = (a.get("ParentRef") or {}).get("value") if a.get("ParentRef") else None
        new_parent_ref = edit.get("ParentRef") if "ParentRef" in edit else a.get("ParentRef")
        new_parent_id = (new_parent_ref or {}).get("value") if new_parent_ref else None

        changed = (
            new_num != (a.get("AcctNum") or "")
            or new_name != a["Name"]
            or new_type != (a.get("AccountType") or "")
            or new_sub != (a.get("AccountSubType") or "")
            or bool(new_subaccount) != bool(a.get("SubAccount", False))
            or new_parent_id != old_parent_id
        )
        if changed:
            update_count += 1
            if new_type and not validators.is_valid_type(new_type):
                val_errors.append({"account": new_name, "message": f"Unrecognized AccountType: {new_type}"})
            if new_type and new_sub and not validators.is_valid_pair(new_type, new_sub):
                val_warnings.append({"account": new_name, "message": f"AccountSubType '{new_sub}' may not be valid for AccountType '{new_type}'"})
            tn = (new_num or "").strip()
            if tn:
                if tn in seen_numbers and seen_numbers[tn] != new_name:
                    val_errors.append({"account": new_name, "message": f"Account number {tn} duplicated with '{seen_numbers[tn]}'"})
                seen_numbers[tn] = new_name

        after.append({
            "id": a["Id"], "number": new_num, "name": new_name,
            "type": new_type, "subtype": new_sub,
            "balance": bal(a),
            "change_type": "updated" if changed else "unchanged",
        })

    def sum_by_type(rows):
        out: dict[str, float] = {}
        for r in rows:
            t = r["type"] or "Other"
            out[t] = round(out.get(t, 0) + (r["balance"] or 0), 2)
        return out

    before_total = round(sum(r["balance"] or 0 for r in before), 2)
    after_total = round(sum(r["balance"] or 0 for r in after), 2)

    return JSONResponse({
        "before": before, "after": after,
        "before_totals": sum_by_type(before),
        "after_totals": sum_by_type(after),
        "before_grand_total": before_total,
        "after_grand_total": after_total,
        "balance_unchanged": abs(before_total - after_total) < 0.005,
        "summary": {"updates": update_count, "creates": 0, "subs": 0, "ignored": 0,
                    "untouched": len(client_accounts) - update_count},
        "validation": {"errors": val_errors, "warnings": val_warnings},
        "trial_balance_as_of": trial_balance["as_of"],
    })


@app.post("/edit/{realm_id}/execute")
async def edit_execute(realm_id: str, payload: dict):
    edits = payload.get("edits", {})

    snapshot_accounts = await qbo.fetch_chart_of_accounts(realm_id)
    snap_id = db.create_snapshot(realm_id, snapshot_accounts, label="Pre-execute: direct edit", mode="direct_edit")

    results = await executor.execute_direct_edits(realm_id, edits)

    db.save_sync_run(realm_id=realm_id, mode="direct_edit", snapshot_id=snap_id, summary=results)
    return JSONResponse({"snapshot_id": snap_id, **results})


# --- Snapshots ------------------------------------------------------------

@app.get("/snapshots/{realm_id}", response_class=HTMLResponse)
async def snapshots_page(request: Request, realm_id: str):
    realms = await qbo.list_hub_realms()
    realm_info = next((r for r in realms if r["realm_id"] == realm_id), None)
    if not realm_info:
        return render("error.html", request, message=f"Realm {realm_id} not connected. Connect it via the hub first.")
    snaps = db.list_snapshots(realm_id)
    return render(
        "snapshots.html", request,
        company_name=realm_info.get("company_name") or realm_id,
        realm_id=realm_id, snapshots=snaps,
    )


@app.get("/snapshots/{realm_id}/api")
async def list_snapshots_api(realm_id: str):
    return {"snapshots": db.list_snapshots(realm_id)}


@app.post("/snapshots/{realm_id}/take")
async def take_snapshot(realm_id: str, payload: dict | None = None):
    label = (payload or {}).get("label", "Manual snapshot")
    accounts = await qbo.fetch_chart_of_accounts(realm_id)
    snap_id = db.create_snapshot(realm_id, accounts, label=label, mode="manual")
    return {"snapshot_id": snap_id, "account_count": len(accounts), "label": label}


@app.post("/snapshots/{realm_id}/{snapshot_id}/restore")
async def restore_snapshot(realm_id: str, snapshot_id: str):
    snap = db.get_snapshot(realm_id, snapshot_id)
    if not snap:
        raise HTTPException(404, "Snapshot not found")

    # Snapshot the CURRENT state first, in case the restore itself goes wrong
    pre_restore_accounts = await qbo.fetch_chart_of_accounts(realm_id)
    pre_restore_id = db.create_snapshot(
        realm_id, pre_restore_accounts,
        label=f"Pre-restore (from {snap['label']})", mode="pre_restore",
    )

    snap_by_id = {a["Id"]: a for a in snap["accounts"]}

    import httpx
    results = {"restored": [], "skipped": [], "errors": []}
    async with httpx.AsyncClient(timeout=90.0) as http:
        ex = executor.Executor(realm_id, http)
        await ex.prepare()

        for acct_id, snap_acct in snap_by_id.items():
            current = ex.live.get(acct_id)
            if not current:
                results["skipped"].append({"id": acct_id, "name": snap_acct.get("Name"), "reason": "Account no longer exists"})
                continue
            fields = {
                "Name": snap_acct.get("Name", current.get("Name", "")),
                "AcctNum": snap_acct.get("AcctNum", "") or "",
                "AccountType": snap_acct.get("AccountType", current.get("AccountType", "")),
                "AccountSubType": snap_acct.get("AccountSubType", current.get("AccountSubType", "")),
            }
            if snap_acct.get("SubAccount") and snap_acct.get("ParentRef"):
                fields["SubAccount"] = True
                fields["ParentRef"] = snap_acct["ParentRef"]
            else:
                fields["SubAccount"] = False
            ok, _ = await ex.patch(acct_id, fields, log_as="updated")
            if ok:
                results["restored"].append({"id": acct_id, "name": snap_acct.get("Name")})

        results["errors"] = ex.results["errors"]

    db.save_sync_run(realm_id=realm_id, mode="restore", snapshot_id=pre_restore_id, summary=results)
    return {"snapshot_id": snapshot_id, "pre_restore_snapshot_id": pre_restore_id, **results}


# --- Health ---------------------------------------------------------------

@app.get("/health")
async def health():
    return {"ok": True, "app": settings.app_name}
