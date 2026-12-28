import datetime as dt
import importlib.util
import json
import pathlib
import tempfile
import unittest
from unittest import mock

from storewatch.report import StoreReport, to_markdown

spec = importlib.util.spec_from_file_location(
    "shops_check", pathlib.Path(__file__).resolve().parents[1] / "niche" / "shops_check.py")
sc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sc)
T = dt.date(2026, 12, 28)
LATE = "пропущен: лимит времени запуска"


class ShopsCheck(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)

    def day(self, niche, d, total, failed=0, late=0):
        # written by the real report code, so a change of its wording breaks this test
        errors = [LATE] * late + ["network error"] * failed
        errors += [None] * (total - len(errors))
        summary = {"products": 1, "variants": 1, "in_stock_pct": 1, "on_sale_pct": 0,
                   "avg_discount_pct": 0, "median_price": 1, "min_price": 1, "max_price": 1}
        reps = [StoreReport(f"https://s{i}.example", f"s{i}", "2026", summary, None, error=e)
                for i, e in enumerate(errors)]
        f = self.root / "reports" / niche / f"2026-12-{d}.md"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(to_markdown(reps), encoding="utf-8")

    def run_check(self, *ids, **kw):
        return sc.check({"niches": [{"id": i} for i in ids]}, str(self.root / "reports"), T, **kw)

    def test_the_28_12_case(self):
        for d in range(23, 28):
            self.day("pl", d, 90, failed=28)
        self.day("pl", 28, 96, failed=15, late=49)
        self.assertEqual(self.run_check("pl"),
                         (1, [("pl", "прочитано магазинов 32, обычно около 62; не хватило времени на 49 из 96")]))

    def test_time_over_alone(self):
        for d in range(25, 28):
            self.day("choco", d, 247, failed=3)
        self.day("choco", 28, 247, failed=3, late=24)
        self.assertEqual(self.run_check("choco")[1], [("choco", "не хватило времени на 24 из 247")])

    def test_small_changes_are_quiet(self):
        for d in range(25, 28):
            self.day("a", d, 100, failed=5)
            self.day("small", d, 4)
        self.day("a", 28, 100, failed=15)
        self.day("small", 28, 4, failed=2)
        self.assertEqual(self.run_check("a", "small"), (2, []))

    def test_not_collected_today_new_off_and_only(self):
        self.day("quiet", 27, 50)
        self.day("new", 28, 50, failed=40)
        self.assertEqual(self.run_check("quiet", "new", "missing"), (1, []))
        self.assertEqual(self.run_check("new", "quiet", only={"quiet"}), (0, []))

    def test_one_message_a_day(self):
        for d in range(25, 28):
            self.day("pl", d, 60)
        self.day("pl", 28, 60, failed=30)
        (self.root / "n.json").write_text(json.dumps({"niches": [{"id": "pl"}]}))
        args = ["--registry", str(self.root / "n.json"), "--reports", str(self.root / "reports"),
                "--out", str(self.root / "o.md"), "--sent", str(self.root / "sent.csv"),
                "--today", "2026-12-28", "--telegram"]
        env = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "c"}
        with mock.patch.dict("os.environ", env), mock.patch("storewatch.notify.send_telegram") as send:
            send.return_value = False                    # not delivered: tried again by the next run
            sc.main(args)
            send.return_value = True
            sc.main(args)
            sc.main(args)
        self.assertEqual(send.call_count, 2)
        self.assertIn("pl: прочитано магазинов 30, обычно около 60", send.call_args[0][2])
        self.assertIn("🟠", (self.root / "o.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
