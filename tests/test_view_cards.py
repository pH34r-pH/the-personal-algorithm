"""Synthetic rendered home feeds. All browser requests stay inside the test."""

from pathlib import Path

import pytest

from personal_algorithm.sources.social import direct_post

playwright = pytest.importorskip("playwright.sync_api")
SCRIPT = Path(__file__).resolve().parents[1] / "edge" / "view-cards.js"
YOUTUBE = "https://www.youtube.com/"
TIKTOK = "https://www.tiktok.com/"
INSTAGRAM = "https://www.instagram.com/"
X = "https://x.com/home"


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as pw:
        if not Path(pw.chromium.executable_path).exists():
            pytest.skip("Install Chromium with playwright install chromium")
        chromium = pw.chromium.launch()
        yield chromium
        chromium.close()


@pytest.fixture
def read(browser):
    context = browser.new_context(service_workers="block")
    page = context.new_page()
    script = SCRIPT.read_text(encoding="utf-8")

    def measure(source, url, html):
        calls = []

        def serve(route):
            calls.append(route.request.url)
            # First request is the synthetic document. Disallow all other traffic.
            if len(calls) > 1:
                return route.abort()
            route.fulfill(content_type="text/html", body="<meta charset=utf-8>" + html)

        page.route("**/*", serve)
        page.goto(url)
        before = page.content()
        data = page.evaluate("source => (" + script + ")(source)", source)
        assert page.content() == before
        assert page.url == url
        assert calls == [url]
        for post in data["items"]:
            assert direct_post(post["url"])[1] == post["url"]
        return data

    yield measure
    context.close()


@pytest.mark.parametrize(("source", "url", "card", "post", "title", "author"), [
    ("youtube", YOUTUBE, """
        <ytd-rich-item-renderer><yt-lockup-view-model>
          <a href="/watch?v=12345678901&list=drop">Play</a>
          <h3><a href="/watch?v=12345678901">A night in the observatory</a></h3>
          <a href="/@scientist">Sky Lab</a>
        </yt-lockup-view-model></ytd-rich-item-renderer>
    """, YOUTUBE + "watch?v=12345678901", "A night in the observatory", "Sky Lab"),
    ("tiktok", TIKTOK + "foryou", """
        <article data-e2e="recommend-list-item-container">
          <a href="/@comic/video/10000000001?ref=drop">Clip</a>
          <div data-e2e="video-desc">A comedy <span>special</span></div>
          <div data-e2e="comment-level-1">Unrelated comment</div>
        </article>
    """, TIKTOK + "@comic/video/10000000001", "A comedy special", "@comic"),
    ("instagram", INSTAGRAM, """
        <article><header><a href="/stars/">stars</a></header>
          <a href="/stars/reels/clip_1/?igsh=drop"><time>Monday</time></a>
          <h1>Stargazing</h1>
          <ul><li><a href="/p/comment/">Unrelated comment</a></li></ul>
        </article>
    """, INSTAGRAM + "reel/clip_1/", "Stargazing", "@stars"),
    ("twitter", X, """
        <article data-testid="tweet">
          <a href="/science/status/42?s=20"><time>Monday</time></a>
          <div data-testid="tweetText">Review <span hidden>secret</span>of the week</div>
          <article data-testid="tweet"><a href="/other/status/1">Quoted post</a></article>
        </article>
    """, "https://x.com/science/status/42", "Review of the week", "@science"),
])
def test_read_home_feed_from_visible_card_only(read, source, url, card, post, title, author):
    assert read(source, url, "<main>" + card + "</main>") == {
        "state":"ready", "items":[{"url":post, "title":title, "author":author}],
    }


@pytest.mark.parametrize(("source", "url"), [
    ("youtube", YOUTUBE + "feed/history"), ("youtube", "https://www.youtube.com.invalid/"),
    ("tiktok", TIKTOK + "messages"), ("instagram", INSTAGRAM + "direct/inbox/"),
    ("twitter", "https://x.com/messages"), ("twitter", "http://x.com/home"),
    ("twitter", X + "?view=private"), ("twitter", YOUTUBE), ("unknown", X),
])
def test_non_home_locations_are_unavailable(read, source, url):
    assert read(source, url, "<main><article>Private</article></main>") == {
        "state":"unavailable", "items":[],
    }


