"""Composition root for a configured single-owner Personal Algorithm instance."""

from __future__ import annotations

import asyncio
import math
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI

from .archive_api import create_archive_router
from .archives import ArchiveInbox
from .azure_blob_snapshot import configured_blob_snapshot
from .azure_credentials import AzureKeyVaultCredentialStore
from .bootstrap import BootstrapCoordinator
from .config import load_config
from .connections import ConnectionStore
from .connections_api import create_connections_router
from .delegated_auth import SPECS, DelegatedAuthorization, DelegatedProvider, google_like_spec
from .feed import create_feed_router, private_request
from .fenced_http import FencedHttpGate
from .github_auth import GitHubAuthorization
from .github_provider import GitHubProvider
from .instance_auth import InstanceAuth
from .leased_snapshot import LeasedSnapshot
from .oauth_state import DurableAuthorizationStateStore
from .private_api import protect
from .provider_registry import ProviderRegistry
from .sharing import create_public_router, create_sharing_router
from .store import Store
from .ui import create_ui_router
from .youtube_discovery import create_youtube_router


@dataclass(frozen=True, slots=True)
class ApplicationSettings:
    database: str
    owner_object_id: str
    key_vault_url: str = ""
    github_client_id: str = ""
    github_client_secret: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = ""
    spotify_client_id: str = ""
    spotify_client_secret: str = ""
    spotify_redirect_uri: str = ""
    database_snapshot: str | None = None
    blob_snapshot_url: str = ""
    blob_identity_client_id: str = ""
    archive_dir: str = "data/archives"
    archive_max_bytes: int = 50 * 1024 * 1024 * 1024
    body_idle_timeout: float = 120.0
    body_max_duration: float | None = None
    feed_config: str = ""
    youtube_likes: bool = False
    x_client_id: str = ""
    x_client_secret: str = ""
    x_redirect_uri: str = ""
    local_oauth: bool = False

    @classmethod
    def from_env(cls) -> ApplicationSettings:
        required = {
            "database": os.getenv("TPA_DATABASE", "data/personal-algorithm.sqlite3"),
            "owner_object_id": os.getenv("TPA_OWNER_OBJECT_ID", ""),
        }
        missing = [name for name, value in required.items() if not value]
        if missing:
            raise RuntimeError(f"missing application settings: {', '.join(missing)}")
        raw_max_duration = os.getenv("TPA_BODY_MAX_DURATION", "")
        return cls(
            **required,
            feed_config=os.getenv("TPA_CONFIG", ""),
            youtube_likes=os.getenv("TPA_YOUTUBE_LIKES") == "1",
            key_vault_url=os.getenv("TPA_KEY_VAULT_URL", ""),
            github_client_id=os.getenv("TPA_GITHUB_CLIENT_ID", ""),
            github_client_secret=os.getenv("TPA_GITHUB_CLIENT_SECRET", ""),
            google_client_id=os.getenv("TPA_GOOGLE_CLIENT_ID", ""),
            google_client_secret=os.getenv("TPA_GOOGLE_CLIENT_SECRET", ""),
            google_redirect_uri=os.getenv("TPA_GOOGLE_REDIRECT_URI", ""),
            x_client_id=os.getenv("TPA_X_CLIENT_ID", ""),
            x_client_secret=os.getenv("TPA_X_CLIENT_SECRET", ""),
            x_redirect_uri=os.getenv("TPA_X_REDIRECT_URI", ""),
            spotify_client_id=os.getenv("TPA_SPOTIFY_CLIENT_ID", ""),
            spotify_client_secret=os.getenv("TPA_SPOTIFY_CLIENT_SECRET", ""),
            spotify_redirect_uri=os.getenv("TPA_SPOTIFY_REDIRECT_URI", ""),
            database_snapshot=os.getenv("TPA_DATABASE_SNAPSHOT"),
            blob_snapshot_url=os.getenv("TPA_BLOB_SNAPSHOT_URL", ""),
            blob_identity_client_id=os.getenv("TPA_BLOB_IDENTITY_CLIENT_ID", ""),
            archive_dir=os.getenv("TPA_ARCHIVE_DIR", "data/archives"),
            archive_max_bytes=int(
                os.getenv("TPA_ARCHIVE_MAX_BYTES", str(50 * 1024 * 1024 * 1024))
            ),
            body_idle_timeout=float(os.getenv("TPA_BODY_IDLE_TIMEOUT", "120.0")),
            body_max_duration=float(raw_max_duration) if raw_max_duration else None,
        )


