import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from personal_algorithm.application import ApplicationSettings, create_private_app
from personal_algorithm.connections import ConnectionStore
from personal_algorithm.delegated_auth import SPECS, YOUTUBE_READ_SCOPE
from personal_algorithm.providers import Connection, ConnectionStatus
from personal_algorithm.youtube_discovery import can_read, parse_subscriptions

CHANNEL = "UCabcdefghijklmnopqrstuv"
OTHER = "UC" + "z" * 22
HEADER = "Channel Id,Channel Url,Channel Title\r\n"
ROW = f'{CHANNEL},https://www.youtube.com/channel/{CHANNEL},"Science, explained"\r\n'
CHOICE = {"channel_id": CHANNEL, "title": "Science, explained"}
OWNER = {"x-ms-client-principal-id": "owner"}


class Credentials:
    reads = 0

    def get(self, ref):
        assert ref == "memory://google"
        self.reads += 1
        return json.dumps(
            {
                "access_token": "mock-token",
                "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            }
        )


def _settings(tmp_path, **kwargs):
    return ApplicationSettings(
        database=str(tmp_path / "test.db"),
        owner_object_id="owner",
        archive_dir=str(tmp_path / "archives"),
        **kwargs,
    )


def _connected_app(tmp_path, http, credentials, scopes=("openid", YOUTUBE_READ_SCOPE)):
    settings = _settings(
        tmp_path,
        google_client_id="client",
        google_client_secret="secret",
        google_redirect_uri="https://example.test/connections/google/callback",
    )
    app = create_private_app(settings, credentials=credentials, youtube_http=http)
    ConnectionStore(app.state.store).put(
        Connection(
            provider_id="google",
            account_label="Google",
            status=ConnectionStatus.CONNECTED,
            granted_scopes=scopes,
            connected_at=datetime.now(UTC),
            credential_ref="memory://google",
        )
    )
    return app


def test_choices_only_load_one_private_read_only_page_and_do_not_persist(tmp_path):
    requests = []

    def respond(request):
        requests.append(request)
        assert request.method == "GET"
        assert request.url.host == "www.googleapis.com"
        assert request.url.path == "/youtube/v3/subscriptions"
        assert request.headers["authorization"] == "Bearer mock-token"
        params = request.url.params
        assert params["mine"] == "true" and params["part"] == "snippet"
        assert params["maxResults"] == "50"
        if "pageToken" in params:
            assert params["pageToken"] == "Next_-=="
            return httpx.Response(200, json={"items": []})
        item = {"snippet": {"resourceId": {"channelId": CHANNEL}, "title": CHOICE["title"]}}
        return httpx.Response(200, json={"items": [item, item], "nextPageToken": "Next_-=="})

    credentials = Credentials()
    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        app = _connected_app(tmp_path, http, credentials)
        client = TestClient(app)
        store = app.state.store
        auth = SimpleNamespace(spec=SPECS["google"], credentials=credentials)
        assert can_read(ConnectionStore(store), auth)
        assert client.get("/youtube/choices").status_code == 401
        assert (
            client.get("/youtube/choices", params={"cursor": "a\nb"}, headers=OWNER).status_code
            == 422
        )
        assert credentials.reads == 0
        first = client.get("/youtube/choices?cursor=", headers=OWNER)
        assert first.headers["cache-control"] == "no-store"
        assert first.json() == {"subscriptions": [CHOICE], "cursor": "Next_-=="}
        assert len(requests) == 1
        second = client.get(
            "/youtube/choices", headers=OWNER, params={"cursor": first.json()["cursor"]}
        )
        assert second.json() == {"subscriptions": [], "cursor": None}
        assert len(requests) == 2
        dump = "\n".join(store.connection.iterdump())
        assert CHANNEL not in dump and "mock-token" not in dump


def test_missing_grant_prevents_google_access(tmp_path):
    credentials = Credentials()
    app = _connected_app(tmp_path, object(), credentials, scopes=("openid",))
    auth = SimpleNamespace(spec=SPECS["google"], credentials=credentials)
    assert not can_read(ConnectionStore(app.state.store), auth)
    assert TestClient(app).get("/youtube/choices", headers=OWNER).status_code == 409
    assert not credentials.reads


@pytest.mark.parametrize(
    "body",
    [
        None,
        {"items": "mock-token"},
        {"items": [], "nextPageToken": []},
        {"items": [{"snippet": {"resourceId": {"channelId": "UCbad"}, "title": "mock-token"}}]},
    ],
)
def test_provider_errors_and_redirects_are_private(tmp_path, body):
    calls = []

    def respond(request):
        calls.append(request)
        if body is None:
            return httpx.Response(307, headers={"Location": "https://other.test"})
        return httpx.Response(200, json=body)

    with httpx.Client(transport=httpx.MockTransport(respond), follow_redirects=True) as http:
        app = _connected_app(tmp_path, http, Credentials())
        response = TestClient(app).get("/youtube/choices", headers=OWNER)
        assert response.status_code == 502
        assert len(calls) == 1 and "mock-token" not in response.text


def test_takeout_csv_preserves_first_occurrence_and_handles_quoted_titles_and_bom():
    more = f"{OTHER},http://youtube.com/channel/{OTHER},Math\n"
    assert parse_subscriptions("\ufeff" + HEADER + ROW + ROW.replace("Science", "Tech") + more) == [
        CHOICE,
        {"channel_id": OTHER, "title": "Math"},
    ]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "wrong header\n" + ROW,
        HEADER + ROW.replace(CHANNEL, "UCshort"),
        HEADER + ROW.replace(CHANNEL, OTHER, 1),
        HEADER + ROW.replace("youtube.com", "example.com"),
        HEADER + ROW + 'a,b,"unclosed',
    ],
    ids=["empty", "header", "short-id", "mismatch", "domain", "quoted"],
)
def test_takeout_csv_rejects_invalid_inputs(text):
    with pytest.raises(ValueError):
        parse_subscriptions(text)


def test_takeout_limits_apply_before_deduplication_and_count_encoded_bytes():
    with pytest.raises(ValueError, match="10,000"):
        parse_subscriptions(HEADER + ROW * 10_001)
    with pytest.raises(ValueError, match="2 MiB"):
        parse_subscriptions(HEADER + "\u00e9" * (1024 * 1024))


def test_offline_preview_requires_owner_and_same_origin_json_but_no_google(tmp_path):
    app = create_private_app(_settings(tmp_path), youtube_http=object())
    client = TestClient(app)
    body = {"text": HEADER + ROW}
    assert client.post("/youtube/choices", json=body).status_code == 401
    client.headers.update(OWNER)
    cross_origin = client.post(
        "/youtube/choices", json=body, headers={"Sec-Fetch-Site": "cross-site"}
    )
    assert cross_origin.status_code == 403
    bad = client.post("/youtube/choices", json={"text": "private malformed data"})
    assert bad.status_code == 422 and "private malformed data" not in bad.text
    response = client.post("/youtube/choices", json=body)
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"subscriptions": [CHOICE], "cursor": None}
    assert CHANNEL not in "\n".join(app.state.store.connection.iterdump())
