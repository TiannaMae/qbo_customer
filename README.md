# QBO Authorization Hub

Central QuickBooks Online OAuth and token management service. The hub is the single owner of QBO OAuth flows and token refresh — task apps call the hub for access tokens and never hold credentials.

## Prerequisites

- Python 3.11+
- PostgreSQL (local install or Docker)
- An Intuit Developer account with a sandbox app ([developer.intuit.com](https://developer.intuit.com))

## Setup

```bash
# Create and activate a virtual environment
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Copy and edit environment variables
cp .env.example .env
# Fill in: INTUIT_CLIENT_ID, INTUIT_CLIENT_SECRET, ENCRYPTION_KEY, HUB_API_KEY
# Generate an encryption key:
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### Database

**Option A — Docker:**
```bash
docker compose up -d
# Uses port 5433, DATABASE_URL=postgresql+asyncpg://qbo:qbo@localhost:5433/qbo_hub
```

**Option B — Local Postgres:**
```bash
createdb qbo_hub
# Set DATABASE_URL=postgresql+asyncpg://localhost/qbo_hub in .env
```

Run the migration:
```bash
alembic upgrade head
```

### Intuit Sandbox App

1. Go to [developer.intuit.com](https://developer.intuit.com) → Dashboard → create (or select) an app.
2. Under Keys & credentials (Sandbox), copy the Client ID and Client Secret into `.env`.
3. Add `http://localhost:8000/callback` as a Redirect URI.
4. Scope needed: `com.intuit.quickbooks.accounting`.

## Run

```bash
uvicorn hub.main:app --reload
```

Visit [http://localhost:8000](http://localhost:8000) and click "Connect QuickBooks" to authorize a sandbox company.

## Test App (prove it works)

The test app is a separate script that knows nothing about OAuth. It calls the hub for an access token, then calls the QBO sandbox API directly.

```bash
# After connecting a sandbox company via the hub, note the realm_id from the callback page.
python test_app/main.py <realm_id>
```

It fetches and prints CompanyInfo from the QBO sandbox.

## API

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/` | — | HTML page with "Connect QuickBooks" link |
| GET | `/connect` | — | Redirects to Intuit OAuth |
| GET | `/callback` | — | OAuth callback (Intuit redirects here) |
| GET | `/token/{realm_id}` | `X-Api-Key` header | Returns a valid access token, refreshing if expired |
| POST | `/disconnect/{realm_id}` | `X-Api-Key` header | Revokes and deletes a realm's tokens |

## Tests

Tests run against a real Postgres instance (the concurrent refresh test is only meaningful with real row locks).

```bash
# Ensure Postgres is running, then:
pytest tests/ -v
```

The critical test (`test_concurrent_refresh.py`) fires 10 concurrent `/token` requests for a realm with an expired access token and asserts:
- The Intuit refresh endpoint was called **exactly once**
- All 10 requests got the same valid token

This proves the `SELECT ... FOR UPDATE` row lock prevents the double-refresh race that would silently break a QBO connection.

## Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `DATABASE_URL` | Yes | — | Async Postgres URL (`postgresql+asyncpg://...`) |
| `INTUIT_CLIENT_ID` | Yes | — | Intuit app Client ID |
| `INTUIT_CLIENT_SECRET` | Yes | — | Intuit app Client Secret |
| `ENCRYPTION_KEY` | Yes | — | Fernet key for encrypting tokens at rest |
| `HUB_API_KEY` | Yes | — | Shared secret for task apps to call `/token` |
| `INTUIT_REDIRECT_URI` | No | `http://localhost:8000/callback` | OAuth redirect URI |
| `QBO_BASE_URL` | No | `https://sandbox-quickbooks.api.intuit.com` | QBO API base (change for production) |
