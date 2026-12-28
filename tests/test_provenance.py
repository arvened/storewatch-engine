"""Data provenance (26.12.2026): one row per store with robots.txt state and reading method."""

import csv
import gzip
import hashlib
import io
import os
import sys
import tempfile
import unittest
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from fake_shop import FakeShop, product  # noqa: E402

from storewatch import cli  # noqa: E402
from storewatch import provenance  # noqa: E402
from storewatch.engine import run_cycle  # noqa: E402
from storewatch.fetcher import HttpResponse, ShopifyFetcher  # noqa: E402
from storewatch.http import USER_AGENT  # noqa: E402
from storewatch.report import StoreReport, to_json  # noqa: E402
from storewatch.storage import Storage  # noqa: E402

NO_SLEEP = lambda s: None  # noqa: E731
ROBOTS = "User-agent: *\nDisallow: /admin\nCrawl-delay: 3\n"


def catalog():
    return [product(1, "Runner", [(11, "40", "100.00", None, True)])]


def read_rows(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return list(csv.DictReader(f))


class TestProvenance(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Storage(os.path.join(self.tmp.name, "t.db"))
        env = mock.patch.dict(os.environ, {"STOREWATCH_ROBOTS_RETRY_WAIT": "0"})   # no real 2-min pause
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def _run(self, shops):
        for host in shops:
            self.db.add_store("https://" + host, host)

        def router(url, headers, timeout):
            return shops[url.split("/")[2]](url, headers, timeout)

        return run_cycle(self.db, ShopifyFetcher(http_get=router, sleep=NO_SLEEP, delay=0))

    def test_found_absent_and_refused(self):
        def unreadable(url, headers, timeout):
            if url.endswith("/robots.txt"):
                return HttpResponse(503, "busy")
            return FakeShop(catalog())(url, headers, timeout)

        reports = self._run({
            "a.test": FakeShop(catalog(), robots=ROBOTS),
            "b.test": FakeShop(catalog(), robots=None),                                  # 404
            "c.test": FakeShop(catalog(), robots="User-agent: *\nDisallow: /products.json\n"),
            "d.test": unreadable,
        })
        rows = {r["store_url"]: r for r in provenance.rows(reports)}

        a = rows["https://a.test"]
        self.assertEqual((a["result"], a["method"], a["robots"], a["robots_http"]), ("ok", "shopify", "found", 200))
        self.assertEqual(a["robots_sha256"], hashlib.sha256(ROBOTS.encode()).hexdigest())
        self.assertEqual((a["crawl_delay_asked"], a["crawl_delay"]), (3.0, 3.0))
        self.assertEqual(a["pages_refused_by_robots"], 0)
        self.assertEqual(a["user_agent"], USER_AGENT)

        b = rows["https://b.test"]
        self.assertEqual((b["robots"], b["robots_http"], b["robots_sha256"]), ("absent", 404, ""))

        c = rows["https://c.test"]
        self.assertEqual(c["result"], "error")              # nothing read: robots.txt said no
        self.assertGreaterEqual(c["pages_refused_by_robots"], 1)
        self.assertEqual(c["robots"], "found")

        d = rows["https://d.test"]                           # 5xx robots.txt is recorded as such
        self.assertEqual((d["robots"], d["robots_http"]), ("http 503", 503))

    def test_write_gzip_and_json_unchanged(self):
        reports = self._run({"a.test": FakeShop(catalog(), robots=ROBOTS)})
        path = os.path.join(self.tmp.name, "prov", "x", "2026-12-26.csv.gz")
        self.assertEqual(provenance.write(path, reports), 1)
        rows = read_rows(path)
        self.assertEqual(list(rows[0].keys()), provenance.COLUMNS)
        self.assertEqual(rows[0]["robots"], "found")
        self.assertFalse(os.path.exists(path + ".tmp"))
        self.assertNotIn("provenance", to_json(reports))     # latest.json format stays as it was

    def test_long_crawl_delay_is_recorded_as_asked(self):
        reports = self._run({"slow.test": FakeShop(catalog(), robots="User-agent: *\nCrawl-delay: 30\n")})
        row = provenance.rows(reports)[0]
        self.assertEqual((row["crawl_delay_asked"], row["crawl_delay"]), (30.0, 30.0))   # strict: kept in full

    def test_skipped_store(self):
        r = StoreReport("https://s.test", "s", "2026-12-26T02:00:00+00:00", {}, None,
                        error="пропущен: лимит времени запуска", platform="shopify")
        row = provenance.rows([r])[0]
        self.assertEqual((row["result"], row["robots"]), ("skipped", ""))

    def test_cli_flag(self):
        os.environ["STOREWATCH_DB"] = os.path.join(self.tmp.name, "cli.db")
        try:
            path = os.path.join(self.tmp.name, "p.csv.gz")
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(["add", "https://a.test"]), 0)
                code = cli.main(["run", "--provenance", path],
                                fetcher=ShopifyFetcher(http_get=FakeShop(catalog(), robots=ROBOTS), sleep=NO_SLEEP))
            self.assertEqual(code, 0)
            self.assertEqual(read_rows(path)[0]["store_url"], "https://a.test")
        finally:
            del os.environ["STOREWATCH_DB"]

    def test_cli_write_failure_does_not_fail_run(self):
        os.environ["STOREWATCH_DB"] = os.path.join(self.tmp.name, "cli2.db")
        try:
            bad = os.path.join(self.tmp.name, "file")
            open(bad, "w").close()                           # a file where a folder is needed
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                cli.main(["add", "https://a.test"])
                code = cli.main(["run", "--provenance", os.path.join(bad, "p.csv.gz")],
                                fetcher=ShopifyFetcher(http_get=FakeShop(catalog()), sleep=NO_SLEEP))
            self.assertEqual(code, 0)
            self.assertIn("provenance not written", err.getvalue())
        finally:
            del os.environ["STOREWATCH_DB"]


if __name__ == "__main__":
    unittest.main()
