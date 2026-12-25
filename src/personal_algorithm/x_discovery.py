"""Explicit X following timeline reads. Keep account credentials out of ranking and storage."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from fastapi import HTTPException

from .providers import ConnectionStatus
from .sources.rss import FeedError
from .sources.x_timeline import fetch_timeline


def _connection(connections, auth):
    if not auth or auth.spec.id != "x":
        return None
    try:
        connection = connections.get("x")
    except KeyError:
        return None
    if (connection.status == ConnectionStatus.CONNECTED
            and set(auth.spec.scopes).issubset(connection.granted_scopes)):
        return connection
    return None


def can_read_x(connections, auth) -> bool:
    return _connection(connections, auth) is not None


def pull_x(store, connections, auth, *, http=None) -> dict:
    connection = _connection(connections, auth)
    if not connection:
        raise HTTPException(409, "Connect X before reading your timeline.")
    try:
        secret = json.loads(auth.credentials.get(connection.credential_ref))
        if datetime.fromisoformat(secret["expires_at"]) <= datetime.now(UTC):
            auth.refresh(connection)
            secret = json.loads(auth.credentials.get(connection.credential_ref))
        account, access = secret["account_id"], secret["access_token"]
        key = "x-timeline-" + hashlib.sha256(account.encode()).hexdigest()
    except Exception:  # noqa: BLE001 - provider and credential errors may include sensitive details
        raise HTTPException(409, "Reconnect X to continue.") from None

    since = store.feed_setting(key).get("since_id")
    try:
        items = fetch_timeline(account, access, since_id=since, http=http)
    except FeedError as exc:
        raise HTTPException(502, str(exc)) from None
    if items:
        store.add_to_feed(items)
        newest = max(int(item.source_id) for item in items)
        store.set_feed_setting(key, {"since_id": str(max(newest, int(since or 0)))})
    return {"count": len(items)}
