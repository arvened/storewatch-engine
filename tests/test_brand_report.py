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
        with mock.patch.object(R.D, "load", return_value=(rows, {})):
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
        with mock.patch.object(R.D, "load", return_value=([], {})):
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


class Independent(unittest.TestCase):
    """Faults found by the independent check of 24.12.2026."""
    P100 = "Eau de Parfum 100 ml"

    def test_parts_of_a_perfume_line_stay_apart(self):
        t = lambda n: f"Parfums Acme {n} {self.P100}"
        rows = [row("a.it", "IT", 285, t("Delina")), row("b.de", "DE", 330, t("Delina Exclusif")),
                row("c.fr", "FR", 335, "Delina EXKLUSIF Acme 100ml EDP"), row("d.es", "ES", 290, "Acme - Delina La Rosée 100 ml"),
                row("e.nl", "NL", 280, "Delina, Apa de Parfum, Femei - 100ml")]
        got = sorted(sorted(r[7] for r in p) for p in R.D.perfume_parts(rows))
        self.assertEqual(got, [[280, 285], [290], [330, 335]])

    def test_barcode_joins_other_spelling_but_not_exclusif(self):
        g = "3700578500000"
        rows = [row("a.it", "IT", 1, f"Acme Intense Cafe Ristretto {self.P100}", gtin=g),
                row("b.de", "DE", 2, "Acme Ristretto Intense Cafe Kaffeeduft 100 ml", gtin=g),
                row("c.fr", "FR", 3, "Acme Ristretto Exclusif 100 ml", gtin=g)]
        self.assertEqual(sorted(len(p) for p in R.D.perfume_parts(rows)), [1, 2])

    def test_men_and_women_are_two_products(self):
        t = lambda n: f"Acme Journey {n} 100 ml"
        rows = [row("a.it", "IT", 1, t("Man")), row("b.de", "DE", 2, t("Herren")), row("c.fr", "FR", 3, t("Femme")),
                row("d.es", "ES", 4, t("Women")), row("e.nl", "NL", 5, t("EDP"))]
        self.assertEqual(sorted(sorted(r[7] for r in p) for p in R.D.perfume_parts(rows)), [[1, 2], [3, 4]])
        self.assertEqual(len(R.D.perfume_parts(rows[:2] + rows[4:])), 1)

    def test_shop_with_mostly_strange_prices(self):
        names = ("Rose", "Oud", "Musk", "Cafe", "Vanilla")
        rows = [r for i, n in enumerate(names) for r in
                (row("a.it", "IT", 100, f"Acme {n} 100 ml"), row("b.de", "DE", 110, f"Acme {n} 100 ml"),
                 row("c.fr", "FR", 105, f"Acme {n} 100 ml"), row("x.ro", "RO", 40 if i < 3 else 60, f"Acme {n} 100 ml"))]
        gs, odd = R.gaps(rows)
        self.assertEqual(({g["low_shop"] for g in gs}, len(gs), len(odd)), ({"a.it"}, 5, 5))

    def test_cheap_shop_is_not_taken_for_euros(self):
        t = lambda b, n: f"{b} {n} Eau de Parfum 100 ml"
        def rows(b, eu, ro):
            return [(b, *r[1:]) for n in ("Rose", "Oud", "Musk", "Vanilla") for r in
                    (row("a.it", "IT", eu, t(b, n)), row("b.de", "DE", eu, t(b, n)), row("c.ro", "RO", ro, t(b, n)))]
        with mock.patch.dict(R.P.RATES, {"RON": 5.0}):
            mine = rows("acme", 300, 62)                           # looks like euros divided by five
            self.assertEqual(set(R.euro_shops(mine)), {"https://c.ro"})
            normal, euros = rows("other", 30, 28), rows("other", 30, 6)
            self.assertEqual(R.euro_shops(mine, True, lambda u: normal), {})      # other brands normal: really lei
            self.assertEqual(set(R.euro_shops(mine, True, lambda u: euros)), {"https://c.ro"})

    def test_brand_names(self):
        c = lambda b: R.D.core(B.norm_brand(b))
        self.assertEqual({c("Montale"), c("MONTALE PARIS"), c("Montale Parfums")}, {"montale"})
        self.assertEqual({c("Parfums de Marly"), c("Parfum de Marly"), c("Parfums De Marly Paris")}, {"de marly"})
        self.assertEqual(c("Paris"), "paris")

    def test_whose_offer_and_which_kind(self):
        import sqlite3
        c = sqlite3.connect(":memory:")
        c.executescript("""create table stores(url, market); insert into stores values('https://fragrancepassion.fr', 'perfume');
            create table variants(snapshot_id, variant_id, product_title, variant_title, vendor, handle, tags, price,
                                  compare_at_price, available, gtin);""")
        add = lambda i, title, vendor, handle="h", tags="", price=100, old=0: c.execute(
            "insert into variants values(1,?,?,'',?,?,?,?,?,1,'')", (i, title, vendor, handle, tags, price, old))
        add(1, "Rose 100 ml", "Montale Paris")
        add(2, "Montale Oud 100 ml", "fragrancepassion.nantes")              # the shop's own name as the brand
        add(3, "Inspirado en White Musk Montale 100 ml", "")
        add(4, "Montale Cafe 100 ml (Scatolato)", "Montale", "cafe-100ml-tester")
        add(5, "Montale Sapparot 100 ml", "Montale", old=13500)
        add(6, "Montale Rose 10 ml", "Montale")
        add(7, "Montale Rose 100 ml", "Lattafa")
        add(8, "Montale Minta EDP", "Montale")
        add(9, "Montale Cafe 100 ml", "Montale", "cafe-100ml-tester")
        add(10, "Montale Rose tester 2 ml", "Montale")
        add(11, "FragrancePassion 448 Ricorda Rose di Montale 1 Litro", "")
        add(12, "Montale Musk 100 ml", "Montale", tags="TESTER, SCATOLATO")
        add(14, "Montale Ricordami 100 ml", "Montale")
        add(13, "Montale Musk 2ml 0.06 oz parfymprov parfymtestare", "Montale")
        got = {v["id"]: (v["mark"], v["old"]) for v in R.D.variants(c, 1, "https://fragrancepassion.fr", "Montale")}
        self.assertEqual(got, {1: ("", 0), 2: ("", 0), 4: ("unclear", 0), 5: ("", 0), 6: ("sample", 0), 8: ("sample", 0), 9: ("tester", 0), 10: ("sample", 0), 12: ("unclear", 0), 13: ("sample", 0), 14: ("", 0)})


if __name__ == "__main__":
    unittest.main()
