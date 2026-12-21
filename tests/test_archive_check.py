import datetime as dt
import importlib.util
import pathlib

spec = importlib.util.spec_from_file_location(
    "archive_check", pathlib.Path(__file__).resolve().parents[1] / "niche" / "archive_check.py")
ac = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ac)

T = dt.date(2026, 12, 21)


def _hist(tmp_path, niche, day, size=10):
    d = tmp_path / niche
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{day}.csv.gz").write_bytes(b"x" * size)


def test_all_saved_is_clean(tmp_path):
    reg = {"niches": [{"id": "choco"}]}
    _hist(tmp_path, "choco", "2026-12-21")
    saved = {("2026-12-21", "choco", "db"): {"2026-12-21", ""}, ("2026-12-21", "choco", "r2"): {"2026-12-21"}}
    n, gaps = ac.check(reg, {"choco": {"2026-12-21"}}, saved, str(tmp_path), T, expect_r2=True)
    assert (n, gaps) == (1, [])


def test_collected_but_not_saved_is_a_gap(tmp_path):
    # the 17-20.12.2026 case: usage.csv row written, history and database not
    reg = {"niches": [{"id": "choco"}]}
    saved = {("2026-12-21", "choco", "db"): {""}}  # stale database pushed: no data day stamp
    n, gaps = ac.check(reg, {"choco": {"2026-12-21"}}, saved, str(tmp_path), T, expect_r2=True)
    problems = [p for _, p in gaps]
    assert len(problems) == 3
    assert any("history" in p for p in problems)
    assert any("база" in p for p in problems)
    assert any("R2" in p for p in problems)


def test_empty_history_file_is_a_gap(tmp_path):
    reg = {"niches": [{"id": "tea"}]}
    _hist(tmp_path, "tea", "2026-12-21", size=0)
    saved = {("2026-12-21", "tea", "db"): {"2026-12-21"}}
    _, gaps = ac.check(reg, {"tea": {"2026-12-21"}}, saved, str(tmp_path), T)
    assert gaps == [("tea", "собрана, но в архив (history) день не записан")]


def test_backfill_file_counts(tmp_path):
    reg = {"niches": [{"id": "new"}]}
    (tmp_path / "new").mkdir()
    (tmp_path / "new" / "backfill-2026-12-21.csv.gz").write_bytes(b"x")
    saved = {("2026-12-21", "new", "db"): {"2026-12-21"}}
    assert ac.check(reg, {"new": {"2026-12-21"}}, saved, str(tmp_path), T)[1] == []


def test_schedule_every_and_off(tmp_path):
    reg = {"niches": [{"id": "quiet", "every": 3}, {"id": "late", "every": 2},
                      {"id": "daily"}, {"id": "off", "on": False}]}
    usage = {"quiet": {"2026-12-19"}, "late": {"2026-12-18"}, "daily": {"2026-12-20"}}
    n, gaps = ac.check(reg, usage, {}, str(tmp_path), T)
    assert n == 3
    assert [g[0] for g in gaps] == ["late", "daily"]


def test_main_writes_section_and_output(tmp_path, monkeypatch):
    reg = tmp_path / "niches.json"
    reg.write_text('{"niches": [{"id": "choco"}]}', encoding="utf-8")
    usage = tmp_path / "usage.csv"
    usage.write_text("date,market,seconds,requests,stores,run\n2026-12-21,choco,1,1,1,1\n", encoding="utf-8")
    out = tmp_path / "latest.md"
    out.write_text("# summary\n", encoding="utf-8")
    gh = tmp_path / "gh_out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh))
    ac.main(["--registry", str(reg), "--usage", str(usage), "--saved", str(tmp_path / "none.csv"),
             "--history", str(tmp_path / "h"), "--out", str(out), "--today", "2026-12-21"])
    text = out.read_text(encoding="utf-8")
    assert text.startswith("# summary") and "## Архив" in text and "choco" in text
    assert gh.read_text() == "gaps=1\n"


def test_only_limits_the_check(tmp_path):
    reg = {"niches": [{"id": "a"}, {"id": "b"}]}
    n, gaps = ac.check(reg, {}, {}, str(tmp_path), T, only={"b"})
    assert n == 1 and [g[0] for g in gaps] == ["b"]


def test_load_saved_keeps_every_stamp(tmp_path):
    p = tmp_path / "saved.csv"
    p.write_text("2026-12-21,cards,db,2026-12-21\n2026-12-21,cards,db,\n", encoding="utf-8")
    assert ac.load_saved(str(p))[("2026-12-21", "cards", "db")] == {"2026-12-21", ""}
