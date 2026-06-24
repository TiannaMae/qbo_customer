# COA Sync

A standalone tool for accounting firms to clean up their clients' QuickBooks Online charts of accounts — without clicking through QBO one account at a time.

> **Status:** Single-tenant build, sandbox-only. The roadmap section at the bottom outlines the path to multi-tenant SaaS.

---

## The problem

Standardizing a QuickBooks chart of accounts is mechanical work that takes hours per client. QBO only lets you edit one account at a time, account number uniqueness rules cause cascading "duplicate" errors when you renumber, and changing parent/child relationships requires unwinding the existing structure first. Doing it by hand is slow, error-prone, and a waste of an accountant's time.

## The two modes

**Mode 1 — Match to template.** Upload your firm's standard chart of accounts. Connect a client's QBO. Auto-match, drag-drop to fix, then push.

- Three-pass auto-match cascade: account number → exact name → type + fuzzy name similarity
- Drag-drop to assign matches; **Shift-drag** to assign as a sub-account with a custom child number
- **Right-click to ignore** an account so the sync leaves it alone
- Search both panes by name, number, type, or subtype
- Live diff summary, then a full dry run before commit

**Mode 2 — Direct edit.** No template needed. Pull the COA, edit cells, save.

- Inline-editable: number, name, type, subtype
- Multi-select (with shift-click range) and bulk toolbar:
  - Set type+subtype on N accounts at once
  - Sequential renumber starting from a given number, stepping by 5
- Search, dry run, save with snapshot

## Safety features

- **Auto-snapshot before every write.** Every sync captures the full chart of accounts to SQLite first. The snapshots page lists them all and one click restores any.
- **Pre-restore snapshot.** Restoring a snapshot itself takes a snapshot first, so undoing an undo is one click away.
- **Multi-pass executor.** QBO has interlocking constraints (AcctNum uniqueness, parent/child rules, sub-account depth limits). The executor runs writes in the right order: detach grandchildren → flatten subs → free up account numbers → create new → update fields → re-establish parents. This prevents the dreaded "duplicate account number" cascade and stale-SyncToken errors.
- **Bank-account protection.** Bank-typed accounts are tied to active bank feeds; the executor refuses structural changes (type, parent re-assignment, renumbering) on them and reports them as skipped, not as errors.
- **Live SyncToken cache.** Every write refreshes the cached token so the next write doesn't 400 with "stale object."

## The dry run

Before any write, the dry run shows a side-by-side comparison:

- **Before** — current QBO chart of accounts with balances pulled from the live Trial Balance report
- **After** — proposed chart with the same balances reattached
- **Validation** — type/subtype combos checked against QBO's known list, account-number uniqueness checked
- **Grand-total reconciliation** — totals on both sides should match exactly. If they don't, the apply button is blocked.

The Trial Balance is the authoritative source of account balances at a point in time. Pulling it during the dry run is what lets the tool tell an accountant, with confidence, *"these structural changes don't move a single dollar."*

---

## Architecture

```
┌─────────────────┐
│  Browser UI     │  Server-rendered Jinja + small vanilla JS controllers
│  (Mode 1, 2,    │  drag-drop with HTML5 DnD; multi-select; live diff
│   snapshots)    │
└────────┬────────┘
         │
┌────────▼────────┐         ┌──────────────────────┐
│  FastAPI app    │ ──────► │  QuickBooks Online   │
│  - OAuth flow   │  REST   │  REST API + Trial    │
│  - matching     │ ◄────── │  Balance report      │
│  - executor     │         └──────────────────────┘
│  - snapshots    │
└────────┬────────┘
         │
┌────────▼────────┐
│  SQLite         │
│  - tokens (enc) │
│  - templates    │
│  - snapshots    │
│  - sync_history │
└─────────────────┘
```

**Stack**
- Python 3.11 + FastAPI + httpx
- Jinja2 + vanilla JS (HTML5 drag-and-drop)
- SQLite (single-file, zero-setup)
- OAuth 2.0 to Intuit; Fernet-encrypted token storage; session cookies for CSRF state
- Geist + Geist Mono via Fontsource; Tabler icons webfont

**File map**
- `app/qbo.py` — OAuth flow, paginated COA fetch, sparse update, create, Trial Balance fetch + parser
- `app/matching.py` — three-pass auto-match cascade, diff computation
- `app/executor.py` — multi-pass write orchestrator with live SyncToken cache
- `app/validators.py` — QBO AccountType/SubType combination validation
- `app/db.py` — SQLite schema and queries
- `app/main.py` — FastAPI routes
- `app/static/js/sync.js` — Mode 1 controller (drag-drop, dry-run modal)
- `app/static/js/edit.js` — Mode 2 controller (inline edit, bulk toolbar)
- `app/templates/*.html` — pages

---

## Local setup

You'll need:
- Python 3.11+
- An [Intuit Developer](https://developer.intuit.com) account with a sandbox app

### 1. Create your Intuit Developer app
- Sign in → **My Apps → Create an app → QuickBooks Online and Payments**
- Under **Keys & credentials → Development settings**, copy the Client ID and Client Secret
- Add `http://localhost:8000/oauth/callback` as a Redirect URI
- Scope: `com.intuit.quickbooks.accounting`

### 2. Configure
```bash
cp .env.example .env
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"  # → TOKEN_ENCRYPTION_KEY
python3 -c "import secrets; print(secrets.token_urlsafe(32))"                                # → SESSION_SECRET
# Paste those + Intuit Client ID/Secret into .env
```

### 3. Run
```bash
./run.sh
# or manually:
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Open <http://localhost:8000>.

### 4. Demo flow
1. Upload `app/static/sample_template.csv` as a master template.
2. Connect your sandbox QBO company.
3. **Mode 1**: Open the sync page. Auto-matches appear instantly. Drag any unmatched account onto a master row to assign it. Hold Shift while dragging to assign as a sub-account. Right-click to ignore. Click **Dry run** → confirm balances unchanged → **Apply**.
4. **Mode 2**: Open the edit page. Click any cell to edit. Select multiple rows for the bulk toolbar. **Dry run** → **Apply**.
5. **Snapshots**: After any sync, view the snapshots page to see the auto-saved backup. Restore is one click.

---

## What's deliberately not built (yet)

- **Multi-tenant auth.** Single-user via env vars. Production would use Clerk or WorkOS for organizations + RBAC.
- **Inline edit during Mode 1.** Mode 2 covers the same use case; doing it in both is duplicate UX surface.
- **Industry template library.** Pre-built dental / restaurant / retail templates are roadmap.
- **Bulk apply across N clients.** The data model supports it; the UI doesn't yet.
- **Sub-account hierarchies in template upload.** The CSV format supports a `parent` column but the writer flattens to top-level on create.
- **Audit log UI.** Sync history rows are written; no view yet.
- **Job queue for long-running syncs.** All writes are synchronous. Bulk would need Celery / Inngest.

These are honest scope cuts, not unknowns. Each is a few hours of work in the right priority order.

---

## Roadmap to production SaaS

In rough priority order:
1. Multi-tenant data model: Postgres + organizations + per-org isolation middleware
2. Auth: Clerk for org/user/invite flows
3. Audit-log page with exportable per-sync change reports
4. Industry template library: curated starter templates per vertical
5. Bulk sync: apply one template to N clients with per-client review queue, backed by a real job runner
6. Multi-platform: Xero connector behind the same matching + executor
7. Billing: Stripe + per-seat or per-client pricing

---

## License

MIT.
