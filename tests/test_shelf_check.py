import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("shelf_check", ROOT / "tools" / "shelf_check.py")
sc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sc)

LD = '<script type="application/ld+json">{"@type":"Product","name":"Snail Mucin 96","gtin13":"%s",' \
     '"offers":{"@type":"Offer","price":"12.50","priceCurrency":"EUR","availability":"https://schema.org/%s"}}</script>'


def test_page_out_of_stock_is_confirmed():
    assert sc.classify_page(200, LD % ("8809416470009", "OutOfStock"), "8809416470009") == "confirmed"


def test_page_back_in_stock():
    assert sc.classify_page(200, LD % ("8809416470009", "InStock"), "8809416470009") == "in_stock"


def test_blocked_and_check_pages_are_suspect():
    assert sc.classify_page(403, "Forbidden") == "suspect"
    assert sc.classify_page(200, "<title>Just a moment...</title>") == "suspect"
    assert sc.classify_page(503, "") == "suspect"


def test_page_without_product_is_suspect():
    assert sc.classify_page(200, "<html><body>Home page</body></html>") == "suspect"


def test_mixed_sizes_matched_by_barcode():
    v = [("111", True), ("222", False)]
    assert sc.classify_variants(v, "222") == "confirmed"
    assert sc.classify_variants(v, "111") == "in_stock"
    assert sc.classify_variants(v, "") == "suspect"


def _w(n_oos, host="a.de", listings=20):
    oos = [{"product": f"P{i}", "host": host, "link": f"https://{host}/products/p{i}", "gtin": ""} for i in range(n_oos)]
    return {"oos": oos, "listings": listings}


def test_apply_keeps_confirmed_and_drops_others():
    w = _w(4)
    w["oos"].append({"product": "X", "host": "b.de", "link": "https://b.de/products/x", "gtin": ""})
    res = ["confirmed", "in_stock", "suspect", "confirmed", "skipped"]
    rep = sc.apply(w, {"a.de": 10, "b.de": 10}, check=lambda items, c, l: {i: res[i] for i in range(len(items))})
    assert rep["after"] == 3 and len(w["oos"]) == 3
    assert rep["in_stock"] == 1 and rep["suspect"] == 1 and rep["skipped"] == 1


def test_whole_shop_flip_is_dropped_and_flagged():
    w = _w(6, listings=40)
    rep = sc.apply(w, {"a.de": 8}, check=lambda items, c, l: {})
    assert w["oos"] == [] and rep["flip_dropped"] == 6
    assert any("сломанную страницу" in a for a in rep["anomalies"])


def test_many_unconfirmed_warns():
    w = _w(10, listings=100)
    rep = sc.apply(w, {"a.de": 100}, check=lambda items, c, l: {i: ("suspect" if i < 5 else "confirmed")
                                                                 for i in range(len(items))})
    assert any("ненадёжен" in a for a in rep["anomalies"])


def test_half_of_brand_empty_warns():
    w = _w(3, listings=5)
    w["oos"] = [dict(x, host=f"h{i}.de") for i, x in enumerate(w["oos"])]
    rep = sc.apply(w, {"h0.de": 2, "h1.de": 2, "h2.de": 1},
                   check=lambda items, c, l: {i: "confirmed" for i in range(len(items))})
    assert any("необычно много" in a for a in rep["anomalies"])


class FakeClient:
    def __init__(self, pages):
        self.pages = pages

    def allowed(self, store, url):
        return "blocked" not in url

    def get(self, url, accept=""):
        from storewatch.http import HttpResponse
        st, body = self.pages.get(url, (404, ""))
        return HttpResponse(st, body)


def test_recheck_with_client_and_shopify_fallback():
    items = [{"link": "https://a.de/products/x", "gtin": ""},
             {"link": "https://a.de/products/y", "gtin": ""},
             {"link": "https://blocked.de/products/z", "gtin": ""}]
    pages = {"https://a.de/products/x": (200, LD % ("1", "OutOfStock")),
             "https://a.de/products/y": (200, "<html>no markup</html>"),
             "https://a.de/products/y.js": (200, '{"variants":[{"available":false,"barcode":""}]}')}
    out = sc.recheck(items, FakeClient(pages), limit=10)
    assert out == {0: "confirmed", 1: "confirmed", 2: "skipped"}


def test_limit():
    items = [{"link": f"https://a.de/products/p{i}", "gtin": ""} for i in range(3)]
    out = sc.recheck(items, FakeClient({}), limit=1)
    assert out[1] == "skipped" and out[2] == "skipped"


def test_network_failure_calls_the_check_off():
    w = _w(6, listings=100)
    rep = sc.apply(w, {"a.de": 100}, check=lambda items, c, l: {i: "error" for i in range(len(items))})
    assert len(w["oos"]) == 6 and rep["after"] == 6
    assert any("вручную" in a for a in rep["anomalies"])
