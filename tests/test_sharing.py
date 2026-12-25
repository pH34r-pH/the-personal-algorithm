"""Public links expose only the owner's explicit publication, independent of the feed."""

from contextlib import closing, contextmanager
from html import escape

import pytest
from fastapi.testclient import TestClient

from personal_algorithm.application import ApplicationSettings, create_private_app

OWNER = {"x-ms-client-principal-id": "fixture-owner", "content-type": "application/json"}
URL = "https://example.org/story?section=art&edition=2"


@pytest.fixture
def settings(tmp_path):
    return ApplicationSettings(
        database=str(tmp_path / "state.sqlite3"),
        archive_dir=str(tmp_path / "archives"),
        owner_object_id="fixture-owner",
    )


@contextmanager
def _open_client(settings):
    app = create_private_app(settings)
    with closing(app.state.store.connection), TestClient(app) as client:
        yield client


@pytest.fixture
def client(settings):
    with _open_client(settings) as client:
        yield client


def _publish(client, **fields):
    response = client.post("/shares", json={"url": URL, **fields}, headers=OWNER)
    assert response.status_code == 201
    share = response.json()
    assert share["path"] == f"/s/{share['slug']}"
    return share


def _pin(client, share, slot):
    return client.put(f"/shares/{share['slug']}/pin", json={"slot": slot}, headers=OWNER)


def test_only_owner_can_manage_real_shares_and_cross_site_writes_are_blocked(client):
    share = _publish(client, title="Original")
    path = f"/shares/{share['slug']}"
    original = client.get("/shares", headers=OWNER).json()
    for headers, expected in (
        ({}, 401),
        ({"x-ms-client-principal-id": "someone-else"}, 403),
        ({**OWNER, "sec-fetch-site": "cross-site"}, 403),
    ):
        if "sec-fetch-site" not in headers:
            assert client.get("/shares", headers=headers).status_code == expected
        for method, target, body in (
            ("POST", "/shares", {"url": URL, "title": "Unapproved"}),
            ("PUT", "/shares/profile", {"name": "Unapproved"}),
            ("PUT", f"{path}/pin", {"slot": 1}),
            ("DELETE", path, {}),
        ):
            assert client.request(method, target, json=body, headers=headers).status_code == expected
    form = client.post("/shares", headers={"x-ms-client-principal-id": "fixture-owner"},
                       data={"url": URL})
    assert form.status_code == 403
    assert client.get("/shares", headers=OWNER).json() == original


def test_unlisted_shortlink_is_a_public_snapshot_without_private_feed_data(client):
    private = {"url": URL, "title": "Draft title", "summary": "Personal reading notes"}
    assert client.post("/feed/link", json=private, headers=OWNER).is_success
    card = client.post("/feed/run", headers=OWNER).json()["items"][0]
    assert card["summary"] == private["summary"]
    assert client.get("/shares", headers=OWNER).json()["shares"] == []
    share = _publish(client, title="Read this", note="An introduction")
    assert _publish(client, title="Read this", note="An introduction") == share
    other = _publish(client, title="Different version", note="A separate note")
    assert other != share
    private["title"] = "Revised draft"
    assert client.post("/feed/link", json=private, headers=OWNER).is_success

    landing = client.get("/").text
    assert share["path"] not in landing and "Read this" not in landing
    response = client.get(share["path"], follow_redirects=False)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert '<meta property="og:title" content="Read this">' in response.text
    assert '<meta property="og:description" content="An introduction">' in response.text
    assert f'href="{escape(URL)}"' in response.text
    for value in (card["id"], card["title"], card["summary"], private["title"],
                  other["path"], "A separate note", "source_affinity"):
        assert value not in response.text and value not in landing


def test_pin_order_move_replace_and_unpin_preserve_shortlinks(client):
    first = _publish(client, title="First", slot=8)
    second = _publish(client, title="Second", slot=1)
    landing = client.get("/").text
    assert landing.index(second["path"]) < landing.index(first["path"])
    assert _pin(client, first, 3).status_code == 200
    assert _pin(client, second, 3).status_code == 200
    # A failed replacement must not clear the current occupant.
    assert _pin(client, {"slug": "missing"}, 3).status_code == 404
    managed = client.get("/shares", headers=OWNER).json()["shares"]
    assert {row["slug"]: row["slot"] for row in managed} == {
        first["slug"]: None, second["slug"]: 3,
    }
    assert first["path"] not in client.get("/").text
    assert client.get(first["path"]).status_code == 200
    assert _pin(client, second, None).status_code == 200
    assert second["path"] not in client.get("/").text
    assert client.get(second["path"]).status_code == 200


