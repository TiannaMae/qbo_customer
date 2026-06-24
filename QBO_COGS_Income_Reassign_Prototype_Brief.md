# Build Brief — QBO "COGS & Income Transaction Reassigner" (standalone sandbox prototype)

**For:** a fresh Claude / Claude Code session with no prior context.
**Status:** Stage 1 of 3 — a **standalone prototype** that talks to an Intuit QuickBooks **sandbox** company. It is **not** the production MCP server tool and not the platform UI; those come later and reuse this code. Build only what's in this brief.

---

## 1. What you're building

A small command-line tool (TypeScript, runnable with Deno) that, against a single QBO company:

1. **Pulls transactions that post to COGS or Income accounts** (the entity types are listed below).
2. Shows each one with its **current customer/project** assignment.
3. Lets the operator **bulk-reassign the customer/project** on a selected set — either set one where there's none, or change an existing one.
4. Does this **preview-first**: a dry run prints exactly what would change; writing back to QBO only happens on an explicit `--apply` flag.

This is a real bookkeeping cleanup workflow (job-costing re-coding), so correctness and a safe preview matter more than polish.

### Decisions already made (change only if you have a reason)
- **Entity coverage:** support all three groups, selectable by config — **Income** (`Invoice`, `SalesReceipt`, `CreditMemo`), **Expenses/COGS** (`Bill`, `Purchase`), and **JournalEntry**. Start with `Bill` + `Purchase` + `JournalEntry` working end-to-end (the line-level job-costing case is the core use), then add the sales docs.
- **Reassignment grain:** *whichever fits each entity* — header `CustomerRef` for sales docs; **line-level** customer/project for expenses and journal entries (see §4).
- **Apply mode:** **dry run by default; `--apply` to write.**

---

## 2. Why standalone first, and the one rule that makes it portable

The hard part is the QuickBooks API logic. The eventual homes (a Deno MCP tool on the `redhammer-qbo` server, then a platform UI tile) are thin wrappers around that logic. So we prove the logic in isolation, then wrap it.

**The rule that makes the port painless:** the core functions must **receive the access token, realm ID, and API base URL as arguments** — they must never fetch or refresh a token themselves. In this prototype the CLI reads them from a `.env`; later the MCP server will pass in the realm's token from its `qbo_tokens` store. Same core, different feeder. Keep all I/O of credentials at the edges (the CLI), and keep the QBO logic as pure, importable functions.

Structure the code so the core module has **no CLI and no token-fetching** — just `(token, baseUrl, realmId, …args) => result`.

---

## 3. Sandbox setup (do this before coding; it needs no production access)

Everything below is isolated from any real RedHammer books.

1. Sign in at **developer.intuit.com** and open (or create) an app under **My Apps**. Note the app's **Client ID / Client Secret** (only needed to mint a token).
2. Intuit gives every developer account a **sandbox company** (Dashboard → Sandbox). It's pre-filled with fake customers, vendors, and transactions — perfect for testing writes.
3. Get a token with the **OAuth 2.0 Playground** (developer.intuit.com → Playground):
   - Scope: `com.intuit.quickbooks.accounting`
   - Run the flow against the **sandbox** company. It returns an **access token** (≈1 hour life) and the **realmId** (the sandbox company ID).
4. **Sandbox API base URL is different from production:**
   - Sandbox: `https://sandbox-quickbooks.api.intuit.com`
   - Production: `https://quickbooks.api.intuit.com`
   This is the second reason the base URL is a parameter — never hard-code it.

When the token expires, just mint a fresh one from the Playground. The prototype does **not** implement refresh; that's the MCP server's job later.

---

## 4. QuickBooks domain facts you must respect (don't invent endpoints)

- **"COGS" and "Income" are *account types*, not transaction types.** You find the relevant accounts first, then find transactions whose lines post to them. List accounts with:
  `SELECT * FROM Account WHERE AccountType IN ('Income','Other Income','Cost of Goods Sold')`
