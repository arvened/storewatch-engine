import importlib.util
import json
import pathlib

spec = importlib.util.spec_from_file_location(
    "americas_waves", pathlib.Path(__file__).resolve().parents[1] / "tools" / "americas_waves.py")
aw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(aw)

D = "2026-12-27"


def _setup(tmp_path, waves={"auto": True}, retry="", stores=("pet-us", "electronics-us")):
    us = tmp_path / "us"
    (us / "stores").mkdir(parents=True)
    (us / "status").mkdir()
    reg = {"_readme": "x", "niches": [
        {"id": "cosmetics-us", "stores": "us/stores/cosmetics-us.txt", "on": True, "wave": 1},
        {"id": "pet-us", "stores": "us/stores/pet-us.txt", "on": False, "wave": 2},
        {"id": "electronics-us", "stores": "us/stores/electronics-us.txt", "on": False, "wave": 2},
        {"id": "cosmetics-ca", "stores": "us/stores/cosmetics-ca.txt", "on": False, "wave": 3},
    ]}
    (us / "niches.json").write_text(json.dumps(reg, indent=2, ensure_ascii=False) + "\n")
    for s in stores:
        (us / "stores" / f"{s}.txt").write_text("https://shop.example\n")
    if waves is not None:
        (us / "waves.json").write_text(json.dumps(waves))
    if retry:
        (us / "status" / "retry.csv").write_text(retry)
    (us / "status" / "latest.md").write_text("# summary\n")
    return us


def _on(us):
    return {e["id"]: e["on"] for e in json.loads((us / "niches.json").read_text())["niches"]}


def _run(tmp_path, gaps="0", kind="night", today=D):
    return aw.main(["--data", str(tmp_path), "--gaps", gaps, "--run-kind", kind, "--today", today,
                    "--summary", str(tmp_path / "us" / "status" / "latest.md")])


def test_clean_night_enables_next_wave_only(tmp_path):
    us = _setup(tmp_path)
    _run(tmp_path)
    on = _on(us)
    assert on["pet-us"] and on["electronics-us"] and not on["cosmetics-ca"]
    assert "включена волна 2" in (us / "status" / "latest.md").read_text()


def test_one_wave_per_day_even_with_backup_run(tmp_path):
    us = _setup(tmp_path, stores=("pet-us", "electronics-us", "cosmetics-ca"))
    _run(tmp_path)
    _run(tmp_path)  # backup run the same day
    assert not _on(us)["cosmetics-ca"]
    _run(tmp_path, today="2026-12-28")
    assert _on(us)["cosmetics-ca"]


def test_gaps_pause(tmp_path):
    us = _setup(tmp_path)
    _run(tmp_path, gaps="1")
    assert not _on(us)["pet-us"]
    assert "пауза" in (us / "status" / "latest.md").read_text()


def test_archive_not_run_pauses(tmp_path):
    us = _setup(tmp_path)
    _run(tmp_path, gaps="")
    assert not _on(us)["pet-us"]


def test_retry_today_is_not_clean(tmp_path):
    us = _setup(tmp_path, retry=f"{D},toys-us\n")
    _run(tmp_path)
    assert not _on(us)["pet-us"]


def test_missing_store_file_pauses(tmp_path):
    us = _setup(tmp_path, stores=("pet-us",))
    _run(tmp_path)
    assert not _on(us)["pet-us"] and not _on(us)["electronics-us"]
    assert "нет списка магазинов" in (us / "status" / "latest.md").read_text()


def test_no_waves_file_does_nothing(tmp_path):
    us = _setup(tmp_path, waves=None)
    before = (us / "niches.json").read_text()
    _run(tmp_path)
    assert (us / "niches.json").read_text() == before
    assert not (us / "status" / "waves-state.json").exists()


def test_auto_false_does_nothing(tmp_path):
    us = _setup(tmp_path, waves={"auto": False})
    _run(tmp_path)
    assert not _on(us)["pet-us"]


def test_retry_run_does_nothing(tmp_path):
    us = _setup(tmp_path)
    _run(tmp_path, kind="retry")
    assert not _on(us)["pet-us"]


def test_max_wave_stops(tmp_path):
    us = _setup(tmp_path, waves={"auto": True, "max_wave": 1})
    _run(tmp_path)
    assert not _on(us)["pet-us"]


def test_registry_format_kept(tmp_path):
    us = _setup(tmp_path)
    _run(tmp_path)
    s = (us / "niches.json").read_text()
    assert s == json.dumps(json.loads(s), indent=2, ensure_ascii=False) + "\n"


def test_start_wave_leaves_earlier_wave_to_hand(tmp_path):
    us = _setup(tmp_path, waves={"auto": True, "start_wave": 3}, stores=("cosmetics-ca",))
    _run(tmp_path)
    assert not _on(us)["pet-us"] and not _on(us)["cosmetics-ca"]
    assert "Волны" not in (us / "status" / "latest.md").read_text()   # silent while the hand wave is open
