"""Brand report: fair price gaps (decision 24.12.2026)."""
import csv, io, os, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import brand_report as R
import brandmatch as B


def row(shop, cc, price, title="Acme Rose Noir Eau de Parfum 100 ml", comp=0, gtin=""):
    s, n, t = B.parse(title, "acme")
    return ("acme", f"https://{shop}", cc, gtin, s, n, t, float(price), comp, title[:90])


class Gaps(unittest.TestCase):
    def test_plain_gap(self):
        gs, odd = R.gaps([row("a.it", "IT", 100), row("b.de", "DE", 120)])
        self.assertEqual((len(gs), round(gs[0]["gap_pct"]), odd), (1, 20, []))

    def test_tester_is_not_compared_with_regular(self):
        t = "Acme Rose Noir Eau de Parfum 100 ml "
        for mark in ("Tester", "BEZ OPAKOWANIA", "bez pudełka", "senza scatola", "БЕЗ ОПАКОВКА"):
            gs, _ = R.gaps([row("a.it", "IT", 60, t + mark), row("b.de", "DE", 100), row("c.fr", "FR", 105)])
            self.assertEqual([round(g["gap_pct"]) for g in gs], [5], mark)

    def test_boxed_in_italian_is_regular(self):
        self.assertEqual(R.kind(row("a.it", "IT", 90, "Acme Rose Noir 100 ml Scatolato")), "regular")

    def test_samples_are_left_out(self):
        t = "Acme Rose Noir Eau de Parfum 3 ml"
        self.assertEqual(R.gaps([row("a.it", "IT", 13, t), row("b.de", "DE", 25, t)]), ([], []))

    def test_unusual_price_is_listed_not_counted(self):
        gs, odd = R.gaps([row("a.it", "IT", 40), row("b.de", "DE", 100), row("c.fr", "FR", 110), row("d.es", "ES", 105)])
        self.assertEqual(round(gs[0]["gap_pct"]), 10)
        self.assertEqual([o[0][7] for o in odd], [40])
        self.assertNotIn(40, [r[7] for r in gs[0]["rows"]])

    def test_two_shops_too_far_apart(self):
        gs, odd = R.gaps([row("a.it", "IT", 40), row("b.de", "DE", 100)])
        self.assertEqual((gs, len(odd)), ([], 2))


class Euro(unittest.TestCase):
    TITLES = [f"Acme {w} Eau de Parfum 100 ml" for w in ("Rose", "Oud", "Vanilla", "Musk")]

    def rows(self, ro):
        return [r for t in self.TITLES for r in (row("a.it", "IT", 300, t), row("b.de", "DE", 310, t),
                                                row("c.ro", "RO", ro, t, comp=ro * 1.1))]

    def test_shop_showing_euros_is_not_converted_twice(self):
        with mock.patch.dict(R.P.RATES, {"RON": 5.0}):
            got = [r for r in R.fix_euro(self.rows(61)) if r[2] == "RO"]
        self.assertEqual({round(r[7]) for r in got}, {305})
        self.assertEqual({round(r[8], 1) for r in got}, {335.5})

    def test_really_cheaper_shop_is_untouched(self):
        with mock.patch.dict(R.P.RATES, {"RON": 5.0}):
            self.assertEqual({r[7] for r in R.fix_euro(self.rows(210)) if r[2] == "RO"}, {210})


class Build(unittest.TestCase):
    def test_report_and_table(self):
        rows = [row("a.it", "IT", 40), row("b.de", "DE", 100), row("c.fr", "FR", 110), row("d.es", "ES", 105),
                row("a.it", "IT", 70, "Acme Rose Noir Eau de Parfum 100 ml tester")]
        with mock.patch.object(R.P, "load", return_value=rows):
            page, table, summ = R.build("Acme", [], day="2026-12-24")
            self.assertIn("Unusual prices", page)
            self.assertEqual((summ["products_compared"], summ["unusual"]), (1, 1))
            offs = list(csv.DictReader(io.StringIO(table)))
            self.assertEqual(sorted({o["type"] for o in offs}), ["regular", "tester"])
            with tempfile.TemporaryDirectory() as d:       # an older table without the new column still compares
                p = os.path.join(d, "prev.csv")
                with open(p, "w", newline="", encoding="utf-8") as f:
                    w = csv.DictWriter(f, [k for k in offs[0] if k != "type"], extrasaction="ignore")
                    w.writeheader(); w.writerows(offs)
                self.assertIn("Prices up: 0", R.build("Acme", [], prev=p, day="2026-12-31")[0])

    def test_unknown_brand(self):
        with mock.patch.object(R.P, "load", return_value=[]):
            self.assertEqual(R.build("Nobody", [])[2]["offers"], 0)

    def test_internal_prefix_is_not_shown(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.db")
            c = sqlite3.connect(p)
            c.executescript("""create table stores(url, active, market);
                create table snapshots(id, store_url, status, taken_at);
                create table variants(snapshot_id, product_title, variant_title, vendor, price, compare_at_price, available, gtin);
                insert into stores values('https://a.de', 1, 'pet-de');
                insert into snapshots values(1, 'https://a.de', 'ok', '2026-12-24');
                insert into variants values(1, 'ProductGroup 1000014421 Rinti Kennerfleisch 800 g', '', 'Rinti', 3.5, 0, 1, '');""")
            c.commit(); c.close()
            self.assertEqual(R.P.load([p + ":pet-de"])[0][9], "Rinti Kennerfleisch 800 g")


if __name__ == "__main__":
    unittest.main()
