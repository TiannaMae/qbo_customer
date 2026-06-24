# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

QBO Authorization Hub — a central QuickBooks Online OAuth and token management service for an accounting firm. The hub is the **single component** that owns QBO OAuth flows and token refresh; downstream "task apps" (built separately) call the hub for access tokens and never hold credentials themselves.

## Commands

```bash
# Dev server
uvicorn hub.main:app --reload

# Run all tests (requires local Postgres running)
pytest tests/ -v

# Run just the critical concurrent-refresh test
pytest tests/test_concurrent_refresh.py -v

# DB migration
alembic upgrade head

# Generate a Fernet encryption key
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

## Architecture

**Hub (FastAPI)** — `hub/` directory:
- `main.py` — FastAPI app with all routes (/, /connect, /callback, /token/{realm_id}, /disconnect/{realm_id})
- `token_service.py` — **Critical path**: `get_valid_token()` uses `SELECT ... FOR UPDATE` row lock to guarantee exactly one refresh per realm. This is the core correctness property.
- `oauth.py` — Intuit OAuth helpers (auth URL, code exchange, token refresh, revoke)
- `crypto.py` — Fernet encrypt/decrypt for tokens at rest
- `config.py` — Pydantic Settings from env vars
- `db.py` — SQLAlchemy async engine + session factory
- `models.py` — `QBOToken` ORM model (single table `qbo_tokens`, keyed by `realm_id`)

**Test App** — `test_app/main.py`: standalone script that calls the hub's `/token` endpoint then hits QBO sandbox directly. Proves task apps work without touching OAuth.

**Tests** — `tests/`: run against real Postgres (not mocks) because the concurrent-refresh test only works with real row locks. The `test_concurrent_refresh.py` fires 10 parallel requests and asserts refresh was called exactly once.

## Key Design Constraints

- **Single refresh-token owner**: QBO refresh tokens rotate on use and invalidate the previous token. The `SELECT ... FOR UPDATE` lock in `token_service.py` is the single-writer guarantee. Do not bypass or weaken this.
- **Firm-level access**: One Intuit app authorized via the Accountant console grants access to multiple client companies, each identified by Realm ID.
- **Tokens encrypted at rest**: App-level Fernet encryption (key from `ENCRYPTION_KEY` env var). Tokens are stored as `BYTEA` in Postgres.
- **Client secret + refresh tokens are server-side only**: The test app and future task apps never hold them.
- **Broker model**: Hub returns access tokens; task apps call QBO directly.

## Database

Single table `qbo_tokens` — one row per Realm ID. Migrations via Alembic (sync psycopg2 driver). App uses async SQLAlchemy + asyncpg.

## Prior Work

An existing project ("AttachMate") has QBO OAuth working in sandbox with Firestore. Tokens/records will need migrating from Firestore to Supabase.