@pytest.mark.parametrize(("source", "url", "login"), [
    ("youtube", YOUTUBE, '<ytd-masthead><a href="https://accounts.google.com/">Sign in</a></ytd-masthead>'),
    ("tiktok", TIKTOK, '<button data-e2e="top-login-button">Log in</button>'),
    ("instagram", INSTAGRAM, '<a href="/accounts/login/">Log in</a>'),
    ("twitter", X, '<a data-testid="loginButton" href="/login">Log in</a>'),
])
def test_visible_login_controls_are_not_personalized_results(read, source, url, login):
    assert read(source, url, login + "<main>Public home</main>") == {"state":"sign-in", "items":[]}


def test_excludes_non_feed_content_and_wrong_origins(read):
    ad = '<article><a href="/p/promo/">Promo</a></article>'
    markup = f"""
        {ad}
        <main><aside>{ad}</aside><nav>{ad}</nav><div role="dialog">{ad}</div>
          <div hidden>{ad}</div><div aria-hidden="true">{ad}</div>
          <div style="opacity:0">{ad}</div><div style="display:none">{ad}</div>
          <article><header><span>Sponsored</span></header><a href="/p/ad/">Buy now</a></article>
          <article><a href="//other.example/p/abc/">External address</a></article>
          <article><a href="/direct/inbox/">Direct messages</a></article>
          <article><a href="/share/reel/foo/">Redirect</a></article>
          <article><a href="https://user@www.instagram.com/p/abc/">Unsafe</a></article>
          <article><a href="/p/good/" style="display:none">Hidden</a></article>
          <div data-testid="suggestions">{ad}</div>
        </main>
    """
    assert read("instagram", INSTAGRAM, markup) == {"state":"empty", "items":[]}


def test_no_quoted_links_replies_sidebar_or_unrendered_text(read):
    markup = """
        <div role="main">
          <div data-testid="sidebarColumn"><article><a href="/user/status/1">Sidebar</a></article></div>
          <article><blockquote><a href="/quote/status/2">Quote</a></blockquote></article>
          <article><div data-testid="tweetText"><a href="/other/status/3">Embedded</a></div></article>
          <div data-testid="placementTracking"><article><a href="/ad/status/4">Paid</a></article></div>
          <div role="article">
            <a href="/user/status/5"><time>Today</time></a>
            <div data-testid="tweetText">Visible <span aria-hidden="true">secret</span>
              <span style="opacity:0">hidden</span><span data-testid="comments">reply</span>
              <span>words</span></div>
          </div>
        </div>
    """
    assert read("twitter", X, markup) == {
        "state":"ready",
        "items":[{"url":"https://x.com/user/status/5", "title":"Visible words", "author":"@user"}],
    }


def test_player_without_an_exposed_link_cannot_use_internal_metadata(read):
    markup = """
        <main>
          <article data-e2e="recommend-list-item-container" data-video-id="12345">
            <video controls></video>
            <a href="/@star">Creator</a>
            <script type="application/json">{"url":"https://www.tiktok.com/@star/video/12345"}</script>
          </article>
        </main>
    """
    assert read("tiktok", TIKTOK, markup) == {"state":"empty", "items":[]}


def test_post_order_dedup_and_output_limits(read):
    title = "😀" * 200
    creator = "a" * 150
    cards = "".join(
        f'<ytd-rich-item-renderer><a id="video-title-link" href="/shorts/{i:011}?ref=test">{title}</a>'
        f'<a href="/@creator">{creator}</a></ytd-rich-item-renderer>'
        for i in (2, 1, 2, *range(3, 25))
    )
    result = read("youtube", YOUTUBE, "<main>" + cards + "</main>")
    assert result["state"] == "ready"
    assert [i["url"] for i in result["items"]] == [
        f"{YOUTUBE}watch?v={n:011}" for n in (2, 1, *range(3, 21))
    ]
    for item in result["items"]:
        assert item["title"] and len(item["title"].encode("utf-16-le")) <= 440
        assert item["author"] == creator[:100]
