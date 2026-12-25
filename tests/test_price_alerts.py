"""Price-drop alerts and the internal empty-shelf draft (24.12.2026)."""
import os, sqlite3, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import price_alerts as A
import stock_watch as S


def offer(price, day, product="Rose 100 ml"):
    return {"k": {"shop": "s.de", "country": "DE", "product": product, "price": price, "eur": price, "day": day, "link": ""}}


def run(*steps):
    state, out = {}, []
    for o in steps:
        got, state = A.detect(state, o)
        out.append([round(d["drop"] * 100) for d in got])
    return out


class Detect(unittest.TestCase):
    def test_first_reading_only_remembers(self):
        self.assertEqual(run(offer(10, "2027-01-01")), [[]])

    def test_exactly_20_percent_is_not_more_than_20(self):
        self.assertEqual(run(offer(100, "2027-01-01"), offer(80, "2027-01-02")), [[], []])
        self.assertEqual(run(offer(100, "2027-01-01"), offer(79.9, "2027-01-02")), [[], [20]])

    def test_drop_in_two_steps_within_a_week(self):
        self.assertEqual(run(offer(100, "2027-01-01"), offer(88, "2027-01-03"), offer(75, "2027-01-05")), [[], [], [25]])

    def test_slow_drift_over_weeks_is_silent(self):
        self.assertEqual(run(offer(100, "2027-01-01"), offer(88, "2027-01-10"), offer(75, "2027-01-19")), [[], [], []])

    def test_same_drop_once_but_a_further_drop_again(self):
        self.assertEqual(run(offer(100, "2027-01-01"), offer(70, "2027-01-02"), offer(70, "2027-01-03"),
                             offer(50, "2027-01-04")), [[], [30], [], [29]])

    def test_shop_not_read_again(self):
        self.assertEqual(run(offer(100, "2027-01-01"), offer(100, "2027-01-01"), offer(70, "2027-01-20")), [[], [], [30]])

    def test_other_product_under_the_same_id(self):
        self.assertEqual(run(offer(100, "2027-01-01"), offer(30, "2027-01-02", "Rose 10 ml")), [[], []])

    def test_renamed_product_of_the_same_size(self):
        o = lambda price, day, name, size: {"k": {**offer(price, day, name + size)["k"], "size": size, "name": name.split()}}
        a = o(100, "2027-01-01", "rose", "50ml")
        self.assertEqual(run(a, {"k": {**a["k"], "price": 70, "eur": 70, "day": "2027-01-02", "product": "Rose Spray 50 ml"}}), [[], [30]])
        self.assertEqual(run(a, o(70, "2027-01-02", "rose noir", "50ml")), [[], []])
        self.assertEqual(run(a, o(70, "2027-01-02", "vanilla cake", "50ml")), [[], []])      # an old id, another product
        self.assertEqual(run(a, o(70, "2027-01-02", "rose", "10ml")), [[], []])

    def test_more_than_half_is_marked(self):
        _, st = A.detect({}, offer(100, "2027-01-01"))
        self.assertTrue(A.detect(st, offer(23, "2027-01-02"))[0][0]["check"])
        self.assertFalse(A.detect(st, offer(60, "2027-01-02"))[0][0]["check"])


class Db(unittest.TestCase):
    def setUp(self):
        self.p = os.path.join(tempfile.mkdtemp(), "x.db")
        self.c = sqlite3.connect(self.p)
        self.c.executescript("""create table stores(url, platform, active, market);
            create table snapshots(id integer primary key, store_url, taken_at, status);
            create table variants(snapshot_id, variant_id, product_title, variant_title, vendor, handle, price,
                                  compare_at_price, available, gtin, tags default '');""")

    def shop(self, url, days, platform="shopify"):
        """days: {day: [(variant, title, vendor, price, in stock)]}"""
        self.c.execute("insert into stores values(?,?,1,'m')", (url, platform))
        for day, items in days.items():
            sid = self.c.execute("insert into snapshots(store_url,taken_at,status) values(?,?,'ok')", (url, day + "T05:00")).lastrowid
            for v, t, b, p, a in items:
                self.c.execute("insert into variants(snapshot_id,variant_id,product_title,variant_title,vendor,handle,price,compare_at_price,available,gtin) values(?,?,?,?,?,?,?,?,?,?)", (sid, v, t, "Default Title", b, f"h{v}", p, None, a, ""))
        self.c.commit()

    def test_read(self):
        self.shop("https://a.de", {"2027-01-01": [(1, "Acme Rose 100 ml", "Acme", 90, 1)],
                                   "2027-01-02": [(1, "Acme Rose 100 ml", "Acme", 80, 1), (2, "Acme Oud 100 ml", "", 70, 1),
                                                  (3, "Acme Musk 100 ml", "Acme", 60, 0), (4, "Acme Rose 2 ml", "Acme", 5, 1),
                                                  (5, "Inspired by Acme", "Dupes", 9, 1)]})
        self.shop("https://b.pl", {"2027-01-02": [(1, "Acme Rose 100 ml", "ACME", 400, 1)]}, "woocommerce")
        with mock.patch.dict(A.P.RATES, {"PLN": 4.0}):
            got = A.read([self.p + ":m"], "Acme")
        self.assertEqual({k: (o["price"], round(o["eur"])) for k, o in got.items()},
                         {"https://a.de|1": (80, 80), "https://a.de|2": (70, 70), "https://b.pl|1": (400, 100)})
        self.assertEqual(got["https://a.de|1"]["link"], "https://a.de/products/h1")
        self.assertEqual(got["https://b.pl|1"]["link"], "https://b.pl")
        self.assertEqual(len(A.read([self.p + ":m"], "Acme", {"DE"})), 2)

    def test_empty_shelves(self):
        t = lambda a, b: [(1, "Acme Rose 100 ml", "Acme", 90, a), (2, "Acme Oud 100 ml", "Acme", 90, b)]
        self.shop("https://a.de", {"2027-01-01": t(1, 1), "2027-01-02": t(0, 1), "2027-01-03": t(0, 1)})     # Rose is empty
        self.shop("https://b.de", {"2027-01-01": t(1, 1), "2027-01-02": t(1, 1), "2027-01-03": t(0, 1)})     # one day only
        self.shop("https://c.de", {"2027-01-02": t(1, 1), "2027-01-03": t(1, 1)})                            # never shows it
        self.shop("https://d.de", {"2027-01-01": t(1, 1), "2027-01-02": t(0, 0), "2027-01-03": t(0, 0)})     # closed shop
        rows, sums = S.watch([self.p + ":m"], "Acme")
        self.assertEqual([(r["shop"], r["product"], r["last_in_stock"]) for r in rows], [("a.de", "Acme Rose 100 ml", "2027-01-01")])
        self.assertEqual((sums["shops_never_out"], sums["shops_mostly_out"], sums["out"], sums["empty"]), (1, 1, 2, 1))


if __name__ == "__main__":
    unittest.main()