def _build_github(settings, store, credentials, github_http, oauth_http):
    registry = ProviderRegistry()
    if not (settings.github_client_id and settings.github_client_secret):
        return None, registry, None
    if credentials is None and not settings.key_vault_url:
        return None, registry, None
    credential_store = (
        credentials if credentials is not None
        else AzureKeyVaultCredentialStore(settings.key_vault_url)
    )
    github = GitHubProvider(credential_store, client=github_http)
    registry.register(github)
    github_auth = GitHubAuthorization(
        client_id=settings.github_client_id,
        client_secret=settings.github_client_secret,
        credentials=credential_store,
        states=DurableAuthorizationStateStore(store),
        http=oauth_http,
        provider=github,
    )
    return github, registry, github_auth


def _build_services(settings: ApplicationSettings, credentials, github_http, oauth_http,
                    leased_snapshot: LeasedSnapshot | None = None):
    database_path = Path(settings.database)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    store = Store(database_path, snapshot_path=settings.database_snapshot,
                  leased_snapshot=leased_snapshot)
    try:
        return _build_services_for_store(settings, store, credentials, github_http, oauth_http)
    except Exception:
        if leased_snapshot is not None:
            store.connection.close()
        raise


def _build_services_for_store(settings, store, credentials, github_http, oauth_http):
    # A local, process-only secret store must not leave apparent connections on disk.
    connection_store = ConnectionStore(Store() if settings.local_oauth and not settings.key_vault_url
                                       else store)
    bootstrap = BootstrapCoordinator(store)
    archive_inbox = ArchiveInbox(
        store, settings.archive_dir, max_bytes=settings.archive_max_bytes
    )
    github, registry, github_auth = _build_github(
        settings, store, credentials, github_http, oauth_http
    )
    delegated = {}
    for provider_id, spec in SPECS.items():
        if provider_id == "google" and settings.youtube_likes:
            spec = google_like_spec()
        client_id = getattr(settings, f"{provider_id}_client_id")
        client_secret = getattr(settings, f"{provider_id}_client_secret")
        redirect_uri = getattr(settings, f"{provider_id}_redirect_uri")
        if not (client_id and client_secret and redirect_uri and (credentials or settings.key_vault_url)):
            continue
        credential_store = credentials or AzureKeyVaultCredentialStore(settings.key_vault_url)
        delegated[provider_id] = DelegatedAuthorization(
            spec, client_id, client_secret, redirect_uri, credential_store,
            DurableAuthorizationStateStore(connection_store.store, allow_loopback=settings.local_oauth),
        )
        if oauth_http is not None:
            delegated[provider_id].http = oauth_http
        registry.register(DelegatedProvider(spec))
    return store, connection_store, bootstrap, archive_inbox, github, registry, github_auth, delegated


