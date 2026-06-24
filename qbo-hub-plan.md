# QBO Authorization Hub — Project Plan & Open Decisions

## Goal

Build a central **QuickBooks Online (QBO) authorization hub** for the firm. The hub is the single component that handles QBO OAuth and token management. Multiple standalone internal apps (potentially in different languages) then perform tasks against client QuickBooks data by getting credentials/access from the hub, rather than each app handling auth on its own. Different staff get access to different apps/tasks.

In scope now: the hub itself (auth + token management only).
Out of scope now: the individual task apps (e.g., chart-of-accounts updater) — those are built later on top of the hub.

## Why a hub (the reasoning behind this design)

- **Refresh-token rotation makes it necessary.** QBO access tokens last ~1 hour; refresh tokens rotate on use and invalidate the previous token. If multiple apps each refreshed the same client's token, they'd invalidate each other and break the connection. Exactly one component must own refresh, with locking. That component is the hub.
- **Smallest blast radius (security).** The client secret and refresh tokens live in one place, encrypted. Task apps never hold credentials, so compromising a task app doesn't leak tokens.
- **Language-agnostic.** If the hub exposes its function over HTTP, any app in any language can use it without re-implementing OAuth/rotation logic.
- **Single place for access control and audit** over who touches which client's books.

## Current state (from existing work)

- An existing project ("AttachMate") already has QBO OAuth working in sandbox.
- The firm connects via the **QuickBooks Online Accountant console (firm-level access)**: one authorization grants access to multiple client companies, each with its own Realm ID — not a separate consent flow per client.
- Existing storage was Firestore; the firm now wants to standardize on **Supabase**.

## Target architecture

**One Intuit app** (one Client ID + Secret), connected at the firm level via the Accountant console.

**The hub** (auth/token service only):
- Runs the OAuth authorization-code flow and handles the callback.
- Stores refresh tokens in Supabase, encrypted, keyed by Realm ID.
- Is the single owner of token refresh, using a database row lock so two refreshes can't race.
- Exposes a single internal interface to task apps — e.g. `get_access_token(realmId)`.
- Handles the disconnect callback (revoke/delete tokens when a company disconnects).

**Task apps** (built later):
- Never run OAuth and never hold the client secret or refresh tokens.
- Ask the hub for access, then do their task logic.
- Implement their own user-facing access control (which staff member may run which task).

**Supabase mapping (initial thinking — to confirm):**
- **Token store:** a Postgres table, one row per Realm ID, tokens encrypted (Supabase Vault/pgsodium, or app-level encryption — TBD).
- **Refresh locking:** native Postgres `SELECT ... FOR UPDATE` row lock — clean single-writer guarantee.
- **People/auth layer:** Supabase Auth (staff logins) + Row-Level Security policies could enforce which user accesses which client/task. (Separate concern from QBO auth.)
- **Hub runtime:** either Supabase Edge Functions or a separate small backend that uses Supabase as its database. The client secret must stay server-side either way.

## Decisions that still need to be made

1. **Hub interaction model — broker vs proxy.**
   - *Broker* (current lean: "hub only authorizes"): hub returns an access token; each task app calls QBO directly.
   - *Proxy*: apps call the hub, hub attaches the token and forwards to QBO.
   - Trade-off: broker is simpler and matches "hub does auth only," but proxy keeps tokens fully inside the hub, centralizes rate-limit handling (500 req/min per client) and audit, and is the most language-agnostic. Decide whether the hub is purely auth or also the QBO call path.

2. **Hosting / where the hub runs.** Undecided. Tied to decision #1 and to whether the runtime is Supabase Edge Functions vs a standalone backend.

3. **Firm-level access details.** Confirm exactly how authorization is obtained through the Accountant console and how the production declaration should describe firm-level (vs per-company) access. Also confirm **Intuit's connection limits for a private/unlisted production app** — relevant if the firm manages many clients.

4. **Reuse vs new Intuit app.** Use the existing app (add redirect URIs) or register a fresh one for the hub.

5. **Token encryption approach in Supabase.** Supabase Vault/pgsodium vs application-level encryption before storage.

6. **People/access-control model.** Use Supabase Auth + RLS, or an external identity system? Define the roles (which staff can run which task on which clients).

7. **Production keys / Intuit App Assessment.** When to apply, and finalizing what to declare: purpose (internal firm tool, accounting scope), data accessed, security/token handling (the hub story), hosting, privacy policy URL, host/launch/disconnect URLs. Note: declaring "hub only authorizes" does **not** narrow this — the app is assessed on what its tokens reach across the whole system.

8. **Audit logging.** What to log (who did what to which client's books) and retention — likely matters for the firm's own compliance.

9. **Resilience.** The hub is a single point of failure; decide on backups for the token store (losing it means re-authorizing every client) and uptime expectations.

10. **Migration.** Plan to move existing tokens/client records from Firestore to Supabase, accounting for the accountant-console token model.

## Notes / flags

- **Custody of client financial data:** self-hosting on Supabase keeps custody in-house (good) versus handing tokens to a third-party connector platform. The firm should still confirm any obligations around handling client financial data — this is a firm/compliance call, not a technical one.
- **Start simple, keep the interface stable:** if the hub interface stays `get_access_token(realmId)`, the internals can start lightweight and grow into a fuller service later without rewriting the task apps.
