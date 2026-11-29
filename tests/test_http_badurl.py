from storewatch.http import HttpClient, FetchError


def test_url_with_space_is_encoded_not_crashing():
    seen = []

    def fake_get(url, headers, timeout):
        seen.append(url)
        from storewatch.http import HttpResponse
        return HttpResponse(status=200, body="ok", headers={})

    c = HttpClient(http_get=fake_get, delay=0, retries=0)
    c.get("https://shop.example/fr/plan du site")
    assert seen  # the client passes it on; urllib_get encodes spaces


def test_invalid_url_becomes_fetch_error():
    import http.client

    def bad_get(url, headers, timeout):
        raise http.client.InvalidURL("control characters")

    c = HttpClient(http_get=bad_get, delay=0, retries=0)
    try:
        c.get("https://shop.example/x")
    except FetchError:
        return
    raise AssertionError("expected FetchError")


def test_urllib_get_encodes_spaces(monkeypatch):
    import urllib.request
    from storewatch import http as h
    got = {}

    class R:
        status = 200
        headers = {}
        def read(self, n): return b"ok"
        def getcode(self): return 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(req, timeout):
        got["url"] = req.full_url
        return R()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    try:
        h.urllib_get("https://shop.example/fr/plan du site", {}, 5)
    except Exception:
        pass
    assert got["url"] == "https://shop.example/fr/plan%20du%20site"