- **There is no single "transactions" endpoint and no bulk-reassign call.** You query each entity type and write each one back. Reassigning is **read → modify → write**, per transaction (batchable, see below).
- **Where the customer/project lives differs by entity:**
  - `Invoice` / `SalesReceipt` / `CreditMemo`: header field **`CustomerRef`** (one customer per document). The income account comes from each line's item, not a settable per-line customer. Reassign = change the header `CustomerRef`. *(Caveat: on a sales doc the customer is the bill-to, so changing it is a real semantic change, not just a tag — surface that in the preview.)*
  - `Bill` / `Purchase` (Check / CreditCardCredit / Cash): each line is either `AccountBasedExpenseLineDetail` (has `AccountRef` + optional **`CustomerRef`** + `BillableStatus`) or `ItemBasedExpenseLineDetail` (has **`CustomerRef`**). The COGS/expense account is the line's `AccountRef`; the **job-costing customer/project is the line's `CustomerRef`**. Reassign = change `CustomerRef` on the lines that post to a COGS account.
  - `JournalEntry`: each line is `JournalEntryLineDetail` with `AccountRef`, `PostingType` (`Debit`/`Credit`), and optional **`Entity`** (`{ Type: 'Customer', EntityRef: {...} }`). Reassign = set/replace `Entity.EntityRef` on lines posting to COGS/Income accounts.
- **Projects are sub-customers.** A QBO Project (or Job) is a `Customer` with a `ParentRef` (and `IsProject = true` on recent minor versions). For this prototype, treat the target as a **`CustomerRef` Id** that may point to a top-level customer *or* a sub-customer/project. List targets with `SELECT * FROM Customer` and show the `ParentRef`/name hierarchy so the operator can pick a project. (The newer dedicated `Project` entity exists but is less uniformly available — stick with `Customer` + `ParentRef` here.)
- **Writes use the SyncToken (optimistic lock).** To update, send the **full entity** back including its current `Id` and `SyncToken`. If the token is stale you get a stale-object fault — re-read and retry. Prefer full-object update over sparse update for transactions, because sparse update of line arrays is error-prone.
- **Batch endpoint for bulk:** `POST /v3/company/{realmId}/batch` accepts up to **30** `BatchItemRequest` items, each an update operation with its own `bId`. Counts as one HTTP request but returns per-item results — handle per-item faults individually.
- **Throttling:** ~500 requests/min per realm plus concurrency limits. Handle HTTP 429 with exponential backoff. Chunk updates into batches of ≤30.
- **Headers:** `Authorization: Bearer <token>`, `Accept: application/json`, `Content-Type: application/json`. Add `?minorversion=70` (or current) to requests.
- **Pagination on query:** use `STARTPOSITION` and `MAXRESULTS` (max 1000) in the query string; loop until a page returns fewer than `MAXRESULTS`.

### Minimal endpoint cheat-sheet
```
Base (sandbox):  https://sandbox-quickbooks.api.intuit.com
Query:           GET  {base}/v3/company/{realmId}/query?query=<urlencoded SQL>&minorversion=70
Read one:        GET  {base}/v3/company/{realmId}/{entity}/{id}?minorversion=70
Update one:      POST {base}/v3/company/{realmId}/{entity}?minorversion=70   (body = full entity w/ Id+SyncToken)
Batch:           POST {base}/v3/company/{realmId}/batch?minorversion=70
```
`{entity}` is lowercase singular: `bill`, `purchase`, `journalentry`, `invoice`, `salesreceipt`, `creditmemo`, `customer`, `account`.

---

## 5. Functional requirements

**A. List target accounts** — fetch and cache the COGS + Income accounts (id → name, type) so transactions can be classified and the operator can see which account a line hits.

**B. List customers/projects** — fetch all customers + sub-customers; expose a lookup by name and id, showing the parent/project hierarchy, so a target can be chosen.

**C. Pull transactions** — for each configured entity type:
- Query the entity (paginated).
- Keep only transactions with at least one line posting to a COGS/Income account.
- Produce a **normalized preview row** per reassignable unit: for sales docs, one row per document (header customer); for expenses/JEs, one row per qualifying **line**. Each row shows: entity type, txn id, date, doc number, amount, the COGS/Income account, and the **current customer/project** (name + id, or "—" if unset).
- Support simple filters: date range, "only unassigned", and filter by current customer/project.

