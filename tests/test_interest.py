import datetime as dt
import io
import json
import os
import sys
import urllib.error

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "niche"))
import interest  # noqa: E402


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake(denied=False):
    def opener(req, timeout=30):
        url = req.full_url
        if url.endswith("/zones?name=eupriceindex.com"):
            return Resp(json.dumps({"result": [{"id": "Z1", "account": {"id": "A1"}}]}).encode())
        body = json.loads(req.data.decode())
        q = body["query"]
        if denied:
            return Resp(json.dumps({"errors": [{"message": "not authorized for that account"}]}).encode())
        if "httpRequests1dGroups" in q:
            data = {"zones": [{"httpRequests1dGroups": [
                {"sum": {"requests": 900, "pageViews": 120}, "uniq": {"uniques": 40}},
                {"sum": {"requests": 100, "pageViews": 30}, "uniq": {"uniques": 10}}]}]}
        elif "httpRequestsAdaptiveGroups" in q:
            data = {"zones": [{"httpRequestsAdaptiveGroups": [
                {"count": 3, "dimensions": {"clientRequestPath": "/plugins/eupriceindex-coffee.zip"}},
                {"count": 1, "dimensions": {"clientRequestPath": "/plugins/eupriceindex-chocolate.zip"}}]}]}
        else:
            data = {"accounts": [{"workersInvocationsAdaptive": [
                {"sum": {"requests": 50}, "dimensions": {"scriptName": "eupriceindex-feeds"}},
                {"sum": {"requests": 7}, "dimensions": {"scriptName": "eupriceindex-wellness"}}]}]}
        return Resp(json.dumps({"data": {"viewer": data}}).encode())
    return opener


def test_counts():
    res, d0, d1 = interest.collect("t", "eupriceindex.com", 7, dt.date(2026, 12, 7), fake())
    assert res["site"] == {"views": 150, "visitors": 50}
    assert res["plugins"]["files"] == {"eupriceindex-coffee.zip": 3, "eupriceindex-chocolate.zip": 1}
    assert res["workers"]["eupriceindex-feeds"] == 50
    text = interest.render(res, d0, d1)
    assert "150 просмотров" in text and "Скачивания плагинов" in text and "нет доступа" not in text


def test_no_rights_does_not_fail():
    res, d0, d1 = interest.collect("t", "eupriceindex.com", 7, dt.date(2026, 12, 7), fake(denied=True))
    text = interest.render(res, d0, d1)
    assert "нет данных" in text and "Analytics: Read" in text


def test_no_token(tmp_path, monkeypatch):
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    out = tmp_path / "latest.md"
    out.write_text("# сводка\n", encoding="utf-8")
    assert interest.main(["--out", str(out)]) == 0
    assert "токен Cloudflare не задан" in out.read_text(encoding="utf-8")
