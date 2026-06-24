import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select

from hub.config import settings
from hub.crypto import decrypt, encrypt
from hub.db import async_session, engine
from hub.models import QBOToken
from hub.oauth import build_auth_url, exchange_code, revoke_token
from hub.token_service import get_valid_token

# In-memory CSRF state store (adequate for a single-process dev tool).
_oauth_states: set[str] = set()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    await engine.dispose()


app = FastAPI(title="QBO Authorization Hub", lifespan=lifespan)


# ---------- Auth dependency ----------

async def verify_api_key(x_api_key: str = Header()):
    if not secrets.compare_digest(x_api_key, settings.hub_api_key):
        raise HTTPException(status_code=401, detail="Invalid API key")


# ---------- Routes ----------

@app.get("/", response_class=HTMLResponse)
async def index():
    async with async_session() as session:
        rows = (await session.execute(
            select(QBOToken).order_by(QBOToken.created_at.desc())
        )).scalars().all()

    realm_rows = ""
    for r in rows:
        name = r.company_name or "Unknown"
        exp = r.refresh_token_exp.strftime("%Y-%m-%d") if r.refresh_token_exp else "—"
        realm_rows += f"""
        <tr>
          <td style="font-weight:500">{name}</td>
          <td><code>{r.realm_id}</code></td>
          <td>{exp}</td>
          <td>
            <form method="post" action="/disconnect/{r.realm_id}"
                  onsubmit="return confirm('Disconnect {name}?')"
                  style="margin:0">
              <button type="submit" class="btn-disconnect">Disconnect</button>
            </form>
          </td>
        </tr>"""

    if not rows:
        realm_rows = '<tr><td colspan="4" style="text-align:center;color:#888;padding:32px 0">No companies connected yet.</td></tr>'

    return f"""\
<!DOCTYPE html>
<html>
<head>
<title>QBO Hub</title>
<style>
  * {{ margin:0; padding:0; box-sizing:border-box }}
  body {{ font-family:-apple-system,system-ui,sans-serif; background:#fafafa; color:#111 }}
  .container {{ max-width:640px; margin:0 auto; padding:48px 24px }}
  h1 {{ font-size:20px; font-weight:600; margin-bottom:4px }}
  .sub {{ font-size:13px; color:#666; margin-bottom:32px }}
  .card {{ background:#fff; border:1px solid #e5e5e5; border-radius:8px; overflow:hidden }}
  .card-header {{ display:flex; justify-content:space-between; align-items:center; padding:16px 20px; border-bottom:1px solid #e5e5e5 }}
  .card-header h2 {{ font-size:14px; font-weight:600 }}
  .btn-connect {{ display:inline-flex; align-items:center; gap:6px; padding:6px 14px;
    font-size:13px; font-weight:500; color:#fff; background:#0077c5; border:none;
    border-radius:6px; cursor:pointer; text-decoration:none }}
  .btn-connect:hover {{ background:#006bb3 }}
  .btn-disconnect {{ padding:4px 10px; font-size:12px; color:#c53030; background:none;
    border:1px solid #e5e5e5; border-radius:4px; cursor:pointer }}
  .btn-disconnect:hover {{ background:#fff5f5; border-color:#c53030 }}
  table {{ width:100%; border-collapse:collapse }}
  th {{ text-align:left; font-size:11px; font-weight:500; color:#888;
    text-transform:uppercase; letter-spacing:0.04em; padding:10px 20px; border-bottom:1px solid #e5e5e5 }}
  td {{ padding:12px 20px; font-size:13px; border-bottom:1px solid #f0f0f0 }}
  tr:last-child td {{ border-bottom:none }}
  code {{ font-size:11px; background:#f5f5f5; padding:2px 6px; border-radius:3px }}
  .count {{ display:inline-flex; align-items:center; justify-content:center;
    min-width:20px; height:20px; font-size:11px; font-weight:600;
    background:#e8f5e9; color:#2e7d32; border-radius:10px; padding:0 6px }}
</style>
</head>
<body>
<div class="container">
  <h1>QBO Authorization Hub</h1>
  <p class="sub">Central OAuth &amp; token management for QuickBooks Online.</p>

  <div class="card">
    <div class="card-header">
      <div style="display:flex;align-items:center;gap:8px">
        <h2>Connected companies</h2>
        <span class="count">{len(rows)}</span>
      </div>
      <a href="/connect" class="btn-connect">+ Connect company</a>
    </div>
    <table>
      <thead><tr><th>Company</th><th>Realm ID</th><th>Refresh expires</th><th></th></tr></thead>
      <tbody>{realm_rows}</tbody>
    </table>
  </div>
</div>
</body>
</html>"""


@app.get("/connect")
async def connect():
    state = secrets.token_urlsafe(32)
    _oauth_states.add(state)
    return RedirectResponse(build_auth_url(state))


@app.get("/callback")
async def callback(request: Request):
    params = request.query_params
    error = params.get("error")
    if error:
        raise HTTPException(status_code=400, detail=f"OAuth error: {error}")

    state = params.get("state", "")
    if state not in _oauth_states:
        raise HTTPException(status_code=400, detail="Invalid or expired state")
    _oauth_states.discard(state)

    code = params.get("code")
    realm_id = params.get("realmId")
    if not code or not realm_id:
        raise HTTPException(status_code=400, detail="Missing code or realmId")

    token_data = await exchange_code(code)

    # Fetch company name from QBO for display purposes.
    import httpx

    company_name = None
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                f"{settings.qbo_base_url}/v3/company/{realm_id}/companyinfo/{realm_id}",
                headers={
                    "Authorization": f"Bearer {token_data.access_token}",
                    "Accept": "application/json",
                },
            )
            if resp.status_code == 200:
                company_name = resp.json()["CompanyInfo"]["CompanyName"]
    except Exception:
        pass

    async with async_session() as session:
        async with session.begin():
            row = await session.get(QBOToken, realm_id)
            if row is None:
                row = QBOToken(realm_id=realm_id)
                session.add(row)
            row.access_token = encrypt(token_data.access_token)
            row.refresh_token = encrypt(token_data.refresh_token)
            row.access_token_exp = token_data.access_token_exp
            row.refresh_token_exp = token_data.refresh_token_exp
            row.company_name = company_name

    return RedirectResponse("/", status_code=303)


@app.get("/realms")
async def list_realms(_: None = Depends(verify_api_key)):
    async with async_session() as session:
        rows = (await session.execute(select(QBOToken))).scalars().all()
    return [
        {"realm_id": r.realm_id, "company_name": r.company_name}
        for r in rows
    ]


@app.get("/token/{realm_id}")
async def get_token(realm_id: str, _: None = Depends(verify_api_key)):
    async with async_session() as session:
        async with session.begin():
            try:
                access_token = await get_valid_token(realm_id, session)
            except LookupError:
                raise HTTPException(status_code=404, detail="Realm not found")
    return {"access_token": access_token, "realm_id": realm_id}


@app.post("/disconnect/{realm_id}")
async def disconnect(realm_id: str, request: Request):
    async with async_session() as session:
        async with session.begin():
            row = await session.get(QBOToken, realm_id)
            if row is None:
                raise HTTPException(status_code=404, detail="Realm not found")
            refresh = decrypt(row.refresh_token)
            try:
                await revoke_token(refresh)
            except Exception:
                pass  # Still delete locally even if Intuit revoke fails
            await session.delete(row)
    # Browser form submissions get a redirect; API calls get JSON.
    accept = request.headers.get("accept", "")
    if "text/html" in accept:
        return RedirectResponse("/", status_code=303)
    return {"status": "disconnected", "realm_id": realm_id}
