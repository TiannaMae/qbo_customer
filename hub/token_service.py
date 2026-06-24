"""Single-owner token refresh with Postgres row-level locking.

The row lock (SELECT ... FOR UPDATE) guarantees that at most one transaction
refreshes a given realm's tokens at a time.  Concurrent callers for the same
realm_id block at the SELECT until the first caller commits, then read the
already-refreshed row and return without hitting Intuit again.

This is the critical correctness property: QBO refresh tokens rotate on use
and invalidate the prior token.  A double-refresh race silently breaks the
client connection.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hub.crypto import decrypt, encrypt
from hub.models import QBOToken
from hub.oauth import refresh_tokens

# Refresh proactively when the access token has less than this remaining.
_EXPIRY_BUFFER = timedelta(seconds=60)


async def get_valid_token(realm_id: str, session: AsyncSession) -> str:
    """Return a valid access token for *realm_id*, refreshing if needed.

    Must be called inside a transaction (the default for AsyncSession).
    The FOR UPDATE lock is held until the caller commits/rolls back.
    """
    stmt = (
        select(QBOToken)
        .where(QBOToken.realm_id == realm_id)
        .with_for_update()
    )
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise LookupError(f"No tokens stored for realm {realm_id}")

    now = datetime.now(timezone.utc)

    if row.access_token_exp > now + _EXPIRY_BUFFER:
        return decrypt(row.access_token)

    # --- Token expired: refresh while holding the lock ---
    old_refresh = decrypt(row.refresh_token)
    token_data = await refresh_tokens(old_refresh)

    row.access_token = encrypt(token_data.access_token)
    row.refresh_token = encrypt(token_data.refresh_token)
    row.access_token_exp = token_data.access_token_exp
    row.refresh_token_exp = token_data.refresh_token_exp
    row.updated_at = now

    await session.flush()
    return token_data.access_token
