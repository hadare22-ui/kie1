"""ספריית מקרים קשים — רצה בלי רשת בכל בקשת מיזוג (pr-check) ומקומית:
    python3 -m unittest discover -s tests -v
כל באג שנמצא באיסוף או בתדריך מקבל כאן בדיקה, כדי שלא יחזור.
"""
import datetime as dt
import importlib.util
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cd = load_module("collect_data")


def days(n, start=dt.date(2026, 1, 2), px=100.0):
    """n ימי מסחר רצופים (ימי חול) — (תאריך, פתיחה, גבוה, נמוך, סגירה, מחזור)."""
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            p = px + len(out)
            out.append((d, p, p + 1, p - 1, p, 1000))
        d += dt.timedelta(days=1)
    return out


class CollectSimple(unittest.TestCase):
    def test_short_history_index_has_no_w52_key(self):
        """02.12.2026: ל-WIG20 יאהו מחזירה יום אחד; w52=None הפיל את כל האיסוף שלוש פעמים."""
        with mock.patch.object(cd, "history", return_value=days(1, start=dt.date(2026, 12, 1))), \
             mock.patch.object(cd, "hourly_days", return_value=days(22, start=dt.date(2026, 11, 1))):
            out, missing = cd.collect_simple({"WIG20": "WIG20.WA"}, "indices")
        w = out["WIG20"]
        self.assertNotIn("w52", w)
        self.assertTrue(w.get("short_history"))
        self.assertEqual(missing, [])
        cd.check_clean(out, "indices")  # לא זורק

    def test_long_history_index_keeps_w52(self):
        with mock.patch.object(cd, "history", return_value=days(260)):
            out, _ = cd.collect_simple({"SPX": "^GSPC"}, "indices")
        self.assertEqual(len(out["SPX"]["w52"]), 2)

    def test_one_failing_index_does_not_stop_the_others(self):
        def hist(sym, period="2y"):
            if sym == "BAD":
                raise cd.CollectError("יאהו החזירה תשובה ריקה")
            return days(260)
        with mock.patch.object(cd, "history", side_effect=hist):
            out, missing = cd.collect_simple({"SPX": "^GSPC", "X": "BAD"}, "indices")
        self.assertIn("SPX", out)
        self.assertNotIn("X", out)
        self.assertEqual(len(missing), 1)


class PriceBlock(unittest.TestCase):
    def test_new_listing_has_no_fields_before_first_day(self):
        """אנתרופיק (נסחרת מ-19.11.2026): אין תשואה לחודש או לשנה לפני יום המסחר הראשון."""
        b = cd.price_block(days(10, start=dt.date(2026, 11, 19)), 66)
        self.assertNotIn("m", b["px"])
        self.assertNotIn("y1", b["px"])
        self.assertEqual(b["listed"], "19.11.2026")
        cd.check_clean(b, "stocks")


class Cleaning(unittest.TestCase):
    def test_prune_bad_removes_null_and_nan_only_where_called(self):
        obj = {"WIG20": {"px": {"last": 1.0}, "w52": None, "spark": [1.0, float("nan"), 2.0]}, "OK": {"w52": [1, 2]}}
        gone = cd.prune_bad(obj, "indices")
        self.assertEqual(sorted(gone), ["indices.WIG20.spark[]", "indices.WIG20.w52"])
        cd.check_clean(obj, "indices")

    def test_stocks_stay_all_or_nothing(self):
        with self.assertRaises(cd.CollectError):
            cd.check_clean({"NVDA": {"px": {"last": None}}}, "stocks.json")


