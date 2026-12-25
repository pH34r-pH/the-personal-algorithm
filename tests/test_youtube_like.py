import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from personal_algorithm.application import ApplicationSettings, create_private_app
from personal_algorithm.connections import ConnectionStore
from personal_algorithm.delegated_auth import SPECS, DelegatedAuthorization, google_like_spec
from personal_algorithm.oauth_state import DurableAuthorizationStateStore
from personal_algorithm.providers import Connection, ConnectionStatus
from personal_algorithm.store import Store
from personal_algorithm.youtube_discovery import can_like, send_like

VIDEO = "abcdefghij_"
READ = "https://www.googleapis.com/auth/youtube.readonly"
WRITE = "https://www.googleapis.com/auth/youtube.force-ssl"


class Credentials:
    def __init__(self):
        self.reads = 0
        self.expiry = datetime.now(UTC) + timedelta(hours=1)

    def get(self, ref):
        assert ref == "memory://google"
        self.reads += 1
        return json.dumps({"access_token": "mock-access", "expires_at": self.expiry.isoformat()})


def connected(*, scopes=("openid", READ, WRITE), status=ConnectionStatus.CONNECTED, store=None):
    connections = ConnectionStore(store or Store())
    connections.put(Connection(
        provider_id="google", account_label="Google", status=status,
        granted_scopes=scopes, connected_at=datetime.now(UTC), credential_ref="memory://google",
    ))
    auth = SimpleNamespace(spec=google_like_spec(), credentials=Credentials())
    return connections, auth


def test_like_permission_requires_an_explicit_new_grant():
    credentials = Credentials()
    auth = DelegatedAuthorization(
        google_like_spec(), "client", "secret", "https://example.test/connections/google/callback",
        credentials, DurableAuthorizationStateStore(Store()),
    )
    params = parse_qs(urlsplit(auth.begin()).query)
    assert params["scope"] == [f"openid {READ} {WRITE}"]
    assert SPECS["google"].scopes == ("openid", READ)
    assert params["prompt"] == ["consent"]
    auth.http.close()
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json={
        "access_token": "mock-access", "refresh_token": "mock-refresh",
        "expires_in": 3600, "scope": f"openid {READ}",
    }))) as http:
        auth.http = http
        with pytest.raises(ValueError, match="required provider scopes"):
            auth.complete(code="example", state=params["state"][0])


def test_send_like_only_uses_validated_video_id_and_does_not_persist_credential():
    connections, auth = connected()
    assert can_like(connections, auth)
    assert auth.credentials.reads == 0
    requests = []

    def rate(request):
        requests.append(request)
        assert request.method == "POST"
        assert str(request.url) == (
            f"https://youtube.googleapis.com/youtube/v3/videos/rate?id={VIDEO}&rating=like"
        )
        assert not request.content
        assert request.headers["authorization"] == "Bearer mock-access"
        return httpx.Response(204)

    with httpx.Client(transport=httpx.MockTransport(rate)) as http:
        send_like(connections, auth, VIDEO, http=http)
    assert len(requests) == 1
    assert auth.credentials.reads == 1
    assert "mock-access" not in "\n".join(connections.store.connection.iterdump())


@pytest.mark.parametrize("case", ["disabled", "missing", "disconnected", "read", "write", "absent"])
def test_no_provider_calls_without_configuration_and_both_grants(case):
    connections, auth = connected(
        scopes={"read": (READ,), "write": (WRITE,)}.get(case, ("openid", READ, WRITE)),
        status=ConnectionStatus.DISCONNECTED if case == "disconnected" else ConnectionStatus.CONNECTED,
    )
    credentials = auth.credentials
    if case == "disabled":
        auth.spec = SPECS["google"]
    elif case == "missing":
        auth = None
    elif case == "absent":
        connections = ConnectionStore(Store())
    assert not can_like(connections, auth)
    with pytest.raises(HTTPException) as error:
        send_like(connections, auth, VIDEO, http=object())
    assert error.value.status_code in {409, 503}
    assert credentials.reads == 0


def test_invalid_id_and_expired_credential_never_reach_youtube():
    connections, auth = connected()
    with pytest.raises(HTTPException) as error:
        send_like(connections, auth, "abc/defghij", http=object())
    assert error.value.status_code == 422
    assert auth.credentials.reads == 0
    auth.credentials.expiry = datetime.now(UTC) - timedelta(seconds=1)
    with pytest.raises(HTTPException) as error:
        send_like(connections, auth, VIDEO, http=object())
    assert error.value.status_code == 409
    assert "Refresh" in error.value.detail


def test_secret_store_errors_are_sanitized(monkeypatch):
    connections, auth = connected()

    def unavailable(ref):
        raise RuntimeError(f"Provider details: {ref}")

    monkeypatch.setattr(auth.credentials, "get", unavailable)
    with pytest.raises(HTTPException) as error:
        send_like(connections, auth, VIDEO, http=object())
    assert error.value.status_code == 503
    assert "memory://" not in str(error.value)


@pytest.mark.parametrize("status", [200, 307, 403, 503, None])
def test_provider_failures_never_leak_credentials_or_follow_redirects(status):
    connections, auth = connected()
    requests = []

    def rate(request):
        requests.append(request)
        if status is None:
            raise httpx.ReadTimeout("mock-access")
        return httpx.Response(status, text="mock-access", headers={"location": "https://other.test"})

    with (
        httpx.Client(transport=httpx.MockTransport(rate), follow_redirects=True) as http,
        pytest.raises(HTTPException) as error,
    ):
        send_like(connections, auth, VIDEO, http=http)
    assert len(requests) == 1
    assert error.value.status_code == 502
    assert "mock-access" not in str(error.value)


@pytest.mark.parametrize("status", [204, 503])
def test_feed_only_sends_explicit_positive_votes_on_seen_items(tmp_path, status):
    calls = []

    def rate(request):
        calls.append(request.url.params["id"])
        return httpx.Response(status)

    settings = ApplicationSettings(
        database=str(tmp_path / "test.db"), archive_dir=str(tmp_path / "archives"),
        owner_object_id="owner", google_client_id="client", google_client_secret="secret",
        google_redirect_uri="https://example.test/connections/google/callback", youtube_likes=True,
    )
    with httpx.Client(transport=httpx.MockTransport(rate)) as http:
        app = create_private_app(settings, credentials=Credentials(), youtube_http=http)
        connected(store=app.state.store)
        client = TestClient(app, headers={"x-ms-client-principal-id": "owner"})
        assert client.post("/feed/link", json={"url": f"https://youtu.be/{VIDEO}"}).is_success
        run = client.post("/feed/run", json={}).json()
        assert run["youtube_likes"]
        candidate = run["items"][0]["id"]
        seen = client.post("/feed/seen", json={"run_id": run["run_id"], "candidate_id": candidate})
        payload = {"candidate_id": candidate, "impression_id": seen.json()["id"], "rating": 1}
        assert not client.post("/feed/rating", json=payload).json()["sent"]
        payload["send_to_youtube"] = True
        assert client.post("/feed/rating", json={**payload, "rating": -1}).status_code == 422
        forged = {**payload, "impression_id": "never-seen"}
        assert client.post("/feed/rating", json=forged).status_code == 409
        assert not calls
        result = client.post("/feed/rating", json=payload)
        assert result.json()["sent"] is (status == 204)
        assert calls == [VIDEO]
        assert app.state.store.feed_ratings()[candidate] == 1
