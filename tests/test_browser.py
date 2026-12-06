"""Browser reader: used last, only when enabled; robots.txt still honoured."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from storewatch.fetcher import CatalogFetcher, FetchError  # noqa: E402
from storewatch.platforms import browser  # noqa: E402
from test_platforms import JSONLD_PAGE, NO_SLEEP, FakeSite  # noqa: E402

SHELL = '<html><body><div id="app"></div><script src="/app.js"></script></body></html>'


def js_shop(robots="User-agent: *\nDisallow: /admin\n"):
    """Plain HTTP sees empty shells; after scripts run the pages hold links and products."""
    plain = FakeSite({"/": (200, SHELL), "/kategorie": (200, SHELL), "/produkt/a": (200, SHELL)}, robots=robots)
    rendered = {"https://shop.de": '<a href="/kategorie">k</a>',
                "https://shop.de/kategorie": '<a href="/produkt/a">a</a>',
                "https://shop.de/produkt/a": JSONLD_PAGE}
    opened = []

    def fake_render(plain_get):
        def get(url, headers, timeout):
            if "text/html" not in headers.get("Accept", ""):
                return plain_get(url, headers, timeout)
            opened.append(url)
            from storewatch.http import HttpResponse
            key = url.rstrip("/")
            return HttpResponse(200, rendered.get(key, SHELL)) if key in rendered else HttpResponse(404, "")
        return get
    return plain, fake_render, opened


class BrowserReader(unittest.TestCase):
    def test_off_by_default(self):
        plain, fake_render, opened = js_shop()
        with mock.patch.object(browser, "enabled", return_value=False), \
                mock.patch.object(browser, "render_get", fake_render):
            with self.assertRaises(FetchError):
                CatalogFetcher(http_get=plain, sleep=NO_SLEEP, delay=0).fetch("shop.de")
        self.assertEqual(opened, [])

    def test_reads_script_built_pages(self):
        plain, fake_render, opened = js_shop()
        with mock.patch.object(browser, "enabled", return_value=True), \
                mock.patch.object(browser, "render_get", fake_render):
            platform, vs = CatalogFetcher(http_get=plain, sleep=NO_SLEEP, delay=0).fetch("shop.de")
        self.assertEqual(platform, "browser")
        self.assertEqual(len(vs), 1)

    def test_remembered_platform_goes_straight_to_browser(self):
        plain, fake_render, opened = js_shop()
        with mock.patch.object(browser, "enabled", return_value=True), \
                mock.patch.object(browser, "render_get", fake_render):
            platform, vs = CatalogFetcher(http_get=plain, sleep=NO_SLEEP, delay=0).fetch("shop.de", platform="browser")
        self.assertEqual(platform, "browser")
        self.assertFalse(any("/products.json" in c or "wp-json" in c for c in plain.calls))

    def test_robots_still_honoured(self):
        plain, fake_render, opened = js_shop(robots="User-agent: *\nDisallow: /produkt/\n")
        with mock.patch.object(browser, "enabled", return_value=True), \
                mock.patch.object(browser, "render_get", fake_render):
            with self.assertRaises(FetchError):
                CatalogFetcher(http_get=plain, sleep=NO_SLEEP, delay=0).fetch("shop.de")
        self.assertFalse(any("/produkt/" in u for u in opened))

    def test_page_cap(self):
        with mock.patch.dict(os.environ, {"STOREWATCH_BROWSER_PAGES": "2"}):
            plain, fake_render, opened = js_shop()
            with mock.patch.object(browser, "enabled", return_value=True), \
                    mock.patch.object(browser, "render_get", fake_render):
                with self.assertRaises(FetchError):
                    CatalogFetcher(http_get=plain, sleep=NO_SLEEP, delay=0).fetch("shop.de")
            self.assertLessEqual(len(opened), 2)


if __name__ == "__main__":
    unittest.main()
