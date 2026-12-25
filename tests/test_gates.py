"""Gate checklist 23.12.2026: publish gate, gate record of the archive control, metrics, Duet schema."""
import csv
import gzip
import importlib.util
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


pg = _load("publish_gate", "niche/publish_gate.py")
ac = _load("archive_check_g", "niche/archive_check.py")
gm = _load("gate_metrics", "niche/gate_metrics.py")
dc = _load("duet_check", "tools/duet_check.py")

D = "2026-12-23"


def _gate(tmp_path, checks):
    (tmp_path / "gate").mkdir(exist_ok=True)
    (tmp_path / "gate" / f"{D}.json").write_text(json.dumps({"day": D, "checks": checks}))


def test_gate_closed_without_check(tmp_path):
    assert pg.decide(str(tmp_path), D) == (False, "archive control has not run today")


def test_gate_retry_fixes_gap(tmp_path):
    _gate(tmp_path, [{"kind": "full", "checked": ["a", "b"], "gaps": ["b"]}])
    assert pg.decide(str(tmp_path), D)[0] is False
    _gate(tmp_path, [{"kind": "full", "checked": ["a", "b"], "gaps": ["b"]},
                     {"kind": "partial", "checked": ["b"], "gaps": []}])
    ok, reason = pg.decide(str(tmp_path), D)
    assert ok and "archive clean" in reason


def test_gate_r2_mismatch_today_closes(tmp_path):
    _gate(tmp_path, [{"kind": "full", "checked": ["a"], "gaps": []}])
    (tmp_path / "history-r2.md").write_text(f"# История цен в R2 — проверка {D}\n\nИтог: ЕСТЬ РАСХОЖДЕНИЯ ИЛИ ОШИБКИ.\n")
    assert pg.decide(str(tmp_path), D) == (False, "R2 check today found mismatches")
    (tmp_path / "history-r2.md").write_text("# История цен в R2 — проверка 2026-12-22\n\nИтог: ЕСТЬ РАСХОЖДЕНИЯ.\n")
    assert pg.decide(str(tmp_path), D)[0] is True          # yesterday's check does not block today


def test_archive_check_writes_gate(tmp_path):
    reg = {"niches": [{"id": "a"}, {"id": "b"}, {"id": "c", "on": False}]}
    path = tmp_path / "gate" / f"{D}.json"
    ac.write_gate(str(path), reg, None, ["b"], ac.dt.date(2026, 12, 23))
    ac.write_gate(str(path), reg, {"b"}, [], ac.dt.date(2026, 12, 23))
    doc = json.loads(path.read_text())
    assert [c["kind"] for c in doc["checks"]] == ["full", "partial"]
    assert doc["checks"][0]["checked"] == ["a", "b"] and doc["checks"][1]["checked"] == ["b"]
    assert pg.archive_gaps(doc) == set()


def test_metrics_line(tmp_path):
    (tmp_path / "h" / "x").mkdir(parents=True)
    (tmp_path / "q" / "x").mkdir(parents=True)
    with gzip.open(tmp_path / "h" / "x" / f"{D}.csv.gz", "wt", newline="") as f:
        csv.writer(f).writerows([["store_url", "price"]] + [["https://s.de", "1"]] * 9)
    with gzip.open(tmp_path / "q" / "x" / f"{D}.csv.gz", "wt", newline="") as f:
        csv.writer(f).writerows([["reason", "store_url", "price"], ["zero", "https://s.de", "0"]])
    lines, v, h = gm.build({"niches": [{"id": "x"}, {"id": "y"}]}, str(tmp_path / "h"), str(tmp_path / "q"),
                           {"x": (90.0, 900)}, D)
    assert (v, h) == (9, 1)
    assert "| x | 9 | 1 (10.0%) | цена 0 1 | 100000 запр., 10000 с | s.de 1 |" in lines
    # stale count file and flagged jumps (since 25.12.2026)
    (tmp_path / "q" / "x" / f"{D}-stale.csv").write_text("store_url,taken_at,rows\nhttps://old.de,2026-12-20T03:00:00+00:00,5\n")
    with gzip.open(tmp_path / "q" / "x" / f"{D}.csv.gz", "wt", newline="") as f:
        csv.writer(f).writerows([["reason", "store_url", "price"], ["zero", "https://s.de", "0"],
                                 ["jump_flag", "https://s.de", "9"]])
    lines, v, h = gm.build({"niches": [{"id": "x"}]}, str(tmp_path / "h"), str(tmp_path / "q"), {}, D)
    assert h == 6 and any("старые 5, цена 0 1; скачков помечено 1" in l for l in lines)
    assert any(l.startswith("Всего: 1 ниш") for l in lines)


def _ref():
    return {"store_url": "https://shop.de", "handle": "p", "variant_title": ""}


def test_duet_schema_ok_and_rejects():
    good = {"kind": "sku_match", "niche": "cosmetics-de", "day": D, "author": "duet",
            "items": [{"a": _ref(), "b": _ref(), "decision": "same", "confidence": 0.9, "evidence": "same EAN"}]}
    assert dc.check(good) == []
    bad = json.loads(json.dumps(good))
    bad["items"][0]["commit"] = True                        # unknown key
    bad["items"][0]["confidence"] = 2
    errs = dc.check(bad)
    assert any("unknown keys" in e for e in errs)
    too_many = dict(good, items=good["items"] * 201)
    assert any("items" in e for e in dc.check(too_many))
    diag = {"kind": "shop_diagnosis", "niche": "cards", "day": D, "author": "duet",
            "items": [{"store_url": "https://shop.de", "symptom": "layout_changed", "cause": "new theme",
                       "fix": "read the product markup", "files": ["../etc/passwd"]}]}
    assert any("files" in e for e in dc.check(diag))