def test_pins_and_revocations_survive_restart(settings):
    with _open_client(settings) as client:
        first = _publish(client, title="First", slot=8)
        second = _publish(client, title="Second", slot=1)
        assert client.delete(f"/shares/{second['slug']}", headers=OWNER).status_code == 204
    with _open_client(settings) as restarted:
        assert first["path"] in restarted.get("/").text
        assert restarted.get(second["path"]).status_code == 404
        assert restarted.delete(f"/shares/{first['slug']}", headers=OWNER).status_code == 204
        assert first["path"] not in restarted.get("/").text
        assert restarted.get(first["path"]).status_code == 404
        assert restarted.get("/shares", headers=OWNER).json()["shares"] == []
        # Publishing the same snapshot later must not revive the revoked URL.
        assert _publish(restarted, title="First")["path"] != first["path"]
        assert restarted.get(first["path"]).status_code == 404


def test_themed_home_and_share_escape_owner_controlled_html(client):
    profile = {"name": 'A & B "picks"', "bio": "<b>Just in</b>", "theme": "ocean"}
    assert client.put("/shares/profile", json=profile, headers=OWNER).json() == profile
    title = "<script>alert(1)</script>"
    note = '"><img src=x onerror=alert(2)>'
    share = _publish(client, title=title, note=note, slot=1)
    home = client.get("/").text
    preview = client.get(share["path"]).text
    for page in (home, preview):
        assert '<body class="ocean">' in page
        assert escape(profile["name"]) in page
        assert escape(title) in page
        assert title not in page and note not in page
    assert escape(profile["bio"]) in home
    assert f'property="og:description" content="{escape(note)}"' in preview
    assert f'property="og:site_name" content="{escape(profile["name"])}"' in preview


def test_rejected_destinations_slots_and_profile_changes_do_not_persist(client):
    for url in ("javascript:alert(1)", "//example.org", "https://user:pass@example.org",
                "https://example.org/?access_token=synthetic", "https://example.org/\n"):
        assert client.post("/shares", json={"url": url}, headers=OWNER).status_code == 422
    share = _publish(client, slot=8)
    before = client.get("/shares", headers=OWNER).json()
    assert before["shares"] == [{"slug": share["slug"], "slot": 8, "url": URL,
                                 "title": "example.org/story", "note": ""}]
    for slot in (0, 9, 1.5, True, "3"):
        payload = {"url": URL, "slot": slot}
        assert client.post("/shares", json=payload, headers=OWNER).status_code == 422
        assert _pin(client, share, slot).status_code == 422
    for field, size in (("title", 301), ("note", 1001)):
        payload = {"url": URL, field: "x" * size}
        assert client.post("/shares", json=payload, headers=OWNER).status_code == 422
    for profile in ({"name": "   "}, {"theme": 'red" onclick="alert(1)'}, {"bio": "x" * 201}):
        assert client.put("/shares/profile", json=profile, headers=OWNER).status_code == 422
    assert client.get("/shares", headers=OWNER).json() == before


def test_video_previews_use_known_player_hosts_and_keep_original_links(client):
    for url, player in (
        ("https://youtu.be/abcdef01234", "https://www.youtube-nocookie.com/embed/abcdef01234"),
        ("https://www.tiktok.com/@artist/video/123456789012345",
         "https://www.tiktok.com/player/v1/123456789012345"),
        ("https://youtube.com.example.org/watch?v=abcdef01234", None),
    ):
        share = _publish(client, url=url)
        page = client.get(share["path"]).text
        assert f'href="{url}"' in page
        assert "<iframe" not in page
        if player:
            assert f'data-player="{player}' in page
        else:
            assert 'data-player="' not in page
        if "youtu.be/" in url:
            assert 'property="og:image" content="https://i.ytimg.com/vi/abcdef01234/' in page
