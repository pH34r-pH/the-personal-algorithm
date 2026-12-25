"""Loopback-only development server for a single trusted local user."""

from __future__ import annotations

import os
import secrets

import uvicorn
from fastapi import Request, Response
from fastapi.responses import HTMLResponse

from .application import ApplicationSettings, create_private_app
from .config import load_config


class SessionCredentials:
    """Opaque references for one local server lifetime, including token rotations."""

    def __init__(self):
        self._refs = {}
        self._values = {}

    def put(self, provider_id, account_id, secret):
        ref = self._refs.setdefault((provider_id, account_id), "session://" + secrets.token_urlsafe())
        self._values[ref] = secret
        return ref

    def get(self, credential_ref):
        return self._values[credential_ref]

    def delete(self, credential_ref):
        del self._values[credential_ref]


def local_app(*, oauth_http=None, feed_http=None):
    config = os.getenv("TPA_CONFIG", "")
    database = load_config(config).database if config else "data/personal-algorithm.sqlite3"
    identity = secrets.token_urlsafe()
    settings = ApplicationSettings(
        database=os.getenv("TPA_DATABASE") or database, owner_object_id=identity,
        archive_dir=os.getenv("TPA_ARCHIVE_DIR", "data/archives"), feed_config=config,
        local_oauth=True, youtube_likes=os.getenv("TPA_YOUTUBE_LIKES") == "1",
        google_client_id=os.getenv("TPA_GOOGLE_CLIENT_ID", ""),
        google_client_secret=os.getenv("TPA_GOOGLE_CLIENT_SECRET", ""),
        google_redirect_uri="http://127.0.0.1:8000/connections/google/callback",
        x_client_id=os.getenv("TPA_X_CLIENT_ID", ""),
        x_client_secret=os.getenv("TPA_X_CLIENT_SECRET", ""),
        x_redirect_uri="http://127.0.0.1:8000/connections/x/callback",
    )
    app = create_private_app(settings, credentials=SessionCredentials(), oauth_http=oauth_http,
                             feed_http=feed_http)
    callbacks = {f"/connections/{provider}/callback" for provider in ("google", "x")
                 if getattr(settings, f"{provider}_client_id") and getattr(settings, f"{provider}_client_secret")}

    @app.middleware("http")
    async def loopback(request: Request, call_next):
        # Use only with the direct, proxy-disabled listener below. Ignore identity headers.
        host = request.headers.get("host", "")
        # Only the exact registered top-level OAuth return may cross sites. The
        # callback still consumes a provider-bound, expiring state and uses PKCE.
        callback = (
            request.method == "GET" and host == "127.0.0.1:8000" and request.url.path in callbacks
            and request.headers.get("sec-fetch-mode") == "navigate"
            and request.headers.get("sec-fetch-dest") == "document"
            and request.query_params.get("state") and request.query_params.get("code")
        )
        if (not request.client or request.client.host != "127.0.0.1"
                or host not in {"127.0.0.1:8000", "localhost:8000"}
                or request.headers.get("origin") not in {None, f"http://{host}"}
                or (not callback and request.headers.get("sec-fetch-site")
                    not in {None, "none", "same-origin"})):
            return Response(status_code=403)
        headers = [(k, v) for k, v in request.scope["headers"]
                   if k.lower() != b"x-ms-client-principal-id"]
        request.scope["headers"] = [*headers, (b"x-ms-client-principal-id", identity.encode())]
        response = await call_next(request)
        if request.url.path in callbacks and response.status_code == 303:
            # A 303 would keep Sec-Fetch-Site: cross-site across the redirect chain.
            # Finish the navigation here, then return from the local origin.
            response = HTMLResponse(
                '<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=/app/">'
                '<title>Connected</title><a href="/app/">Return to your feed</a>',
                headers={"Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'"},
            )
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path in callbacks:
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Cache-Control"] = "no-store"
        return response

    return app


def main():
    uvicorn.run(local_app(), host="127.0.0.1", port=8000, proxy_headers=False, access_log=False)


if __name__ == "__main__":
    main()