def _include_private_routers(app: FastAPI, settings: ApplicationSettings, services,
                             youtube_http=None, feed_http=None) -> None:
    store, connection_store, bootstrap, archive_inbox, github, registry, github_auth, delegated = services
    auth = InstanceAuth(owner_object_id=settings.owner_object_id)
    config = load_config(settings.feed_config) if settings.feed_config else None
    feed = APIRouter(dependencies=[Depends(private_request)])
    feed.include_router(create_feed_router(
        store, config, http=feed_http, connections=connection_store,
        google=delegated.get("google"), youtube_http=youtube_http, x_auth=delegated.get("x"),
        local_views=settings.local_oauth,
    ))
    feed.include_router(create_sharing_router(store))
    app.include_router(protect(feed, auth))
    app.include_router(
        protect(
            create_connections_router(
                registry=registry,
                connections=connection_store,
                bootstrap=bootstrap,
                github_auth=github_auth,
                github_provider=github,
                delegated_auth=delegated,
            ),
            auth,
        )
    )
    app.include_router(protect(create_archive_router(archive_inbox), auth))
    app.include_router(protect(create_youtube_router(
        store, connection_store, delegated.get("google"), http=youtube_http,
    ), auth))
    app.include_router(
        protect(
            create_ui_router(
                registry=registry,
                connections=connection_store,
                archives=archive_inbox,
                personal_event_count=store.count_personal_events,
            ),
            auth,
            redirect_unauthenticated=True,
        ),
        prefix="/app",
    )


def create_private_app(
    settings: ApplicationSettings,
    *,
    credentials=None,
    github_http=None,
    oauth_http=None,
    youtube_http=None,
    leased_snapshot: LeasedSnapshot | None = None,
    **options,
) -> FastAPI:
    feed_http = options.pop("feed_http", None)
    body_idle_timeout: float | None = options.pop("body_idle_timeout", None)
    if options:
        unexpected = ", ".join(sorted(options))
        raise TypeError(f"create_private_app() got unexpected keyword arguments: {unexpected}")
    idle_timeout = settings.body_idle_timeout if body_idle_timeout is None else body_idle_timeout
    max_duration = settings.body_max_duration
    if leased_snapshot is not None:
        if not math.isfinite(idle_timeout) or idle_timeout <= 0:
            raise ValueError("body idle timeout must be positive and finite")
        if max_duration is not None and (not math.isfinite(max_duration) or max_duration <= 0):
            raise ValueError("body max duration must be positive and finite")
    services = _build_services(settings, credentials, github_http, oauth_http, leased_snapshot)

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            if services[1].store is not services[0]:
                services[1].store.connection.close()
            if leased_snapshot is not None:
                await asyncio.to_thread(services[0].connection.close)

    app = FastAPI(
        title="The Personal Algorithm", version="0.1.0",
        docs_url=None, redoc_url=None, openapi_url=None,
        lifespan=lifespan,
    )
    app.state.store = services[0]
    _include_private_routers(app, settings, services, youtube_http, feed_http)
    if leased_snapshot is not None:
        app.add_middleware(
            FencedHttpGate,
            verify=services[0].connection.check_available,
            cleanup=services[0].connection.finish_request,
            check_complete=services[0].connection.finish_request,
            body_idle_timeout=idle_timeout,
            body_max_duration=max_duration,
        )

    app.include_router(create_public_router(services[0]))

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


def app_from_env() -> FastAPI:
    if os.getenv("TPA_TRUSTED_HOST_AUTH") != "azure-container-apps-easy-auth":
        raise RuntimeError("hosted application requires TPA_TRUSTED_HOST_AUTH=azure-container-apps-easy-auth")
    settings = ApplicationSettings.from_env()
    if not settings.blob_snapshot_url and not settings.blob_identity_client_id:
        return create_private_app(settings)
    if (not settings.blob_snapshot_url or not settings.blob_identity_client_id
            or settings.database_snapshot):
        raise RuntimeError("Blob snapshot requires its URL and identity, without a file snapshot")
    snapshot = configured_blob_snapshot(settings.blob_snapshot_url, settings.blob_identity_client_id)
    try:
        return create_private_app(settings, leased_snapshot=snapshot)
    except Exception:
        try:
            snapshot.close()
        except Exception:  # noqa: BLE001, S110 - preserve the startup failure
            pass
        raise
