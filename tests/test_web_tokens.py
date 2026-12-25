"""Every themed page carries the shared tokens inline, because the CSP blocks other sheets."""

from personal_algorithm.feed import feed_page
from personal_algorithm.sharing import WEB, page


def test_pages_inline_register_tokens_ahead_of_the_app_stylesheet():
    tokens = (WEB / "tokens.css").read_text(encoding="utf-8")
    style = (WEB / "style.css").read_text(encoding="utf-8")
    for response in (feed_page(), page("Shared", "<main></main>", theme="ocean")):
        html = response.body.decode()
        assert f"<style>{tokens}{style}</style>" in html
        assert '<html lang="en" data-register="folio" data-theme="light">' in html
        assert "@import" not in html and "<link" not in html
        assert "style-src 'unsafe-inline'" in response.headers["content-security-policy"]
