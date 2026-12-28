"""Strict robots.txt (26.12.2026): 5xx/429/unreachable = not read today; Crawl-delay kept in full."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from fake_shop import FakeShop, product  # noqa: E402

from storewatch.fetcher import CatalogFetcher, FetchError, HttpResponse  # noqa: E402

STRICT = {"STOREWATCH_STRICT_ROBOTS": "1"}


def catalog():
    return [product(1, "Runner", [(11, "40", "100.00", None, True)])]


def robots_answers(status):
    shop = FakeShop(catalog())

    def get(url, headers, timeout):
        if url.endswith("/robots.txt"):
            if status == "down":
                raise OSError("connection refused")
            return HttpResponse(status, "busy")
        return shop(url, headers, timeout)
    get.calls = shop.calls
    return get


class Recorder:
    def __init__(self):
        self.waits = []

    def __call__(self, s):
        self.waits.append(s)


def make(http_get, sleep=lambda s: None):
    return CatalogFetcher(http_get=http_get, sleep=sleep, delay=0)


class TestStrictRobots(unittest.TestCase):
    def test_5xx_and_429_and_unreachable_mean_not_read(self):
        for status in (500, 503, 429, "down"):
            with self.subTest(status=status), mock.patch.dict(os.environ, STRICT):
                get = robots_answers(status)
                calls = []
                wrapped = lambda u, h, t: (calls.append(u), get(u, h, t))[1]  # noqa: E731
                f = make(wrapped)
                with self.assertRaises(FetchError) as cm:
                    f.fetch("shop.test")
                self.assertIn("not read today", str(cm.exception))
                self.assertTrue(all(u.endswith("/robots.txt") for u in calls))   # only robots.txt asked
                self.assertTrue(f.provenance()["not_read_reason"])

    def test_old_mode_unchanged(self):
        with mock.patch.dict(os.environ, {"STOREWATCH_STRICT_ROBOTS": "0"}):
            platform, vs = make(robots_answers(503)).fetch("shop.test")
        self.assertEqual((platform, len(vs)), ("shopify", 1))

    def test_strict_is_the_default(self):
        env = {k: v for k, v in os.environ.items() if k != "STOREWATCH_STRICT_ROBOTS"}
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(FetchError):
                make(robots_answers(503)).fetch("shop.test")

    def test_404_robots_still_allowed(self):
        with mock.patch.dict(os.environ, STRICT):
            platform, vs = make(FakeShop(catalog(), robots=None)).fetch("shop.test")
        self.assertEqual(len(vs), 1)

    def test_crawl_delay_kept_in_full(self):
        many = [product(i, f"P{i}", [(i * 10, "x", "1.00", None, True)]) for i in range(1, 300)]
        rec = Recorder()
        with mock.patch.dict(os.environ, STRICT):
            f = make(FakeShop(many, robots="User-agent: *\nCrawl-delay: 25\n"), sleep=rec)
            f.fetch("shop.test")
        self.assertEqual(f.provenance()["crawl_delay"], 25.0)
        self.assertTrue(rec.waits and max(rec.waits) > 20)                  # no 10 s cap any more

    def test_crawl_delay_over_limit_means_not_read(self):
        with mock.patch.dict(os.environ, STRICT):
            shop = FakeShop(catalog(), robots="User-agent: *\nCrawl-delay: 120\n")
            f = make(shop)
            with self.assertRaises(FetchError):
                f.fetch("shop.test")
        self.assertEqual([u for u in shop.calls if not u.endswith("/robots.txt")], [])
        self.assertIn("120", f.provenance()["not_read_reason"])

    def test_old_mode_cap_stays(self):
        with mock.patch.dict(os.environ, {"STOREWATCH_STRICT_ROBOTS": "0"}):
            f = make(FakeShop(catalog(), robots="User-agent: *\nCrawl-delay: 120\n"))
            f.fetch("shop.test")
        self.assertEqual(f.provenance()["crawl_delay"], 10.0)


if __name__ == "__main__":
    unittest.main()