class MainEndToEnd(unittest.TestCase):
    """הרצה מלאה של main בלי רשת: מה נכתב ומתי הריצה נכשלת."""

    def run_main(self, indices, stocks=None):
        stocks = stocks or {"NVDA": cd.price_block(days(260), 66)}
        tmp = pathlib.Path(tempfile.mkdtemp())
        cfg = tmp / "tickers.json"
        cfg.write_text(json.dumps({"portfolio": {"NVDA": {}}, "indices": {"SPX": "^GSPC"}, "fx": {}, "yields": {}}))
        with mock.patch.object(cd, "collect_stocks", return_value=stocks), \
             mock.patch.object(cd, "fix_stale", return_value=[]), \
             mock.patch.object(cd, "collect_simple", side_effect=lambda m, label: (indices if label == "indices" else {}, [])), \
             mock.patch.object(cd, "boi_usd_ils", return_value=(dt.date(2026, 12, 1), 3.25)), \
             mock.patch.object(cd, "collect_rates", return_value=({"us": {"date": "01.12.2026"}}, [])), \
             mock.patch.object(sys, "argv", ["collect_data.py", "--out", str(tmp / "data"), "--config", str(cfg)]):
            rc = cd.main()
        return rc, tmp / "data"

    def test_null_in_index_is_pruned_and_run_succeeds(self):
        rc, out = self.run_main({"SPX": {"px": {"last": 7404.2}, "w52": None, "date": "01.12.2026", "spark": [1.0]}})
        self.assertEqual(rc, 0)
        status = json.loads((out / "status.json").read_text(encoding="utf-8"))
        self.assertTrue(any("SPX.w52" in m for m in status["missing"]))
        self.assertNotIn("w52", json.loads((out / "indices.json").read_text(encoding="utf-8"))["items"]["SPX"])

    def test_null_in_stock_fails_and_writes_nothing(self):
        bad = {"NVDA": {"px": {"last": None}, "pxDate": "01.12.2026"}}
        rc, out = self.run_main({}, stocks=bad)
        self.assertEqual(rc, 1)
        self.assertFalse((out / "stocks.json").exists())


class StatusBar(unittest.TestCase):
    """הפס העליון באתר נבנה מ-data/ (היה ידני ונתקע על 27.11)."""

    def setUp(self):
        self.ab = load_module("auto_brief")
        self.files = {
            "data/indices.json": {"items": {
                "SPX": {"px": {"last": 7404.2, "d1": 0.81}, "date": "01.12.2026"},
                "VIX": {"px": {"last": 19.81, "d1": 2.86}, "date": "01.12.2026"},
                "KOSPI": {"px": {"last": 5348.86}, "date": "02.12.2026"},  # בלי שינוי יומי
            }},
            "data/rates.json": {"us_live": {"UST10Y": {"v": 5.05, "chg_d_bp": 13, "date": "01.12.2026"}},
                                "fred": {"fedfunds_upper": {"v": 4.0}}},
        }

    def bar(self, old, today):
        with mock.patch.object(self.ab, "load", side_effect=lambda n: self.files.get(n, {})):
            return self.ab.status_bar(old, today)

    def test_values_come_from_data(self):
        b = self.bar([], dt.date(2026, 12, 2))
        names = [r[0] for r in b]
        self.assertEqual(b[0], ["אס-אנד-פי 500", "7,404.20", "+0.81%"])
        self.assertEqual(names.index("אג״ח 10 שנים"), names.index("מדד הפחד") + 1)
        self.assertIn(["אג״ח 10 שנים", "5.05%", "+13 נ״ב"], b)
        self.assertIn(["קוספי", "5,348.86", "02.12"], b)  # בלי שינוי — תאריך במקום מספר
        self.assertNotIn("נאסד״ק", names)  # אין נתון — לא מוצג
        self.assertEqual(b[-1][:2], ["ריבית הפד", "3.75–4.00%"])

    def test_fed_decision_date_kept_until_it_passes(self):
        old = [["ריבית הפד", "3.75–4.00%", "החלטה ב-09.12"]]
        self.assertEqual(self.bar(old, dt.date(2026, 12, 2))[-1][2], "החלטה ב-09.12")
        self.assertEqual(self.bar(old, dt.date(2026, 12, 10))[-1][2], "")


class AsofDates(unittest.TestCase):
    """auto_pages: תוויות "נכון ל-" — 02.12.2026 "ממוצע 11.2026" הפיל את עדכון עמוד האג״ח."""

    def test_formats(self):
        ap = load_module("auto_pages")
        self.assertEqual(ap.asof_dates("ממוצע 11.2026 (בנק ישראל)"), [dt.date(2026, 11, 30)])
        self.assertEqual(ap.asof_dates("30.11.2026"), [dt.date(2026, 11, 30)])
        self.assertEqual(ap.asof_dates("רבעון 3 2026 (30.09.2026)"), [dt.date(2026, 9, 30)])
        self.assertEqual(ap.asof_dates("תשואה 14.39% ו-2.709%"), [])
        self.assertEqual(len(ap.asof_dates("27.11")), 1)


if __name__ == "__main__":
    unittest.main()
