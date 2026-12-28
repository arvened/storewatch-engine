import csv, gzip, json, os, sys, tempfile, unittest
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import brand_letter as L  # noqa: E402

COLS = ["market", "store_url", "store", "taken_at", "product_title", "variant_title", "handle", "vendor", "product_type",
        "price", "compare_at_price", "available", "weight_g", "price_per_kg", "tags", "created_at", "gtin"]
END = date(2026, 12, 25)
DAYS = [END - timedelta(days=i) for i in range(13, -1, -1)]          # 14 days


def row(shop, title, vendor, price, avail=True, was="", gtin="", handle=None):
    return {"market": "kb", "store_url": shop, "store": shop, "taken_at": "", "product_title": title, "variant_title": "Default Title",
            "handle": handle or title.lower().replace(" ", "-"), "vendor": vendor, "product_type": "", "price": str(price),
            "compare_at_price": str(was), "available": "1" if avail else "0", "weight_g": "", "price_per_kg": "", "tags": "",
            "created_at": "", "gtin": gtin}


def shop_day(shop, d, price_up=False, out=(), promo=False, other=30, brand=25):
    rows = [row(shop, f"Other {i}", "Elsewhere", 5) for i in range(other)]
    for i in range(brand):
        p = 10 + i
        if price_up and d >= END - timedelta(days=2):
            p *= 1.1
        rows.append(row(shop, f"Acme Cream {i}", "ACME", round(p, 2), avail=i not in out,
                        was=round(p * 1.25, 2) if promo and i < 10 else "", gtin=f"40000000000{i:02d}"))
    return rows


class TestBrandLetter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = self.tmp.name
        h = os.path.join(self.data, "history", "kb")
        os.makedirs(h)
        with open(os.path.join(self.data, "niches.json"), "w") as f:
            json.dump({"niches": [{"id": "kb", "cc": "eu", "stores": "stores/kb.txt"}]}, f)
        os.makedirs(os.path.join(self.data, "stores"))
        with open(os.path.join(self.data, "stores", "kb.txt"), "w") as f:
            f.write("https://shop-a.com | A (DE)\n")
        for d in DAYS:
            rows = []
            # shop-a: Cream 1 out for the last 3 days (in stock before), promo on 10 listings, +10% for the last 3 days
            rows += shop_day("https://shop-a.com", d, price_up=True, promo=True, out=(1,) if d >= END - timedelta(days=2) else ())
            # shop-b.fr: Cream 2 out only today (one night = not an empty shelf)
            rows += shop_day("https://shop-b.fr", d, out=(2,) if d == END else ())
            # koreanbeauty.nl / .be: copies of one price list, counted once
            rows += shop_day("https://koreanbeauty.nl", d)
            rows += shop_day("https://koreanbeauty.be", d)
            # futterhaus.de: always "0" for Cream 3 after day 5 -> never an empty shelf
            rows += shop_day("https://www.futterhaus.de", d, out=(3,) if d >= DAYS[5] else ())
            # a shop of another brand's name in the title only: not ACME
            rows.append(row("https://shop-b.fr", "Gift + ACME sample", "Other", 3))
            with gzip.open(os.path.join(h, f"{d.isoformat()}.csv.gz"), "wt", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=COLS)
                w.writeheader()
                w.writerows(rows)
        os.makedirs(os.path.join(self.data, "brand-letters"))
        with open(os.path.join(self.data, "brand-letters", "brands.csv"), "w", encoding="utf-8") as f:
            f.write("brand,niche,market,niches,status,note\n"
                    "ACME,test,EU Price Index,kb,active,\n"
                    "NOPE,test,EU Price Index,kb,no,answered no\n"
                    "LATER,test,EU Price Index,kb,paused,\n")

    def tearDown(self):
        self.tmp.cleanup()

    def week(self):
        return L.brand_week(self.data, "ACME", ["kb"], "EU Price Index", END)

    def test_counts(self):
        w = self.week()
        self.assertEqual(w["sources"], 4)                                 # a, b, koreanbeauty.*, futterhaus
        self.assertEqual(w["listings"], 100)
        self.assertEqual([x["product"] for x in w["oos"]], ["Acme Cream 1"])
        self.assertEqual(w["oos"][0]["since"], (END - timedelta(days=2)).isoformat())
        self.assertEqual(w["oos"][0]["country"], "DE")                     # from the store file, not .com
        self.assertIn("futterhaus.de", w["left_out"]["no_oos_flag"])

    def test_price_and_promo(self):
        w = self.week()
        # shop-a +10%, three others 0%: every shop counts once -> +2.5%
        self.assertAlmostEqual(w["price"]["change_pct"], 2.5, places=1)
        self.assertEqual(w["price"]["movers"][0]["shop"], "shop-a.com")
        self.assertEqual(w["promo"]["share_pct"], 10)
        self.assertEqual(w["promo"]["depth_pct"], 20)

    def test_letter_and_files(self):
        out = os.path.join(self.data, "out")
        L.main([self.data, out, "--day", END.isoformat()])
        self.assertEqual(sorted(os.listdir(out)), ["acme.md", "summary.json", "telegram.txt"])   # "no"/"paused" skipped
        with open(os.path.join(out, "acme.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("Subject: ACME in EU online shops, week of 19–25 Dec: 1 empty shelves, average price +2.5%", text)
        self.assertIn("Acme Cream 1: out at shop-a.com (DE) since 23 Dec.", text)
        self.assertIn('reply "no"', text)
        self.assertIn("shelf prices incl. local VAT", text)
        # trust line (decision 26.12.2026): countries from the data, dates, no claim about held-back jumps
        self.assertIn("from online shops in Germany, Belgium and France:", text)
        self.assertIn("prices are as read on 25 Dec", text)
        self.assertNotIn("opened once more", text)                   # no recheck in this run
        self.assertNotIn("quarantine", text)
        self.assertIn("**What makes us different**", text)
        self.assertIn("the first report is free", text)
        self.assertNotIn("daily", text.split("---")[-1].lower())
        with open(os.path.join(out, "telegram.txt"), encoding="utf-8") as f:
            tg = f.read()
        self.assertIn("https://shop-a.com/products/acme-cream-1", tg)
        self.assertNotIn("NOPE", tg)

    def test_no_numbers_when_too_few(self):
        w = self.week()
        w["price"] = w["promo"] = None
        subj, body = L.letter(w)
        self.assertNotIn("average price", subj)
        self.assertNotIn("Average price", body)
        self.assertNotIn("On promotion", body)

    def test_no_brand_list(self):
        out = os.path.join(self.data, "out2")
        self.assertEqual(L.main([self.data, out, "--brands", "/nonexistent.csv"]), 0)
        self.assertFalse(os.path.exists(out))


if __name__ == "__main__":
    unittest.main()
