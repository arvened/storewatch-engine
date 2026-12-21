import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "niche"))
import discover as d  # noqa: E402


class RegionTest(unittest.TestCase):
    def test_domains(self):
        us, br, mx = d.REGIONS["us"], d.REGIONS["br"], d.REGIONS["mx"]
        self.assertTrue(d.in_region("shop.com", us))
        self.assertFalse(d.in_region("loja.com.br", us))
        self.assertTrue(d.in_region("loja.com.br", br))
        self.assertTrue(d.in_region("tienda.mx", mx))
        self.assertFalse(d.in_region("shop.de", us))

    def test_currency(self):
        us = d.REGIONS["us"]
        shop_us = 'Shopify.currency = {"active":"USD","rate":"1.0"}; Shopify.country = "US";'
        shop_ca = 'Shopify.currency = {"active":"CAD","rate":"1.0"}; Shopify.country = "CA";'
        self.assertEqual(d.region_ok(shop_us, us), (True, "USD"))
        self.assertFalse(d.region_ok(shop_ca, us)[0])
        self.assertFalse(d.region_ok('"priceCurrency": "EUR"', us)[0])
        self.assertFalse(d.region_ok("<html>no prices</html>", us)[0])
        self.assertEqual(d.region_ok("<html>loja</html>", d.REGIONS["br"]), (True, "tld"))
        self.assertFalse(d.region_ok('"priceCurrency":"USD"', d.REGIONS["mx"])[0])

    def test_words(self):
        w = d.REGION_WORDS["us"]
        niche, _ = d.score_words(w, "dog food cat food pet supplies treats", "pet store")
        self.assertEqual(niche, "petfood")
        niche, _ = d.score_words(w, "about us contact", "home")
        self.assertIsNone(niche)


if __name__ == "__main__":
    unittest.main()