**D. Preview reassignment** — given selected rows + a target customer/project id, print a clear table of "txn → line → current → new". Change nothing.

**E. Apply (`--apply`)** — group selected changes by transaction, read each transaction fresh (for current `SyncToken`), modify the right header field or line(s), and write back via the batch endpoint in chunks of ≤30. Report per-item success/failure; on stale-token faults, re-read once and retry. Print a final summary.

**F. Output** — human-readable table to stdout, plus optional `--json` for machine-readable output (this is what the MCP tool will return later).

---

## 6. Suggested layout

```
qbo-reassign/
  .env                 # token, realm, base url — gitignored
  .env.example         # same keys, blank
  .gitignore           # .env
  src/
    qboClient.ts       # thin fetch wrapper: query(), read(), batchUpdate(); takes {token, baseUrl, realmId}
    accounts.ts        # list COGS/Income accounts
    customers.ts       # list customers/projects, lookup helpers
    pull.ts            # pull + normalize transactions -> preview rows   (PURE CORE)
    reassign.ts        # build updated entities + batch write            (PURE CORE)
    cli.ts             # arg parsing, reads .env, calls the core, prints
  README.md            # how to mint a sandbox token + run
```
`pull.ts` and `reassign.ts` are the parts that lift into the MCP tool later — keep them free of `.env`, `console.log`, and process exit.

### Config (`.env`)
```
QBO_ACCESS_TOKEN=...        # from the OAuth Playground (sandbox)
QBO_REALM_ID=...            # the sandbox company id
QBO_BASE_URL=https://sandbox-quickbooks.api.intuit.com
QBO_MINOR_VERSION=70
```

### Example CLI shape
```
deno run -A src/cli.ts list-accounts
deno run -A src/cli.ts list-customers
deno run -A src/cli.ts pull --types bill,purchase,journalentry --from 2024-01-01 --unassigned-only
deno run -A src/cli.ts preview --ids <txn-or-line-ids> --to-customer <customerId>
deno run -A src/cli.ts preview --ids ... --to-customer <id> --apply
```
(Runnable with Node + `tsx` instead of Deno if preferred, but Deno matches the eventual edge-function runtime, so the port is cleaner.)

---

## 7. Safety rules (non-negotiable)

- **Sandbox only.** This prototype must never be pointed at a real company. The base URL defaults to sandbox; do not add production as a convenience flag.
- **Dry run is the default.** Writes happen *only* with `--apply`. Print the full planned diff first.
- **Token lives in `.env`, never in code or git.** Commit `.env.example` with blank values; `.gitignore` the real `.env`. The token is short-lived; expect to re-mint it.
- **No token fetching/refreshing in this prototype** — it receives a token, period. Refresh and concurrency-locking belong to the MCP server later.
- **Per-item fault handling.** A batch where 3 of 30 fail must report the 3 and keep the 27 — never silently swallow faults.

---

## 8. "Done" looks like

- `list-accounts` prints the sandbox's COGS + Income accounts.
- `list-customers` prints customers and their sub-customers/projects.
- `pull` returns a clean table of COGS/Income transactions (and lines) with their current customer/project.
- `preview` shows an accurate before→after for a chosen target, changing nothing.
- `--apply` writes the changes via batch, reports per-item results, and a fresh `pull` confirms the new assignments stuck.
- `pull.ts` / `reassign.ts` have no dependency on the CLI or `.env` and could be imported as-is by another caller.

---

## 9. Explicitly out of scope (later stages — do not build now)

- Wrapping the core as an MCP tool / Deno edge function.
- OAuth, token refresh, concurrency locking, the `qbo_tokens` store.
- The platform ToolsView tile and any UI.
- Production/live company support.

Keep the surface small and the core pure; the next stage just feeds it real tokens and exposes it as a tool.
