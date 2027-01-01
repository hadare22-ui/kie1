"""ספריית מקרים קשים — רצה בלי רשת בכל בקשת מיזוג (pr-check) ומקומית:
    python3 -m unittest discover -s tests -v
כל באג שנמצא באיסוף או בתדריך מקבל כאן בדיקה, כדי שלא יחזור.
"""
import datetime as dt
import importlib.util
import json
import re
import math
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
os.environ.pop("FRED_API_KEY", None)  # הבדיקות בלי רשת מדמות את ה-CSV; בדיקת הממשק (FredApi) קובעת את המפתח בעצמה
# תדירות המודל (config/ai_schedule.json) תלויה בשעה; הבדיקות הקיימות מניחות ריצת מודל. בדיקות התזמון מנקות את המשתנים בעצמן.
os.environ.setdefault("AI_NEWS_ALWAYS", "1")
os.environ["AI_SPEND_FILE"] = os.path.join(tempfile.mkdtemp(), "ai_spend.json")
os.environ["FEEDPOOL_FILE"] = os.path.join(tempfile.mkdtemp(), "feedpool.json")  # מאגר הפידים לא נכתב למאגר בבדיקות  # מד העלות לא נכתב למאגר בבדיקות
os.environ.setdefault("AI_RUN_SLOT", "morning")


# שעון קבוע לכל הבדיקות (לא תלוי בשעון הקיר): שני 14.12.2026 16:00 UTC = מסחר רגיל פתוח בארה״ב. אפשר לדרוס מבחוץ (MARKET_SESSION_NOW) כדי לוודא שהכול ירוק גם במסחר מוקדם.
os.environ.setdefault("MARKET_SESSION_NOW", "2026-12-14T16:00:00+00:00")


def load_module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cd = load_module("collect_data")
cd.RETRY_WAIT = (0, 0)  # בלי המתנה אמיתית בבדיקות
cd.now_utc = lambda: dt.datetime(2030, 1, 2, 23, 0, tzinfo=dt.timezone.utc)  # הנרות הסינתטיים (days) מגיעים עד סוף 2026 — כולם סגירות שהושלמו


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

    def test_short_daily_series_is_filled_from_two_years_of_hourly(self):
        """03.12.2026: לת״א בנקים 5 ולת״א ביטוח יאהו מחזירה רק 5 ימים — בלי תשואות. משעתי של שנתיים יש שנה מלאה."""
        hd = mock.Mock(return_value=days(430, start=dt.date(2025, 1, 1)))
        with mock.patch.object(cd, "history", return_value=days(1, start=dt.date(2026, 9, 1))), mock.patch.object(cd, "hourly_days", hd):
            out, _ = cd.collect_simple({"TABANKS": "TA-BANKS.TA"}, "indices")
        self.assertEqual(hd.call_args[0][1], "2y")
        w = out["TABANKS"]
        self.assertIn("w52", w); self.assertNotIn("short_history", w)
        self.assertTrue(all(k in w["px"] for k in ("w", "m", "ytd", "y1")))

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
        with mock.patch.object(cd, "collect_stocks", return_value=(stocks, [])), \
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


class StockRetryAndFallback(unittest.TestCase):
    """תקלה חולפת מתוקנת בניסיון חוזר; מניה שעדיין נכשלה — נשאר הערך התקין האחרון; תקלה כללית — הריצה נכשלת."""

    def setUp(self):
        self.p = mock.patch.object(cd, "RETRY_WAIT", (0, 0)); self.p.start()
        self.cfg = {"portfolio": {t: {} for t in ("A", "B", "C", "D", "E", "F", "G")}}
        self.prev = {t: cd.price_block(days(260), 66) for t in self.cfg["portfolio"]}

    def tearDown(self):
        self.p.stop()

    def test_transient_error_is_retried(self):
        calls = {"n": 0}
        def hist(sym, period="2y"):
            if sym == "A" and calls["n"] < 2:
                calls["n"] += 1
                raise RuntimeError("429 Too Many Requests")
            return days(260)
        with mock.patch.object(cd, "history", side_effect=hist):
            out, kept = cd.collect_stocks(self.cfg, self.prev)
        self.assertEqual(kept, [])
        self.assertEqual(len(out), 7)

    def test_one_failed_stock_keeps_last_good_value(self):
        def hist(sym, period="2y"):
            if sym == "B":
                raise RuntimeError("no data")
            return days(261)
        with mock.patch.object(cd, "history", side_effect=hist):
            out, kept = cd.collect_stocks(self.cfg, self.prev)
        self.assertEqual(out["B"], self.prev["B"])
        self.assertTrue(kept and kept[0].startswith("B:"))

    def test_source_going_back_a_day_keeps_newer_value(self):
        # SKHY בלילה של 02.12: יאהו החזירה סדרה שנגמרת ב-01.12 אף שב-02.12 כבר נשמרה סגירה — לא חוזרים אחורה
        prev = dict(self.prev, B=cd.price_block(days(261), 66))
        with mock.patch.object(cd, "history", side_effect=lambda s, period="2y": days(260)):
            out, kept = cd.collect_stocks(self.cfg, prev)
        self.assertEqual(out["B"], prev["B"])
        self.assertTrue(any(k.startswith("B:") for k in kept))
        self.assertEqual(out["A"]["pxDate"], prev["A"]["pxDate"])  # אותו תאריך — מתעדכן כרגיל

    def test_failed_stock_without_previous_value_fails_the_run(self):
        with mock.patch.object(cd, "history", side_effect=lambda s, period="2y": (_ for _ in ()).throw(RuntimeError("x")) if s == "C" else days(260)):
            with self.assertRaises(cd.CollectError):
                cd.collect_stocks(self.cfg, {})

    def test_widespread_failure_fails_the_run(self):
        with mock.patch.object(cd, "history", side_effect=RuntimeError("blocked")):
            with self.assertRaises(cd.CollectError):
                cd.collect_stocks(self.cfg, self.prev)


class Israel(unittest.TestCase):
    """עמוד ישראל: מניות בתל אביב באגורות — מומרות לשקלים; מניה שנכשלה לא מפילה את האיסוף."""

    def setUp(self):
        self.p = mock.patch.object(cd, "RETRY_WAIT", (0, 0)); self.p.start()
        self.cfg = {"stocks": {"LUMI": {"symbol": "LUMI.TA", "he": "לאומי", "sector": "בנקים"},
                               "ESLT": {"symbol": "ESLT.TA", "he": "אלביט", "sector": "ביטחון"}}}

    def tearDown(self):
        self.p.stop()

    def test_agorot_become_shekels(self):
        with mock.patch.object(cd, "history", return_value=days(260, px=7400.0)):
            out, miss = cd.collect_israel(self.cfg, {})
        self.assertEqual(miss, [])
        self.assertAlmostEqual(out["LUMI"]["px"]["last"], (7400.0 + 259) / 100, places=2)
        self.assertEqual((out["LUMI"]["cur"], out["LUMI"]["he"], out["LUMI"]["sector"]), ("ILS", "לאומי", "בנקים"))
        self.assertLess(out["LUMI"]["w52"][1], 100)

    def test_dividends_agorot_to_shekels_yield_and_sanity(self):
        T = dt.date(2026, 12, 10)
        divs = [(dt.date(2025, 3, 1), 70.0), (dt.date(2026, 3, 2), 75.0), (dt.date(2026, 6, 1), 65.0), (dt.date(2026, 8, 20), 77.0), (dt.date(2026, 12, 2), 81.0)]
        b = cd.dividend_block(divs, 73.7, today=T)
        self.assertEqual(b["ex"], "02.12.2026"); self.assertEqual(len(b["last"]), 4)
        self.assertEqual(b["last"][0], {"d": "02.12.2026", "a": 0.81})
        self.assertAlmostEqual(b["ttm"], 2.98, places=2); self.assertAlmostEqual(b["yield"], 4.04, places=2)
        self.assertIsNone(cd.dividend_block(divs, 5.0, today=T))        # תשואה 59% — נפסלת
        self.assertIsNone(cd.dividend_block([(dt.date(2024, 1, 1), 50.0)], 73.7, today=T))  # אין דיבידנד ב-12 חודשים
        self.assertIsNone(cd.dividend_block([], 73.7, today=T))
        rec = [(dt.date.today() - dt.timedelta(days=30), 80.0)]
        def fake(sym):
            if sym == "ESLT.TA":
                raise RuntimeError("429")
            return rec
        prev = {"ESLT": {"div": {"yield": 1.0}}}
        with mock.patch.object(cd, "history", return_value=days(260, px=7400.0)):
            out, miss = cd.collect_israel(self.cfg, prev, divs=fake)
        self.assertEqual(miss, []); self.assertEqual(out["LUMI"]["div"]["last"][0]["a"], 0.8)
        self.assertEqual(out["ESLT"]["div"], {"yield": 1.0})  # כשל ביאהו — נשאר הערך הקודם

    def test_failed_stock_keeps_previous_or_is_left_out(self):
        prev = {"LUMI": dict(cd.price_block(cd.agorot_to_ils(days(260, px=7400.0)), 66), he="לאומי")}
        with mock.patch.object(cd, "history", side_effect=RuntimeError("429")):
            out, miss = cd.collect_israel(self.cfg, prev)
        self.assertEqual(out["LUMI"], prev["LUMI"]); self.assertNotIn("ESLT", out); self.assertEqual(len(miss), 2)

    def test_live_list_matches_config(self):
        import re
        cfg = json.loads((ROOT / "config" / "israel.json").read_text(encoding="utf-8"))
        js = (ROOT / "functions" / "api" / "live.js").read_text(encoding="utf-8")
        live = re.findall(r'"([A-Z]+)"', re.search(r"export const IL = \[(.*?)\]", js).group(1))
        self.assertEqual(live, list(cfg["stocks"]))
        self.assertTrue(all(v["symbol"] == k + ".TA" for k, v in cfg["stocks"].items()))
        tick = json.loads((ROOT / "config" / "tickers.json").read_text(encoding="utf-8"))["indices"]
        for k, v in cfg["indices"].items():
            self.assertEqual(tick.get(k), v["symbol"], k)
            self.assertIn('"' + v["symbol"] + '"', js, k)

    def test_audit_catches_price_100x_off(self):
        au = load_module("audit")
        tmp = pathlib.Path(tempfile.mkdtemp())
        good = dict(cd.price_block(cd.agorot_to_ils(days(260, px=7400.0)), 66), he="לאומי")
        bad = dict(cd.price_block(days(260, px=7400.0), 66), he="לאומי")  # אגורות שלא הומרו
        stocks = {"NVDA": cd.price_block(days(260), 66)}
        (tmp / "stocks.json").write_text(json.dumps({"tickers": stocks}))
        (tmp / "indices.json").write_text(json.dumps({"items": {}}))
        (tmp / "israel.json").write_text(json.dumps({"tickers": {"LUMI": bad}}))
        prev = lambda path: {"tickers": {"LUMI": good}} if path.endswith("israel.json") else None  # noqa: E731
        with mock.patch.object(au, "previous_version", side_effect=prev), mock.patch.object(au, "record"), \
             mock.patch.object(sys, "argv", ["audit.py", "--data", str(tmp), "--no-fred"]):
            au.main()
        self.assertEqual(json.loads((tmp / "israel.json").read_text())["tickers"]["LUMI"]["px"], good["px"])


class IndexProfiles(unittest.TestCase):
    """הרכב מדדי ארה״ב מקרן הסל: מספר לא סביר לא נשמר."""

    def setUp(self):
        self.ip = load_module("collect_index_profiles")
        self.sec = {"technology": 0.38, "financial_services": 0.12, "healthcare": 0.10, "consumer_cyclical": 0.09, "communication_services": 0.08,
                    "industrials": 0.08, "consumer_defensive": 0.05, "energy": 0.04, "utilities": 0.02, "realestate": 0.02, "basic_materials": 0.02}
        self.top = {"NVDA": ("NVIDIA Corp", 0.0758), "AAPL": ("Apple Inc", 0.077), "MSFT": ("Microsoft Corp", 0.059)}

    def test_good_profile_and_pe_from_earnings_yield(self):
        errs, p = self.ip.profile("SPY", lambda e: (self.top, self.sec, {"Price/Earnings": 0.0416}))
        self.assertEqual(errs, [])
        self.assertEqual((p["pe"], p["top"][0]["t"], p["sectors"][0]["he"]), (24.0, "AAPL", "טכנולוגיה"))

    def test_bad_numbers_are_rejected(self):
        errs, _ = self.ip.profile("SPY", lambda e: (self.top, dict(self.sec, technology=3.8), {}))
        self.assertTrue(errs)
        errs, p = self.ip.profile("SPY", lambda e: (self.top, self.sec, {"Price/Earnings": 0.001}))
        self.assertNotIn("pe", p)

    def test_failed_index_keeps_previous_value(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        cfg = tmp / "israel.json"; cfg.write_text(json.dumps({"index_etf": {"SPX": "SPY", "NDX": "QQQ"}}))
        out = tmp / "p.json"; out.write_text(json.dumps({"items": {"NDX": {"etf": "QQQ", "date": "01.12.2026", "top": []}}}))
        def fetch(e):
            if e == "QQQ":
                raise RuntimeError("401")
            return self.top, self.sec, {}
        self.assertEqual(self.ip.main(["--out", str(out), "--config", str(cfg)], fetch=fetch), 0)
        d = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual((d["items"]["NDX"]["date"], sorted(d["items"])), ("01.12.2026", ["NDX", "SPX"]))


class IndexDrivers(unittest.TestCase):
    """מה מזיז את המדד: תרומה = משקל × תשואה, מתאם על תאריכים משותפים, מספר שגוי לא נשמר."""

    def setUp(self):
        self.dr = load_module("collect_index_drivers")
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        (self.tmp / "t.json").write_text(json.dumps({"indices": {"SPX": "^GSPC"}}))
        (self.tmp / "il.json").write_text(json.dumps({"indices": {"TABANKS": {"symbol": "TA-BANKS.TA"}},
            "stocks": {t: {"symbol": t + ".TA", "he": t} for t in ("LUMI", "POLI", "DSCT", "MZTF", "FIBI")}}))
        (self.tmp / "p.json").write_text(json.dumps({"items": {"SPX": {"etf": "SPY", "date": "01.12.2026",
            "top": [{"t": "NVDA", "name": "NVIDIA", "w": 7.5}, {"t": "BRK.B", "name": "Berkshire", "w": 2.0}],
            "sectors": [{"k": "technology", "he": "טכנולוגיה", "w": 40.0}]}}}))

    @staticmethod
    def series(n=120, end=dt.date(2026, 12, 3), f=lambda i: 100.0 + i):
        out, d = [], end
        while len(out) < n:
            if d.weekday() < 5:
                out.append(d)
            d -= dt.timedelta(days=1)
        out.reverse()
        return [(d, float(f(i))) for i, d in enumerate(out)]

    def fetcher(self, over=None):
        import random
        rnd = random.Random(7)
        base = {s: self.series(f=lambda i, k=rnd.random(): 100 * (1 + 0.01 * math.sin(i * (1 + k)) + 0.001 * i))
                for s in ("^GSPC", "^TNX", "ILS=X", "BZ=F", "TA35.TA", "TA-BANKS.TA", "XLK", "BRK-B",
                          "LUMI.TA", "POLI.TA", "DSCT.TA", "MZTF.TA", "FIBI.TA")}
        base["NVDA"] = self.series(f=lambda i: 100.0 if i < 119 else 110.0)  # יום אחרון: +10%
        base.update(over or {})
        def fetch(sym):
            if sym not in base:
                raise RuntimeError("no data " + sym)
            return base[sym]
        return fetch

    def run_main(self, fetch, mcap=lambda s: 1e9):
        out = self.tmp / "d.json"
        rc = self.dr.main(["--out", str(out), "--tickers", str(self.tmp / "t.json"), "--israel", str(self.tmp / "il.json"),
                           "--profiles", str(self.tmp / "p.json")], fetch=fetch, mcap=mcap)
        return rc, (json.loads(out.read_text(encoding="utf-8")) if out.exists() else None)

    def test_contribution_is_weight_times_return(self):
        rc, d = self.run_main(self.fetcher())
        self.assertEqual(rc, 0)
        nv = [x for x in d["items"]["SPX"]["contrib"]["rows"] if x["t"] == "NVDA"][0]
        self.assertEqual((nv["r"]["d1"], nv["c"]["d1"]), (10.0, 0.75))  # 7.5% × 10% = 0.75 נ״א
        self.assertIn("BRK.B", [x["t"] for x in d["items"]["SPX"]["contrib"]["rows"]])  # יאהו: BRK-B
        self.assertEqual(d["items"]["SPX"]["sectors"]["rows"][0]["etf"], "XLK")

    def test_weights_normalized_by_market_cap(self):
        caps = {"LUMI.TA": 4e10, "POLI.TA": 3e10, "DSCT.TA": 1e10, "MZTF.TA": 1e10, "FIBI.TA": 1e10}
        self.assertAlmostEqual(sum(self.dr.normalize({"a": 3, "b": 1}).values()), 100)
        rc, d = self.run_main(self.fetcher(), mcap=lambda s: caps[s])
        c = d["items"]["TABANKS"]["contrib"]
        self.assertEqual({x["t"]: x["w"] for x in c["rows"]}, {"LUMI": 40.0, "POLI": 30.0, "DSCT": 10.0, "MZTF": 10.0, "FIBI": 10.0})
        self.assertTrue(c["normalized"]); self.assertFalse(c["partial"])

    def test_correlation_uses_common_dates_only(self):
        a = self.series(n=10, f=lambda i: 100 + i)
        b = [r for i, r in enumerate(self.series(n=10, f=lambda i: 50 + 2 * i)) if i != 4]  # יום חסר בסדרה השנייה
        x, y, _ = self.dr.aligned(a, b)
        self.assertEqual(len(x), 8)
        self.assertAlmostEqual(x[3], (105 / 103 - 1) * 100)  # השינוי מכסה את אותו מרווח (יומיים) בשתי הסדרות
        self.assertAlmostEqual(self.dr.corr([1, 2, 3, 4], [2, 4, 6, 8]), 1)
        self.assertAlmostEqual(self.dr.corr([1, 2, 3], [3, 2, 1]), -1)
        self.assertIsNone(self.dr.corr([1, 1, 1], [1, 2, 3]))

    def test_short_overlap_is_omitted(self):
        rc, d = self.run_main(self.fetcher({"BZ=F": self.series(n=30)}))
        self.assertNotIn("BRENT", [x["k"] for x in d["items"]["SPX"]["sens"]["rows"]])
        self.assertTrue(all(x["n"] >= 40 and -1 <= x["r"] <= 1 for x in d["items"]["SPX"]["sens"]["rows"]))

    def test_bad_numbers_rejected_and_previous_kept(self):
        item = {"ret": {"d1": 1.0}, "contrib": {"normalized": True, "rows": [{"t": "A", "w": 60.0, "r": {"d1": 1.0}, "c": {"d1": 0.6}},
                                                                        {"t": "B", "w": 30.0, "r": {"d1": 1.0}, "c": {"d1": 0.3}}]}}
        self.assertTrue(any("סכום" in e for e in self.dr.validate(item, dt.date(2026, 12, 3))))
        item["contrib"]["rows"][1].update(w=40.0, c={"d1": 2.0})
        self.assertTrue(any("תרומה" in e for e in self.dr.validate(item, dt.date(2026, 12, 3))))
        self.assertTrue(self.dr.validate({"sens": {"rows": [{"k": "X", "r": 1.3, "n": 60}], "to": "03.12.2026"}}, dt.date(2026, 12, 3)))
        # ריצה שבה ערך לא סופי — המדד שומר את הערך הקודם
        out = self.tmp / "d.json"
        out.write_text(json.dumps({"items": {"SPX": {"date": "01.12.2026", "ret": {"d1": 0.5}}}}))
        bad = self.fetcher({"^GSPC": self.series(f=lambda i: 100.0 if i < 119 else float("inf"))})
        rc, d = self.run_main(bad)
        self.assertEqual(d["items"]["SPX"]["date"], "01.12.2026")
        self.assertTrue(any(m.startswith("SPX:") for m in d["missing"]))

    def test_missing_profiles_file_and_stale_constituent(self):
        (self.tmp / "p.json").unlink()
        rc, d = self.run_main(self.fetcher({"BRK-B": self.series(end=dt.date(2026, 11, 20))}))
        self.assertEqual(rc, 0)
        self.assertNotIn("contrib", d["items"]["SPX"]); self.assertIn("sens", d["items"]["SPX"])
        (self.tmp / "p.json").write_text(json.dumps({"items": {"SPX": {"top": [{"t": "BRK.B", "w": 2.0}, {"t": "NVDA", "w": 7.5}]}}}))
        rc, d = self.run_main(self.fetcher({"BRK-B": self.series(end=dt.date(2026, 11, 20))}))
        self.assertEqual([x["t"] for x in d["items"]["SPX"]["contrib"]["rows"]], ["NVDA"])  # ישנה מ-5 ימים — לא נכללת
        self.assertTrue(any("BRK.B" in m for m in d["missing"]))

    def test_whole_run_failure_keeps_previous_file(self):
        out = self.tmp / "d.json"; out.write_text('{"items":{"SPX":{"date":"x"}}}')
        rc, _ = self.run_main(lambda s: (_ for _ in ()).throw(RuntimeError("down")))
        self.assertEqual(rc, 0)  # הערך הקודם נשמר
        self.assertEqual(json.loads(out.read_text())["items"]["SPX"]["date"], "x")
        out.unlink()
        rc, _ = self.run_main(lambda s: (_ for _ in ()).throw(RuntimeError("down")))
        self.assertEqual(rc, 1); self.assertFalse(out.exists())


class Audit(unittest.TestCase):
    """בודק הנתונים: מספר שגוי לא עולה לאתר."""

    def setUp(self):
        self.au = load_module("audit")
        self.good = cd.price_block(days(260), 66)

    def test_good_stock_passes(self):
        self.assertEqual(self.au.check_stock("X", self.good), [])

    def test_wrong_daily_change_is_caught(self):
        b = json.loads(json.dumps(self.good)); b["px"]["d1"] = 9.9
        self.assertTrue(any("שינוי יומי" in x for x in self.au.check_stock("X", b)))

    def test_price_not_matching_candles_is_caught(self):
        b = json.loads(json.dumps(self.good)); b["px"]["last"] = b["px"]["last"] * 1.2
        self.assertTrue(self.au.check_stock("X", b))

    def test_zero_price_is_caught(self):
        b = json.loads(json.dumps(self.good)); b["px"]["last"] = 0
        self.assertTrue(self.au.check_stock("X", b))

    def test_index_vs_fred(self):
        fred = {"SP500": {dt.date(2026, 12, 1): 7404.2}, "DGS10": {dt.date(2026, 12, 1): 5.05}}
        fetch = lambda sid: fred.get(sid, {})  # noqa: E731
        ok, n = self.au.check_vs_fred({"SPX": {"px": {"last": 7404.2}, "date": "01.12.2026"}},
                                      {"us_live": {"UST10Y": {"v": 5.05, "date": "01.12.2026"}}}, fetch)
        self.assertEqual((ok, n), ([], 2))
        bad, _ = self.au.check_vs_fred({"SPX": {"px": {"last": 7500.0}, "date": "01.12.2026"}},
                                       {"us_live": {"UST10Y": {"v": 4.5, "date": "01.12.2026"}}}, fetch)
        self.assertEqual(len(bad), 2)

    def test_index_vs_fred_previous_day(self):
        # בריצת הלילה ב-FRED יש רק את היום הקודם — משווים את הסגירה הקודמת (spark[-2])
        fred = {"SP500": {dt.date(2026, 12, 1): 7404.2}}
        fetch = lambda sid: fred.get(sid, {})  # noqa: E731
        it = {"px": {"last": 7450.0}, "date": "02.12.2026", "prevDate": "01.12.2026", "spark": [7380.0, 7404.2, 7450.0]}
        self.assertEqual(self.au.check_vs_fred({"SPX": it}, {}, fetch), ([], 1))
        it["spark"][-2] = 7600.0
        bad, n = self.au.check_vs_fred({"SPX": it}, {}, fetch)
        self.assertEqual((len(bad), n), (1, 1))


class SelfHealClassify(unittest.TestCase):
    """סיווג כשלים: מה מתוקן לבד ועל מה נשלחת התראה."""

    def setUp(self):
        self.c = load_module("selfheal").classify

    def test_real_failures_of_02_12(self):
        self.assertEqual(self.c("Traceback (most recent call last):\n  File auto_pages.py\nValueError: month must be in 1..12"), "code")
        self.assertEqual(self.c("FAIL: null ב-indices.json.items.WIG20.w52"), "code")

    def test_transient(self):
        self.assertEqual(self.c("urllib.error.HTTPError: HTTP Error 429: Too Many Requests"), "transient")
        self.assertEqual(self.c("Traceback (most recent call last):\n socket.timeout: The read operation timed out in urllib"), "transient")
        self.assertEqual(self.c("! [rejected] HEAD -> main (fetch first) failed to push some refs"), "transient")

    def test_account_problems_alert(self):
        self.assertEqual(self.c('{"type":"error","error":{"type":"invalid_request_error","message":"Your credit balance is too low"}}'), "account")
        self.assertEqual(self.c("gh: Bad credentials (HTTP 401)"), "account")
        self.assertEqual(self.c("Authentication error [code: 10000]"), "account")


class RunStep(unittest.TestCase):
    """אין כשל שקט: שלב שנכשל נרשם לתיקון אוטומטי; שלב קריטי מכשיל את הריצה."""

    def test_failed_step_is_recorded(self):
        rs = load_module("run_step")
        tmp = pathlib.Path(tempfile.mkdtemp()) / "p.json"
        with mock.patch.object(rs, "PROBLEMS", tmp), mock.patch.object(rs, "WAITS", {False: (0,), True: (0, 0)}):
            self.assertEqual(rs.main(["עמודי רקע", "--", sys.executable, "-c", "raise ValueError('month must be in 1..12')"]), 0)
            self.assertEqual(rs.main(["--critical", "איסוף", "--", sys.executable, "-c", "import sys; sys.exit(3)"]), 1)
            self.assertEqual(rs.main(["תקין", "--", sys.executable, "-c", "print('ok')"]), 0)
        items = json.loads(tmp.read_text(encoding="utf-8"))["items"]
        self.assertEqual([i["step"] for i in items], ["עמודי רקע", "איסוף"])
        self.assertIn("month must be in 1..12", items[0]["tail"])
        self.assertEqual(load_module("selfheal").classify(items[0]["tail"]), "code")


class NumberCheck(unittest.TestCase):
    """בודק המספרים בטקסט אוטומטי: תאריך אינו נתון; עיגול מותר; מספר שלא במקורות — פסול."""

    def setUp(self):
        self.u = load_module("auto_brief").unknown_numbers

    def test_dates_times_years_are_not_facts(self):
        # 02.12.2026: "ב-04.12" פסל כל יום את הטקסט על הודו
        self.assertEqual(self.u("הבחירות ב-04.12 ובמהלך 2027, נכון ל-02.12.2026, בשעה 16:30", "{}"), [])

    def test_rounding_is_allowed(self):
        # 02.12.2026: "רובינהוד עולה ב-6.5%" נפסל כשבמקור 6.52
        self.assertEqual(self.u("עלתה ב-6.5% וכמעט 7%", '{"d1": 6.52}'), [])

    def test_real_unknown_number_is_rejected(self):
        self.assertEqual(self.u("המניה עלתה ב-9.4%", '{"d1": 6.52}'), ["9.4"])
        self.assertEqual(self.u("תשואה של 5.05% ולא 4.12%", '{"y": 5.05}'), ["4.12"])  # מספר עשרוני רגיל אינו "תאריך"
        self.assertEqual(self.u("יעד של 12.11$", "{}"), ["12.11"])


class NewsVC(unittest.TestCase):
    """חדשות הון סיכון (--market vc): אותו צינור, "התיק" = שלוש הקרנות ב-content/site/vc.json, וכל ידיעה מסווגת (cat)."""

    def setUp(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        self.cn = load_module("collect_news")
        self.addCleanup(setattr, self.cn, "MARKET", "us")

    def test_vc_portfolio_is_the_funds(self):
        self.cn.MARKET = "vc"
        info = self.cn.portfolio_info()
        self.assertEqual(set(info), {"DXYZ", "VCX", "RVI"})
        self.assertIn("אנתרופיק", info["VCX"])
        self.assertIn("Mercor", self.cn.vc_port_words())

    def _check(self, o):
        self.cn.MARKET = "vc"
        it = {"title": "אנתרופיק גייסה סבב חדש", "he": True, "ctx": {"alts": [], "descs": []}}
        base = {"title_he": "", "what": "אנתרופיק השלימה סבב גיוס חדש ממשקיעים.", "why": "הסבב משפיע על שווי האחזקה של הקרנות שמחזיקות בחברה.",
                "tickers": [{"t": "VCX", "how": "אנתרופיק היא האחזקה הגדולה בקרן"}, {"t": "NVDA", "how": "לא ברשימה"}], "level": "עיקרי", "cat": "גיוס"}
        base.update(o)
        return self.cn.check_explained(base, it, self.cn.portfolio_info())

    def test_vc_accepts_fund_tickers_and_category(self):
        errs, val = self._check({})
        self.assertEqual(errs, [])
        self.assertEqual([x["t"] for x in val["tickers"]], ["VCX"])
        self.assertEqual(val["cat"], "גיוס")

    def test_vc_category_required_and_validated(self):
        self.assertIn("קטגוריה לא תקינה", self._check({"cat": "אחר"})[0])
        self.assertIn("קטגוריה לא תקינה", self._check({"cat": None})[0])
        errs, val = self._check({"level": "לא רלוונטי", "cat": None, "tickers": []})
        self.assertEqual(errs, [])  # לא רלוונטי — מוסר בהמשך, בלי קטגוריה

    def test_vc_main_without_ticker_is_ok(self):
        errs, _ = self._check({"tickers": []})
        self.assertEqual(errs, [])

    def test_cli_flag_selects_vc_queries(self):
        seen = {}
        def fake_gnews(q, d, he):
            seen.setdefault("q", set()).add(q); return []
        with tempfile.TemporaryDirectory() as td, mock.patch.object(self.cn, "gnews", fake_gnews), mock.patch.object(self.cn, "get", side_effect=OSError("offline")), mock.patch.dict(os.environ, {"USE_GOOGLE_NEWS": "1"}):  # שאילתות החירום
            self.assertEqual(self.cn.main(os.path.join(td, "hotnews_vc.json"), "--market", "vc"), 1)
        self.assertEqual(self.cn.MARKET, "vc")
        self.assertIn("venture capital", seen["q"])
        self.assertIn("הון סיכון", seen["q"])
        self.assertNotIn("Wall Street", seen["q"])


class NewsIsrael(unittest.TestCase):
    """חדשות בורסת תל אביב (--market il): אותו צינור, "התיק" = 16 מניות עמוד ישראל."""

    def setUp(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        self.cn = load_module("collect_news")

    def test_il_portfolio_is_the_16_stocks(self):
        st = json.loads((ROOT / "config/israel.json").read_text(encoding="utf-8"))["stocks"]
        self.cn.MARKET = "il"
        info = self.cn.portfolio_info()
        self.assertEqual(set(info), set(st))
        self.assertEqual(len(info), 16)
        self.assertIn("לאומי", info["LUMI"])
        self.assertEqual(self.cn.il_names(), [v["he"] for v in st.values()])
        nq = sum(len(v.get("queries") or [v["he"]]) for v in st.values())
        self.assertEqual(len(self.cn.il_queries()), -(-nq // 4))
        self.assertIn("אלביט מערכות", " ".join(self.cn.il_queries()))

    def test_il_tagging_accepts_il_tickers_only(self):
        self.cn.MARKET = "il"
        port = self.cn.portfolio_info()
        it = {"title": "בנק לאומי הכריז על דיבידנד", "he": True, "ctx": {}}
        o = {"title_he": "", "what": "בנק לאומי הכריז על דיבידנד לבעלי המניות.", "why": "הדיבידנד משפיע על תשואת המשקיעים בבנק.",
             "tickers": [{"t": "LUMI", "how": "הבנק עצמו"}, {"t": "NVDA", "how": "לא קשור"}], "level": "עיקרי"}
        errs, val = self.cn.check_explained(o, it, port)
        self.assertEqual(errs, [])
        self.assertEqual([x["t"] for x in val["tickers"]], ["LUMI"])

    def test_il_relevance_patterns(self):
        # 04.12.2026: "טור:" כבר לא נפסל אוטומטית — טור דעה ממקור מכובד נשאר (מסומן kind=opinion, ראו test_opinion_columns); שיווק ומדיה נשארים בחוץ
        for t in ["המלצות השבוע: חמש מניות לקנייה", "פודקאסט: שיחה על הבורסה", "וידאו: סיכום יום המסחר"]:
            self.assertFalse(self.cn.relevant(t), t)
        self.assertFalse(self.cn.relevant("טור: למה כדאי לקנות מניות בנקים", "", "בלוג אישי"))  # טור ממקור שאינו מכובד — נפסל
        for t in ["ת״א 35 ננעל בעלייה של 0.8%", "בנק ישראל הותיר את הריבית ללא שינוי", "לאומי מדווח על רווח של 2.1 מיליארד שקל"]:
            self.assertTrue(self.cn.relevant(t), t)
        self.assertFalse(self.cn.relevant("לוח דוחות רבעוניים לשבוע הקרוב"))
        self.cn.PORT = self.cn.il_names()
        self.assertTrue(self.cn.relevant("לוח דוחות: טבע מדווחת מחר"))

    def test_cli_flag_selects_il_and_output_path(self):
        seen = {}
        def fake_gnews(q, d, he):
            seen.setdefault("q", set()).add(q); return []
        with tempfile.TemporaryDirectory() as td, mock.patch.object(self.cn, "gnews", fake_gnews), mock.patch.object(self.cn, "get", side_effect=OSError("offline")), mock.patch.dict(os.environ, {"USE_GOOGLE_NEWS": "1"}):  # שאילתות החירום
            out = os.path.join(td, "hotnews_il.json")
            self.assertEqual(self.cn.main(out, "--market", "il"), 1)  # בלי חדשות — כשל, אבל השאילתות הן של ישראל
        self.assertEqual(self.cn.MARKET, "il")
        self.assertIn("בורסת תל אביב", seen["q"])
        self.assertIn("Tel Aviv Stock Exchange", seen["q"])
        self.assertNotIn("Wall Street", seen["q"])

    def _il_check(self, title, tickers, level, extra=None):
        self.cn.MARKET = "il"
        port = self.cn.portfolio_info()
        it = {"title": title, "he": True, "ctx": {"alts": [], "descs": extra or []}}
        o = {"title_he": "", "what": "האירוע התרחש והוא מדווח באתרי החדשות.", "why": "ההשלכות על המשקיעים והשוק הישראלי.",
             "tickers": [{"t": t, "how": "קשר לידיעה"} for t in tickers], "level": level}
        errs, val = self.cn.check_explained(o, it, port)
        return errs, [x["t"] for x in val["tickers"]]

    def test_il_ticker_must_appear_in_source(self):
        errs, tk = self._il_check("מאיר שמיר ומשפחת שמלצר מנפיקים אנרגיה, כלל והפועלים גוזרים קופון נאה", ["HARL", "CLIS", "POLI"], "משני")
        self.assertEqual((errs, tk), ([], ["CLIS", "POLI"]))
        errs, tk = self._il_check("הדולר זינק לשיא של 21 חודש; טוקיו ווושינגטון בכוננות להתערבות במטבע", ["ICL"], "כללי")
        self.assertEqual((errs, tk), ([], []))
        errs, tk = self._il_check('"סיכנת את הביטחון הלאומי": מנכ"ל אנבידיה תחת מתקפה בסנאט', ["NICE"], "כללי")
        self.assertEqual((errs, tk), ([], []))

    def test_il_sector_wide_and_market_wide(self):
        errs, tk = self._il_check("בנק ישראל הוריד את הריבית; הבנקים צפויים להרוויח פחות", ["LUMI", "POLI", "HARL"], "עיקרי")
        self.assertEqual((errs, tk), ([], ["LUMI", "POLI"]))  # ענף הבנקים (המילה בנק) — לא מבטחים
        errs, tk = self._il_check("ביטוח לאומי יעלה את הקצבאות", ["HARL"], "משני")
        self.assertEqual(tk, [])  # "ביטוח לאומי" אינו ענף הביטוח
        # ת"א 35 עולה 3.37% — עיקרי בלי מניה (מזיז את כל השוק) והמספר מופיע במקור: לא נפסל
        errs, tk = self._il_check("Israel shares higher at close of trade; TA 35 up 3.37%", [], "עיקרי")
        self.assertNotIn("עיקרי בלי מניה מהתיק", errs)

    def test_il_not_relevant_level_only_in_il(self):
        errs, _ = self._il_check('"בונים להראל חיים": המרוץ נגד הזמן להצלת הנער בן ה־16 מחדרה', [], "לא רלוונטי")
        self.assertEqual(errs, [])
        self.cn.MARKET = "us"
        o = {"title_he": "", "what": "תיאור האירוע כפי שדווח.", "why": "ההשלכות על המשקיעים והשוק.", "tickers": [], "level": "לא רלוונטי"}
        errs, _ = self.cn.check_explained(o, {"title": "כותרת בעברית", "he": True, "ctx": {}}, {})
        self.assertIn("רמה לא תקינה", errs)

    def test_il_queries_are_unambiguous(self):
        q = " ".join(self.cn.il_queries())
        for want in ["הראל השקעות", "מגדל ביטוח", "כלל ביטוח", "טבע תעשיות", "בנק לאומי", "בנק הפועלים"]:
            self.assertIn(want, q)
        self.assertNotIn('"הראל"', q)
        self.assertFalse(self.cn.alias_hit("בונים להראל חיים", "הראל השקעות"))
        self.assertTrue(self.cn.alias_hit("דוחות של הראל השקעות", "הראל השקעות"))

    def test_il_top10_candidate_count(self):
        now = dt.datetime.now(self.cn.TZ)
        W = [f"{a} {b} {c}" for a, b, c in zip('אלפא בטא גמא דלתא הוטל זולו חלב טיול יובל כרמל לימון מנגו נחל סלע'.split(), 'ברבור גמל דג הר ורד זית חתול טוס ים כלב לב מים נר סוס'.split(), 'עץ פרח צמח קיר רכב שמש תות אבן בית גשר דלת הד וילון שולחן'.split())]
        items = [{"title": W[i], "link": f"l{i}", "src": f"גלובס{i}", "t": now, "desc": "", "he": True} for i in range(14)]
        with mock.patch.object(self.cn, "allowed", return_value=True), mock.patch.object(self.cn, "family", side_effect=lambda s: s):
            self.assertEqual(len(self.cn.top10(items, 14)), 14)
            self.assertEqual(len(self.cn.top10(items)), 10)

    def test_global_behavior_unchanged(self):
        self.assertEqual(self.cn.MARKET, "us")
        self.assertNotIn("LUMI", self.cn.portfolio_info())
        self.assertIn("NVDA", self.cn.portfolio_info())
        self.assertIn("אנבידיה", self.cn.PORT)


class NewsExplain(unittest.TestCase):
    """10 החדשות החמות: הסבר בעברית — מה דווח, ההשלכות, המניות בתיק, ורמת חשיבות. נבדק בקוד לפני שעולה."""

    def setUp(self):
        _p = mock.patch.dict(os.environ, {"MARKET_SESSION_NOW": "2026-12-14T16:00:00+00:00"}); _p.start(); self.addCleanup(_p.stop)  # שעון מוצמד: מסחר פתוח
        sys.path.insert(0, str(ROOT / "scripts"))
        self.cn = load_module("collect_news")
        self.port = {"NVDA": "אנבידיה", "MSFT": "מיקרוסופט"}
        self.it = {"title": "Nvidia shares fall 3% after Huang testimony", "link": "L1", "he": False, "sources": ["CNBC"],
                   "ctx": {"alts": ["Nvidia slides as lawmakers press Huang (Reuters)"], "descs": []}}

    def good(self, **kw):
        o = {"i": 0, "title_he": "מניית אנבידיה יורדת ב-3% אחרי עדות הואנג", "what": "מניית אנבידיה ירדה אחרי שהמנכ״ל העיד בקונגרס.",
             "why": "לחץ רגולטורי עלול להכביד על המכירות לסין ועל מניות השבבים.", "tickers": [{"t": "NVDA", "how": "ישירות"}], "level": "עיקרי"}
        o.update(kw); return o

    def test_valid_explanation_passes(self):
        errs, v = self.cn.check_explained(self.good(), self.it, self.port)
        self.assertEqual(errs, []); self.assertEqual(v["tickers"][0]["t"], "NVDA")

    def test_source_notes_never_reach_visitors(self):
        # 21.12.2026: הבודק העצמאי מצא באתר "אך הסקירה אינה מפרטת..." ו"הכותרת אינה מציינת את תוכנו"
        s = self.cn.strip_source_notes
        self.assertEqual(s("הלחץ עלול להכביד על המניה, אך הסקירה אינה מפרטת את תוכן ההמלצות."), "הלחץ עלול להכביד על המניה.")
        self.assertEqual(s("תמליל השיחה מכיל מידע מהותי, אך הכותרת אינה מציינת את תוכנו"), "תמליל השיחה מכיל מידע מהותי.")
        self.assertEqual(s("שבבים נמצאו במשאיות גנובות. הכותרות אינן מפרטות את היקף הנזק."), "שבבים נמצאו במשאיות גנובות.")
        self.assertEqual(s("הידיעה אינה מפרטת את המניות, ולכן אין בה מידע מספיק לניתוח."), "")
        for ok in ("הידיעה אינה נוגעת ישירות למניות התיק, ולכן ההשפעה עקיפה בלבד.", "ההכנסות עלו ב-5% ברבעון."):
            self.assertEqual(s(ok), ok)
        # הסבר חדש: ההערה נחתכת וההסבר עובר; הסבר שכולו הערה — נפסל
        errs, v = self.cn.check_explained(self.good(why="לחץ רגולטורי עלול להכביד על המכירות לסין, אך הכותרת אינה מפרטת את היקפו."), self.it, self.port)
        self.assertEqual(errs, []); self.assertEqual(v["why"], "לחץ רגולטורי עלול להכביד על המכירות לסין.")
        errs, _ = self.cn.check_explained(self.good(why="הידיעה אינה מפרטת את ההשלכות על המניות בתיק."), self.it, self.port)
        self.assertTrue(errs)
        self.assertTrue(self.cn.META_RX.search("הסקירה אינה מפרטת את הסיבה"))

    def test_invented_number_is_rejected(self):
        errs, _ = self.cn.check_explained(self.good(what="המניה ירדה ב-7% אחרי העדות בקונגרס של המנכ״ל."), self.it, self.port)
        self.assertTrue(any("מספרים" in e for e in errs))

    def test_ticker_outside_portfolio_is_dropped_and_main_needs_a_ticker(self):
        errs, v = self.cn.check_explained(self.good(tickers=[{"t": "AAPL", "how": "x"}]), self.it, self.port)
        self.assertEqual(v["tickers"], []); self.assertTrue(any("עיקרי" in e for e in errs))

    def test_end_to_end_with_model_and_cache(self):
        items = [dict(self.it), dict(self.it, link="L2", title="TSX futures rise", ctx={"alts": [], "descs": []})]
        out = [self.good(), {"i": 1, "title_he": "החוזים בטורונטו עולים", "what": "החוזים על הבורסה בטורונטו עלו בבוקר.",
                             "why": "מעיד על תיאבון סיכון בצפון אמריקה, בלי קשר ישיר לתיק.", "tickers": [], "level": "כללי"}]
        fake = {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}]}
        ab = load_module("auto_brief")
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), mock.patch.object(self.cn, "portfolio_info", return_value=self.port), \
             mock.patch.dict(sys.modules, {"auto_brief": ab}), mock.patch.object(ab, "ask", return_value=fake):
            log = self.cn.explain_news(items, {})
        self.assertEqual((log["explained"], log["pending"], log["rejected"]), (2, 0, []))
        self.assertEqual([i["level"] for i in items], ["עיקרי", "כללי"])
        again = [dict(self.it)]
        log2 = self.cn.explain_news(again, {"d": items})
        self.assertEqual((log2["cached"], again[0]["title_he"]), (1, items[0]["title_he"]))

    def test_talk_about_sources_or_guessing_is_rejected(self):
        # 02.12.2026: "אין פירוט נוסף בכותרות" ו"כנראה" עלו לאתר
        for bad in ("מניית אנבידיה ירדה. אין פירוט נוסף בכותרות או בתקצירים.", "קולט קרס, כנראה סמנכ״לית הכספים, מסרה חדשות."):
            errs, _ = self.cn.check_explained(self.good(what=bad), self.it, self.port)
            self.assertTrue(any("הערה על המקורות" in e for e in errs), bad)

    def test_missing_details_and_advice_are_rejected(self):
        # 02.12.2026, גרסה 2: "לידיעה אין פרטים מהותיים" ו"כדאי לבחון ... לפני קבלת החלטות"
        for bad in ("דברי ההנהלה חשובים, אך לידיעה אין פרטים מהותיים על התוכן.", "העלייה חדה; כדאי לבחון את הגורמים לפני קבלת החלטות."):
            errs, _ = self.cn.check_explained(self.good(why=bad), self.it, self.port)
            self.assertTrue(any("הערה על המקורות" in e for e in errs), bad)

    def test_question_title_from_source_is_allowed(self):
        it = dict(self.it, title="Is It Time to Buy Nvidia After the Drop?")
        errs, _ = self.cn.check_explained(self.good(title_he="האם כדאי לקנות את אנבידיה אחרי הירידה?"), it, self.port)
        self.assertEqual(errs, [])

    def test_number_from_title_must_survive_translation(self):
        # 03.12.2026: "2 Words From Fed Chair Kevin Warsh..." תורגם "שני משפטים מהנגיד..."
        it = dict(self.it, title="2 Words From Fed Chair Kevin Warsh May Have Turned the AI Bull Market on Its Head")
        errs, v = self.cn.check_explained(self.good(title_he="דברי הנגיד קווין וורש עשויים להפוך את שוק השוורים"), it, self.port)  # המספר נעלם
        self.assertTrue(any("מספר מהכותרת" in e for e in errs)); self.assertFalse(v["title_ok"])
        errs, v = self.cn.check_explained(self.good(title_he="2 מילים מיו״ר הפד קווין וורש עשויות להפוך את שוק השוורים"), it, self.port)
        self.assertEqual(errs, []); self.assertTrue(v["title_ok"])

    def test_number_in_words_or_glued_to_letters_is_fine(self):
        # 03.12.2026: "שתי מילים" ו"רבעון רביעי" נפסלו בטעות כשנדרשו ספרות בלבד
        for title, he in (("2 Words From Fed Chair Kevin Warsh", "שתי מילים מיו״ר הפד קווין וורש"),
                          ("Deere (DE) Q4 Earnings Miss Estimates", "דיר מפספסת את התחזיות ברבעון הרביעי")):
            errs, v = self.cn.check_explained(self.good(title_he=he), dict(self.it, title=title), self.port)
            self.assertTrue(v["title_ok"], title)

    def test_model_json_with_extra_text_or_one_object_per_line(self):
        # 03.12.2026: הבדיקה השנייה נכשלה 6 פעמים על "Extra data"
        ab = load_module("auto_brief")
        self.assertEqual(ab.parse_json('[]\nאין טעויות [כלל]'), [])
        self.assertEqual(ab.parse_json('{"i": 1, "problem": "x"}\n{"i": 2, "problem": "y"}'), [{"i": 1, "problem": "x"}, {"i": 2, "problem": "y"}])
        self.assertEqual(ab.parse_json('{"a": [1, 2]}'), {"a": [1, 2]})

    def test_unfinished_second_check_does_not_publish(self):
        ab = load_module("auto_brief")
        explain = {"content": [{"type": "text", "text": json.dumps([self.good()], ensure_ascii=False)}]}
        items = [dict(self.it)]
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), mock.patch.object(self.cn, "portfolio_info", return_value=self.port), \
             mock.patch.dict(sys.modules, {"auto_brief": ab}), \
             mock.patch.object(ab, "ask", side_effect=[explain, RuntimeError("timeout"), explain, RuntimeError("timeout")]):
            log = self.cn.explain_news(items, {})
        self.assertEqual((items[0].get("level"), items[0].get("xt"), log["explained"], log["pending"]), (None, None, 0, 1))

    def test_ticker_marked_as_unrelated_is_dropped(self):
        # 03.12.2026: אמזון סומנה עם "אין בכותרות קשר ישיר לאמזון"
        port = dict(self.port, AMZN="אמזון")
        errs, v = self.cn.check_explained(self.good(tickers=[{"t": "NVDA", "how": "ישירות"},
                                                             {"t": "AMZN", "how": "נושא רגולטורי כללי, ואין קשר ישיר לאמזון."}]), self.it, port)
        self.assertEqual([x["t"] for x in v["tickers"]], ["NVDA"])

    def test_second_check_rejects_wrong_translation(self):
        # 03.12.2026: "Alleged Chinese Spy Alice Huang..." — "אלכס הואנג, החשוד" בכותרת, "אליס" בהסבר
        it = dict(self.it, title="Alleged Chinese Spy Alice Huang Asked Jensen Huang for Nvidia Job")
        good = self.good(title_he="אלכס הואנג, החשוד בריגול, ביקש מג׳נסן הואנג משרה באנבידיה",
                         what="לפי חברת קונגרס, אליס הואנג, החשודה בריגול לטובת סין, ביקשה משרה באנבידיה.")
        explain = {"content": [{"type": "text", "text": json.dumps([good], ensure_ascii=False)}]}
        verdict = {"content": [{"type": "text", "text": json.dumps([{"i": 0, "problem": "השם אליס תורגם אלכס, ובלשון זכר"}], ensure_ascii=False)}]}
        ab = load_module("auto_brief")
        items = [it]
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), mock.patch.object(self.cn, "portfolio_info", return_value=self.port), \
             mock.patch.dict(sys.modules, {"auto_brief": ab}), mock.patch.object(ab, "ask", side_effect=[explain, verdict, explain, verdict, verdict]):  # החמישי — חוות הדעת השנייה מאשרת את הטעות
            log = self.cn.explain_news(items, {})
        self.assertEqual((items[0].get("level"), items[0].get("title_he"), items[0].get("xt")), (None, None, 1))
        self.assertTrue(log["rejected"] and "תרגום הכותרת" in log["rejected"][0])

    def _run(self, items, answers):
        ab = load_module("auto_brief")
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), mock.patch.object(self.cn, "portfolio_info", return_value=self.port), \
             mock.patch.dict(sys.modules, {"auto_brief": ab}), mock.patch.object(ab, "ask", side_effect=[{"content": [{"type": "text", "text": json.dumps(a, ensure_ascii=False)}]} for a in answers]):
            return self.cn.explain_news(items, {})

    def test_title_flag_is_fixed_not_rejected(self):
        # 23.12: ארבע כותרות נפסלו בבודק השני — עכשיו כותרת מתוקנת שעוברת את הבדיקות מחליפה, והידיעה מתקבלת
        items = [dict(self.it)]
        log = self._run(items, [[self.good()],
                                [{"i": 0, "problem": "חסר המספר", "title_he_fixed": "מניית אנבידיה יורדת ב-3% אחרי שהואנג העיד"}]])
        self.assertEqual((items[0]["level"], items[0]["title_he"], log["rejected"]), ("עיקרי", "מניית אנבידיה יורדת ב-3% אחרי שהואנג העיד", []))

    def test_title_flag_that_says_no_error_is_ignored(self):
        items = [dict(self.it)]
        log = self._run(items, [[self.good()], [{"i": 0, "problem": "המקור מדבר על ירידה של 3%, וזה מתאים. לא נמצאה טעות"}]])
        self.assertEqual((items[0]["level"], log["rejected"]), ("עיקרי", []))

    def test_title_flag_without_fix_gets_second_opinion(self):
        items = [dict(self.it)]
        flag = [{"i": 0, "problem": "המשמעות השתנתה"}]
        log = self._run(items, [[self.good()], flag, [self.good()], flag, []])  # המודל החזק לא מאשר את הטעות
        self.assertEqual((items[0]["level"], log["rejected"]), ("עיקרי", []))
        self.assertTrue(log["title_second_ok"])

    def test_general_level_with_portfolio_ticker_becomes_secondary(self):
        errs, v = self.cn.check_explained(self.good(level="כללי"), self.it, self.port)
        self.assertEqual((errs, v["level"]), ([], "משני"))

    def test_dates_and_scale_words_in_titles(self):
        # 23.12: "$1 trillion" → "טריליון דולר"; "Dec. 22" → "22.12"
        self.assertEqual(self.cn.lost_title_numbers("Citi sees Anthropic revenue topping $1 trillion by 2031, backs $185 target",
                                                    "סיטי: הכנסות אנתרופיק יעברו טריליון דולר עד 2031, יעד של 185 דולר"), [])
        self.assertEqual(self.cn.lost_title_numbers("Citi sees $1 trillion", "סיטי צופה מיליארד"), ["1"])
        self.assertEqual(self.cn.lost_title_numbers("Stock Market Midday, Dec. 22", "המסחר באמצע היום, 22.12"), [])
        self.assertEqual(self.cn.lost_title_numbers("Israel buying NIS 2.6b worth of AI compute from Nebius", "ישראל קונה כוח מחשוב ב-2.6 מיליארד ש״ח מנביוס"), [])
        self.assertIn("2.6", self.cn.lost_title_numbers("Israel buying NIS 2.6b worth", "ישראל קונה ב-2 מיליארד"))
        self.assertEqual(self.cn.title_numbers("Q4 sales of 5G phones rose 12%"), {"12"})
        ab = load_module("auto_brief")
        self.assertEqual(ab.unknown_numbers("במסחר האמצעי של 22.12 המדדים עלו", "Stock Market Midday, Dec. 22"), [])
        self.assertEqual(ab.unknown_numbers("במסחר של 23.12", "Stock Market Midday, Dec. 22"), ["23.12"])

    def test_old_version_explanation_is_redone_not_shown(self):
        old = dict(self.it, title_he="ישן", what="ישן", why="ישן", tickers=[], level="כללי")  # בלי xv — גרסה 1
        cur = [dict(self.it)]
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            log = self.cn.explain_news(cur, {"d": [old]})
        self.assertEqual((log["cached"], log["pending"]), (0, 1))
        self.assertNotIn("what", cur[0])

    def test_rejected_explanation_still_gets_hebrew_title_and_gives_up_after_3(self):
        bad = self.good(what="לפי הכותרת, המניה ירדה אחרי העדות של המנכ״ל.")  # נפסל על "כותרת"
        fake = {"content": [{"type": "text", "text": json.dumps([bad], ensure_ascii=False)}]}
        ab = load_module("auto_brief")
        items = [dict(self.it)]
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), mock.patch.object(self.cn, "portfolio_info", return_value=self.port), \
             mock.patch.dict(sys.modules, {"auto_brief": ab}), mock.patch.object(ab, "ask", return_value=fake):
            self.cn.explain_news(items, {})
            self.assertEqual((items[0].get("title_he"), items[0].get("level"), items[0].get("xt")), (bad["title_he"], None, 1))
            later = [dict(self.it)]
            self.cn.explain_news(later, {"d": [dict(items[0], xt=3)]})  # אחרי 3 ניסיונות — לא מנסים שוב
            self.assertEqual((later[0].get("title_he"), ab.ask.call_count), (bad["title_he"], 2))

    def test_relevance_filter(self):
        """רק חדשות: דעה/תחזית/שיווק ופריטי שירות של חברות מחוץ לתיק — יוצאים (02.12.2026: 30 מ-100)."""
        out = ["Prediction: This Will Be Nvidia's Stock Price by the End of 2028", "Alphabet Stock Is Near a 52-Week Low. Here's Why I'd Buy the Dip.",
               "Is SoFi Stock a Buy in This Nasdaq Stock Market Correction? Here's My Honest Take.", "Earnings calendar for:",
               "Is the Stock Market Open Today? Here Are the Trading Hours for Black Friday.", "Why Is Boeing (BA) Down 1.6% Since Last Earnings Report?",
               "Mitchells & Butlers H2 2026 Earnings Call Is Live", "Corpay Stock: Is Wall Street Bullish or Bearish?",
               "$10,000 Invested in Nvidia in December Could Be Worth This Much in 5 Years", "Why is Future stock sliding today?",
               "This Chip Stock Is Beating Nvidia in 2026 and Could Soar Further in 2027", "3 AI Healthcare Stocks With Up To 24% Earnings Growth",
               "La-Z-Boy Incorporated (LZB) Stock Price, News, Quote & History", "אלביט מערכות/eslt,נסדק,יומי.אם",
               "Wall Street will remember Warren Buffett as an investing genius. I'll remember the man.",
               "If a Stock Market Crash Is Coming, Warren Buffett Recommends Investors Take These Steps to Generate Terrific Long-Term Returns",
               "Not Alphabet. Not Meta. This Is the Magnificent Seven Stock I’d Buy Right Now.", "A Recession Could Be Coming in 2027. Here's Why I'm Not Worried.",
               "The Most Shorted Stocks on Wall Street", "Most shorted stocks on Wall Street",
               "Stock Market Correction: Here's the Simple Investing Plan I'm Following Right Now"]
        keep = ["Jensen Huang admitted that Nvidia chips had been diverted to China, lawmakers say", "Tenth District Beige Book",
                "Buy the stock dip? Options market signals say wait", "Marvell Q3 Earnings Call Highlights", "Wall St ends higher as bruised AI trade steadies",
                "Yikes! Anthropic Stock Is Down 28%, but Wall Street says This Will Happen Next.", "Why is Nvidia stock falling today?",
                "12 S&P 500 stocks lost more than a fifth in November, the worst month since 2022",
                'Powell says "I\'m not worried" about inflation']
        self.assertEqual([t for t in out if self.cn.relevant(t)], [])
        self.assertEqual([t for t in keep if not self.cn.relevant(t)], [])

    def test_opinion_columns(self):
        """טור דעה ממקור מכובד: נשאר, מסומן kind=opinion, מדורג אחרי החדשות (עד 2 ליום); שיווק בסגנון Motley Fool נשאר בחוץ."""
        cn = self.cn
        now = dt.datetime.now(cn.TZ)
        mk = lambda title, src, link="https://x/y", n=0: {"title": title, "link": link + str(n), "src": src, "t": now, "desc": "", "he": False}
        wsj = "Opinion | The Fed Is Walking Into A Policy Trap"
        self.assertTrue(cn.relevant(wsj, "", "The Wall Street Journal"))
        self.assertTrue(cn.relevant("Breakingviews: Chipmakers face a reckoning", "", "Reuters"))
        self.assertTrue(cn.relevant("Why rates will fall", "https://www.ft.com/opinion/abc", "Financial Times"))
        self.assertTrue(cn.relevant("דעה: הבורסה בתל אביב צריכה רפורמה", "", "TheMarker"))
        self.assertFalse(cn.relevant("Opinion | 5 Stocks to Buy Right Now", "", "The Wall Street Journal"))  # שיווק בתוך טור
        self.assertFalse(cn.relevant("Opinion: Why I'd Buy the Dip", "", "Barron's"))
        self.assertFalse(cn.relevant("Opinion | A take", "", "Some Blog"))  # מקור לא מכובד
        self.assertFalse(cn.relevant("This Millionaire-Maker Stock Could Be Worth a Fortune", "", "Motley Fool"))
        W = "apple banana cherry dragon eagle falcon garden harbor island jungle kettle lemon mango nectar orchid pepper quartz river sunset tulip umbrella violin walnut yogurt zebra amber bishop castle desert ember forest".split()
        news = [mk(" ".join(W[i * 3:i * 3 + 3]) + " rally", "Alpha Beta Gamma Delta Epsilon Zeta Eta Theta".split()[i] + " News", n=i) for i in range(8)]
        ops = [mk("Opinion | " + ["inflation", "tariffs", "stocks", "banks"][i] + " " + " ".join(W[24 + i * 2:26 + i * 2]), "The Wall Street Journal", n=10 + i) for i in range(4)]
        with mock.patch.object(cn, "allowed", return_value=True):
            res = cn.top10(ops + news, 10)
        kinds = [r.get("kind") for r in res]
        self.assertEqual(kinds, [None] * 8 + ["opinion"] * 2)  # אחרי כל החדשות, ולא יותר משניים
        self.assertEqual(len(res), 10)
        # הנחיה: ההסבר של טור חייב להיות כדעת הכותב
        o = {"title_he": "הפד נכנס למלכודת", "what": "הפד נכנס למלכודת מדיניות.", "why": "זה משפיע על השווקים בעולם.", "tickers": [], "level": "כללי"}
        it = {"title": wsj, "he": False, "ctx": {}, "kind": "opinion"}
        errs, _ = cn.check_explained(o, it, {})
        self.assertTrue(any("דעת הכותב" in e for e in errs))
        o["what"] = "לדעת הכותב, הפד נכנס למלכודת מדיניות."
        errs, _ = cn.check_explained(o, it, {})
        self.assertFalse(any("דעת הכותב" in e for e in errs))

    def test_source_name_is_not_part_of_the_title(self):
        # 03.12.2026: "... - שוק ההון - TheMarker" ו"... מאת Investing.com" הוצגו ככותרת
        self.assertEqual(self.cn.clean_title("אחרי פיטורים של 150 עובדים, הוכרז סכסוך עבודה בטבע בכפר סבא - שוק ההון - TheMarker"),
                         "אחרי פיטורים של 150 עובדים, הוכרז סכסוך עבודה בטבע בכפר סבא")
        self.assertEqual(self.cn.clean_title("FuboTV COO sells $509,524 in stock to cover taxes by Investing.com"), "FuboTV COO sells $509,524 in stock to cover taxes")
        keep = "רונן אגסי הוא לא ג'נסן הואנג - מניית מגדל לא תיפול בגלל פרישת אגסי"
        self.assertEqual(self.cn.clean_title(keep), keep)

    def test_no_key_is_logged_not_silent(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            log = self.cn.explain_news([dict(self.it)], {})
        self.assertEqual(log["pending"], 1); self.assertTrue(log["errors"])


# ---------- מאקרו ישראל: תשובות אמיתיות מקוצרות (נלכדו 03.12.2026) ----------
BOI_BR = """SERIES_CODE,FREQ,IR_FV_TYPE,DATA_SOURCE,TIME_COLLECT,CONF_STATUS,PUB_WEBSITE,UNIT_MEASURE,UNIT_MULT,TIME_PERIOD,OBS_VALUE,RELEASE_STATUS
MNT_RIB_BOI_D,D,RIB_BOI,BOI,V,F,Y,PT,0,2026-09-02,3.5,YP
MNT_RIB_BOI_D,D,RIB_BOI,BOI,V,F,Y,PT,0,2026-09-03,3.25,YP
MNT_RIB_BOI_D,D,RIB_BOI,BOI,V,F,Y,PT,0,2026-12-02,3.25,YP
MNT_RIB_BOI_D,D,RIB_BOI,BOI,V,F,Y,PT,0,2026-12-03,3.25,YP
"""
BOI_EXR = """SERIES_CODE,FREQ,BASE_CURRENCY,COUNTER_CURRENCY,UNIT_MEASURE,DATA_TYPE,DATA_SOURCE,TIME_COLLECT,CONF_STATUS,PUB_WEBSITE,UNIT_MULT,COMMENTS,TIME_PERIOD,OBS_VALUE,RELEASE_STATUS
RER_USD_ILS,D,USD,ILS,ILS,OF00,BOI_MRKT,V,F,Y,0,,{d1},3.258,YP
RER_USD_ILS,D,USD,ILS,ILS,OF00,BOI_MRKT,V,F,Y,0,,{d2},3.27,YP
RER_EUR_ILS,D,EUR,ILS,ILS,OF00,BOI_MRKT,V,F,Y,0,,{d1},3.5407,YP
RER_EUR_ILS,D,EUR,ILS,ILS,OF00,BOI_MRKT,V,F,Y,0,,{d2},3.5405,YP
"""
BOI_ZCM = """SERIES_CODE,FREQ,NOMINAL_REAL,TIME_PERIOD_TYPE,DATA_TYPE,MODEL_TYPE,TIME_TO_MATURITY,FCT_TOPIC,FCT_SOURCE,DATA_SOURCE,TIME_COLLECT,CONF_STATUS,PUB_WEBSITE,UNIT_MEASURE,UNIT_MULT,TIME_PERIOD,OBS_VALUE,RELEASE_STATUS
ZC_TSB_ZND_02Y_MA,M,N,_Z,ZC_YTM,M_T,Y2T2,_Z,_Z,BOI_IS,A,F,Y,PT,0,2026-10,3.4453464143,YP
ZC_TSB_ZND_02Y_MA,M,N,_Z,ZC_YTM,M_T,Y2T2,_Z,_Z,BOI_IS,A,F,Y,PT,0,2026-11,3.368920029,YP
ZC_TSB_ZND_05Y_MA,M,N,_Z,ZC_YTM,M_T,Y5T5,_Z,_Z,BOI_IS,A,F,Y,PT,0,2026-10,3.8611,YP
ZC_TSB_ZND_05Y_MA,M,N,_Z,ZC_YTM,M_T,Y5T5,_Z,_Z,BOI_IS,A,F,Y,PT,0,2026-11,3.8302,YP
ZC_TSB_ZND_10Y_MA,M,N,_Z,ZC_YTM,M_T,Y10T10,_Z,_Z,BOI_IS,A,F,Y,PT,0,2026-10,4.2378932973,YP
ZC_TSB_ZND_10Y_MA,M,N,_Z,ZC_YTM,M_T,Y10T10,_Z,_Z,BOI_IS,A,F,Y,PT,0,2026-11,4.2685143957,YP
EXP_EXB_ZD_5Y_MA,M,_Z,_Z,EXP,_Z,Y5T5,_Z,_Z,BOI_IS,A,F,Y,PT,0,2026-10,1.8911,YP
EXP_EXB_ZD_5Y_MA,M,_Z,_Z,EXP,_Z,Y5T5,_Z,_Z,BOI_IS,A,F,Y,PT,0,2026-11,1.8646727101,YP
"""
BOI_LBM = """SERIES_CODE,MAIN_SUBJECT,SUBJECT,FREQ,ADJUSTMENT,UNIT_MEASURE,DATA_SOURCE,UNIT_MULT,CONF_STATUS,TIME_PERIOD,OBS_VALUE,RELEASE_STATUS
UE_R_M_SA,UE,UE4,M,Y,PT,CBS,0,F,2026-09,3.0102,YP
UE_R_M_SA,UE,UE4,M,Y,PT,CBS,0,F,2026-10,3.06074276122535,YP
"""
CBS_CPI = {"month": [{"code": 120010, "name": "מדד המחירים לצרכן - כללי", "date": [
    {"year": 2026, "percent": -0.1, "percentYear": 1.1, "currBase": {"baseDesc": "2024 ממוצע", "value": 105.2}, "prevBase": None, "month": 10, "monthDesc": "אוקטובר"},
    {"year": 2026, "percent": -0.5, "percentYear": 1.6, "currBase": {"baseDesc": "2024 ממוצע", "value": 105.3}, "prevBase": None, "month": 9, "monthDesc": "ספטמבר"}]}],
    "quarter": None, "paging": {"total_items": 2}}
def _cbs_series(sid, time, pts):
    return {"id": sid, "ffu_num": None, "time": time, "data": {"value": 1, "name": "מקורי"}, "unit": {"value": 9, "name": "מיליוני דולרים"},
            "precis": 1, "update": "2026-11-16", "obs": [{"TimePeriod": p, "Value": v} for p, v in pts]}
CBS_GDP = {"DataSet": {"Series": [_cbs_series(64043, {"value": 2, "name": "רבע"},
           [("2026-09", 468609.4), ("2026-06", 459666.7), ("2026-03", 441803.7)])]}}
MON = {"value": 3, "name": "חודש"}
CBS_TRADE = {"DataSet": {"Series": [_cbs_series(19, MON, [("2026-10", 5411.2), ("2026-09", 5639.3)]),
                                    _cbs_series(80, MON, [("2026-10", 10587.4), ("2026-09", 9755.3)]),
                                    _cbs_series(5, MON, [("2026-10", 5176.2), ("2026-09", 4116.0)])]}}

def _boi(rows):
    return "SERIES_CODE,FREQ,TIME_PERIOD,OBS_VALUE\n" + "".join(f"{c},{f},{t},{v}\n" for c, f, t, v in rows)
_CURVE = [(f"ZC_TSB_Z{k}D_{m:02d}Y_MA", "M", t, round(base + (0.05 * m if k == "N" else 0.04 * m) - (0.0 if t == "2026-11" else 0.3), 2))
          for m in (1, 2, 3, 4, 5, 7, 10, 15, 20) for k, base in (("N", 3.0), ("R", 1.2)) for t in ("2025-11", "2026-11") if not (k == "N" and m == 20)]
BOI_ZCM_FULL = _boi(_CURVE)
BOI_EXP = _boi([("EXP_EXP_01Y_BI_MA", "M", "2026-10", 1.74), ("EXP_EXP_01Y_BI_MA", "M", "2026-11", 1.75), ("SPF_FCT_CP_01Y_AVG_MA", "M", "2026-10", 2.08),
                ("SPF_FCT_CP_01Y_AVG_MA", "M", "2026-11", 2.2), ("EXP_EXB_ZD_10Y_MA", "M", "2026-10", 1.95), ("EXP_EXB_ZD_10Y_MA", "M", "2026-11", 1.9)])
BOI_PS = _boi([("MOF_DEF_NO_CREDIT_Q_N", "Q", t, v) for t, v in (("2024-Q4", -42881.5), ("2025-Q1", 3849.6), ("2025-Q2", -36220.6), ("2025-Q3", -23945.0),
               ("2025-Q4", -42286.7), ("2026-Q1", 13433.4), ("2026-Q2", -20093.3), ("2026-Q3", -22845.4))] +
              [("DEF_TOTAL_R_GDP_A", "A", "2024", -8.93), ("DEF_TOTAL_R_GDP_A", "A", "2025", -6.53)])
BOI_DEBT = _boi([("CRA_OUT_0186_R_GDP", "Q", t, v) for t, v in (("2025-Q2", 70.7), ("2025-Q3", 71.5), ("2025-Q4", 72.4), ("2026-Q1", 74.0), ("2026-Q2", 75.53))] +
                [("CRA_OUT_0204_R_GDP", "Q", t, v) for t, v in (("2025-Q2", 42.0), ("2025-Q3", 42.1), ("2025-Q4", 42.3), ("2026-Q1", 42.46), ("2026-Q2", 42.58))])


BOI_BOP = _boi([("BOP_N47210N3_Q", "Q", t, v) for t, v in (("2025-Q4", 136.1), ("2026-Q1", -22802.5), ("2026-Q2", 525.7))])


class IsraelMacro(unittest.TestCase):
    """מאקרו ישראל (בנק ישראל, הלמ״ס): פענוח, טווח סביר, ערך ישן נפסל, כשל — נשאר הערך הקודם."""
    TODAY = dt.date(2026, 12, 3)

    def setUp(self):
        self.im = load_module("collect_israel_macro")
        self.pay = {"/BR/": BOI_BR, "/EXR/": BOI_EXR.format(d1="2026-12-02", d2="2026-12-03"), "/ZCM/": BOI_ZCM, "/LBM/": BOI_LBM,
                    "index/data/price": json.dumps(CBS_CPI, ensure_ascii=False), "id=64043": json.dumps(CBS_GDP, ensure_ascii=False),
                    "id=19,80,5": json.dumps(CBS_TRADE, ensure_ascii=False)}
        # לפני /ZCM/ הכללי: העקום המלא והציפיות (מילון — הסדר קובע)
        self.pay = dict([("ZC_TSB_ZND_01Y_MA+", BOI_ZCM_FULL), ("EXP_EXP_01Y_BI_MA+", BOI_EXP), ("/PS/", BOI_PS), ("/DEBT_AGG/", BOI_DEBT), ("/BOP/", BOI_BOP)] + list(self.pay.items()))
        self.calls = []

    def get(self, url):
        self.calls.append(url)
        for k, v in self.pay.items():
            if k in url:
                if isinstance(v, Exception):
                    raise v
                return v
        raise AssertionError("כתובת לא צפויה: " + url)

    def run_main(self, prev=None):
        out = pathlib.Path(tempfile.mkdtemp()) / "israel_macro.json"
        if prev is not None:
            out.write_text(json.dumps(prev, ensure_ascii=False), encoding="utf-8")
        rc = self.im.main(["--out", str(out)], get=self.get, today=self.TODAY)
        return rc, (json.loads(out.read_text(encoding="utf-8")) if out.exists() else None), out

    def test_parses_real_payloads(self):
        rc, d, _ = self.run_main()
        self.assertEqual(rc, 0); self.assertEqual(d["missing"], [])
        I = d["items"]
        self.assertEqual(len(I), 23)
        self.assertEqual((I["nonres_eq"]["v"], I["nonres_eq"]["prev"], I["nonres_eq"]["date"], I["nonres_eq"]["unit"]), (0.53, -22.8, "רבעון 2 2026", "מיליארד $"))
        self.assertEqual((I["deficit_12m"]["v"], I["deficit_12m"]["prev"], I["deficit_12m"]["date"]), (-71.8, -99.2, "רבעון 3 2026"))
        self.assertEqual((I["deficit_gg_gdp"]["v"], I["deficit_gg_gdp"]["date"]), (-6.5, "2025"))
        self.assertEqual((I["biz_debt_gdp"]["v"], I["biz_debt_gdp"]["prev"], I["hh_debt_gdp"]["v"]), (75.5, 70.7, 42.6))
        self.assertEqual((I["exp_1y"]["v"], I["spf_1y"]["v"], I["be_10y"]["v"]), (1.75, 2.2, 1.9))
        c = I["curve_full"]
        self.assertEqual((len(c["rows"]), c["date"], c["y1"], c["v"]), (9, "11.2026", "11.2025", 3.5))
        self.assertEqual(c["rows"][-1], {"m": 20, "real": 2.0, "real_y1": 1.7})
        self.assertEqual((I["boi_rate"]["v"], I["boi_rate"]["prev"], I["boi_rate"]["changed"], I["boi_rate"]["chg"]), (3.25, 3.5, "03.09.2026", -0.25))
        self.assertEqual((I["cpi_m"]["v"], I["cpi_12m"]["v"], I["cpi_12m"]["prev"], I["cpi_12m"]["date"]), (-0.1, 1.1, 1.6, "10.2026"))
        self.assertEqual((I["gdp_q"]["v"], I["gdp_q"]["prev"], I["gdp_q"]["date"]), (8.0, 17.2, "רבעון 3 2026"))
        self.assertEqual((I["exports"]["v"], I["imports"]["v"], I["trade_bal"]["v"], I["trade_bal"]["prev"]), (5.41, 10.59, -5.18, -4.12))
        self.assertEqual((I["il_10y"]["v"], I["il_10y"]["chg"], I["il_2y"]["v"]), (4.27, 0.03, 3.37))
        self.assertEqual((I["unemp"]["v"], I["usdils_boi"]["v"], I["usdils_boi"]["date"]), (3.1, 3.27, "03.12.2026"))
        self.assertTrue(all(o["src"] and o["url"].startswith("https://") for o in I.values()))

    def test_period_parsing(self):
        self.assertEqual(self.im.period("2026-Q3"), ("Q", dt.date(2026, 7, 1)))
        self.assertEqual(self.im.period_end("Q", dt.date(2026, 7, 1)), dt.date(2026, 9, 30))
        self.assertEqual(self.im.parse_boi_csv(BOI_LBM)["UE_R_M_SA"][-1][:2], ("M", dt.date(2026, 10, 1)))
        self.assertEqual(self.im.parse_cbs_series(json.dumps(CBS_GDP))[64043][-1][:2], ("Q", dt.date(2026, 7, 1)))

    def test_out_of_range_rejected_and_previous_kept(self):
        bad = json.loads(json.dumps(CBS_CPI)); bad["month"][0]["date"][0]["percent"] = 4.5
        self.pay["index/data/price"] = json.dumps(bad)
        rc, d, _ = self.run_main()
        self.assertEqual(rc, 0); self.assertNotIn("cpi_m", d["items"]); self.assertIn("cpi_12m", d["items"])
        self.assertTrue(any(m.startswith("cpi_m:") and "מחוץ לטווח" in m for m in d["missing"]))
        prev_cpi = {"he": "x", "v": -0.5, "unit": "%", "freq": "M", "date": "09.2026", "asof": "2026-09-30", "src": "s", "url": "https://x"}
        rc, d, _ = self.run_main({"items": {"cpi_m": prev_cpi}})
        self.assertEqual(d["items"]["cpi_m"], prev_cpi)
        self.assertTrue(any("נשאר הערך מ-09.2026" in m for m in d["missing"]))

    def test_stale_daily_rejected(self):
        self.pay["/EXR/"] = BOI_EXR.format(d1="2026-11-19", d2="2026-11-20")
        rc, d, _ = self.run_main()
        self.assertNotIn("usdils_boi", d["items"]); self.assertNotIn("eurils_boi", d["items"])
        self.assertTrue(any("נתון ישן" in m for m in d["missing"]))
        self.assertIn("boi_rate", d["items"])

    def test_fetch_failure_keeps_previous_unless_too_old(self):
        self.pay["index/data/price"] = TimeoutError("timed out")
        ok = {"he": "x", "v": 1.6, "unit": "%", "freq": "M", "date": "09.2026", "asof": "2026-09-30", "src": "s", "url": "https://x"}
        old = dict(ok, date="01.2026", asof="2026-01-31")
        rc, d, _ = self.run_main({"items": {"cpi_12m": ok, "cpi_m": old}})
        self.assertEqual(rc, 0)
        self.assertEqual(d["items"]["cpi_12m"], ok); self.assertNotIn("cpi_m", d["items"])
        self.assertTrue(any(m.startswith("cpi_m:") and "TimeoutError" in m for m in d["missing"]))

    def test_trade_mismatch_rejected(self):
        bad = json.loads(json.dumps(CBS_TRADE)); bad["DataSet"]["Series"][2]["obs"][0]["Value"] = 4000.0
        self.pay["id=19,80,5"] = json.dumps(bad)
        rc, d, _ = self.run_main()
        self.assertFalse({"exports", "imports", "trade_bal"} & set(d["items"]))

    def test_total_failure_keeps_file_and_exits_1(self):
        for k in self.pay:
            self.pay[k] = OSError("down")
        prev = {"generated": "2026-12-01T00:00:00+00:00", "items": {}, "missing": []}
        rc, d, _ = self.run_main(prev)
        self.assertEqual(rc, 1); self.assertEqual(d, prev)
        self.assertEqual(len(set(self.calls)), len(self.calls))  # כל כתובת נשאבת פעם אחת בריצה


class AutoIsrael(unittest.TestCase):
    """סקירת השוק הישראלי: עובדות, בדיקת מספרים, פרק חסר, ניסיון חוזר ושמירת הסקירה הקודמת, בלי מפתח."""
    NOW = dt.datetime(2026, 12, 4, 9, 0, tzinfo=dt.timezone.utc)

    def test_garbled_text_and_wrong_month(self):
        ai = load_module("auto_israel")
        fj = '{"unemp": {"v": 3.1, "date": "10.2026"}}'
        self.assertEqual(len(ai.garble_errors("שיעור האבטלה ביוני 2026... עומד על 3.1%", fj)), 2)
        self.assertEqual(ai.garble_errors("שיעור האבטלה באוקטובר 2026 עמד על 3.1%", fj), [])

    def test_old_rate_cut_not_described_as_new(self):
        ai = load_module("auto_israel")
        F = {"today": "04.12.2026", "macro": {"boi_rate": {"v": 3.25, "in_effect_since": "03.09.2026"}}}
        self.assertTrue(ai.rate_errors("ובנק ישראל הוריד את הריבית ל-3.25%", F))
        self.assertEqual(ai.rate_errors("הריבית עומדת על 3.25%, בתוקף מאז 03.09", F), [])
        self.assertEqual(ai.rate_errors("בנק ישראל הוריד את הריבית ל-3.25% ב-03.09", F), [])
        self.assertEqual(ai.rate_errors("השוק יעקוב אחרי הציפיות להורדת ריבית ואחרי השאלה אם בנק ישראל יוריד את הריבית", F), [])  # מבט קדימה — מותר

    def test_dollar_change_checked_against_official_rate(self):
        ai = load_module("auto_israel")
        # 18.12.2026: יאהו — 3.32 אחרי סגירה קודמת של 3.39 (‎-2.03%); השער היציג של 17.12 היה 3.363
        F = {"fx": {"USDILS": {"date": "18.12.2026", "last": 3.32, "d1_pct": -2.03}},
             "macro": {"usdils_boi": {"v": 3.363, "date": "17.12.2026", "prev": 3.379, "prev_date": "16.12.2026"}}}
        ai.official_fx(F)
        self.assertEqual(F["fx"]["USDILS"]["d1_pct"], -1.28)
        self.assertIn("17.12.2026", F["fx"]["USDILS"]["d1_basis"])
        # השער היציג של אותו יום כבר פורסם — הבסיס הוא השער היציג הקודם
        F = {"fx": {"USDILS": {"date": "18.12.2026", "last": 3.32, "d1_pct": -2.05}},
             "macro": {"usdils_boi": {"v": 3.321, "date": "18.12.2026", "prev": 3.363, "prev_date": "17.12.2026"}}}
        ai.official_fx(F)
        self.assertEqual(F["fx"]["USDILS"]["d1_pct"], -1.28)
        # שינוי שתואם את השער היציג — נשאר כמו שהוא
        F = {"fx": {"USDILS": {"date": "18.12.2026", "last": 3.32, "d1_pct": -1.2}}, "macro": {"usdils_boi": {"v": 3.363, "date": "17.12.2026"}}}
        ai.official_fx(F)
        self.assertEqual(F["fx"]["USDILS"], {"date": "18.12.2026", "last": 3.32, "d1_pct": -1.2})
        ai.official_fx({"fx": {}, "macro": {}})  # אין נתונים — לא נופל

    def test_shekel_direction_and_week_wording(self):
        ai = load_module("auto_israel")
        self.assertEqual(ai.shekel_errors("השקל מתחזק", {"fx": {"USDILS": {"d1_pct": 0.37, "week_pct": -0.5}}}), [])  # מגמה שבועית — מותר
        F = {"fx": {"USDILS": {"d1_pct": 0.37}}}
        self.assertTrue(ai.shekel_errors("הריבית יורדת והשקל מתחזק", F))
        self.assertEqual(ai.shekel_errors("השקל נחלש מעט מול הדולר", F), [])
        self.assertEqual(ai.shekel_errors("השקל מתחזק", {"fx": {"USDILS": {"d1_pct": -0.2}}}), [])

    def setUp(self):
        self.ai = load_module("auto_israel")
        self.F = {"macro": {"boi_rate": {"he": "ריבית", "v": 4.25, "unit": "%", "date": "11.2026"}},
                  "indices": {"TA35": {"he": "ת״א 35", "date": "03.12.2026", "last": 3500.5, "d1_pct": 3.37, "week_pct": 8.03}},
                  "fx": {}, "stocks": [], "news": [], "today": "04.12.2026", "weekday": "שישי"}
        self.good = {"headline": "מדד ת״א 35 עלה בחדות ביום המסחר האחרון ושבוע חזק לשוק המקומי",
                     "sections": [{"id": i, "title": "x", "html": "<p>" + "הריבית עומדת על 4.25% והמדד עלה 3.37% ביום האחרון. " * 2 + "</p>"}
                                  for i in self.ai.IDS]}

    def tmp_root(self):
        d = pathlib.Path(tempfile.mkdtemp())
        (d / "data").mkdir()
        return d

    def test_facts_build_from_empty_data(self):
        with mock.patch.object(self.ai.B, "ROOT", self.tmp_root()):
            F = self.ai.build_facts(self.NOW)
        self.assertEqual((F["macro"], F["indices"], F["stocks"], F["news"]), ({}, {}, [], []))

    def test_facts_keep_only_explained_recent_news(self):
        d = self.tmp_root()
        hot = {"days": [{"date": "01.12.2026", "items": [{"title_he": "ישן", "what": "w", "why": "y", "level": "עיקרי"}]},
                        {"date": "03.12.2026", "items": [{"title_he": "משני", "what": "w", "why": "y", "level": "משני"},
                                                         {"title_he": "בלי הסבר", "level": "עיקרי"},
                                                         {"title_he": "ראשי", "what": "w", "why": "y", "level": "עיקרי"}]}]}
        (d / "data/hotnews_il.json").write_text(json.dumps(hot, ensure_ascii=False), encoding="utf-8")
        with mock.patch.object(self.ai.B, "ROOT", d):
            F = self.ai.build_facts(self.NOW)
        self.assertEqual([n["title"] for n in F["news"]], ["ראשי", "ישן", "משני"])

    def test_many_paragraphs_allowed_but_none_rejected(self):
        ok = json.loads(json.dumps(self.good, ensure_ascii=False))
        p = "<p>הריבית עומדת על 4.25% והמדד עלה 3.37% ביום האחרון.</p>"
        ok["sections"][0]["html"] = p * 5
        self.assertEqual(self.ai.validate(ok, self.F), [])
        ok["sections"][0]["html"] = "הריבית עומדת על 4.25% והמדד עלה 3.37% ביום האחרון בלי פסקה בכלל."
        self.assertTrue(any("פסקה" in e for e in self.ai.validate(ok, self.F)))

    def test_scrub_drops_only_sentence_with_invented_number(self):
        bad = json.loads(json.dumps(self.good, ensure_ascii=False))
        eq = [x for x in bad["sections"] if x["id"] == "equities"][0]
        eq["html"] = "<p>הריבית עומדת על 4.25% והמדד עלה 3.37% ביום האחרון. הפער הוא 0.66 נקודות. המדד עלה 3.37% ביום האחרון והריבית 4.25%.</p>"
        res, log = self.ai.run("m", None, self.F, self.NOW, fake=lambda: (bad, {}), fake_verify=lambda *a: [])
        self.assertIsNotNone(res)
        h = [x for x in res["sections"] if x["id"] == "equities"][0]["html"]
        self.assertNotIn("0.66", h); self.assertIn("3.37%", h)
        self.assertTrue(log["attempts"][-1].get("scrubbed"))
        self.assertIsNone(self.ai.scrub_unknown(bad, ["כותרת: מספרים שאינם בעובדות: 1.5"]))
        self.assertIsNone(self.ai.scrub_unknown(bad, ["equities: חסרה פסקה"]))
        q = self.ai.scrub_unknown(bad, ["equities: כיוון שגוי: 'הפער הוא 0.66 נקודות' — בנתונים ירידה"])
        self.assertNotIn("0.66", [x for x in q["sections"] if x["id"] == "equities"][0]["html"])

    def test_flagged_section_dropped_rest_published(self):
        calls = {"n": 0}

        def fv():
            calls["n"] += 1
            return [{"section": "geo", "verdict": "שגוי", "problem": "אירוע שלא מופיע בעובדות"}] if calls["n"] <= 2 else []
        res, log = self.ai.run("m", None, self.F, self.NOW, fake=lambda: (self.good, {}), fake_verify=fv)
        self.assertIsNotNone(res)
        self.assertNotIn("geo", [s["id"] for s in res["sections"]]); self.assertEqual(len(res["sections"]), 5)

    def test_verifier_confirmations_are_not_errors(self):
        out = [{"section": "equities", "problem": "ת״א 35: עלייה שבועית 6.34% – תואם."},
               {"section": "rates", "problem": "הדולר-שקל ירד ב-1.8% בשבוע, אך הסקירה מציינת עלייה"},
               {"section": "geo", "problem": "אין סתירה; תקין."},
               {"section": "macro", "verdict": "תקין", "problem": "צמיחה 8.0% לעומת 17.2% — נכון, אבל הניסוח תקין"},
               {"section": "macro", "problem": "האבטלה עלתה ל-3.1%, אך זה נכון. (ללא שגיאה)"}]
        errs = self.ai.verify_review(self.good, "{}", None, "m", fake_verify=lambda: out)
        self.assertEqual(len(errs), 1); self.assertIn("rates", errs[0])

    def test_valid_passes_invented_number_fails(self):
        self.assertEqual(self.ai.validate(self.good, self.F), [])
        bad = json.loads(json.dumps(self.good, ensure_ascii=False))
        bad["sections"][0]["html"] = bad["sections"][0]["html"].replace("4.25%", "7.77%")
        self.assertTrue(any("7.77" in e for e in self.ai.validate(bad, self.F)))

    def test_missing_section_and_bad_link_rejected(self):
        bad = json.loads(json.dumps(self.good, ensure_ascii=False))
        bad["sections"].pop()
        self.assertTrue(any("חסר פרק watch" in e for e in self.ai.validate(bad, self.F)))
        bad = json.loads(json.dumps(self.good, ensure_ascii=False))
        bad["sections"][1]["html"] = bad["sections"][1]["html"].replace("<p>", '<p><a href="http://x.com">x</a> ', 1)
        self.assertTrue(any("קישור" in e for e in self.ai.validate(bad, self.F)))

    def test_wrong_direction_rejected(self):
        bad = json.loads(json.dumps(self.good, ensure_ascii=False))
        bad["sections"][2]["html"] = "<p>" + "המדד ירד 3.37% ביום האחרון בשוק המקומי והמסחר היה עשיר. " * 2 + "</p>"
        self.assertTrue(any("כיוון שגוי" in e for e in self.ai.validate(bad, self.F)))

    def test_second_check_rejects_then_accepts(self):
        seq = iter([(self.good, {}), (self.good, {})])
        verdicts = iter([[{"section": "rates", "problem": "השקל לא התחזק"}], []])
        res, log = self.ai.run("m", "k", self.F, self.NOW, fake=lambda: next(seq), fake_verify=lambda: next(verdicts))
        self.assertEqual((log["source"], len(log["attempts"])), ("model", 2))
        self.assertIn("בדיקה שנייה", log["attempts"][0]["errors"][0])

    def test_second_check_failure_does_not_publish(self):
        def boom():
            raise RuntimeError("timeout")
        res, log = self.ai.run("m", "k", self.F, self.NOW, fake=lambda: (self.good, {}), fake_verify=boom)
        self.assertNotEqual(log.get("source"), "model")

    def test_retry_then_ok(self):
        bad = json.loads(json.dumps(self.good, ensure_ascii=False))
        bad["sections"].pop()
        seq = iter([(bad, {}), (self.good, {})])
        res, log = self.ai.run("m", "k", self.F, self.NOW, fake=lambda: next(seq))
        self.assertEqual(log["source"], "model")
        self.assertEqual(len(log["attempts"]), 2)
        self.assertEqual([x["title"] for x in res["sections"]], [t for _, t in self.ai.SECTIONS])

    def test_failure_keeps_previous(self):
        d = self.tmp_root()
        old = dict(json.loads(json.dumps(self.good, ensure_ascii=False)), generated="2026-12-03T09:00", asof="02.12.2026", src="s")
        (d / "data/israel_review.json").write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
        bad = json.loads(json.dumps(self.good, ensure_ascii=False))
        bad["headline"] = "קצר"
        with mock.patch.object(self.ai.B, "ROOT", d):
            res, log = self.ai.run("m", "k", self.F, self.NOW, fake=lambda: (bad, {}))
        self.assertEqual((res["headline"], res["generated"], log["source"]), (self.good["headline"], "2026-12-03T09:00", "kept-previous"))
        self.assertIn("כותרת", res["log"]["rejected"])
        # סקירה קודמת שכבר לא עוברת את הבדיקות — לא נשארת
        (d / "data/israel_review.json").write_text(json.dumps(dict(old, headline="ישנה"), ensure_ascii=False), encoding="utf-8")
        with mock.patch.object(self.ai.B, "ROOT", d):
            res, _ = self.ai.run("m", "k", self.F, self.NOW, fake=lambda: (bad, {}))
        self.assertEqual(res["sections"], [])

    def test_recent_model_review_survives_failure_twice(self):
        d = self.tmp_root()
        gen = (self.NOW - dt.timedelta(hours=5)).isoformat(timespec="minutes")
        old = dict(json.loads(json.dumps(self.good, ensure_ascii=False)), headline="ישנה", generated=gen, log={"source": "model"})
        (d / "data/israel_review.json").write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
        bad = dict(json.loads(json.dumps(self.good, ensure_ascii=False)), headline="קצר")
        with mock.patch.object(self.ai.B, "ROOT", d):
            res, log = self.ai.run("m", "k", self.F, self.NOW, fake=lambda: (bad, {}))
            self.assertEqual((res["headline"], log["kept_from"]), ("ישנה", "model"))
            (d / "data/israel_review.json").write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
            res2, _ = self.ai.run("m", "k", self.F, self.NOW, fake=lambda: (bad, {}))
        self.assertEqual(len(res2["sections"]), len(old["sections"]))

    def test_no_key_writes_nothing(self):
        d = self.tmp_root()
        with mock.patch.object(self.ai, "ROOT", d), mock.patch.object(self.ai.B, "ROOT", d), \
             mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            self.assertEqual(self.ai.main(["--mode", "live"]), 0)
        self.assertEqual(list((d / "data").iterdir()), [])


class CompanyWeeklyIL(unittest.TestCase):
    """סיכום שבועי למניות ישראל: עובדות בלי רשת, בדיקת מספרים, והתיק נשאר כפי שהיה."""
    NOW = dt.datetime(2026, 12, 4, 9, 0, tzinfo=dt.timezone.utc)

    def setUp(self):
        self.cw = load_module("company_weekly")
        row = {"he": "לאומי", "px": {"last": 74.24, "d1": 2.97, "w": 72.49, "m": 73.36, "ytd": 70.2}, "pxDate": "03.12.2026"}
        content = {"he": "בנק לאומי", "verdict": {"score": 7.5, "label": "חיובי"}}
        hot = [{"date": "03.12.2026", "items": [{"title_he": "ידיעה על לאומי", "what": "הבנק פרסם", "tickers": ["LUMI"]},
                                                {"title_he": "אחר", "what": "w", "tickers": ["ESLT"]},
                                                {"title_he": "בלי הסבר", "tickers": ["LUMI"]}]},
               {"date": "20.11.2026", "items": [{"title_he": "ישן", "what": "w", "tickers": ["LUMI"]}]}]
        self.F = self.cw.il_facts_for("LUMI", self.NOW, row, content, hot)

    def test_il_facts(self):
        F = self.F
        self.assertEqual((F["company"], F["price"]["last"], F["price"]["change_week"], F["price"]["change_day"]), ("בנק לאומי", 74.24, "+2.40%", "+2.97%"))
        self.assertEqual(F["analysis_verdict"], {"score": 7.5, "label": "חיובי"})
        self.assertEqual([n["title"] for n in F["news"]], ["ידיעה על לאומי"])

    def test_il_number_check(self):
        good = "מניית בנק לאומי עלתה 2.40% השבוע ונסגרה ב-74.24 שקלים, והניתוח נותן לה ציון 7.5 בתווית חיובי."
        self.assertEqual(self.cw.check(good, self.F), [])
        self.assertTrue(any("9.99" in e for e in self.cw.check(good.replace("2.40", "9.99"), self.F)))

    def test_portfolio_facts_unchanged(self):
        F = self.cw.facts_for("AAPL", self.NOW, {"AAPL": {"px": {"last": 110.0, "w": 100.0, "m": 100.0}}}, {}, {}, [], "אפל")
        self.assertEqual((F["price"]["change_week"], F["ticker"], "analysis_verdict" in F), ("+10.00%", "AAPL", False))


class PaywallSources(unittest.TestCase):
    """חדשות רק מאתרים פתוחים: אתר עם חומת תשלום נחסם גם אם מתאים לרשימה המותרת."""

    def test_paywall_blocked_free_allowed(self):
        cn = load_module("collect_news")
        for s in ("WSJ", "Bloomberg.com", "Barron's", "TheMarker", "Financial Times", "MarketWatch", "Seeking Alpha"):
            self.assertFalse(cn.allowed(s), s)
        for s in ("Globes", "כלכליסט", "Yahoo Finance", "Reuters", "CNBC", "AP News", "ynet", "ביזפורטל"):
            self.assertTrue(cn.allowed(s), s)
        ok = load_module("collect_research").allowed_fn()
        self.assertFalse(ok("WSJ")); self.assertTrue(ok("Yahoo Finance")); self.assertFalse(ok("The Motley Fool"))
        self.assertFalse(cn.allowed("TradingView")); self.assertFalse(cn.allowed("TipRanks"))
        self.assertTrue(cn.is_opinion("Is Nvidia stock a buy after earnings?", "", "The Motley Fool"))


class Scenarios(unittest.TestCase):
    """שלושה תרחישים: היוון, טווח תחזיות, קובץ האנליסטים."""

    def test_dcf_and_trio(self):
        vs = load_module("val_scenarios")
        self.assertAlmostEqual(vs.dcf_ps(10, 0.0, 0.10, years=1, fade=0), 10 / 1.1 + 10 * 1.025 / 0.075 / 1.1, places=6)
        self.assertLess(vs.dcf_ps(10, 0.05, 0.12), vs.dcf_ps(10, 0.05, 0.10))
        import pandas as pd
        df = pd.DataFrame({"avg": [5.0], "low": [5.0], "high": [5.0]}, index=["+1y"])
        self.assertEqual([round(x, 2) for x in vs.trio_from(df, "+1y")], [4.5, 5.0, 5.5])  # אנליסט אחד — ±10%

    def test_analysts_file_clean(self):
        A = json.loads((ROOT / "content" / "val" / "analysts.json").read_text(encoding="utf-8"))
        bad = re.compile(r"לא נמצא|לא אומת|יש לאמת|capex|\bEPS\b|\bBuy\b|\bHold\b")
        for t, v in A.items():
            for k, line in (v.get("he") or {}).items():
                self.assertFalse(line and bad.search(line), f"{t}.{k}: {line}")
            for n in v.get("notes") or []:
                self.assertRegex(n.get("date") or "", r"^\d\d\.\d\d\.\d{4}$", t)


class ScenarioRuleV2(unittest.TestCase):
    """כלל תרחישים עקבי ומתון, מתחרות ידניות, מכפיל עצמי ושער איכות (בלי רשת)."""

    def setUp(self):
        self.vs = load_module("val_scenarios")

    def test_scenario_rule_no_compounding(self):
        vs = self.vs
        es = vs.shrink3([12.27, 16.654, 18.785])  # NVDA: הקצוות מוקטנים ל-70%
        self.assertAlmostEqual(es[0], 16.654 + 0.7 * (12.27 - 16.654), places=6)
        m = vs.mult_scen(8.0, [13.0, 20.0, 27.0])
        self.assertTrue(m[0] <= m[1] <= m[2])
        self.assertAlmostEqual(m[1], 14.0)  # (own + חציון) / 2
        self.assertGreaterEqual(m[0], 14.0 * 0.85 - 1e-9)  # חיתוך לרצועה
        self.assertLessEqual(m[2], 14.0 * 1.20 + 1e-9)
        v = [es[i] * m[i] for i in range(3)]
        self.assertLessEqual(v[2] / v[0], 2.0)  # עבר: 4.7 (קצוות מוכפלים)
        raw = [12.27 * 8.0, 16.654 * 14.0, 18.785 * 27.0]
        self.assertGreater(raw[2] / raw[0], 4)

    def test_mult_scen_without_own(self):
        m = self.vs.mult_scen(None, [10.0, 15.0, 30.0])
        self.assertEqual(m[1], 15.0)
        self.assertAlmostEqual(m[2], 15.0 * 1.2)
        self.assertGreaterEqual(m[0], 15.0 * 0.85 - 1e-9)

    def test_compress_and_growth_and_targets(self):
        vs = self.vs
        c = vs.compress([50.0, 100.0, 400.0], 2.5)
        self.assertEqual(c[1], 100.0)
        self.assertLessEqual(c[2] / c[0], 2.5)
        self.assertEqual(vs.compress([90.0, 100.0, 120.0], 2.5), [90.0, 100.0, 120.0])
        g = vs.growth_scen(100.0, 50.0, 200.0)
        self.assertEqual(g, [70.0, 100.0, 160.0])
        self.assertEqual(vs.clean_targets([54, 160, 149128.0, 3], 106.5), [54, 160])  # טעות הקלדה נפסלת

    def test_dcf_terminal_growth_capped_by_rf(self):
        vs = self.vs
        hi = vs.dcf_ps(10, 0.05, 0.10, tg=0.025)
        lo = vs.dcf_ps(10, 0.05, 0.10, tg=0.01)
        self.assertLess(lo, hi)
        self.assertAlmostEqual(vs.dcf_ps(10, 0.0, 0.10, years=1, fade=0, tg=0.0), 10 / 1.1 + 10 / 0.10 / 1.1, places=6)

    def test_own_pe(self):
        vs = self.vs
        self.assertAlmostEqual(vs.own_pe_calc(132.82, 16.654), 7.975, places=2)  # מחיר ÷ רווח צפוי ממוצע (לא הרווח הנמוך 12.27)
        self.assertIsNone(vs.own_pe_calc(100, -1))
        self.assertIsNone(vs.own_pe_calc(None, 5))

    def test_peer_fpe_forward_positive_capped_currency(self):
        import pandas as pd
        vs = self.vs
        ee = lambda a, cur="USD": pd.DataFrame({"avg": [a], "currency": [cur]}, index=["+1y"])
        i = {"currentPrice": 200.0, "currency": "USD", "financialCurrency": "USD"}
        self.assertAlmostEqual(vs.peer_fpe(i, ee(10.0)), 20.0)
        self.assertIsNone(vs.peer_fpe(i, ee(-2.0)))           # רווח שלילי
        self.assertIsNone(vs.peer_fpe(i, ee(2.0)))            # 100 > תקרה 80
        self.assertAlmostEqual(vs.peer_fpe(i, ee(2.0), cap=150.0), 100.0)
        il = {"currentPrice": 14150.0, "currency": "ILA", "financialCurrency": "ILS"}  # אגורות מול שקלים
        self.assertAlmostEqual(vs.peer_fpe(il, ee(4.25, "ILS"), 3.3), 141.5 / 4.25)
        usd_tase = {"currentPrice": 1726.0, "currency": "ILA", "financialCurrency": "USD"}  # מחיר באגורות, דוחות בדולר
        self.assertAlmostEqual(vs.peer_fpe(usd_tase, ee(1.72, "USD"), 3.3), 17.26 / 3.3 / 1.72)
        self.assertAlmostEqual(vs.peer_fpe({"forwardPE": 12.0, "currency": "USD", "financialCurrency": "USD"}), 12.0)  # בלי טבלת תחזיות
        self.assertIsNone(vs.peer_fpe({"forwardPE": 12.0, "currency": "USD", "financialCurrency": "TWD"}))  # מטבע לא ניתן ליישוב

    def _item(self, **kw):
        d = {"t": "X", "price": 100.0, "model": "dcf", "scen": [80.0, 100.0, 140.0], "methods": [{"kind": "pe", "v": [80.0, 100.0, 140.0]}],
             "own_pe": 10.0, "eps1": 10.0}
        d.update(kw)
        return d

    def test_validate_gate(self):
        vs = self.vs
        self.assertEqual(vs.validate(self._item()), [])
        self.assertTrue(vs.validate(self._item(scen=[100.0, 90.0, 140.0])))  # סדר
        self.assertTrue(vs.validate(self._item(scen=[0.0, 90.0, 140.0])))  # לא חיובי
        self.assertTrue(vs.validate(self._item(scen=[40.0, 90.0, 140.0])))  # יחס 3.5 > 2.5
        self.assertEqual(vs.validate(self._item(scen=[40.0, 90.0, 140.0], model="growth")), [])  # מותר לצמיחה
        self.assertTrue(vs.validate(self._item(own_pe=7.0)))  # 7 מול 100/10
        self.assertEqual(vs.validate(self._item(own_pe=10.3)), [])  # בתוך 5%
        self.assertTrue(vs.validate(self._item(methods=[{"kind": "pe", "v": [90.0, 80.0, 100.0]}])))
        self.assertTrue(vs.validate({"scen": None}))

    def test_gate_all_keeps_previous_valid(self):
        vs = self.vs
        bad = self._item(scen=[10.0, 90.0, 400.0])
        prev_ok = self._item(scen=[85.0, 100.0, 120.0])
        w = []
        out = vs.gate_all({"A": dict(bad, warn=["הערה"]), "B": dict(bad), "C": self._item()}, {"A": prev_ok, "B": self._item(scen=[1.0, 2.0, 99.0])}, w)
        self.assertEqual(out["A"]["scen"], [85.0, 100.0, 120.0])  # נשמר הקודם התקין
        self.assertIn("error", out["B"])  # הקודם לא תקין → מוסר
        self.assertEqual(out["C"]["scen"], [80.0, 100.0, 140.0])
        self.assertTrue(any(x.startswith("A:") and "נשמר" in x for x in w))
        self.assertTrue(any(x.startswith("B:") for x in w))
        self.assertNotIn("warn", out["A"])

    def test_curated_peers_load_and_fallback(self):
        vs = self.vs
        cur = vs.load_curated_peers()
        cfg = json.loads((ROOT / "config" / "valuation.json").read_text(encoding="utf-8"))
        names = set(cfg["il"]) | set(cfg["us"])
        self.assertEqual(len(names), 47)
        self.assertEqual(names - set(cur), set())
        for t, ps in cur.items():
            self.assertGreaterEqual(len(ps), 3, t)
            self.assertNotIn(t, ps)
            self.assertEqual(len(set(ps)), len(ps), t)
        self.assertNotIn("TXN", cur["NVDA"])
        self.assertNotIn("QCOM", cur["NVDA"])
        self.assertTrue(all(x.endswith(".TA") for x in cur["LUMI"]))
        self.assertEqual(vs.peers_for("NVDA", {"peers": ["Z"]}, cur), cur["NVDA"])
        self.assertEqual(vs.peers_for("NOPE", {"peers": ["Z"]}, cur), ["Z"])  # בהיעדר — הרשימה האוטומטית
        self.assertEqual(vs.load_curated_peers(ROOT / "config" / "nope.json"), {})
        with tempfile.TemporaryDirectory() as d:
            fp = pathlib.Path(d) / "p.json"
            fp.write_text(json.dumps({"peers": {"A": ["B", "C"], "D": "bad"}}), encoding="utf-8")
            self.assertEqual(vs.load_curated_peers(fp), {"A": ["B", "C"]})


class Valuation(unittest.TestCase):
    """הערכת שווי: נוסחאות, תרחישים, בדיקת יחידות, קלט ישן."""

    def setUp(self):
        self.v = load_module("valuation")
        self.today = dt.date(2026, 12, 6)

    def test_justified_pb_and_dcf_math(self):
        self.assertAlmostEqual(self.v.justified_pb(0.155, 0.105, 0.025), 1.625)
        ps, tv = self.v.dcf_value(100, 0.0, 0.10, 0.0, 0, 10)
        self.assertAlmostEqual(ps, 100.0, places=6)  # תזרים קבוע 100, היוון 10%, בלי צמיחה = 1000 / 10 מניות
        with self.assertRaises(self.v.ValError):
            self.v.dcf_value(100, 0.05, 0.03, 0.03, 0, 10)

    def test_company_scenarios_fx_and_unit_check(self):
        spec = {"t": "X", "cur": "USD", "asof": "30.09.2026", "methods": [
            {"kind": "dcf", "w": 2, "p": {"fcf0": 100, "net_debt": 0, "shares": 10, "growth": [0.0, 0.05, 0.1], "wacc": [0.08, 0.09, 0.1], "tg": 0.02}},
            {"kind": "peers", "p": {"per_share": 10, "peers": [["a", 15], ["b", 20], ["c", 25]]}},
            {"kind": "peers", "label": "agorot bug", "p": {"per_share": 1000, "peers": [["a", 15], ["b", 20], ["c", 25]]}}]}
        out, miss = self.v.value_company(spec, 600.0, 3.3, self.today)
        self.assertEqual(len(out["methods"]), 2)  # השיטה שיצאה פי 100 נפסלה
        self.assertTrue(any("לא סביר" in m for m in miss))
        for m in out["methods"]:
            self.assertTrue(m["v"][0] <= m["v"][1] <= m["v"][2])
        self.assertEqual(out["methods"][1]["v"][1], 660.0)  # 10$ × 20 × 3.3
        self.assertNotIn("stale", out)
        out, miss = self.v.value_company(dict(spec, asof="01.01.2026"), 600.0, 3.3, self.today)
        self.assertTrue(out["stale"])

    def test_real_inputs_load(self):
        for f in (ROOT / "content" / "val").glob("*.json"):
            if f.stem == "analysts":
                continue
            spec = json.loads(f.read_text(encoding="utf-8"))
            self.assertEqual(spec["t"], f.stem)
            for m in spec["methods"]:
                self.assertIn(m["kind"], self.v.METHODS)
                self.assertTrue(m.get("assume") and m.get("src"), f.stem)



class DirectNewsPaywallDigest(unittest.TestCase):
    """פידים ישירים, בדיקת חומת תשלום בקישורים ישירים ו"תמונת היום" (בלי רשת)."""

    def setUp(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        self.cn = load_module("collect_news")
        T = dt.datetime(2026, 12, 10, 12, 0, tzinfo=self.cn.TZ)
        self.mk = lambda title, link, src, m=0: {"title": title, "link": link, "src": src, "t": T + dt.timedelta(minutes=m), "desc": ""}

    def test_date_formats_without_zone(self):
        self.assertEqual(self.cn.parse_date("2026/12/10 12:40:00").hour, 12)
        self.assertEqual(self.cn.parse_date("2026-12-10 10:31:13", 0).hour, 12)  # UTC -> שעון ישראל
        self.assertEqual(self.cn.parse_date("Thu, 10 Dec 2026 13:04:00 GMT").hour, 15)

    def test_parse_only_filter(self):
        xml = "<item><title>א</title><link>https://www.ice.co.il/finance/news/article/1</link><pubDate>2026/12/10 12:40:00</pubDate></item>" \
              "<item><title>ב</title><link>https://www.ice.co.il/culture/news/article/2</link><pubDate>2026/12/10 12:41:00</pubDate></item>"
        self.assertEqual([i["title"] for i in self.cn.parse(xml, "ice", 2, self.cn._ILB)], ["א"])

    def test_detect_paywall_markers(self):
        d = self.cn.detect_paywall
        self.assertTrue(d('<script type="application/ld+json">{"isAccessibleForFree": false}</script>', "https://x.com/a"))
        self.assertTrue(d('<meta property="article:content_tier" content="locked">', "https://x.com/a"))
        self.assertTrue(d("<div>למנויים בלבד</div>", "https://www.globes.co.il/news/1"))
        self.assertFalse(d("<div>למנויים בלבד</div>", "https://www.ynet.co.il/1"))
        self.assertTrue(d("Yahoo Finance Premium", "https://finance.yahoo.com/x"))
        self.assertFalse(d('{"isAccessibleForFree": true}', "https://x.com/a"))

    def test_paywalled_replaced_by_free_source_else_dropped(self):
        pay = self.mk("Fed holds rates steady in surprise move", "https://pay.com/a", "Yahoo Finance")
        free = self.mk("Fed holds rates steady in surprise move today", "https://www.cnbc.com/b", "CNBC", 5)
        gn = self.mk("Fed holds rates steady in surprise move today", "https://news.google.com/rss/articles/x", "Reuters", 9)
        lone = self.mk("Nvidia unveils secret chip roadmap", "https://pay.com/c", "Yahoo Finance")
        cache = {}
        self.cn.paywall_check([pay, free, lone], cache, fetch=lambda u: '{"isAccessibleForFree": false}' if "pay.com" in u else "ok")
        res = self.cn.top10([pay, free, gn, lone])
        fed = next(r for r in res if "Fed" in r["title"])
        self.assertEqual(fed["link"], "https://www.cnbc.com/b"); self.assertNotIn("pay", fed); self.assertEqual(fed["dom"], "cnbc.com")
        self.assertFalse([r for r in res if "Nvidia" in r["title"]])  # רק מקור נעול — לא מופיעה
        self.assertFalse([r for r in res if r.get("pay")])

    def test_direct_beats_google_news_and_check_limit_and_cache(self):
        gn = self.mk("Oil prices jump as OPEC cuts output", "https://news.google.com/rss/articles/x", "Reuters")
        dr = self.mk("Oil prices jump as OPEC cuts output sharply", "https://www.cnbc.com/o", "CNBC", 3)
        calls, cache = [], {}
        items = [self.mk(f"t{k}", f"https://www.cnbc.com/{k}", "CNBC", k) for k in range(40)]
        self.cn.paywall_check(items, cache, limit=30, fetch=lambda u: calls.append(u) or "ok")
        self.assertEqual((len(calls), len(cache)), (30, 30))
        self.cn.paywall_check(items, cache, limit=30, fetch=lambda u: calls.append(u) or "ok")
        self.assertEqual(len(calls), 40)  # מה שכבר במטמון לא נבדק שוב
        self.assertEqual(self.cn.top10([gn, dr])[0]["link"], "https://www.cnbc.com/o")

    def test_digest_numbers_must_come_from_items(self):
        items = [{"title": "Nvidia up 3%", "title_he": "אנבידיה עולה ב-3%", "what": "אנבידיה עלתה ב-3% בוול סטריט.", "why": "מחזק את מגזר השבבים כולו.", "link": "a", "ctx": {}}]
        ok = "הנושא המרכזי היום היה מגזר השבבים: אנבידיה עלתה ב-3% ומשכה אחריה את שאר החברות במגזר, וכך נשאר מגזר הטכנולוגיה המוביל בשוק האמריקאי."
        self.assertEqual(self.cn.check_digest(ok, items), [])
        self.assertTrue(any("מספרים" in e for e in self.cn.check_digest(ok.replace("3%", "9%"), items)))

    def test_digest_end_to_end_cached_and_hidden_on_failure(self):
        ab = load_module("auto_brief")
        day = dt.date(2026, 12, 10)
        mk = lambda k: {"title": f"Story {k}", "link": f"L{k}", "title_he": f"סיפור {k}", "what": "אירוע שדווח בשוק ההון היום.", "why": "משפיע על סנטימנט המשקיעים.", "ctx": {}}
        items = [mk(1), mk(2), mk(3)]
        good = "היום עסקו הידיעות בעיקר בשוק ההון: אירועים שדווחו במהלך המסחר השפיעו על הסנטימנט של המשקיעים, והמגמה המרכזית נשארה זהירה ומתמקדת בחברות הגדולות."
        reply = lambda t: {"content": [{"type": "text", "text": json.dumps({"digest": t}, ensure_ascii=False)}]}
        log = {"errors": [], "rejected": []}
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), mock.patch.dict(sys.modules, {"auto_brief": ab}), mock.patch.object(ab, "ask", return_value=reply(good)) as m:
            out = self.cn.digest_days({day: items}, {}, log)
            self.assertEqual(out[day][0], good)
            old = {"10.12.2026": {"digest": out[day][0], "dsig": out[day][1]}}
            n = m.call_count
            self.assertIn(day, self.cn.digest_days({day: items}, old, log)); self.assertEqual(m.call_count, n)  # מהמטמון
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), mock.patch.dict(sys.modules, {"auto_brief": ab}), mock.patch.object(ab, "ask", return_value=reply("קצר 99%")):
            self.assertEqual(self.cn.digest_days({day: items}, {}, log), {})  # נכשל בבדיקות — מוסתר
        self.assertEqual(self.cn.digest_days({day: items[:2]}, {}, log), {})  # פחות משלוש ידיעות מוסברות

class TestFreshness(unittest.TestCase):
    """בדיקת טריות לפי תאריך הנתון (scripts/freshness.py) — תאריכים סינתטיים, בלי רשת."""
    fr = load_module("freshness")
    IL = fr.IL

    def now(self, y, m, d, h=12):
        return dt.datetime(y, m, d, h, 0, tzinfo=self.IL)

    def run_cfg(self, files, docs, now, cal=None):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            for f, doc in docs.items():
                (root / f).parent.mkdir(parents=True, exist_ok=True)
                (root / f).write_text(json.dumps(doc), encoding="utf-8")
            cfg = {"calendar": cal or {"us": ["2026-11-26"], "il": []}, "files": files}
            return self.fr.evaluate(now=now, root=root, cfg=cfg)

    def test_parse_formats(self):
        p = self.fr.parse_date
        self.assertEqual(p("09.12.2026"), dt.date(2026, 12, 9))
        self.assertEqual(p("11.2026"), dt.date(2026, 11, 30))
        self.assertEqual(p("רבעון 3 2026"), dt.date(2026, 9, 30))
        self.assertEqual(p("2026-12-10"), dt.date(2026, 12, 10))
        self.assertIsNone(p("abc")); self.assertIsNone(p(None))

    def test_trading_day_lag_skips_weekend_and_us_holiday(self):
        f = {"data/s.json": {"rules": [{"kind": "trading", "path": "t.*.pxDate", "market": "us", "tol": 0}]}}
        # שני 30.11.2026 בבוקר — הסשן האחרון: שישי 27.11 (חמישי 26.11 חג, אז 27.11 הוא יום מסחר)
        r = self.run_cfg(f, {"data/s.json": {"t": {"A": {"pxDate": "27.11.2026"}, "B": {"pxDate": "25.11.2026"}}}}, self.now(2026, 11, 30))
        self.assertEqual([s["path"] for s in r["stale"]], ["t.B.pxDate"])
        # יום ראשון — סופ"ש לא נספר: שישי עדכני
        r = self.run_cfg(f, {"data/s.json": {"t": {"A": {"pxDate": "27.11.2026"}}}}, self.now(2026, 11, 29))
        self.assertEqual(r["stale"], [])
        # יום אחרי חג: 27.11 מחר, הסשן האחרון 25.11 (26.11 חג) — לא מתריע על 25.11
        r = self.run_cfg(f, {"data/s.json": {"t": {"A": {"pxDate": "25.11.2026"}}}}, self.now(2026, 11, 27))
        self.assertEqual(r["stale"], [])

    def test_override_market_and_tolerance(self):
        f = {"data/s.json": {"rules": [{"kind": "trading", "path": "t.*.pxDate", "market": "us", "tol": 0,
                                         "overrides": {"K": {"market": "weekday", "tol": 2}}}]}}
        r = self.run_cfg(f, {"data/s.json": {"t": {"K": {"pxDate": "08.12.2026"}, "U": {"pxDate": "08.12.2026"}}}}, self.now(2026, 12, 10))
        self.assertEqual([s["path"] for s in r["stale"]], ["t.U.pxDate"])  # K: פיגור יום אחד בתוך הסבילות

    def test_freq_based_age_monthly_not_flagged_but_overdue_is(self):
        f = {"data/m.json": {"rules": [{"kind": "age", "path": "items.*.asof", "max_days": 50, "freq_key": "freq"}]}}
        doc = {"items": {"cpi": {"freq": "M", "asof": "2026-10-31"},        # 40 יום — פרסום חודשי רגיל, אין התראה
                         "cpi_old": {"freq": "M", "asof": "2026-09-30"},    # 71 יום — באיחור
                         "gdp": {"freq": "Q", "asof": "2026-06-30"},        # 163 > 120
                         "gdp_ok": {"freq": "Q", "asof": "2026-09-30"},
                         "rate": {"freq": "D", "asof": "2026-12-08"}}}
        r = self.run_cfg(f, {"data/m.json": doc}, self.now(2026, 12, 10))
        self.assertEqual(sorted(s["path"] for s in r["stale"]), ["items.cpi_old.asof", "items.gdp.asof"])
        self.assertTrue(all(s["cls"] == "source" and s["level"] == "crit" for s in r["stale"]))

    def test_stale_generated_is_auto_and_hides_item_alerts(self):
        f = {"data/s.json": {"generated": 40, "rules": [{"kind": "trading", "path": "t.*.pxDate", "market": "us"}]}}
        doc = {"generated": "2026-12-06T08:00+02:00", "t": {"A": {"pxDate": "04.12.2026"}}}
        r = self.run_cfg(f, {"data/s.json": doc}, self.now(2026, 12, 10))
        self.assertEqual([(s["path"], s["cls"]) for s in r["stale"]], [("generated", "auto")])
        self.assertEqual(r["stale"][0]["level"], "crit")  # יותר מפי 2 מהסף — self-heal לא הספיק
        self.assertEqual(r["counts"]["auto"], 1)
        # פיגור קל בלבד — רק low
        doc["generated"] = "2026-12-08T12:00+02:00"  # 48 שעות, סף 40
        r = self.run_cfg(f, {"data/s.json": doc}, self.now(2026, 12, 10))
        self.assertEqual(r["stale"][0]["level"], "low")

    def test_fresh_generated_with_stale_item_is_source_crit(self):
        f = {"data/s.json": {"generated": 40, "rules": [{"kind": "trading", "path": "t.*.pxDate", "market": "us"}]}}
        doc = {"generated": "2026-12-10T08:00+02:00", "t": {"A": {"pxDate": "01.12.2026"}}}
        r = self.run_cfg(f, {"data/s.json": doc}, self.now(2026, 12, 10))
        self.assertEqual([(s["cls"], s["level"]) for s in r["stale"]], [("source", "crit")])

    def test_content_items_are_manual_low_and_newest_of_collect(self):
        f = {"content/a.json": {"rules": [{"kind": "newest", "path": "*", "collect": ["notes.*.date", "consensus.date"], "max_days": 120}]}}
        doc = {"OLD": {"notes": [{"date": "01.01.2026"}], "consensus": {"date": "02.02.2026"}},
               "MIXED": {"notes": [{"date": "01.01.2026"}], "consensus": {"date": "01.12.2026"}},  # הקונצנזוס עדכני — לא ישן
               "EMPTY": {"notes": [], "consensus": {"date": ""}}}
        r = self.run_cfg(f, {"content/a.json": doc}, self.now(2026, 12, 10))
        self.assertEqual([(s["path"], s["cls"], s["level"]) for s in r["stale"]], [("OLD", "manual", "low")])

    def test_horizon_and_future(self):
        f = {"content/e.json": {"rules": [{"kind": "horizon", "path": "list", "field": "d", "min_ahead": 1},
                                           {"kind": "future", "path": "next.*", "grace": 7}]}}
        doc = {"list": [{"d": "01.12.2026"}, {"d": "09.12.2026"}], "next": {"A": "01.12.2026", "B": "20.12.2026", "C": "08.12.2026"}}
        r = self.run_cfg(f, {"content/e.json": doc}, self.now(2026, 12, 10))
        self.assertEqual(sorted(s["path"] for s in r["stale"]), ["list", "next.A"])  # C בתוך ימי החסד

    def test_missing_files_and_paths_are_skipped_and_summary_groups(self):
        f = {"data/none.json": {"generated": 40, "rules": []}, "data/x.json": {"rules": [{"kind": "age", "path": "no.such", "max_days": 1}]}}
        r = self.run_cfg(f, {"data/x.json": {}}, self.now(2026, 12, 10))
        self.assertEqual(r["stale"], [])
        f = {"data/m.json": {"rules": [{"kind": "age", "path": "i.*", "max_days": 10}]}}
        r = self.run_cfg(f, {"data/m.json": {"i": {"a": "01.01.2026", "b": "02.01.2026"}}}, self.now(2026, 12, 10))
        crit, low = self.fr.summarize(r)
        self.assertEqual((len(crit), len(low)), (1, 0))  # שני פריטים באותו קובץ ובאותו סיווג — הודעה אחת

    def test_real_config_is_valid_and_current_data_has_no_crash(self):
        res = self.fr.evaluate(now=self.now(2026, 12, 10))
        self.assertIn("counts", res)
        cfg = json.loads((ROOT / "config/freshness.json").read_text(encoding="utf-8"))
        for f, spec in cfg["files"].items():
            for r in spec.get("rules", []):
                self.assertIn(r["kind"], ("trading", "age", "newest", "horizon", "future"), f)





# ---------- עסקאות בעלי עניין (טופס 4) ומבט על התיק ----------
ins = load_module("collect_insiders")
pfo = load_module("portfolio_overview")

F4 = """<ownershipDocument><reportingOwner><reportingOwnerId><rptOwnerName>DOE JANE</rptOwnerName></reportingOwnerId>
<reportingOwnerRelationship><isDirector>0</isDirector><officerTitle>Chief Financial Officer</officerTitle></reportingOwnerRelationship></reportingOwner>
<nonDerivativeTable>
{}
</nonDerivativeTable></ownershipDocument>"""


def f4tx(code, sh, px, d="2026-12-01"):
    return (f"<nonDerivativeTransaction><transactionDate><value>{d}</value></transactionDate><transactionCoding><transactionCode>{code}</transactionCode></transactionCoding>"
            f"<transactionAmounts><transactionShares><value>{sh}</value></transactionShares><transactionPricePerShare><value>{px}</value></transactionPricePerShare></transactionAmounts></nonDerivativeTransaction>")


class InsidersTest(unittest.TestCase):
    def test_parse_keeps_only_open_market_p_and_s(self):
        x = F4.format("".join(f4tx(c, 100, 10) for c in "PSAMFG"))
        p = ins.parse_form4(x)
        self.assertEqual([t[1] for t in p["tx"]], ["P", "S"])
        self.assertEqual((p["owner"], p["role"]), ("Jane Doe", "סמנכ״ל כספים"))

    def test_summary_net_counts_window_and_dedupe(self):
        today = dt.date(2026, 12, 13)
        fl = {"0001": {"t": "X", "owner": "A", "role": "דירקטור", "tx": [["2026-12-01", "P", 100, 10.0], ["2026-12-02", "S", 50, 20.0]]},
              "0002": {"t": "X", "owner": "A", "role": "דירקטור", "tx": [["2026-12-01", "P", 100, 10.0]]},  # אותה עסקה, מגיש משותף
              "0003": {"t": "X", "owner": "B", "role": "מנכ״ל", "tx": [["2026-12-03", "S", 10, 100.0], ["2026-06-01", "S", 999, 1.0]]},  # ישן מדי
              "0004": {"t": "Y", "owner": "C", "role": "", "tx": [["2026-12-03", "P", 1, 1.0]]}}
        s = ins.summarize(fl, "X", today)
        self.assertEqual((s["buy"], s["sell"], s["net"], s["nb"], s["ns"]), (1000, 2000, -1000, 1, 2))
        self.assertEqual(len(s["rows"]), 3)
        self.assertIsNone(ins.summarize(fl, "Z", today))
        self.assertEqual(s["n"], 3)
        # טפסים נסרקו אך בלי קנייה/מכירה בשוק הפתוח — מצב מפורש, לא היעדר שקט
        fl["0005"] = {"t": "W", "owner": "D", "role": "", "filed": "2026-12-05", "tx": []}
        z = ins.summarize(fl, "W", today)
        self.assertEqual((z["none"], z["rows"]), (1, []))

    def test_cache_is_append_only_and_fetched_once(self):
        today = dt.date(2026, 12, 13)
        sub = {"filings": {"recent": {"form": ["4", "4", "10-Q", "4"], "filingDate": ["2026-12-05", "2026-12-04", "2026-12-01", "2025-11-01"],
                                      "accessionNumber": ["0000-26-000002", "0000-26-000001", "0000-26-000009", "0000-25-000007"],
                                      "primaryDocument": ["xsl/a.xml", "xsl/b.xml", "q.htm", "c.xml"]}}}
        calls = []

        def getter(url, headers):
            calls.append(url)
            return json.dumps(sub) if "submissions" in url else F4.format(f4tx("S", 10, 5.0))
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "i.json"
            doc = ins.run(["X"], lambda t: 123, path, today, getter, 0)
            self.assertEqual(sorted(doc["filings"]), ["0000-26-000001", "0000-26-000002"])  # הישן מ-90 יום והלא-טופס-4 לא נשלפו
            self.assertEqual(len(calls), 3)
            doc["filings"]["OLD-1"] = {"t": "Q", "owner": "Z", "role": "", "tx": []}  # רשומה ישנה מחוץ לחלון — לא נמחקת
            path.write_text(json.dumps(doc), encoding="utf-8")
            calls.clear()
            doc2 = ins.run(["X"], lambda t: 123, path, today, getter, 0)
            self.assertEqual(len(calls), 1)  # רק רשימת ההגשות; הטפסים מהמטמון
            self.assertIn("OLD-1", doc2["filings"])
            self.assertEqual(doc2["tickers"]["X"]["ns"], 1)

    def test_doc_cap_per_ticker(self):
        n = ins.MAX_DOCS + 5
        sub = {"filings": {"recent": {"form": ["4"] * n, "filingDate": ["2026-12-05"] * n, "accessionNumber": [f"A-{i}" for i in range(n)], "primaryDocument": ["a.xml"] * n}}}
        got = []
        fl = {}
        ins.fetch_ticker("X", 1, fl, dt.date(2026, 12, 13), lambda u, h: (got.append(u), json.dumps(sub) if "submissions" in u else F4.format(""))[1], 0)
        self.assertEqual(len(fl), ins.MAX_DOCS)


class InsidersFullSetTest(unittest.TestCase):
    TODAY = dt.date(2026, 12, 13)

    def test_names_and_roles(self):
        for raw, he in (("Kress Colette", "Colette Kress"), ("TETER TIMOTHY S.", "Timothy S. Teter"), ("Doe, Jane", "Jane Doe"),
                        ("Smith John Jr", "John Smith Jr"), ("Vanguard Group Inc", "Vanguard Group Inc")):
            self.assertEqual(ins.fix_name(raw), he)
        for t, he in (("EVP and CFO", "סמנכ״ל כספים"), ("President and CEO", "מנכ״ל"), ("EVP & General Counsel", "יועץ משפטי ראשי"),
                      ("President", "נשיא"), ("", "בעל עניין")):
            self.assertEqual(ins.role_he(t, False, False), he)
        self.assertEqual((ins.role_he("", True, False), ins.role_he("", False, True)), ("דירקטור", "בעל מניות 10%"))

    def test_parse_after_and_10b5_1(self):
        t1 = f4tx("S", 100, 10).replace("</nonDerivativeTransaction>", "<postTransactionAmounts><sharesOwnedFollowingTransaction><value>5000</value></sharesOwnedFollowingTransaction></postTransactionAmounts><transactionCoding2><footnoteId id=\"F1\"/></transactionCoding2></nonDerivativeTransaction>")
        t2 = f4tx("S", 50, 10)
        x = F4.format(t1 + t2).replace("</ownershipDocument>", "<footnotes><footnote id=\"F1\">Sold under a Rule 10b5-1 trading plan adopted 2026.</footnote></footnotes></ownershipDocument>")
        p = ins.parse_form4(x)
        self.assertEqual([(t[4], t[5]) for t in p["tx"]], [(5000.0, True), (None, False)])
        self.assertTrue(all(t[5] for t in ins.parse_form4(F4.format(t2).replace("<nonDerivativeTable>", "<aff10b5One>1</aff10b5One><nonDerivativeTable>"))["tx"]))

    def test_aggregation_per_day_and_headline_equals_sum(self):
        fl = {"1": {"t": "X", "v": 2, "owner": "Jensen Huang", "role": "מנכ״ל", "tx": [["2026-12-01", "S", 100, 10.0, 900, True], ["2026-12-01", "S", 300, 20.0, 600, True]]},
              "2": {"t": "X", "v": 2, "owner": "Jensen Huang", "role": "מנכ״ל", "tx": [["2026-12-02", "S", 1000, 30.0, 100, True]]},
              "3": {"t": "X", "v": 2, "owner": "Colette Kress", "role": "סמנכ״ל כספים", "tx": [["2026-12-02", "S", 10, 10.0, 50, False], ["2026-12-03", "P", 5, 10.0, 55, False]]}}
        s = ins.summarize(fl, "X", self.TODAY)
        r = {(x["d"], x["who"], x["k"]): x for x in s["rows"]}
        a = r[("2026-12-01", "Jensen Huang", "sell")]
        self.assertEqual((a["sh"], a["v"], a["px"], a["after"], a["plan"], a["n"]), (400, 7000, 17.5, 600, True, 2))  # מחיר משוקלל, יתרה אחרונה
        self.assertEqual([x["d"] for x in s["rows"]], sorted((x["d"] for x in s["rows"]), reverse=True))
        self.assertEqual(s["sell"], 37100)
        self.assertEqual(s["buy"], 50)
        self.assertEqual(sum(x["v"] for x in s["rows"] if x["k"] == "sell"), s["sell"])  # כותרת = סכום הטבלה
        self.assertEqual(sum(p["sell"] for p in s["people"]), s["sell"])
        self.assertEqual(sum(p["buy"] for p in s["people"]), s["buy"])
        self.assertEqual((s["people"][0]["who"], s["people"][0]["n"], s["n"]), ("Jensen Huang", 3, 5))
        self.assertEqual((s["ns"], s["nb"]), (2, 1))
        self.assertGreaterEqual(s["plan"], 0.99)
        self.assertEqual(len(s["rows"]), 4)  # אין קיצוץ

    def test_old_format_cache_entries_are_refetched_not_deleted(self):
        sub = {"filings": {"recent": {"form": ["4"], "filingDate": ["2026-12-05"], "accessionNumber": ["A-1"], "primaryDocument": ["a.xml"]}}}
        fl = {"A-1": {"t": "X", "owner": "Doe Jane", "role": "נושא משרה", "tx": [["2026-12-01", "S", 1, 1.0]]}}
        ins.fetch_ticker("X", 1, fl, self.TODAY, lambda u, h: json.dumps(sub) if "submissions" in u else F4.format(f4tx("S", 10, 5.0)), 0)
        self.assertEqual((fl["A-1"]["v"], fl["A-1"]["owner"]), (ins.FORM_V, "Jane Doe"))


class PortfolioOverviewTest(unittest.TestCase):
    def _cd(self, n, f):
        return [[f"{i // 28 + 1:02d}.{i % 28 + 1:02d}", 0, 0, 0, 100 * f(i), 0] for i in range(n)]

    def test_equal_weights_and_file_weights(self):
        w, eq = pfo.weights(["A", "B"], None)
        self.assertTrue(eq)
        self.assertEqual(w, {"A": 0.5, "B": 0.5})
        w, eq = pfo.weights(["A", "B"], {"A": 3, "B": 1, "ZZ": 5})
        self.assertFalse(eq)
        self.assertEqual(w, {"A": 0.75, "B": 0.25})
        self.assertTrue(pfo.weights(["A"], {"A": "x"})[1])  # קובץ לא תקין → משקל שווה

    def test_build_aggregation(self):
        T = ["A", "B", "C", "D"]
        comps = {"A": {"he": "א", "sector": "s1", "country": 'ארה"ב'}, "B": {"he": "ב", "sector": "s1", "country": 'ארה"ב (עוד)'},
                 "C": {"he": "ג", "sector": "s2", "country": "טייוואן"}, "D": {"he": "ד", "sector": "s2", "country": "ישראל"}}
        val = {"A": {"price": 10, "fair": 15, "score": {"total": 80, "rating": "אטרקטיבית"}}, "B": {"price": 10, "fair": 5, "score": {"total": 40, "rating": "יקרה"}},
               "C": {"price": 10, "fair": [1, 12, 20], "score": {"total": 60, "rating": "הוגנת"}}}  # ל-D אין ציון
        o = pfo.build(T, comps, {"s1": "ס1", "s2": "ס2"}, val, {}, {}, None)
        self.assertEqual({x["k"]: x["w"] for x in o["sectors"]}, {"ס1": 0.5, "ס2": 0.5})
        self.assertEqual({x["k"]: x["w"] for x in o["countries"]}["ארה\"ב"], 0.5)
        self.assertEqual(o["score"]["avg"], 60)  # (80+40+60)/3, בלי D
        self.assertEqual(o["score"]["n"], 3)
        self.assertEqual(o["top"][0]["t"], "A")
        self.assertAlmostEqual(o["upside"]["avg"], (50 - 50 + 20) / 3, places=1)
        self.assertNotIn("vol", o)
        self.assertNotIn("corr", o)

    def test_vol_and_corr_only_with_60_closes(self):
        T = ["A", "B", "C"]
        comps = {t: {"sector": "s", "country": "x"} for t in T}
        up = lambda i: 1 + 0.01 * i + (0.02 if i % 2 else 0)  # noqa: E731
        stocks = {"A": {"cd": self._cd(60, up)}, "B": {"cd": self._cd(60, lambda i: 2 - 0.5 * up(i) / 2)}, "C": {"cd": self._cd(60, up)}}
        o = pfo.build(T, comps, {}, {}, stocks, {"SPX": {"spark": [100 + i + (i % 3) for i in range(60)]}}, None)
        self.assertGreater(o["vol"]["basket"], 0)
        self.assertEqual(o["vol"]["idx"][0]["k"], "S&P 500")
        m = o["corr"]["m"]
        self.assertEqual(m[0][0], 1.0)
        self.assertAlmostEqual(m[0][2], 1.0, places=2)
        self.assertLess(m[0][1], 0)
        short = dict(stocks, C={"cd": self._cd(59, up)})
        o2 = pfo.build(T, comps, {}, {}, short, {}, None)
        self.assertEqual(o2["vol"]["n"], 2)
        self.assertNotIn("corr", o2)  # פחות מ-3 מניות עם היסטוריה מספקת
        self.assertNotIn("idx", o2["vol"])

    def test_main_skips_tickers_without_company_page(self):
        cfg = json.loads((ROOT / "config" / "tickers.json").read_text(encoding="utf-8"))["portfolio"]
        seen = {}
        with mock.patch.object(pfo, "build", side_effect=lambda t, *a: seen.setdefault("t", t) and None):
            pfo.main()
        self.assertEqual(seen["t"], [t for t in cfg if (ROOT / "content" / "companies" / f"{t}.json").exists()])
        self.assertIn("MSFT", seen["t"])



class BundleTests(unittest.TestCase):
    """חבילות התוכן ל-dist: אותו תוכן כמו הקבצים הבודדים, לפי המניפסט."""

    def test_bundles_match_files(self):
        mb = load_module("make_bundles")
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td)
            files = mb.build_bundles(ROOT / "content", out)
            self.assertEqual(len(files), 6)
            man = json.loads((ROOT / "content/manifest.json").read_text(encoding="utf-8"))
            for c in mb.COLLECTIONS:
                b = json.loads((out / (c.replace("_", "-") + ".bundle.json")).read_text(encoding="utf-8"))
                self.assertEqual(list(b), man.get(c, []))
                for i in man.get(c, [])[:3]:
                    src = json.loads((ROOT / "content" / c.replace("_", "-") / (i + ".json")).read_text(encoding="utf-8"))
                    self.assertEqual(b[i], src)

if __name__ == "__main__":
    unittest.main()


class NewsAiIL(unittest.TestCase):
    """חדשות ישראל ל-16 המניות (data/company_news_il.json) וסיכום יומי; בלי רשת ובלי מודל."""
    NOW = dt.datetime(2026, 12, 4, 9, 0, tzinfo=dt.timezone.utc)

    def setUp(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        self.na = load_module("news_ai")
        self.na.IL = dt.timezone.utc

    def _x(self, title, src="גלובס", days=1, desc="", link=None):
        return {"title": title, "link": link or "https://e.co/" + str(abs(hash(title))), "src": src,
                "t": self.NOW - dt.timedelta(days=days), "desc": desc}

    def test_il_news_filtered_by_alias(self):
        res = [self._x("בנק לאומי מדווח על רווח גבוה"), self._x("תחזית מזג האוויר לשבוע"),
               self._x("דוחות הבנקים", desc="הרווח של Bank Leumi עלה"),
               self._x("בנק לאומי בכותרת ישנה", days=20), self._x("בנק לאומי במקור לא מאושר", src="blog-xyz-unknown")]
        items = self.na.collect_il(self.NOW, fetch=lambda q: res)
        lumi = [x for x in items.values() if x["t"] == "LUMI"]
        self.assertEqual(sorted(x["title"] for x in lumi), ["בנק לאומי מדווח על רווח גבוה", "דוחות הבנקים"])
        self.assertTrue(all(x["kind"] == "direct" and x["date"] == "03.12.2026" for x in lumi))
        self.assertFalse(any("מזג" in x["title"] for x in items.values()))
        cn = self.na.company_news(items, {}, self.NOW)
        self.assertEqual(len(cn["LUMI"]["direct"]), 2)
        self.assertEqual(cn["LUMI"]["related"], [])

    def test_il_failure_is_contained(self):
        def boom(q):
            raise RuntimeError("net")
        self.assertEqual(self.na.collect_il(self.NOW, fetch=boom), {})

    def test_portfolio_company_news_unchanged(self):
        items = {"a": {"id": "a", "t": "AAPL", "kind": "direct", "via": "", "rel": "", "date": "03.12.2026", "title": "T", "src": "S", "link": "L"},
                 "b": {"id": "b", "t": "AAPL", "kind": "related", "via": "q", "rel": "r", "date": "03.12.2026", "title": "U", "src": "S", "link": "M"}}
        cache = {"a": {"he": "כותרת", "why": "למה", "tone": "pos", "impact": 3}, "b": {"impact": 0}}
        cn = self.na.company_news(items, cache, self.NOW)
        self.assertEqual(cn, {"AAPL": {"direct": [["03.12.2026", "כותרת", "למה", "pos", 3, "S", "L", "", "T", ""]], "related": []}})


class CompanyWeeklyILDaily(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 4, 9, 0, tzinfo=dt.timezone.utc)

    def setUp(self):
        self.cw = load_module("company_weekly")

    def _run(self, generated, errors=()):
        import tempfile
        d = pathlib.Path(tempfile.mkdtemp())
        (d / "data").mkdir()
        (d / "data/company_weekly_il.json").write_text(json.dumps({"generated": generated.isoformat(), "texts": {}, "errors": list(errors)}), encoding="utf-8")
        calls = []
        with mock.patch.object(self.cw, "ROOT", d), mock.patch.object(self.cw, "OUT_IL", d / "data/company_weekly_il.json"), \
             mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}), \
             mock.patch.object(self.cw, "write_one", side_effect=lambda t, F, key, model, tmpl=None: calls.append(t) or (t, "x" * 80, None)):
            self.cw.load = lambda p, d_=None: ({"tickers": {"LUMI": {"px": {"last": 1.0}}}} if p == "data/israel.json" else
                                              {"stocks": {"LUMI": {}}} if p == "config/israel.json" else
                                              json.loads((d / p).read_text(encoding="utf-8")) if (d / p).exists() else {})
            self.cw.main_il(mock.Mock(force=False), self.NOW)
        return calls

    def test_stale_refreshes_fresh_skips(self):
        self.assertEqual(self._run(self.NOW - dt.timedelta(hours=9)), ["LUMI"])   # 23:30 -> 08:35
        self.assertEqual(self._run(self.NOW - dt.timedelta(hours=15)), ["LUMI"])  # 08:35 -> 23:30
        self.assertEqual(self._run(self.NOW - dt.timedelta(hours=2)), [])
        self.assertEqual(self._run(self.NOW - dt.timedelta(hours=2), ["LUMI: rejected"]), ["LUMI"])  # ניסיון חוזר לפסולות

    def test_il_facts_use_two_days_and_company_news(self):
        cn = {"LUMI": {"direct": [["03.12.2026", "כותרת עסקה", "פירוט", "pos", 2, "גלובס", "L", "", "T", ""],
                                  ["25.11.2026", "ישנה", "", "neu", 1, "גלובס", "L2", "", "T", ""]]}}
        F = self.cw.il_facts_for("LUMI", self.NOW, {"px": {"last": 10.0, "w": 9.0}}, {"he": "לאומי"}, [], cn)
        self.assertEqual([n["title"] for n in F["news"]], ["כותרת עסקה"])


class RegulationTracking(unittest.TestCase):
    """רגולציה: מיפוי למניות בקוד, תאריכים רק מהמקור, בדיקה שנייה, וללא מפתח — ממתינים ויציאה תקינה."""
    TODAY = dt.date(2026, 12, 4)

    def setUp(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        self.cr = load_module("collect_regulation")
        self.cfg = self.cr.load_cfg()

    def fr(self, title, agency, kind="Notice", abstract="", **kw):
        d = {"title": title, "type": kind, "abstract": abstract, "publication_date": "2026-12-01", "html_url": "https://www.federalregister.gov/documents/x/" + title[:8].replace(" ", "-"),
             "agencies": [{"slug": agency, "name": agency}], "effective_on": None, "comments_close_on": None, "dates": ""}
        d.update(kw)
        return self.cr.fr_item(d, "us")

    def mapped(self, it):
        return sorted(self.cr.map_tickers(it, self.cfg))

    FED_XML = '<?xml version="1.0" encoding="utf-8" ?>\n<rss version="2.0"><channel><title>FRB: Press Release - All Releases</title>\n<item>\n<title>Federal Reserve issues FOMC statement</title>\n<link><![CDATA[https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm]]></link>\n<guid><![CDATA[https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm]]></guid>\n<description><![CDATA[Federal Reserve issues FOMC statement]]></description>\n<category>Monetary Policy</category>\n<pubDate><![CDATA[Wed, 9 Dec 2026 19:00:00 GMT]]></pubDate>\n</item>\n<item>\n<title>Federal Reserve Board announces approval of application by First Bancorp</title>\n<link><![CDATA[https://www.federalreserve.gov/newsevents/pressreleases/orders20261204a.htm]]></link>\n<guid><![CDATA[https://www.federalreserve.gov/newsevents/pressreleases/orders20261204a.htm]]></guid>\n<description><![CDATA[Federal Reserve Board announces approval of application by First Bancorp]]></description>\n<category>Orders on Banking Applications</category>\n<pubDate><![CDATA[Fri, 4 Dec 2026 21:30:00 GMT]]></pubDate>\n</item>\n<item>\n<title>Federal Reserve Board finalizes rule that will allow banks to use intermediaries for FedNow</title>\n<link><![CDATA[https://www.federalreserve.gov/newsevents/pressreleases/bcreg20261201a.htm]]></link>\n<guid><![CDATA[https://www.federalreserve.gov/newsevents/pressreleases/bcreg20261201a.htm]]></guid>\n<description><![CDATA[Federal Reserve Board finalizes rule that will allow banks to use intermediaries for FedNow]]></description>\n<category>Banking and Consumer Regulatory Policy</category>\n<pubDate><![CDATA[Tue, 1 Dec 2026 15:00:00 GMT]]></pubDate>\n</item>\n<item>\n<title>Federal Reserve announces College Fed Challenge winners</title>\n<link><![CDATA[https://www.federalreserve.gov/newsevents/pressreleases/other20261120a.htm]]></link>\n<guid><![CDATA[https://www.federalreserve.gov/newsevents/pressreleases/other20261120a.htm]]></guid>\n<description><![CDATA[Federal Reserve announces College Fed Challenge winners]]></description>\n<category>Other Announcements</category>\n<pubDate><![CDATA[Fri, 20 Nov 2026 14:00:00 GMT]]></pubDate>\n</item>\n</channel></rss>'

    def test_fed_feed_dates_cdata_and_relevance_filter(self):
        fed = next(r for r in self.cfg["markets"]["us"]["rss"] if r["name"] == "Fed")
        self.assertEqual(fed["url"], "https://www.federalreserve.gov/feeds/press_all.xml")
        its = self.cr.rss_items(self.FED_XML, fed["name"], fed["agency"], "us", fed.get("keep"))
        # תאריך מ-<pubDate> בתוך CDATA, יום בלי ריפוד אפס; הרשאות/אישורי בקשות ופריטי שגרה נחתכים
        self.assertEqual([(i["pub"], i["title"][:29]) for i in its],
                         [("2026-12-09", "Federal Reserve issues FOMC s"), ("2026-12-01", "Federal Reserve Board finaliz")])
        self.assertEqual(its[0]["agencies"], ["federal-reserve-system"])
        self.assertEqual(its[0]["kind"], "press")
        self.assertEqual(self.cr.default_status(its[0], self.TODAY), "הודעה")

    def test_fed_items_survive_build_as_market_wide(self):
        # פריטי הפד נשארו בלי מניה ובלי ביטוי כלל-שוקי ונחתכו ב-build; עכשיו FOMC/ריבית/כללים עוברים, אישורי בקשות לא
        fed = next(r for r in self.cfg["markets"]["us"]["rss"] if r["name"] == "Fed")
        xml = self.FED_XML.replace("</channel>", "").replace("</rss>", "")
        xml += ("<item><title>Minutes of the Federal Open Market Committee, October 27-28, 2026</title><link>https://www.federalreserve.gov/m1.htm</link>"
                "<description>Minutes</description><pubDate>Wed, 18 Nov 2026 19:00:00 GMT</pubDate></item></channel></rss>")
        its = self.cr.rss_items(xml, fed["name"], fed["agency"], "us", fed.get("keep"))
        out = self.cr.build(its, self.cfg, self.TODAY)["us"]
        titles = " | ".join(i["title"] for i in out)
        self.assertIn("FOMC statement", titles)
        self.assertIn("Minutes of the Federal Open Market Committee", titles)
        self.assertIn("finalizes rule", titles)
        self.assertNotIn("approval of application", titles)

    def test_config_covers_every_portfolio_and_israel_stock(self):
        meta = json.loads((ROOT / "content/site/meta.json").read_text(encoding="utf-8"))["portfolio"]
        il = json.loads((ROOT / "config/israel.json").read_text(encoding="utf-8"))["stocks"]
        for t in list(meta) + list(il):
            self.assertIn(t, self.cfg["tickers"], t)
            self.assertTrue(self.cfg["tickers"][t]["topics"], t)
            for tid in self.cfg["tickers"][t]["topics"]:
                self.assertIn(tid, self.cfg["topics"])

    def test_mapping_by_agency_and_keyword(self):
        bis = self.fr("Additions to the Entity List", "industry-and-security-bureau", abstract="advanced computing integrated circuits")
        self.assertIn("NVDA", self.mapped(bis)); self.assertIn("TSM", self.mapped(bis)); self.assertNotIn("HOOD", self.mapped(bis))
        ferc = self.fr("Large Load Interconnection", "federal-energy-regulatory-commission", abstract="data center co-location")
        self.assertEqual([t for t in self.mapped(ferc) if t in ("CEG", "VRT", "BE")], ["BE", "CEG", "VRT"])
        # אותו טקסט מסוכנות אחרת לא ממופה לשבבים; חדשות לא תואמות נושא של סוכנות
        other = self.fr("Additions to the Entity List", "state-department", abstract="advanced computing integrated circuits")
        self.assertNotIn("NVDA", self.mapped(other))
        news = {"market": "asia", "src": "Reuters", "agencies": ["news"], "kind": "news", "url": "u", "title": "BIS entity list semiconductor", "text": "BIS entity list semiconductor", "pub": "2026-12-01", "fr": {}}
        self.assertNotIn("NVDA", self.mapped(dict(news, market="us")))  # export_controls_news לא חל על ארה"ב
        self.assertIn("NVDA", self.mapped(news))

    def test_company_name_needs_regulatory_signal_and_routine_docs_are_excluded(self):
        quiet = {"market": "il", "src": "x", "agencies": ["news"], "kind": "news", "url": "u", "title": "Nvidia technical analysis", "text": "Nvidia technical analysis", "pub": "2026-12-01", "fr": {}}
        self.assertEqual(self.mapped(quiet), [])
        loud = dict(quiet, title="Nvidia faces antitrust probe", text="Nvidia faces antitrust probe")
        self.assertEqual(self.mapped(loud), ["NVDA"])
        routine = self.fr("Agency Information Collection Activities; Comment Request", "food-and-drug-administration", abstract="generic drugs")
        self.assertTrue(self.cr.excluded(routine, self.cfg))

    def test_hebrew_news_maps_banks_and_insurers(self):
        mk = lambda title: {"market": "il", "src": "גלובס", "agencies": ["news"], "kind": "news", "url": "u" + title, "title": title, "text": title, "pub": "2026-12-01", "fr": {}}
        self.assertEqual(self.mapped(mk("הפיקוח על הבנקים מקפיא את המעבר לדיוור דיגיטלי")), ["DSCT", "FIBI", "LUMI", "MZTF", "POLI"])
        self.assertEqual(self.mapped(mk("רשות שוק ההון מחמירה את הדרישות")), ["CLIS", "HARL", "MGDL", "PHOE"])
        self.assertEqual(self.mapped(mk("רשות התחרות עוצרת עסקה")), [])  # כלל-שוקי, בלי מניה

    def explained(self, **kw):
        o = {"i": 0, "relevant": True, "title_he": "הוספות לרשימת הישויות", "what": "משרד המסחר הוסיף ישויות לרשימה.", "status": "הודעה", "level": "עיקרי", "dates": [],
             "impact": {"NVDA": "ייתכן שינוי ברישוי היצוא של מוצרי החברה."}}
        o.update(kw); return o

    def item(self):
        it = self.fr("Additions to the Entity List", "industry-and-security-bureau", abstract="advanced computing integrated circuits. Effective December 5, 2026.", effective_on="2026-12-05")
        mp = self.cr.map_tickers(it, self.cfg)
        return dict(it, id=self.cr.iid(it["url"]), map=mp, topic="", status=self.cr.default_status(it, self.TODAY), dates=self.cr.field_dates(it))

    def test_valid_explanation_and_tickers_cannot_be_added_by_model(self):
        errs, v = self.cr.check_explained(self.explained(impact={"NVDA": "ייתכן שינוי ברישוי היצוא של מוצרי החברה.", "AAPL": "השפעה כלשהי על החברה."}), self.item(), {})
        self.assertEqual(errs, []); self.assertIn("NVDA", v["impact"]); self.assertNotIn("AAPL", v["impact"])

    def test_date_must_come_from_source(self):
        it = self.item()
        errs, v = self.cr.check_explained(self.explained(dates=[{"k": "decision", "d": "2026-12-20"}]), it, {})
        self.assertEqual(errs, [])  # תאריך שלא במקור לא מוצג, והפריט לא נפסל
        self.assertNotIn("2026-12-20", [d["d"] for d in v["dates"]])
        errs, v = self.cr.check_explained(self.explained(dates=[{"k": "effective", "d": "2026-12-05"}]), it, {})  # גם בשדה הרשמי
        self.assertEqual(errs, [])
        it2 = dict(it, text=it["text"] + " Comments due January 12, 2027.")
        errs, v = self.cr.check_explained(self.explained(dates=[{"k": "comments", "d": "2027-01-12"}]), it2, {})
        self.assertEqual(errs, []); self.assertIn("2027-01-12", [d["d"] for d in v["dates"]])

    def test_invented_number_and_bad_status_rejected(self):
        errs, _ = self.cr.check_explained(self.explained(what="נוספו 47 ישויות לרשימה."), self.item(), {})
        self.assertTrue(any("מספרים" in e for e in errs))
        errs, v = self.cr.check_explained(self.explained(status="משהו"), self.item(), {})  # 31.12: סטטוס לא מוכר ממופה, לא נפסל
        self.assertFalse(any("סטטוס" in e for e in errs))
        self.assertIn(v["status"], self.cr.STATUSES)

    def run_explain(self, key, ask_fn):
        markets = {"us": [self.item()]}
        log = {"explained": 0, "cached": 0, "dropped": 0, "rejected": [], "errors": [], "pending": 0}
        with mock.patch.object(self.cr, "ask", ask_fn):
            self.cr.explain(markets, {}, self.TODAY, log, key)
        return markets["us"][0], log

    def test_second_check_rejects_and_passes(self):
        def make(second):
            def ask(payload, key):
                txt = json.dumps([self.explained()]) if "אתה עורך" in payload["messages"][0]["content"] else json.dumps(second)
                return {"content": [{"type": "text", "text": txt}]}
            return ask
        it, log = self.run_explain("k", make([]))
        self.assertEqual(it["state"], "ok"); self.assertEqual(log["explained"], 1)
        it, log = self.run_explain("k", make([{"i": 0, "error": True, "problem": "החברה לא מוזכרת"}]))
        self.assertEqual(it["state"], "rejected"); self.assertEqual(len(log["rejected"]), 1)
        it, log = self.run_explain("k", make([{"i": 0, "error": False, "problem": "הניסוח שונה מעט"}]))  # error=false — לא נפסל
        self.assertEqual(it["state"], "ok")

    def test_second_check_error_gets_one_fix_attempt(self):
        seen, checks = [], []

        def ask(payload, key):
            c = payload["messages"][0]["content"]
            if "אתה עורך" in c:
                seen.append(c)
                return {"content": [{"type": "text", "text": json.dumps([self.explained()])}]}
            checks.append(1)
            v = [{"i": 0, "error": True, "problem": "כתוב אזורים במקום ישויות"}] if len(checks) == 1 else []
            return {"content": [{"type": "text", "text": json.dumps(v)}]}
        it, log = self.run_explain("k", ask)
        self.assertEqual(it["state"], "ok")
        self.assertEqual(len(seen), 2)
        self.assertIn("כתוב אזורים במקום ישויות", seen[1])
        self.assertNotIn("_fix", it)

    def test_old_second_check_reject_is_redone_once(self):
        it = self.item()
        prev = {it["id"]: dict(it, state="rejected", xv=self.cr.XV, reason="בדיקה שנייה: טעות כלשהי")}
        markets = {"us": [it]}
        log = {"explained": 0, "cached": 0, "dropped": 0, "rejected": [], "errors": [], "pending": 0}
        with mock.patch.object(self.cr, "ask", lambda p, k: {"content": [{"type": "text", "text": json.dumps([self.explained()]) if "אתה עורך" in p["messages"][0]["content"] else "[]"}]}):
            self.cr.explain(markets, prev, self.TODAY, log, "k")
        self.assertEqual(markets["us"][0]["state"], "ok")
        it2 = self.item()
        prev2 = {it2["id"]: dict(it2, state="rejected", xv=self.cr.XV, reason="בדיקה שנייה: טעות כלשהי", fx=1)}
        log2 = {"explained": 0, "cached": 0, "dropped": 0, "rejected": [], "errors": [], "pending": 0}
        self.cr.explain({"us": [it2]}, prev2, self.TODAY, log2, "k")
        self.assertEqual(it2["state"], "rejected")  # כבר נוסה תיקון — לא שוב
        self.assertEqual(log2["cached"], 1)

    def test_second_check_failure_keeps_item_pending(self):
        def ask(payload, key):
            if "אתה עורך" in payload["messages"][0]["content"]:
                return {"content": [{"type": "text", "text": json.dumps([self.explained()])}]}
            raise RuntimeError("boom")
        it, log = self.run_explain("k", ask)
        self.assertEqual(it["state"], "pending")

    def run_fed_main(self, answer, prev=None):
        fed_url = "https://www.federalreserve.gov/feeds/press_all.xml"

        def fetch(url):
            if url == fed_url:
                return self.FED_XML
            if "federalregister" in url:
                return json.dumps({"results": []})
            raise OSError("no network")

        def ask(payload, key):
            body = payload["messages"][0]["content"]
            if "אתה עורך" not in body:
                return {"content": [{"type": "text", "text": "[]"}]}
            n = len(json.loads(body.split("הפריטים:")[1]))
            return {"content": [{"type": "text", "text": json.dumps([answer(i) for i in range(n)], ensure_ascii=False)}]}
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "regulation.json"
            if prev:
                out.write_text(json.dumps(prev, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(self.cr, "ask", ask), mock.patch.object(self.cr, "roles_map", return_value={}):
                self.cr.main(str(out), fetch_fn=fetch, today=dt.date(2026, 12, 10), key="k")
            return json.loads(out.read_text(encoding="utf-8"))

    def test_fed_fomc_reaches_written_json_end_to_end(self):
        good = lambda i: {"i": i, "relevant": True, "title_he": "הודעת הפדרל ריזרב על מדיניות הריבית", "what": "הפדרל ריזרב פרסם הודעה של ועדת השוק הפתוח.",
                          "status": "הודעה", "level": "כללי", "dates": [], "impact": {}}
        res = self.run_fed_main(good)
        urls = [r["url"] for r in res["markets"]["us"]]
        self.assertTrue(any("monetary20261209a" in u for u in urls), urls)
        self.assertEqual(next(r for r in res["markets"]["us"] if "monetary20261209a" in r["url"])["state"], "ok")
        # גם כשהמודל מסמן "לא רלוונטי" (כפי שקרה בפרודקשן) פריט מדיניות מוניטרית לא נזרק
        res = self.run_fed_main(lambda i: {"i": i, "relevant": False})
        self.assertTrue(any("monetary20261209a" in r["url"] for r in res["markets"]["us"]))
        # פריט שנזרק בגרסת הסבר ישנה (xv=4) מוסבר מחדש
        url = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm"
        prev = {"markets": {}, "irrelevant": [{"id": self.cr.iid(url), "xv": 4}]}
        res = self.run_fed_main(good, prev)
        self.assertTrue(any("monetary20261209a" in r["url"] and r["state"] == "ok" for r in res["markets"]["us"]))

    def test_irrelevant_is_dropped_and_not_published(self):
        ask = lambda payload, key: {"content": [{"type": "text", "text": json.dumps([{"i": 0, "relevant": False}])}]}
        it, log = self.run_explain("k", ask)
        self.assertEqual(it["state"], "dropped")
        res = self.cr.render({"us": [it]}, self.cfg, self.TODAY, log, [])
        self.assertEqual(res["markets"]["us"], [])

    def esg_item(self, market, title, text="", agency="x", kind="press"):
        return {"market": market, "src": "S", "agencies": [agency], "kind": kind, "url": "https://x/" + title[:12].replace(" ", "-"), "title": title,
                "text": (title + " " + text).strip(), "pub": "2026-12-05", "fr": {}}

    def test_esg_term_matching(self):
        for mk, t in (("eu", "Commission proposes Omnibus package to simplify sustainability reporting (CSRD, CSDDD)"), ("eu", "CBAM definitive period"),
                      ("us", "SEC statement on climate-related disclosure rules"), ("asia", "ISSB standards IFRS S2 adoption consultation"),
                      ("il", "רשות ניירות ערך: דיווח קיימות ו-ESG לחברות ציבוריות"), ("il", "הנחיות אקלים לגופים מוסדיים")):
            self.assertTrue(self.cr.is_esg(self.esg_item(mk, t), self.cfg), t)
        for mk, t in (("eu", "Commission approves merger of two steel makers"), ("us", "SEC charges adviser with fraud"), ("us", "Rule on esgrima equipment")):
            self.assertFalse(self.cr.is_esg(self.esg_item(mk, t), self.cfg), t)
        # מונחים בעברית חלים רק על ישראל
        self.assertFalse(self.cr.is_esg(self.esg_item("us", "קיימות"), self.cfg))

    def test_esg_tagging_keeps_market_list_and_wide_without_ticker(self):
        its = [self.esg_item("eu", "Commission simplifies CSRD reporting", "sustainability omnibus", "european-commission"),
               self.esg_item("asia", "SFC consults on ISSB climate-related disclosure", agency="sfc-hk"),
               self.esg_item("us", "Quarterly bulletin on bananas")]
        res = self.cr.build(its, self.cfg, self.TODAY)
        self.assertEqual([i.get("cat") for i in res["eu"]], ["esg"])  # נשאר ברשימת השוק, עם תג
        self.assertEqual([i.get("cat") for i in res["asia"]], ["esg"])
        self.assertEqual(res["us"], [])

    def test_esg_ticker_mapping_and_cbam(self):
        it = self.esg_item("eu", "CBAM extended to downstream products", "carbon border adjustment", "european-commission")
        self.assertIn("ICL", self.mapped(it))
        disc = self.esg_item("us", "SEC climate-related disclosure update", agency="securities-and-exchange-commission", kind="Rule")
        self.assertTrue({"MSFT", "NVDA", "TEVA"} <= set(self.mapped(disc)))
        self.assertNotIn("HOOD", self.mapped(disc))

    def test_esg_prompt_is_appended_only_for_esg_batches(self):
        prompts = []

        def ask(payload, key):
            prompts.append(payload["messages"][0]["content"])
            return {"content": [{"type": "text", "text": json.dumps([{"i": 0, "relevant": True, "title_he": "דיווח קיימות", "what": "הנציבות הציעה לפשט דיווח.", "status": "הצעה",
                                                                   "level": "כללי", "dates": [], "impact": {}}], ensure_ascii=False)}]}
        base = self.esg_item("eu", "Commission simplifies CSRD reporting", "sustainability omnibus", "european-commission")
        for cat in ("esg", None):
            it = dict(base, id=self.cr.iid(base["url"] + str(cat)), map={}, topic="", status="הצעה", dates=[], **({"cat": cat} if cat else {}))
            log = {"cached": 0, "explained": 0, "dropped": 0, "rejected": [], "errors": [], "pending": 0}
            with mock.patch.object(self.cr, "ask", ask), mock.patch.object(self.cr, "roles_map", return_value={}), \
                    mock.patch("ai_schedule.run_allowed", return_value=True, create=True):
                self.cr.explain({"eu": [it]}, {}, self.TODAY, log, "k")
        self.assertIn('"esg": true', prompts[0]); self.assertNotIn('"esg": true', prompts[1])
        self.assertIn("הוראה נוספת לפריטים עם esg=true", prompts[0])
        self.assertNotIn("הוראה נוספת לפריטים עם esg=true", prompts[1])
        row = self.cr.render({"eu": [dict(it, cat="esg", state="ok", title_he="x", what="y", level="כללי")]}, self.cfg, self.TODAY, log, [])["markets"]["eu"][0]
        self.assertEqual(row["cat"], "esg")

    def test_no_key_writes_pending_items_and_exits_zero(self):
        bis = {"results": [{"title": "Additions to the Entity List", "type": "Rule", "abstract": "advanced computing integrated circuits", "publication_date": "2026-12-01",
                            "html_url": "https://www.federalregister.gov/documents/a", "agencies": [{"slug": "industry-and-security-bureau", "name": "BIS"}],
                            "effective_on": "2026-12-20", "comments_close_on": None, "dates": ""}]}

        def fetch(url):
            if "federalregister" in url and "industry-and-security-bureau" in url:
                return json.dumps(bis)
            if "federalregister" in url:
                return json.dumps({"results": []})
            raise OSError("no network")
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "regulation.json"
            rc = self.cr.main(str(out), fetch_fn=fetch, today=self.TODAY, key="")
            self.assertEqual(rc, 0)
            r = json.loads(out.read_text(encoding="utf-8"))
        row = r["markets"]["us"][0]
        self.assertEqual(row["state"], "pending"); self.assertNotIn("title_he", row); self.assertIn("NVDA", [t["t"] for t in row["tickers"]])
        self.assertEqual(row["status"], "כלל סופי"); self.assertEqual(r["upcoming"][0]["date"], "2026-12-20")
        self.assertIn(row["id"], r["by_ticker"]["NVDA"]); self.assertEqual(r["log"]["pending"], 1)

    def test_build_dedupes_and_drops_items_without_url_or_date(self):
        a = self.fr("Additions to the Entity List", "industry-and-security-bureau", abstract="advanced computing")
        b = dict(a, url="https://other/url")  # אותה כותרת — כפילות
        c = dict(a, url="", title="Other entity list advanced computing")
        out = self.cr.build([a, b, c], self.cfg, self.TODAY)
        self.assertEqual(len(out["us"]), 1)

    def test_source_talk_is_rejected_or_ticker_dropped(self):
        it = self.item()
        # הערה על המקור בתיאור — הפריט נפסל; בהשפעה על מניה — המניה מוסרת (בלי ניסוח מסויג)
        errs, _ = self.cr.check_explained(self.explained(what="הבקשה נוגעת לתחנה, אך המקור אינו מפרט אם היא בבעלות החברה."), it, {})
        self.assertTrue(errs)
        for bad in ("המקור אינו מפרט את היקף ההשפעה על החברה.", "הבקשה נוגעת לתחנת Calvert Cliffs, שהמקור לא מפרט אם היא בבעלות החברה."):
            errs, v = self.cr.check_explained(self.explained(impact={"NVDA": bad}), it, {})
            self.assertEqual(errs, []); self.assertNotIn("NVDA", v["impact"])
        errs, v = self.cr.check_explained(self.explained(impact={"NVDA": "ייתכן שינוי ברישוי היצוא.", "AVGO": ""}, drop=["TSM"]), it, {})
        self.assertEqual(v["impact"]["NVDA"], "ייתכן שינוי ברישוי היצוא."); self.assertIn("AVGO", v["impact"]); self.assertNotIn("TSM", v["impact"])

    def test_title_numbers_not_required_and_longer_texts_allowed(self):
        it = self.item()
        it["title"] = "Order Pursuant to Section 36(a)(1) of the Securities Exchange Act of 1934; $37 million"
        it["text"] += " " + it["title"]
        errs, _ = self.cr.check_explained(self.explained(title_he="צו לפי הסעיף לחוק ניירות הערך", what="א" * 550), it, {})
        self.assertEqual(errs, [])
        errs, _ = self.cr.check_explained(self.explained(what="נוספו 99 ישויות"), it, {})  # מספר שהומצא — עדיין נפסל
        self.assertTrue(any("מספרים" in e for e in errs))

    def test_interim_final_rule_status_is_deterministic(self):
        it = self.fr("Revisions to Rules", "industry-and-security-bureau", kind="Rule", abstract="This interim final rule amends the EAR.", effective_on="2026-11-19")
        self.assertEqual(self.cr.default_status(it, self.TODAY), "כלל ביניים")
        self.assertIn("כלל ביניים", self.cr.STATUSES)

    def test_israeli_sector_news_keeps_all_sector_tickers(self):
        it = {"market": "il", "src": "גלובס", "agencies": ["news"], "kind": "news", "url": "u", "title": "הפיקוח על הבנקים מקפיא לשנה את המעבר לדיוור דיגיטלי",
              "text": "הפיקוח על הבנקים מקפיא לשנה את המעבר לדיוור דיגיטלי", "pub": "2026-12-01", "fr": {}, "dates": [], "status": "הודעה"}
        it["map"] = self.cr.map_tickers(it, self.cfg)
        errs, v = self.cr.check_explained(self.explained(impact={}), it, {})
        self.assertEqual(sorted(v["impact"]), ["DSCT", "FIBI", "LUMI", "MZTF", "POLI"])

    # ---- סבב 3: מקורות רשמיים בישראל, טורי דעה, רלוונטיות, ניסיון חוזר
    def test_isa_official_feed_maps_to_tase(self):
        solr = {"response": {"docs": [{"title_s": "הרשות לניירות ערך מפרסמת להערות ציבור אסדרה לקרנות", "publication_date_tdt": "2026-12-01T00:00:00Z",
                                       "link_url_s": "https://www.new.isa.gov.il/nav-index/supervised-publications/news02122026"},
                                      {"title_s": "ישנה", "publication_date_tdt": "2025-01-01T00:00:00Z", "link_url_s": "https://www.new.isa.gov.il/x"},
                                      {"title_s": "בלי קישור", "publication_date_tdt": "2026-12-01T00:00:00Z", "link_url_s": "https://other.example/x"}]}}
        desc = {"response": {"docs": [{"seo_description_s": "<span>קרנות גידור בנאמנות ובורסה</span>&nbsp;"}]}}
        fetch = lambda url: json.dumps(desc if "uri_s" in url else solr)
        items = self.cr.isa_items("il", "רשות ניירות ערך", "isa", fetch, "2026-10-20")
        self.assertEqual(len(items), 1); self.assertIn("קרנות גידור", items[0]["text"]); self.assertNotIn("<span", items[0]["text"])
        self.assertEqual(self.mapped(items[0]), ["TASE"])

    def test_boi_press_parse_and_bank_mapping(self):
        page = ('<a href="/en/communication-and-publications/press-releases/x-1/" title="Banking Supervision Department publishes directive on banking corporations">'
                '<div class="publicationBlock"><div class="date">30/11/2026</div><div class="spoiler">t</div></div></a>')
        items = self.cr.boi_items("il", "Bank of Israel", "bank-of-israel", lambda u: page)
        self.assertEqual(items[0]["pub"], "2026-11-30"); self.assertTrue(items[0]["url"].startswith("https://www.boi.org.il/en/"))
        self.assertEqual(self.mapped(items[0]), ["DSCT", "FIBI", "LUMI", "MZTF", "POLI"])
        appt = dict(items[0], title="Mr. X is appointed as Deputy Supervisor of Banks")
        self.assertTrue(self.cr.excluded(appt, self.cfg))

    def test_opinion_detection_marking_and_order(self):
        self.assertTrue(self.cr.is_opinion("Opinion | Nvidia and Failing U.S. Export Controls", "", "WSJ"))
        self.assertTrue(self.cr.is_opinion("Breakingviews: EU chips", "", "Reuters"))
        self.assertFalse(self.cr.is_opinion("Opinion | x", "", "Unknown Blog"))
        self.assertFalse(self.cr.is_opinion("Nvidia faces probe", "", "WSJ"))
        # הסבר של טור דעה חייב להיות מוצג כדעת הכותב
        it = dict(self.item(), kind="opinion")
        errs, _ = self.cr.check_explained(self.explained(what="בקרות היצוא נכשלות והחברות עוקפות אותן."), it, {})
        self.assertTrue(any("דעה" in e for e in errs))
        errs, _ = self.cr.check_explained(self.explained(what="לדעת הכותב, בקרות היצוא נכשלות והחברות עוקפות אותן."), it, {})
        self.assertEqual(errs, [])
        # מיון: טור דעה אחרי פריט רשמי
        a = dict(self.item(), state="ok", title_he="א", what="ב", level="כללי", impact={"NVDA": ""}, id="a1")
        b = dict(self.item(), state="ok", title_he="ג", what="לדעת הכותב", level="עיקרי", impact={"NVDA": ""}, id="b1", kind="opinion", pub="2026-12-03")
        res = self.cr.render({"us": [b, a]}, self.cfg, self.TODAY, {"rejected": []}, [])
        self.assertEqual([r["id"] for r in res["markets"]["us"]], ["a1", "b1"])

    def test_eu_asia_unrelated_competition_cases_are_not_kept(self):
        mk = lambda title, m: {"market": m, "src": "European Commission", "agencies": ["european-commission"], "kind": "press", "url": "u" + title, "title": title, "text": title, "pub": "2026-12-01", "fr": {}}
        out = self.cr.build([mk("Commission fines Firmenich, Givaudan and IFF for fragrance cartel", "eu"),
                             mk("Commission opens investigation into Coca-Cola bottler conduct", "eu"),
                             mk("Commission preliminarily finds Temu in breach of the Digital Services Act", "eu"),
                             mk("Commission publishes guidance on the AI Act general-purpose AI", "eu")], self.cfg, self.TODAY)
        self.assertEqual([i["title"][:20] for i in out["eu"]], ["Commission publishes"])

    def test_non_hebrew_answer_is_retried_once(self):
        calls = []

        def ask(payload, key):
            c = payload["messages"][0]["content"]
            if "אתה עורך" in c:
                calls.append(1)
                o = self.explained() if len(calls) > 1 else self.explained(title_he="Additions to the Entity List", what="Commerce added entities to the list.")
                return {"content": [{"type": "text", "text": json.dumps([o])}]}
            return {"content": [{"type": "text", "text": "[]"}]}
        it, log = self.run_explain("k", ask)
        self.assertEqual(len(calls), 2); self.assertEqual(it["state"], "ok")




class EarningsVsEstimates(unittest.TestCase):
    """דוחות מול ציפיות: עובדות XBRL מדומות; רק רבעונים של 3 חודשים, Q4 נגזר, כפילויות, צפי חסר."""

    @staticmethod
    def f(s, e, v, filed="2026-02-01"):
        return {"start": s, "end": e, "val": v, "filed": filed}

    def facts(self):
        rev = [self.f("2024-10-01", "2024-12-31", 100), self.f("2025-01-01", "2025-03-31", 80),
               self.f("2025-01-01", "2025-03-31", 999, "2025-01-01"),  # כפילות ישנה — מתעלמים
               self.f("2025-04-01", "2025-06-30", 90), self.f("2025-07-01", "2025-09-30", 95),
               self.f("2025-01-01", "2025-06-30", 170),  # מצטבר חצי שנה — מתעלמים
               self.f("2025-01-01", "2025-09-30", 265),  # מצטבר תשעה חודשים — מתעלמים
               self.f("2025-01-01", "2025-12-31", 400)]  # שנתי: Q4 = 400-(80+90+95) = 135
        eps = [self.f("2024-10-01", "2024-12-31", 1.0), self.f("2025-01-01", "2025-03-31", 0.8),
               self.f("2025-04-01", "2025-06-30", 0.9), self.f("2025-07-01", "2025-09-30", 1.1),
               self.f("2025-01-01", "2025-12-31", 4.0)]  # Q4 = 4.0-2.8 = 1.2
        return {"facts": {"us-gaap": {
            "Revenues": {"units": {"USD": rev}}, "EarningsPerShareDiluted": {"units": {"USD/shares": eps}}}}}

    def setUp(self):
        self.ce = load_module("collect_earnings")

    def test_ytd_filtered_dedup_and_q4_derived(self):
        s = self.ce.quarterly_series(self.facts()["facts"]["us-gaap"]["Revenues"]["units"]["USD"])
        d = {k.isoformat(): v for k, v in s.items()}
        self.assertEqual(d["2025-03-31"], 80)          # הכפילות הישנה (999) נדחתה
        self.assertNotIn(170, d.values()); self.assertNotIn(265, d.values())  # מצטברים לא נכנסו
        self.assertEqual(d["2025-12-31"], 135)
        self.assertEqual(len(d), 5)

    def test_q4_skipped_when_quarter_missing(self):
        rev = [self.f("2025-01-01", "2025-03-31", 80), self.f("2025-07-01", "2025-09-30", 95),
               self.f("2025-01-01", "2025-12-31", 400)]
        self.assertEqual({k.isoformat() for k in self.ce.quarterly_series(rev)}, {"2025-03-31", "2025-09-30"})

    def test_rows_yoy_estimate_and_missing_estimate(self):
        hist = [["12.02.2026", 1.5, 1.6, 6.7], ["20.10.2025", 1.0, 1.2, 20.0]]
        rows = self.ce.build_rows(self.facts(), hist)
        self.assertEqual([r["q"] for r in rows], ["2025-12-31", "2025-09-30", "2025-06-30", "2025-03-31"])
        q4 = rows[0]
        self.assertEqual(q4["rev"], 135); self.assertEqual(q4["rev_yoy"], 35.0)
        self.assertEqual(q4["eps"], 1.2); self.assertEqual(q4["eps_yoy"], 20.0)
        self.assertEqual(q4["eps_est"], 1.5); self.assertEqual(q4["eps_surprise"], 6.7)
        self.assertEqual(rows[1]["eps_surprise"], 20.0)
        q2 = rows[2]  # אין צפי — רק בפועל
        self.assertNotIn("eps_est", q2); self.assertNotIn("eps_surprise", q2); self.assertEqual(q2["rev"], 90)
        self.assertIsNone(rows[3]["rev_yoy"])  # אין רבעון מקביל אשתקד

    def test_revenue_concepts_merge_per_period(self):
        # מושג ישן (Revenues) עם נתונים ישנים בלבד, והחדש עם הרבעונים האחרונים — כמו MSFT
        old = [self.f("2019-01-01", "2019-03-31", 50)]
        new = [self.f("2025-04-01", "2025-06-30", 90), self.f("2025-07-01", "2025-09-30", 95)]
        facts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": old}},
                                       "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": new}}}}}
        s = self.ce.pick_series(facts, self.ce.REV_CONCEPTS, "USD")
        self.assertEqual({k.isoformat(): v for k, v in s.items()},
                         {"2019-03-31": 50, "2025-06-30": 90, "2025-09-30": 95})
        # אותה תקופה תחת שני מושגים — הראשון ברשימה מנצח
        both = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [self.f("2025-07-01", "2025-09-30", 1)]}},
                                      "SalesRevenueNet": {"units": {"USD": [self.f("2025-07-01", "2025-09-30", 2)]}}}}}
        self.assertEqual(list(self.ce.pick_series(both, self.ce.REV_CONCEPTS, "USD").values()), [1])


def _mean(x):
    return sum(x) / len(x)


def _median(x):
    import statistics
    return statistics.median(x)


class FairValueStage2(unittest.TestCase):
    """שלב 2: תזרים חופשי, שווי הוגן משוקלל, הצמיחה שהמחיר מגלם, בתי השקעות בישראל (בלי רשת)."""

    def setUp(self):
        self.vs = load_module("val_scenarios")

    def _cf(self, ocf, capex, sbc=None):
        import pandas as pd
        cols = pd.to_datetime(["2026-06-30", "2025-06-30", "2024-06-30"][:len(ocf)])
        d = {"Operating Cash Flow": ocf, "Capital Expenditure": capex}
        if sbc is not None:
            d["Stock Based Compensation"] = sbc
        return pd.DataFrame(d, index=cols).T

    def test_fcf_series_and_normalize(self):
        vs = self.vs
        cf = self._cf([120.0, 100.0, 80.0], [-20.0, -20.0, -20.0], [10.0, 10.0, 10.0])
        self.assertEqual(vs.fcf_series(cf), [90.0, 70.0, 50.0])  # תזרים − השקעות − תגמול במניות
        self.assertEqual(vs.fcf_normalize([90.0, 70.0, 50.0]), 90.0)  # עולה בעקביות — השנה האחרונה
        self.assertAlmostEqual(vs.fcf_normalize([60.0, 70.0, 50.0]), 0.5 * 60 + 0.3 * 70 + 0.2 * 50)  # יציב — ממוצע משוקלל
        nosbc = vs.fcf_series(self._cf([100.0], [-20.0]))
        self.assertAlmostEqual(nosbc[0], 80.0 * (1 - vs.SBC_FALLBACK))  # אין נתון תגמול → דילול
        self.assertIsNone(vs.fcf_normalize([-5.0, 40.0, 50.0]))  # שנה אחרונה שלילית — מדלגים
        self.assertIsNone(vs.fcf_normalize([]))
        self.assertLessEqual(vs.fcf_normalize([100.0, 10.0, 90.0]), _mean([100.0, 10.0, 90.0]) + 1e-9)  # תנודתי — שמרני

    def test_fcf_dcf_math(self):
        vs = self.vs
        v = vs.fcf_dcf_scen(10.0, [0.05, 0.06, 0.07], [0.10, 0.09, 0.08], 0.025, netcash_ps=5.0, r=2.0)
        self.assertTrue(v[0] < v[1] < v[2])
        self.assertAlmostEqual(v[1], (vs.dcf_ps(10.0 * 1.06, 0.06, 0.09, tg=0.025) + 5.0) * 2.0, places=6)
        self.assertLess(vs.fcf_dcf_scen(10.0, [0.05] * 3, [0.1] * 3, 0.025, -3.0)[1], vs.fcf_dcf_scen(10.0, [0.05] * 3, [0.1] * 3, 0.025, 3.0)[1])

    def test_reverse_dcf_roundtrip(self):
        vs = self.vs
        for g in (-0.05, 0.0, 0.08, 0.2):
            px = vs.dcf_ps(10.0 * (1 + g), g, 0.09, tg=0.025) + 4.0
            self.assertAlmostEqual(vs.implied_growth(px, 10.0, 0.09, 0.025, 4.0), g, places=4)
        self.assertIsNone(vs.implied_growth(1e9, 10.0, 0.09, 0.025))  # מחוץ לטווח
        self.assertIsNone(vs.implied_growth(vs.dcf_ps(10.0 * 1.9995, 0.9995, 0.09, tg=0.025), 10.0, 0.09, 0.025))  # נצמד לגבול העליון — מוסתר
        self.assertIsNone(vs.implied_growth(100, -3.0, 0.09, 0.025))  # בסיס לא חיובי
        self.assertIsNone(vs.implied_growth(5.0, 10.0, 0.09, 0.025, netcash_ps=9.0))  # מזומן נטו מעל המחיר

    def test_blend_weights_and_reweight(self):
        vs = self.vs
        W = {"weights": {"default": {"pe": 0.5, "fcf_dcf": 0.3, "houses": 0.2}, "bank": {"bank": 0.4, "pb": 0.4, "houses": 0.2}}, "probs": [0.25, 0.5, 0.25]}
        M = {"pe": [80, 100, 120], "fcf_dcf": [60, 90, 150], "houses": [100, 110, 120]}
        scen, fair, w = vs.blend_methods(M, "dcf", W)
        self.assertAlmostEqual(fair, 0.5 * 100 + 0.3 * (0.25 * 60 + 0.5 * 90 + 0.25 * 150) + 0.2 * 110, places=6)
        self.assertAlmostEqual(fair, 0.25 * scen[0] + 0.5 * scen[1] + 0.25 * scen[2], places=6)
        del M["houses"]  # חסר רכיב בתי השקעות → המשקלים מנורמלים
        scen, fair, w = vs.blend_methods(M, "dcf", W)
        self.assertAlmostEqual(w["pe"], 0.5 / 0.8)
        self.assertAlmostEqual(sum(w.values()), 1.0)
        _, _, wb = vs.blend_methods({"bank": [1, 2, 3], "pb": [1, 2, 3], "houses": [1, 2, 3]}, "bank", W)
        self.assertAlmostEqual(wb["bank"] + wb["pb"], 0.8)
        self.assertIsNone(vs.blend_methods({"zzz": [1, 2, 3]}, "dcf", W))
        for m in ("default", "cyclical", "bank", "insurer", "growth", "nav"):  # הקובץ האמיתי
            self.assertTrue(vs.weights_for(m))

    def test_houses_il_currency_agorot_age_outliers(self):
        vs = self.vs
        import datetime as dt
        today = dt.date(2026, 12, 10)
        N = lambda t, d, usd=None: {"target": t, "date": d, **({"usd": True} if usd else {})}  # noqa: E731
        # סימול בארה״ב (דולר) לחברה שנסחרת בשקלים: כל היעדים בדולר × 3.3; יעד ישן ויעד חריג מסוננים; כפילות לא נספרת פעמיים
        notes = [N(50, "01.12.2026"), N(50.0, "01.12.2026"), N(56, "02.12.2026"), N(54, "17.11.2026"), N(40, "01.01.2026"), N(900, "05.12.2026")]
        h = vs.houses_component(notes, {"avg": 51.5 * 3.3}, 126.0, today, "il", False, 3.3, fx_us=3.3)
        self.assertAlmostEqual(h[1], 54 * 3.3, places=6)  # חציון של 50,56,54
        self.assertAlmostEqual(h[1] - h[0], h[2] - h[1], places=9)  # סימטרי — התוחלת = החציון
        # סימול בת״א: יעד באגורות (÷100), יעד עם usd=True (× שער דולר)
        notes = [N(9050, "20.11.2026"), N(88.0, "19.11.2026"), N(27.0, "18.11.2026", usd=True)]
        h = vs.houses_component(notes, None, 73.0, today, "il", True, 3.3, fx_us=1.0)
        self.assertAlmostEqual(h[1], _median([90.5, 88.0, 27.0 * 3.3]), places=6)
        # אין יעד מ-120 הימים האחרונים ואין קונצנזוס טרי → None (המשקלים מנורמלים)
        self.assertIsNone(vs.houses_component([N(90.5, "20.04.2026")], None, 73.0, today, "il", True, 3.3))
        self.assertIsNone(vs.houses_component([N(90.5, "20.04.2026")], {"avg": 90, "date": "01.01.2026"}, 73.0, today, "il", True, 3.3))
        # ארה״ב: קונצנזוס קודם; יעד יחיד ±10%
        us = vs.houses_component([N(300, "01.12.2026")], {"avg": 250, "low": 200, "high": 400, "date": "05.12.2026"}, 200.0, today, "us", False, 3.3, prefer_cons=True)
        self.assertEqual(us[1], 250)
        one = vs.houses_component([N(145, "01.12.2026")], None, 141.6, today, "il", True, 3.3)
        self.assertAlmostEqual(one[0], 145 * 0.9)

    def test_sens_grid_center_equals_base(self):
        vs = self.vs
        g = vs.sens_grid("fcf_dcf", 0.08, {"base_ps": 10.0, "coe": 0.09, "tg": 0.025, "netcash_ps": 2.0, "r": 1.0})
        self.assertAlmostEqual(g["v"][1][1], vs.fcf_dcf_scen(10.0, [0.08] * 3, [0.09] * 3, 0.025, 2.0, 1.0)[1], places=1)
        self.assertTrue(g["v"][0][2] < g["v"][1][1] < g["v"][2][0])  # צמיחה גבוהה והיוון נמוך → שווי גבוה
        p = vs.sens_grid("pe", 0.1, {"eps": 5.0, "mult": 20.0, "r": 1.0})
        self.assertAlmostEqual(p["v"][1][1], 100.0)
        self.assertEqual(p["cols"], [17.0, 20.0, 23.0])
        b = vs.sens_grid("bank", 0.05, {"bv": 50.0, "roe": 0.15, "coe": 0.10})
        self.assertAlmostEqual(b["v"][1][1], 50 * (0.15 - 0.025) / (0.10 - 0.025), places=1)
        self.assertIsNone(vs.sens_grid("an", 0.1, {}))

    def test_fcf_currency_guard(self):
        vs = self.vs
        self.assertTrue(vs.fcf_ccy_ok("USD", "USD"))
        self.assertTrue(vs.fcf_ccy_ok("ILA", "ILS"))
        self.assertTrue(vs.fcf_ccy_ok("ILA", "USD"))  # דוחות בדולר, מחיר בשקלים — לפי שער הדולר
        self.assertTrue(vs.fcf_ccy_ok("USD", None))
        self.assertFalse(vs.fcf_ccy_ok("USD", "TWD"))  # מטבע שלישי — אין המרה אמינה


class ValScoreStage3(unittest.TestCase):
    """ציון אטרקטיביות: רכיבי משנה, ביטחון, דירוג, וכלל חציון בתי ההשקעות הטריים."""

    @classmethod
    def setUpClass(cls):
        cls.sc = load_module("val_score")
        cls.vs = load_module("val_scenarios")
        cls.today = dt.date(2026, 12, 10)

    def test_houses_recent_median_beats_stale_consensus(self):
        vs, today = self.vs, self.today
        N = lambda t, d: {"target": t, "date": d}  # noqa: E731
        cons = {"avg": 1570, "low": 800, "high": 3000, "date": "05.12.2026"}
        notes = [N(1100, "03.12.2026"), N(1300, "03.12.2026"), N(775, "04.12.2026"), N(1500, "01.09.2026")]
        h = vs.houses_component(notes, cons, 730.0, today, "us", False, 3.3, prefer_cons=True)
        self.assertEqual(h[1], 1100)  # חציון של 3 הטריים, לא הקונצנזוס 1570 ולא היעד הישן
        # פחות משלושה טריים → קונצנזוס כמו קודם
        h2 = vs.houses_component(notes[:2] + [N(1500, "01.09.2026")], cons, 730.0, today, "us", False, 3.3, prefer_cons=True)
        self.assertEqual(h2[1], 1570)
        # בדיוק 60 יום נספר, 61 לא
        old = [N(100, "11.10.2026"), N(110, "11.10.2026"), N(120, "10.10.2026")]
        self.assertEqual(len(vs.recent_notes(old, today)), 2)

    def test_value_mapping(self):
        sc = self.sc
        v, ex = sc.value_score(20.0, 0.02, 0.10)  # 20% + 2% - 10% = 12%
        self.assertAlmostEqual(ex, 12.0)
        self.assertAlmostEqual(v, (12 + 30) / 70 * 100)
        self.assertEqual(sc.value_score(-50, 0, 0.1)[0], 0)
        self.assertEqual(sc.value_score(80, 0, 0.08)[0], 100)
        self.assertIsNone(sc.value_score(None, 0, 0.1)[0])

    def test_quality_percentile_and_financial_bands(self):
        sc = self.sc
        uni = {"roe": [0.05, 0.10, 0.20, 0.30, 0.40], "opm": [0.1, 0.2, 0.3, 0.4, 0.5], "opm_trend": [-0.05, 0, 0.05, 0.1, 0.2], "lev": [-1, 0, 1, 2, 3], "fcf_conv": [0.5, 0.8, 1.0, 1.2, 1.5]}
        best = {"roe": 0.40, "opm": 0.5, "opm_old": 0.3, "lev": -1, "fcf_conv": 1.5}
        worst = {"roe": 0.05, "opm": 0.1, "opm_old": 0.3, "lev": 3, "fcf_conv": 0.5}
        qb, nb, tb = sc.quality_score("dcf", best, uni)
        qw, _, _ = sc.quality_score("dcf", worst, uni)
        self.assertTrue(qb > 85 and qw < 15 and nb == tb == 5)
        # מדד חסר - משקללים מחדש מהקיימים
        q1, n1, _ = sc.quality_score("dcf", {"roe": 0.40}, uni)
        self.assertEqual(n1, 1)
        self.assertAlmostEqual(q1, 90.0)
        # יקום קטן מדי - אין אחוזון
        self.assertIsNone(sc.quality_score("dcf", best, {"roe": [0.1, 0.2]})[0])
        # בנק: טווחים מוחלטים (ROE 5%->0, 18%->100; הון/נכסים 4%->0, 10%->100)
        qf, nf, _ = sc.quality_score("bank", {"roe": 0.115, "eq_assets": 0.07}, {})
        self.assertAlmostEqual(qf, 50.0)
        self.assertEqual(nf, 2)

    def test_trend_components(self):
        sc, today = self.sc, self.today
        self.assertAlmostEqual(sc.revisions_score({"d30": 0.10, "d90": 0.10}), 100)
        self.assertAlmostEqual(sc.revisions_score({"d30": -0.2, "d90": -0.1}), 0)
        self.assertIsNone(sc.revisions_score(None))
        rows = [{"eps_surprise": 3}, {"eps_surprise": -1}, {"eps_surprise": 5}, {"eps_surprise": 2}, {"eps_surprise": -9}]
        self.assertEqual(sc.surprise_score(rows), 75.0)  # רק 4 אחרונים
        self.assertIsNone(sc.surprise_score([{"eps_surprise": 1}]))
        notes = [{"date": "01.12.2026", "target": 110, "prev": 100}, {"date": "02.12.2026", "target": 90, "prev": 100}, {"date": "03.12.2026", "target": 120, "prev": 100},
                 {"date": "01.06.2026", "target": 50, "prev": 100}, {"date": "04.12.2026", "target": 100, "prev": None}]
        s, n = sc.house_change_score(notes, today)
        self.assertEqual(n, 3)
        self.assertAlmostEqual(s, 200 / 3)
        t, found, exp = sc.trend_score(None, None, notes, today)
        self.assertEqual((found, exp), (1, 3))

    def test_risk_lower_is_better(self):
        sc = self.sc
        calm = {"vol": 0.15, "mdd": 0.05, "beta": 0.6, "lev": 0.0}
        wild = {"vol": 0.70, "mdd": 0.50, "beta": 2.0, "lev": 4.0}
        self.assertEqual(sc.risk_score("dcf", calm)[0], 100)
        self.assertEqual(sc.risk_score("dcf", wild)[0], 0)
        self.assertEqual(sc.risk_score("bank", {"vol": 0.3, "eq_assets": 0.12})[1], 2)
        r = sc.risk_from_closes([100, 110, 99, 105] * 20)
        self.assertTrue(r["vol"] > 0 and abs(r["mdd"] - 0.10) < 1e-9)
        self.assertEqual(sc.risk_from_closes([100, 101]), {})

    def test_total_and_rating_thresholds(self):
        sc = self.sc
        self.assertAlmostEqual(sc.total_score({"value": 100, "quality": 0, "trend": None, "risk": None}), 100 * 40 / 65)
        self.assertAlmostEqual(sc.total_score({"value": 50, "quality": 50, "trend": 50, "risk": 50}), 50)
        self.assertIsNone(sc.total_score({"value": None, "quality": 80, "trend": 80, "risk": 80}))
        self.assertIsNone(sc.total_score({"value": 80, "quality": None, "trend": None, "risk": None}))
        for s, r in ((65, "אטרקטיבית"), (64.9, "הוגנת"), (45, "הוגנת"), (44.9, "פחות אטרקטיבית"), (0, "פחות אטרקטיבית"), (100, "אטרקטיבית")):
            self.assertEqual(sc.rating_of(s), r)

    def test_confidence_rules(self):
        sc = self.sc
        rich = ["pe", "fcf_dcf", "houses"]
        self.assertEqual(sc.confidence(rich, 5, 0, 0.9), "גבוהה")
        self.assertEqual(sc.confidence(rich, 1, 1, 0.5), "בינונית")
        self.assertEqual(sc.confidence(rich, 0, 2, 0.1), "נמוכה")  # 2 נקודות בלבד
        # שיטה אחת, או רק בתי השקעות/טווח אנליסטים - לכל היותר נמוכה, גם כשהכול אחר מצוין
        self.assertEqual(sc.confidence(["pe"], 9, 0, 1.0), "נמוכה")
        self.assertEqual(sc.confidence(["houses", "an"], 9, 0, 1.0), "נמוכה")
        self.assertEqual(sc.confidence(["houses"], 9, 0, 1.0), "נמוכה")

    def test_sentence_and_score_item(self):
        sc, today = self.sc, self.today
        self.assertIn("אך", sc.sentence({"value": 80, "quality": 70, "trend": 50, "risk": 20}))
        self.assertIn("מאוזן", sc.sentence({"value": 50, "quality": 55, "trend": 52, "risk": 60}))
        self.assertEqual(sc.sentence({"value": 50, "quality": None, "trend": None, "risk": None}), "")
        item = {"model": "dcf", "upside": 25.0, "coe": 0.09, "methods": [{"kind": "pe", "w": 0.5}, {"kind": "fcf_dcf", "w": 0.3}, {"kind": "houses", "w": 0.2}]}
        raw = {"roe": 0.3, "opm": 0.4, "opm_old": 0.3, "lev": 0, "fcf_conv": 1.1, "vol": 0.25, "mdd": 0.2, "beta": 1.1, "div_yield": 0.01, "rev": {"d30": 0.02, "d90": 0.05}}
        uni = {"roe": [0.1, 0.2, 0.3, 0.4, 0.05], "opm": [0.1, 0.2, 0.4, 0.5, 0.3], "opm_trend": [0, 0.1, -0.1, 0.05, 0.02], "lev": [0, 1, 2, 3, 4], "fcf_conv": [0.5, 0.9, 1.1, 1.3, 0.2]}
        notes = [{"date": "01.12.2026", "target": 120, "prev": 100, "house": "x"}] * 3
        s = sc.score_item("X", item, raw, uni, [{"eps_surprise": 2}, {"eps_surprise": 1}], notes, [], today)
        self.assertTrue(0 <= s["total"] <= 100 and s["rating"] in ("אטרקטיבית", "הוגנת", "פחות אטרקטיבית"))
        self.assertEqual(set(("value", "quality", "trend", "risk", "conf", "txt")) - set(s), set())
        self.assertIsNone(sc.score_item("X", dict(item, upside=None), raw, uni, None, None, [], today))
        # מדדי הגלם, המשקלים והספים נשמרים להצגה באתר
        self.assertEqual((s["raw"]["roe"], s["raw"]["surprise_hit"], s["raw"]["house_changes"], s["raw"]["rev_d90"]), (0.3, 100, 3, 0.05))
        self.assertEqual((s["w"]["value"], s["th"]), (40, [65, 45]))

    def test_wide_fair_value_gate(self):
        sc = self.sc
        self.assertTrue(sc.is_wide(10, 25) and sc.is_wide(100, 40))
        self.assertFalse(sc.is_wide(100, 150) or sc.is_wide(None, 5) or sc.is_wide(100, 200))
        item = {"model": "dcf", "upside": 300.0, "coe": 0.09, "price": 4.0, "fair": 16.0, "methods": [{"kind": "pe", "w": 0.5}, {"kind": "fcf_dcf", "w": 0.3}, {"kind": "houses", "w": 0.2}]}
        raw = {"roe": 0.3, "opm": 0.4, "opm_old": 0.3, "lev": 0, "fcf_conv": 1.1, "vol": 0.25, "mdd": 0.2, "beta": 1.1, "rev": {"d30": 0.05, "d90": 0.1}}
        uni = {"roe": [0.1, 0.2, 0.3, 0.4, 0.05], "opm": [0.1, 0.2, 0.4, 0.5, 0.3], "opm_trend": [0, 0.1, -0.1, 0.05, 0.02], "lev": [0, 1, 2, 3, 4], "fcf_conv": [0.5, 0.9, 1.1, 1.3, 0.2]}
        s = sc.score_item("X", item, raw, uni, [{"eps_surprise": 2}, {"eps_surprise": 1}], [], [], self.today)
        self.assertTrue(s["wide"] and s["value"] <= 60 and s["total"] < 65 and s["rating"] != "אטרקטיבית" and s["conf"] == "נמוכה")
        s2 = sc.score_item("X", dict(item, price=10.0, fair=14.0), raw, uni, [{"eps_surprise": 2}], [], [], self.today)
        self.assertFalse(s2["wide"])

    def test_value_cap_beta_clamp_and_old_format_fallback(self):
        sc, vs = self.sc, self.vs
        item = {"model": "dcf", "upside": 100.0, "coe": 0.09, "methods": [{"kind": "an", "w": 1}]}
        raw = {"vol": 0.3, "mdd": 0.2, "beta": 1.0}
        self.assertEqual(sc.score_item("X", item, raw, {}, None, None, [], self.today)["value"], 60)
        item2 = dict(item, methods=[{"kind": "pe", "w": 0.5}, {"kind": "houses", "w": 0.5}])
        self.assertEqual(sc.score_item("X", item2, raw, {}, None, None, [], self.today)["value"], 100)
        # בטא: מתחת ל-0.3 או חסרה - מתעלמים; מעל 2.5 - חיתוך
        a = sc.risk_score("dcf", {"vol": 0.3, "mdd": 0.2, "beta": -0.4})
        b = sc.risk_score("dcf", {"vol": 0.3, "mdd": 0.2})
        self.assertEqual(a, b)
        self.assertEqual(sc.risk_score("dcf", {"beta": 9.0})[0], 0)
        self.assertEqual(sc.risk_score("dcf", {"beta": 0.2})[1], 0)
        # תרחיש קודם בפורמט ישן (fair רשימה) לא קורס ולא נשמר
        old = {"scen": [1, 2, 3], "fair": [1, 2, 3], "price": 2.0}
        self.assertFalse(vs.usable_prev(old))
        self.assertTrue(vs.usable_prev({"scen": [1, 2, 3], "fair": 2.0}))
        out = {"X": {"scen": [1, 2, 3], "fair": 99.0, "price": 2.0}}
        w = []
        vs.gate_all(out, {"X": old}, w)
        out2 = {"X": {"scen": [3, 2, 1], "fair": 2.0, "price": 2.0}}
        vs.gate_all(out2, {"X": old}, w)  # נכשל בשער - אין חזרה לפורמט ישן
        self.assertNotIn("fair", out2["X"]) if "error" in out2["X"] else None


class ApiCreditExhausted(unittest.TestCase):
    """נגמרו הקרדיטים ב-API: כשל מיידי בלי ניסיון חוזר, דגל לכל התהליך, סימון ב-data/api_credit.json, פריט "חשוב" ב-health, והעברה לנתיב ההתראות."""
    BODY = '{"type":"error","error":{"type":"invalid_request_error","message":"Your credit balance is too low to access the Anthropic API."}}'

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.env = mock.patch.dict(os.environ, {"API_CREDIT_FILE": str(self.tmp / "api_credit.json")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.B = load_module("auto_brief")

    def http_err(self, code, body):
        import io
        import urllib.error
        return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(body.encode()))

    def test_fail_fast_no_retry_and_process_flag(self):
        calls = []

        def fake_open(req, timeout=0):
            calls.append(1)
            raise self.http_err(400, self.BODY)
        with mock.patch.object(self.B.urllib.request, "urlopen", fake_open):
            with self.assertRaises(self.B.CreditExhausted):
                self.B.ask({"model": "m", "max_tokens": 5, "temperature": 0, "messages": []}, "k")
            self.assertEqual(len(calls), 1)  # בלי "retry without thinking"
            with self.assertRaises(self.B.CreditExhausted):
                self.B.call_model("p", "k", "m")
            self.assertEqual(len(calls), 1)  # הקריאה השנייה לא פנתה ל-API
        st = json.loads((self.tmp / "api_credit.json").read_text(encoding="utf-8"))
        self.assertIs(st["ok"], False)

    def test_other_400_still_retries_without_thinking_and_success_clears_marker(self):
        (self.tmp / "api_credit.json").write_text('{"ok": false, "at": "x", "msg": ""}', encoding="utf-8")
        seen = []

        def fake_open(req, timeout=0):
            p = json.loads(req.data)
            seen.append("thinking" in p)
            if "thinking" in p:
                raise self.http_err(400, '{"error":{"message":"thinking: not supported"}}')

            class R:
                def __enter__(s): return s
                def __exit__(s, *a): return False
                def read(s): return b'{"content": [], "usage": {}}'
            return R()
        with mock.patch.object(self.B.urllib.request, "urlopen", fake_open):
            self.B.ask({"model": "m", "max_tokens": 5, "messages": []}, "k")
        self.assertEqual(seen, [True, False])
        self.assertIs(json.loads((self.tmp / "api_credit.json").read_text(encoding="utf-8"))["ok"], True)

    def test_qa_check_critical_and_report(self):
        ac = load_module("api_credit")
        ac.mark_out("x")
        self.assertTrue(ac.is_out())
        root = pathlib.Path(tempfile.mkdtemp())
        (root / "data").mkdir()
        src = (ROOT / "scripts/qa_check.py").read_text(encoding="utf-8")
        # qa_check רץ מול data ריק: קבצים חסרים נספרים "חשוב", והפריט החדש חייב להופיע
        ns = {"__file__": str(ROOT / "scripts/qa_check.py"), "__name__": "qa_x"}
        code = src.replace("ROOT = pathlib.Path(__file__).resolve().parent.parent", f"ROOT = pathlib.Path({str(root)!r})")
        with mock.patch("sys.stdout", new=open(os.devnull, "w")):
            exec(compile(code, "qa_check.py", "exec"), ns)
        self.assertIn("נגמרו הקרדיטים ב-API של Anthropic — הטקסטים באתר לא מתעדכנים", ns["critical"])
        health = json.loads((root / "data/health.json").read_text(encoding="utf-8"))
        self.assertFalse(health["ok"])
        # העברה לנתיב self-heal: רשומה ב-.run_problems.json שמסווגת "account"
        sh = load_module("selfheal")
        rs = load_module("run_step")
        rs.PROBLEMS = self.tmp / "rp.json"
        with mock.patch.dict(sys.modules, {"run_step": rs}):
            self.assertTrue(ac.report())
        self.assertEqual(sh.classify((self.tmp / "rp.json").read_text(encoding="utf-8")), "account")
        ac.mark_ok()
        self.assertFalse(ac.report())
        self.assertFalse(ac.is_out())


class IsraelOncePerDay(unittest.TestCase):
    def setUp(self):
        self.ai = load_module("auto_israel")
        self.root = pathlib.Path(tempfile.mkdtemp())
        (self.root / "data").mkdir()
        self.now = dt.datetime(2026, 12, 10, 21, 30, tzinfo=dt.timezone.utc)  # 23:30 בישראל

    def put(self, generated, source="model"):
        (self.root / "data/israel_review.json").write_text(json.dumps(
            {"generated": generated, "sections": [{"id": "macro", "html": "<p>x</p>"}], "log": {"source": source}}), encoding="utf-8")

    def test_generated_today(self):
        with mock.patch.object(self.ai, "ROOT", self.root):
            self.assertFalse(self.ai.generated_today("data/israel_review.json", self.now))  # אין קובץ
            self.put("2026-12-10T08:35+02:00")
            self.assertTrue(self.ai.generated_today("data/israel_review.json", self.now))
            self.put("2026-12-09T23:30+02:00")
            self.assertFalse(self.ai.generated_today("data/israel_review.json", self.now))  # אתמול
            self.put("2026-12-10T08:35+02:00", "kept-previous")
            self.assertFalse(self.ai.generated_today("data/israel_review.json", self.now))  # לא נוצר במודל
            self.put("2026-12-10T00:10+02:00")  # אחרי חצות בישראל, עדיין 09.12 ב-UTC
            self.assertTrue(self.ai.generated_today("data/israel_review.json", self.now))

    def test_main_skips_api_unless_forced(self):
        self.put("2026-12-10T08:35+02:00")
        real = dt.datetime

        class FakeDT(real):
            @classmethod
            def now(cls, tz=None):
                return real(2026, 12, 10, 23, 30, tzinfo=tz or dt.timezone.utc)
        with mock.patch.object(self.ai, "ROOT", self.root), mock.patch.object(self.ai.dt, "datetime", FakeDT), \
                mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}), \
                mock.patch.object(self.ai, "run", side_effect=AssertionError("API called")) as run:
            self.assertEqual(self.ai.main(["--mode", "live"]), 0)
            self.assertFalse(run.called)
        with mock.patch.object(self.ai, "ROOT", self.root), mock.patch.object(self.ai.dt, "datetime", FakeDT), \
                mock.patch.object(self.ai, "build_facts", return_value={}), mock.patch.object(self.ai, "write"), \
                mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}), \
                mock.patch.object(self.ai, "run", return_value=({"x": 1}, {"source": "model", "attempts": []})) as run:
            self.ai.main(["--mode", "live", "--force"])
            self.assertTrue(run.called)


class NewsShortlist(unittest.TestCase):
    def test_only_displayable_items_are_sent_to_model(self):
        na = load_module("news_ai")
        items = {}
        for k in ("direct", "related"):
            for d in range(1, 21):
                items[f"{k}{d}"] = {"id": f"{k}{d}", "t": "AAPL", "kind": k, "date": f"{d:02d}.12.2026"}
        items["o"] = {"id": "o", "t": "MSFT", "kind": "direct", "date": "01.12.2026"}
        out = na.shortlist(items)
        self.assertEqual(len(out), 8 + 8 + 1)
        self.assertIn("direct20", out)
        self.assertNotIn("direct12", out)
        self.assertIn("o", out)


class LinkGate(unittest.TestCase):
    """שער קישורים: ישיר + חי בלבד; הפניית Google News מוחלפת בישיר או נופלת; מטמון, מכסה, הסתרה בלי מחיקה (offline)."""
    GN = "https://news.google.com/rss/articles/CBMabc?oc=5"

    def setUp(self):
        self.lk = load_module("linkcheck")
        self.cn = load_module("collect_news")
        self.na = load_module("news_ai")

    def ck(self, table, cap=40):
        calls = []
        def fetch(u):
            calls.append(u)
            return table.get(u, ("live", 200, u))
        c = self.lk.Checker({}, cap, fetch)
        c.calls = calls
        return c

    def test_live_dead_403_and_cache(self):
        a, b, c = "https://www.cnbc.com/a", "https://www.cnbc.com/b", "https://www.cnbc.com/c"
        ck = self.ck({b: ("dead", 404, b), c: ("unk", 403, c)})
        self.assertTrue(ck.publishable(a))
        self.assertFalse(ck.publishable(b))
        self.assertTrue(ck.publishable(c))  # 403 — לא ידוע, נשאר
        self.assertEqual(ck.state(c), "unk")
        ck.publishable(a); ck.publishable(b)
        self.assertEqual(len(ck.calls), 3)  # כל כתובת נבדקת פעם אחת
        self.assertEqual(ck.summary()["blocked"], ["cnbc.com"])
        self.assertEqual(ck.stats["dead"], 1)
        self.assertTrue(ck.keep_visible(c))  # ידיעה קיימת עם 403 — לא מוסתרת

    def test_transient_not_cached_and_homepage_redirect_is_dead(self):
        a, h = "https://www.cnbc.com/a", "https://www.cnbc.com/old/story"
        ck = self.ck({a: ("unk", 0, a), h: ("live", 200, "https://www.cnbc.com/")})
        self.assertTrue(ck.publishable(a)); self.assertNotIn(a, ck.cache)  # תקלה זמנית — נשאר ולא נשמר
        self.assertFalse(ck.publishable(h))
        self.assertEqual(ck.state(h), "dead")

    def test_cap(self):
        ck = self.ck({}, cap=2)
        urls = [f"https://www.cnbc.com/{i}" for i in range(5)]
        self.assertEqual([ck.publishable(u) for u in urls], [True] * 5)
        self.assertEqual(len(ck.calls), 2)
        self.assertTrue(ck.keep_visible(urls[4]))  # לא נבדק — פריט קיים נשאר

    def test_gn_and_paywall_are_unknown_not_dead(self):
        ck = self.ck({})
        self.assertTrue(ck.publishable(self.GN))
        self.assertTrue(ck.keep_visible(self.GN))
        self.assertEqual(ck.calls, [])

    def test_gn_title_match_replace_and_no_match(self):
        pool = [{"title": "CoreWeave, IREN and Nebius plunge as AI debt worries grow", "src": "Reuters", "link": "https://www.reuters.com/x", "_d": "10.12.2026"}]
        it = {"title": "CoreWeave, IREN and Nebius plunge as AI debt worries grow", "src": "Reuters", "_d": "11.12.2026"}
        self.assertEqual(self.lk.match_direct(it, pool), "https://www.reuters.com/x")
        self.assertIsNone(self.lk.match_direct(dict(it, src="TIKR.com"), pool))  # מקור אחר
        self.assertIsNone(self.lk.match_direct(dict(it, _d="20.12.2026"), pool))  # מעבר ל-±2 ימים
        self.assertIsNone(self.lk.match_direct(dict(it, title="Oil rises as OPEC meets"), pool))

    def test_news_ai_gate_replaces_drops_and_orders(self):
        pool = [{"title": "Nvidia unveils new chip for data centers", "src": "CNBC", "link": "https://www.cnbc.com/n", "_d": "11.12.2026"}]
        items = {
            "g1": {"id": "g1", "t": "NVDA", "kind": "direct", "date": "11.12.2026", "title": "Nvidia unveils new chip for data centers", "src": "CNBC", "link": self.GN},
            "g2": {"id": "g2", "t": "NVDA", "kind": "direct", "date": "11.12.2026", "title": "Unmatched story", "src": "CNBC", "link": self.GN},
            "d1": {"id": "d1", "t": "NVDA", "kind": "direct", "date": "10.12.2026", "title": "x", "src": "CNBC", "link": "https://www.cnbc.com/dead"},
            "o1": {"id": "o1", "t": "NVDA", "kind": "direct", "date": "01.12.2026", "title": "y", "src": "CNBC", "link": "https://www.cnbc.com/old-dead"},
            "o2": {"id": "o2", "t": "NVDA", "kind": "direct", "date": "01.12.2026", "title": "z", "src": "CNBC", "link": "https://www.cnbc.com/old-ok"},
        }
        ck = self.ck({"https://www.cnbc.com/dead": ("dead", 404, ""), "https://www.cnbc.com/old-dead": ("dead", 410, "")})
        out = self.na.link_gate_items(items, pool, ck, old_links={"https://www.cnbc.com/old-dead", "https://www.cnbc.com/old-ok"})
        self.assertEqual(sorted(out), ["g1", "g2", "o2"])  # g2: הפניה בלי התאמה — נשארת
        self.assertEqual(out["g1"]["link"], "https://www.cnbc.com/n")
        self.assertEqual((ck.stats["replaced"], ck.stats["dropped"], ck.stats["hidden"]), (1, 1, 1))

    def test_hotnews_gate_hides_without_deleting(self):
        import datetime as dt
        d0, d1 = dt.date(2026, 12, 14), dt.date(2026, 12, 4)
        pool = []
        def item(link, title, src="CNBC"):
            return {"title": title, "link": link, "src": src, "time": "10:00", "n": 1}
        all_days = {d0: [item("https://www.cnbc.com/new", "A new"), item(self.GN, "Gone GN"), item("https://www.cnbc.com/newdead", "B new")],
                    d1: [item("https://www.cnbc.com/oldok", "C"), item("https://www.cnbc.com/olddead", "D"), item(self.GN + "2", "Old GN")]}
        keep_links = {"https://www.cnbc.com/oldok", "https://www.cnbc.com/olddead", self.GN + "2"}
        ck = self.ck({"https://www.cnbc.com/olddead": ("dead", 404, ""), "https://www.cnbc.com/newdead": ("dead", 404, "")})
        hidden = self.cn.link_gate(all_days, keep_links, pool, ck, lambda d: d.strftime("%d.%m.%Y"))
        self.assertEqual([i["title"] for i in all_days[d0]], ["A new", "Gone GN"])
        self.assertEqual([i["title"] for i in all_days[d1]], ["C", "Old GN"])
        self.assertEqual([(h["item"]["title"], h["why"]) for h in hidden], [("D", "dead")])  # הרשומה נשמרת בצד
        s = ck.stats
        self.assertEqual((s["hidden"], s["dropped"]), (1, 1))

    def test_review_published_hides_flag_and_manifest_skips(self):
        import json, tempfile, pathlib, subprocess, sys
        with tempfile.TemporaryDirectory() as td:
            td = pathlib.Path(td); (td / "content/news").mkdir(parents=True)
            for n, u in (("a1", self.GN), ("a2", "https://www.cnbc.com/ok"), ("a3", "https://www.cnbc.com/dead")):
                (td / "content/news" / f"{n}.json").write_text(json.dumps({"d": "05.12.2026", "title": n, "src": "CNBC", "url": u}), encoding="utf-8")
            ck = self.ck({"https://www.cnbc.com/dead": ("dead", 404, "")})
            with mock.patch.object(self.na, "ROOT", td):
                self.na.review_published(ck, [])
            rd = lambda n: json.loads((td / "content/news" / f"{n}.json").read_text(encoding="utf-8"))  # noqa: E731
            self.assertNotIn("hide", rd("a1")); self.assertTrue(rd("a3")["hide"]); self.assertNotIn("hide", rd("a2"))
            self.assertEqual(rd("a1")["title"], "a1")  # לא נמחק דבר
            subprocess.run([sys.executable, str(ROOT / "scripts/make_manifest.py"), str(td / "content")], check=True, capture_output=True)
            self.assertEqual(json.loads((td / "content/manifest.json").read_text(encoding="utf-8"))["news"], ["a1", "a2"])


class ValHistory(unittest.TestCase):
    """היסטוריית שווי ומעקב בתים: רק מוסיפים, לא דורסים (offline)."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / "scripts"))
        cls.h = load_module("val_history")
        cls.bf = load_module("val_history_backfill")

    def val(self, gen, px=100.0, fair=120.0, score=None):
        it = {"price": px, "fair": fair}
        if score:
            it["score"] = {"total": score, "rating": "הוגנת"}
        return {"generated": gen, "items": {"AAA": it}}

    def mk(self, d, obj=None):
        p = pathlib.Path(d) / "val_history.json"
        p.write_text(json.dumps(obj or {"version": 1, "tickers": {}}), encoding="utf-8")
        return p

    def test_history_point_keeps_components(self):
        it = {"price": 100.0, "fair": 120.0, "score": {"total": 61, "rating": "הוגנת", "value": 70, "quality": 55, "trend": None, "risk": 40}}
        pt = self.h.point_from_item(it, "2026-12-02")
        self.assertEqual((pt["value"], pt["quality"], pt["risk"]), (70, 55, 40))
        self.assertNotIn("trend", pt)

    def test_append_same_day_update_and_old_days_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            old = {"version": 1, "tickers": {"AAA": [{"d": "2026-12-01", "px": 90, "fair": 95, "score": 50, "rating": "הוגנת"}]}}
            p = self.mk(d, old)
            self.h.update_history(p, self.val("2026-12-02T07:00:00+00:00", 100, 120))
            self.h.update_history(p, self.val("2026-12-02T20:00:00+00:00", 101, 121, score=61))  # אותו יום ישראלי
            s = json.loads(p.read_text(encoding="utf-8"))["tickers"]["AAA"]
            self.assertEqual({k: v for k, v in s[0].items() if k != "mv"}, old["tickers"]["AAA"][0])
            self.assertEqual([x["d"] for x in s], ["2026-12-01", "2026-12-02"])
            self.assertEqual((s[1]["px"], s[1]["score"]), (101, 61))
            self.h.update_history(p, self.val("2026-12-03T05:00:00+00:00", 103, 123))  # יום חדש
            self.h.update_history(p, self.val("2026-12-03T08:00:00+00:00", 104, 124))  # אותו יום: score לא נמחק ל-ריק
            s = json.loads(p.read_text(encoding="utf-8"))["tickers"]["AAA"]
            self.assertEqual([x["d"] for x in s], ["2026-12-01", "2026-12-02", "2026-12-03"])
            self.assertEqual((s[1]["px"], s[1]["score"]), (101, 61))
            self.assertEqual(s[2]["px"], 104)
            self.h.update_history(p, self.val("2026-12-03T22:30:00+00:00", 105, 125))  # אחרי חצות בישראל = 04.12
            self.assertEqual(json.loads(p.read_text(encoding="utf-8"))["tickers"]["AAA"][-1]["d"], "2026-12-04")

    def test_earlier_day_never_modifies_history(self):
        s = [{"d": "2026-12-05", "px": 1, "fair": 2, "score": None, "rating": None}]
        self.assertEqual(self.h.put_point(s, {"d": "2026-12-04", "px": 9, "fair": 9, "score": None, "rating": None}), "skip")
        self.assertEqual(s[0]["px"], 1)

    def test_missing_or_corrupt_file_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "val_history.json"
            with self.assertRaises(self.h.HistError):
                self.h.update_history(p, self.val("2026-12-02T07:00:00+00:00"))
            self.assertFalse(p.exists())
            p.write_text("{broken", encoding="utf-8")
            with self.assertRaises(self.h.HistError):
                self.h.update_history(p, self.val("2026-12-02T07:00:00+00:00"))
            self.assertEqual(p.read_text(encoding="utf-8"), "{broken")
            self.assertEqual([f.name for f in pathlib.Path(d).iterdir()], ["val_history.json"])  # בלי קבצים זמניים

    def test_compact_only_old_and_keeps_weekly(self):
        today = dt.date(2027, 12, 1)
        ser = [{"d": (dt.date(2026, 1, 1) + dt.timedelta(days=i)).isoformat(), "px": 1, "fair": 1, "score": None, "rating": None} for i in range(30)]
        recent = {"d": "2027-11-30", "px": 1, "fair": 1, "score": None, "rating": None}
        hist = {"tickers": {"A": ser + [recent]}}
        n = self.h.compact(hist, today)
        self.assertGreater(n, 15)
        self.assertEqual(hist["tickers"]["A"][-1], recent)
        self.assertLess(len(hist["tickers"]["A"]), 10)

    def test_backfill_last_version_per_day_and_formats(self):
        def v(gen, fair, px=10.0):
            return {"generated": gen, "items": {"A": {"price": px, "fair": fair}, "B": {"price": 5, "fair": [1, 2]}}}
        vers = [("s1", "2026-12-05T08:00:00+00:00", v("2026-12-05T08:00:00+00:00", [8, 12, 15])),   # פורמט ישן — הבסיס
                ("s2", "2026-12-05T20:00:00+00:00", v("2026-12-05T20:00:00+00:00", 13.0)),          # אחרון ביום 5
                ("s3", "2026-12-05T09:00:00+00:00", v("2026-12-05T09:00:00+00:00", 99.0)),          # מוקדם יותר — לא נבחר
                ("s4", "2026-12-06T08:00:00+00:00", v("2026-12-06T08:00:00+00:00", 14.0))]
        hist = self.bf.build_history(vers)
        self.assertEqual([(p["d"], p["fair"]) for p in hist["tickers"]["A"]], [("2026-12-05", 13.0), ("2026-12-06", 14.0)])
        self.assertNotIn("B", hist["tickers"])  # fair לא ברור (רשימה באורך 2) — מדולג
        old = self.bf.build_history(vers[:1])
        self.assertEqual(old["tickers"]["A"][0]["fair"], 12)

    def test_track_dedupe_and_never_loses_notes(self):
        an = {"AAA": {"notes": [{"house": "RBC (X)", "target": 130, "date": "01.10.2026", "url": "u"},
                                {"house": "RBC (X)", "target": 130, "date": "01.10.2026", "url": "u2"}]}}
        closes = {"AAA": [("2026-10-01", 100.0)]}
        tr = {"version": 1, "notes": {}}
        self.assertEqual(self.h.update_track(tr, an, {}, closes, None, "2026-12-10"), (1, 0))
        self.assertEqual(self.h.update_track(tr, an, {}, closes, None, "2026-12-11"), (0, 0))
        k = next(iter(tr["notes"]))
        self.assertEqual((tr["notes"][k]["px"], tr["notes"][k]["seen"]), (100.0, "2026-12-10"))
        self.h.update_track(tr, {}, {}, closes, None, "2026-12-12")  # ההערה נעלמה מהמקור — נשארת
        self.assertEqual(len(tr["notes"]), 1)
        tr2 = {"notes": {}}
        self.h.update_track(tr2, an, {}, {}, None, "2026-12-10")
        self.assertIsNone(next(iter(tr2["notes"].values()))["px"])
        self.assertEqual(self.h.update_track(tr2, an, {}, closes, None, "2026-12-11"), (0, 1))  # px ריק מתמלא

    def test_accuracy_needs_60_days_and_min_n(self):
        today = dt.date(2026, 12, 10)
        def note(d, tgt, px=100.0):
            return {"t": "AAA", "house": "H (a)", "target": tgt, "date": d, "px": px}
        tr = {"notes": {str(i): note(d, t) for i, (d, t) in enumerate([("2026-08-01", 120), ("2026-08-02", 130), ("2026-09-01", 80), ("2026-11-20", 150)])}}
        items = {"AAA": {"price": 110.0}}
        acc = self.h.accuracy(tr, None, items, today)
        self.assertEqual(len(acc["houses"]), 1)  # 11.20 צעיר מדי
        r = acc["houses"][0]
        self.assertEqual((r["house"], r["n"]), ("H", 3))
        self.assertEqual(r["hit"], 67)  # שני כיוונים נכונים מתוך שלושה (80 מול עלייה)
        self.assertAlmostEqual(r["mae"], round((10 + 20 + 30) / 3, 1))
        self.assertIsNone(acc["model"])
        self.assertEqual(self.h.accuracy({"notes": {"0": note("2026-08-01", 120)}}, None, items, today)["houses"], [])

    def test_accuracy_model_from_old_points_only(self):
        today = dt.date(2026, 12, 10)
        hist = {"tickers": {"AAA": [{"d": d, "px": 100, "fair": 120, "score": None, "rating": None, "mv": 3} for d in ("2026-08-01", "2026-08-03", "2026-08-10", "2026-08-20", "2026-12-09")]}}
        acc = self.h.accuracy({"notes": {}}, hist, {"AAA": {"price": 112.0}}, today)
        self.assertEqual(acc["model"]["n"], 3)  # 08-03 קרוב מדי ל-08-01; 12-09 צעיר מדי
        self.assertEqual(acc["model"]["hit"], 100)
        self.assertEqual(acc["model"]["mae"], 8.0)

    def test_mv_tagging_in_place_and_model_uses_current_only(self):
        with tempfile.TemporaryDirectory() as d:
            old = {"version": 1, "tickers": {"AAA": [
                {"d": "2026-12-08", "px": 90, "fair": 241, "score": None, "rating": None},
                {"d": "2026-12-10", "px": 90, "fair": 206, "score": 60, "rating": "הוגנת"}]}}
            p = self.mk(d, old)
            _, n = self.h.update_history(p, self.val("2026-12-11T07:00:00+00:00", 100, 120))
            s = json.loads(p.read_text(encoding="utf-8"))["tickers"]["AAA"]
            self.assertEqual([x["mv"] for x in s], [1, 3, 3])
            self.assertEqual((s[0]["px"], s[0]["fair"]), (90, 241))  # ערכים לא השתנו
            self.assertEqual(n["tagged"], 2)
            self.h.update_history(p, self.val("2026-12-11T08:00:00+00:00", 101, 121))
            self.assertEqual([x["mv"] for x in json.loads(p.read_text(encoding="utf-8"))["tickers"]["AAA"]], [1, 3, 3])
        hist = {"tickers": {"AAA": [{"d": d, "px": 100, "fair": 120, "score": None, "rating": None, "mv": 1} for d in ("2026-08-01", "2026-08-10", "2026-08-20")]}}
        self.assertIsNone(self.h.accuracy({"notes": {}}, hist, {"AAA": {"price": 112.0}}, dt.date(2026, 12, 10))["model"])

    def test_backfill_tags_old_method(self):
        v = lambda ver, fair: ("s", "2026-12-05T08:00:00+00:00", {"version": ver, "generated": "2026-12-05T08:00:00+00:00", "items": {"A": {"price": 10.0, "fair": fair}}})
        self.assertEqual(self.bf.build_history([v(None, [8, 12, 15])])["tickers"]["A"][0]["mv"], 1)
        self.assertEqual(self.bf.build_history([v(2, 12.0)])["tickers"]["A"][0]["mv"], 1)
        self.assertEqual(self.bf.build_history([v(3, 12.0)])["tickers"]["A"][0]["mv"], 3)


class AiSchedule(unittest.TestCase):
    """תדירות קריאות המודל: שעה בישראל, בוקר/ערב, ידיעות ממתינות שנקלטות בריצה הבאה, ואין דריסה בערב. הכול offline."""
    IL = dt.timezone(dt.timedelta(hours=2))

    def setUp(self):
        _p = mock.patch.dict(os.environ, {"MARKET_SESSION_NOW": "2026-12-14T16:00:00+00:00"}); _p.start(); self.addCleanup(_p.stop)  # שעון מוצמד: מסחר פתוח
        sys.path.insert(0, str(ROOT / "scripts"))
        self.s = load_module("ai_schedule")
        self.env = mock.patch.dict(os.environ, {"AI_NEWS_ALWAYS": "", "AI_RUN_SLOT": "", "AI_NEWS_EVERY_H": "3"})
        self.env.start()
        self.mods = mock.patch.dict(sys.modules, {"ai_schedule": self.s})  # אותו מופע לכל המודולים — כדי שעקיפת il_now תחול
        self.mods.start()

    def tearDown(self):
        self.mods.stop()
        self.env.stop()

    def utc(self, y, m, d, h, mi=0):
        return dt.datetime(y, m, d, h, mi, tzinfo=dt.timezone.utc)

    def test_config_values(self):
        c = self.s.config()
        self.assertEqual(c["news_every_h"], 1)
        self.assertEqual((c["brief_runs"], c["pages_runs"]), (["morning"], ["morning"]))

    def test_news_hour_in_israel_time_winter_and_summer(self):
        # חורף UTC+2: 07:23Z = 09:23 בישראל -> כן; 08:23Z = 10:23 -> לא
        self.assertTrue(self.s.news_model_allowed(self.utc(2026, 12, 11, 7, 23)))
        self.assertFalse(self.s.news_model_allowed(self.utc(2026, 12, 11, 8, 23)))
        # קיץ UTC+3: 06:23Z = 09:23 -> כן; 07:23Z = 10:23 -> לא
        self.assertTrue(self.s.news_model_allowed(self.utc(2026, 7, 1, 6, 23)))
        self.assertFalse(self.s.news_model_allowed(self.utc(2026, 7, 1, 7, 23)))
        hours = [h for h in range(7, 24) if self.s.news_model_allowed(self.utc(2026, 12, 11, h - 2, 23))]
        self.assertEqual(hours, [9, 12, 15, 18, 21])  # שעות ריצת ה-worker: 5 קריאות במקום 17

    def test_env_override_and_collect_data_always(self):
        t = self.utc(2026, 12, 11, 8, 23)  # 10:23 בישראל
        with mock.patch.dict(os.environ, {"AI_NEWS_EVERY_H": "1"}):
            self.assertTrue(self.s.news_model_allowed(t))
        with mock.patch.dict(os.environ, {"AI_NEWS_EVERY_H": "2"}):
            self.assertTrue(self.s.news_model_allowed(t))
            self.assertFalse(self.s.news_model_allowed(self.utc(2026, 12, 11, 7, 23)))
        with mock.patch.dict(os.environ, {"AI_NEWS_EVERY_H": "zzz"}):
            self.assertFalse(self.s.news_model_allowed(t))  # ערך לא תקין -> ברירת מחדל 3
        with mock.patch.dict(os.environ, {"AI_NEWS_ALWAYS": "1"}):
            self.assertTrue(self.s.news_model_allowed(t))

    def test_morning_evening_detection_asia_jerusalem(self):
        self.assertEqual(self.s.slot(self.utc(2026, 12, 11, 6, 35)), "morning")   # 08:35 חורף
        self.assertEqual(self.s.slot(self.utc(2026, 7, 1, 5, 35)), "morning")     # 08:35 קיץ
        self.assertEqual(self.s.slot(self.utc(2026, 12, 10, 21, 30)), "evening")  # 23:30 חורף
        self.assertEqual(self.s.slot(self.utc(2026, 7, 1, 20, 30)), "evening")    # 23:30 קיץ
        self.assertEqual(self.s.slot(self.utc(2026, 12, 10, 22, 50)), "evening")  # ריצת ערב שהתעכבה אחרי חצות (00:50)
        self.assertEqual(self.s.slot(self.utc(2026, 12, 11, 10, 0)), "morning")   # ריצת בוקר שהתעכבה עד 12:00
        self.assertTrue(self.s.run_allowed("brief", self.utc(2026, 12, 11, 6, 35)))
        self.assertFalse(self.s.run_allowed("brief", self.utc(2026, 12, 10, 21, 30)))
        self.assertFalse(self.s.run_allowed("pages", self.utc(2026, 12, 10, 21, 30)))
        self.assertFalse(self.s.run_allowed("regulation", self.utc(2026, 12, 10, 21, 30)))
        with mock.patch.dict(os.environ, {"AI_RUN_SLOT": "morning"}):
            self.assertTrue(self.s.run_allowed("pages", self.utc(2026, 12, 10, 21, 30)))

    def test_hot_news_pending_item_is_explained_at_next_model_turn(self):
        cn = load_module("collect_news")
        ab = load_module("auto_brief")
        ne = NewsExplain("test_end_to_end_with_model_and_cache"); ne.setUp()
        base, good = ne.it, ne.good()
        calls = []

        def ask(payload, key):
            calls.append(1)
            return {"content": [{"type": "text", "text": json.dumps([good], ensure_ascii=False)}]}
        port = ne.port
        env = {"ANTHROPIC_API_KEY": "x"}
        with mock.patch.dict(os.environ, env), mock.patch.object(cn, "portfolio_info", return_value=port), \
             mock.patch.dict(sys.modules, {"auto_brief": ab}), mock.patch.object(ab, "ask", side_effect=ask):
            items = [dict(base)]
            with mock.patch.object(self.s, "il_now", return_value=self.utc(2026, 12, 11, 8, 23)):  # 10:23 — לא תור המודל
                log = cn.explain_news(items, {})
            self.assertEqual((calls, log["pending"], log["errors"], log["explained"]), ([], 1, [], 0))
            self.assertNotIn("level", items[0])  # הכותרת עדיין מופיעה, בלי הסבר
            # הריצה השמורה (בלי הסבר) נטענת כ-keep בריצה הבאה; הידיעה לא נשכחת
            kept = {"11.12.2026": items}
            items2 = [dict(base)]
            with mock.patch.object(self.s, "il_now", return_value=self.utc(2026, 12, 11, 10, 23)):  # 12:23 — תור המודל
                log2 = cn.explain_news(items2, kept)
        self.assertEqual((bool(calls), log2["pending"], log2["explained"], items2[0]["level"]), (True, 0, 1, "עיקרי"))

    def test_digest_waits_for_model_turn(self):
        cn = load_module("collect_news")
        its = [{"link": f"L{i}", "what": "מה שקרה"} for i in range(3)]
        days = {dt.date(2026, 12, 11): its}
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), \
             mock.patch.object(self.s, "il_now", return_value=self.utc(2026, 12, 11, 8, 23)), \
             mock.patch.object(cn, "make_digest", side_effect=AssertionError("model must not be called")):
            self.assertEqual(cn.digest_days(days, {}, {"errors": []}), {})

    def test_regulation_evening_defers_to_morning(self):
        cr = load_module("collect_regulation")
        item = {"id": "a", "title": "Rule", "url": "https://x/y", "pub": "2026-12-10", "market": "us", "agency": "SEC", "kind": "Rule", "map": {}}
        log = {"explained": 0, "cached": 0, "dropped": 0, "rejected": [], "errors": [], "pending": 0}
        markets = {"us": [item]}
        with mock.patch.dict(os.environ, {"AI_RUN_SLOT": "evening"}), mock.patch.object(cr, "ask", side_effect=AssertionError("no model in the evening")):
            cr.explain(markets, {}, dt.date(2026, 12, 10), log, "k")
        self.assertEqual((log["pending"], log["errors"], item["state"]), (1, [], "pending"))

    def test_brief_evening_leaves_existing_files_untouched(self):
        ab = load_module("auto_brief")
        with tempfile.TemporaryDirectory() as d:
            d = pathlib.Path(d)
            (d / "data").mkdir(); (d / "content/site").mkdir(parents=True)
            old = json.dumps({"date": "11.12.2026", "headline": "ישן"})
            for rel in ("content/site/brief.json", "data/brief_draft.json", "content/site/meta.json"):
                (d / rel).write_text(old, encoding="utf-8")
            with mock.patch.object(ab, "ROOT", d), mock.patch.dict(os.environ, {"AI_RUN_SLOT": "evening", "ANTHROPIC_API_KEY": "x"}), \
                 mock.patch.object(ab, "build_facts", side_effect=AssertionError("must not run")), \
                 mock.patch.object(ab, "call_model", side_effect=AssertionError("no model")), \
                 mock.patch.object(sys, "argv", ["auto_brief.py", "--mode", "live"]):
                self.assertEqual(ab.main(), 0)
            for rel in ("content/site/brief.json", "data/brief_draft.json", "content/site/meta.json"):
                self.assertEqual((d / rel).read_text(encoding="utf-8"), old)

    def test_pages_main_has_gate_before_model_jobs(self):
        src = (ROOT / "scripts/auto_pages.py").read_text(encoding="utf-8")
        self.assertIn('run_allowed("pages", NOW)', src)
        self.assertLess(src.index('run_allowed("pages", NOW)'), src.index("results = list(ex.map(run, jobs))"))
        self.assertIn("if weekly and KEY and ai_ok:", src)  # בערב מצב השבועי לא נצרב

    def test_qa_pending_news_threshold(self):
        import shutil
        import subprocess
        now = dt.datetime.now(self.s.IL)

        def run(minutes_old, errors):
            with tempfile.TemporaryDirectory() as d:
                d = pathlib.Path(d)
                shutil.copytree(ROOT / "scripts", d / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
                shutil.copytree(ROOT / "config", d / "config")
                (d / "data").mkdir()
                t = now - dt.timedelta(minutes=minutes_old)
                hn = {"generated": now.isoformat(), "log": {"pending": 1, "errors": errors},
                      "days": [{"date": t.strftime("%d.%m.%Y"), "items": [{"title": "x", "link": "L", "time": t.strftime("%H:%M")}]}]}
                (d / "data/hotnews.json").write_text(json.dumps(hn), encoding="utf-8")
                subprocess.run([sys.executable, str(d / "scripts/qa_check.py")], cwd=d, capture_output=True, timeout=120)
                h = json.loads((d / "data/health.json").read_text(encoding="utf-8"))
            allm = json.dumps(h, ensure_ascii=False)
            return [m for m in (h.get("critical") or []) if "החמות" in m and "הסבר" in m], [m for m in (h.get("minor") or h.get("issues") or []) if "החמות" in m], allm
        err = ["מודל: API 500"]
        crit_new, low_new, _ = run(60, err)         # צעירה מסף ה-news_every_h+1 — לא קריטי
        self.assertEqual(crit_new, [])
        crit_old, _, _ = run(60 * 6, err)           # ישנה מהסף ועם שגיאה — קריטי
        self.assertEqual(len(crit_old), 1)
        crit_noerr, low_noerr, _ = run(60 * 6, [])  # ישנה בלי שגיאה — משני בלבד
        self.assertEqual((crit_noerr, len(low_noerr)), ([], 1))


class PaywallHostAndRounding(unittest.TestCase):
    """חומת תשלום לפי מארח; דירוג לפי הציון המעוגל; הרשימה בצד הלקוח זהה לרשימה בשרת."""

    def test_host_suffix_not_substring(self):
        pw = load_module("paywall")
        for u in ("https://www.tipranks.com/stocks/aapl/forecast", "https://ft.com/x", "https://www.tradingview.com/x",
                  "https://seekingalpha.com/a", "https://www.marketwatch.com/s", "https://bloomberg.com/a"):
            self.assertTrue(pw.host_pay(u), u)
        for u in ("https://microsoft.com/x", "https://www.soft.com/x", "https://example.com/ft.com", "", None):
            self.assertFalse(pw.host_pay(u), u)

    def test_news_paths_drop_paywalled_links(self):
        cn = load_module("collect_news")
        self.assertFalse(cn.allowed("Yahoo Finance", "https://www.wsj.com/a"))
        self.assertTrue(cn.allowed("Yahoo Finance", "https://finance.yahoo.com/a"))
        ok = load_module("collect_research").allowed_fn()
        self.assertFalse(ok("Yahoo Finance", "https://www.marketwatch.com/story/x"))
        self.assertTrue(ok("Yahoo Finance", "https://finance.yahoo.com/a"))

    def test_client_list_matches_config(self):
        pw = load_module("paywall")
        html_ = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
        m = re.search(r"var PAYDOM = (\[[^\]]*\]);", html_)
        self.assertEqual(json.loads(m.group(1)), pw.DOMAINS)

    def test_rating_uses_rounded_total(self):
        sc = load_module("val_score")
        self.assertEqual(sc.rating_of(round(44.6)), sc.RATING["mid"])  # מוצג 45 → "הוגנת"
        src = (ROOT / "scripts" / "val_score.py").read_text(encoding="utf-8")
        self.assertIn('"rating": rating_of(shown, cfg)', src)


class TriageCancel(unittest.TestCase):
    """איסוף שבוטל: בלי ריצה חדשה יותר — איסוף חוזר אחד; עם חדשה יותר — מתעלמים; בלם 6 שעות."""

    NOW = dt.datetime(2026, 12, 13, 12, 0, tzinfo=dt.timezone.utc)

    def setUp(self):
        self.d = load_module("triage_cancel").decide

    def test_timeout_redispatches(self):
        runs = [{"id": 5, "created_at": "2026-12-13T05:00:00Z", "event": "schedule"}]
        self.assertEqual(self.d(5, runs, self.NOW), "redispatch")

    def test_superseded_ignored(self):
        runs = [{"id": 6, "created_at": "2026-12-13T06:00:00Z", "event": "workflow_dispatch"},
                {"id": 5, "created_at": "2026-12-13T05:00:00Z", "event": "schedule"}]
        self.assertEqual(self.d(5, runs, self.NOW), "ignore")

    def test_second_cancel_after_redispatch_is_limit(self):
        runs = [{"id": 7, "created_at": "2026-12-13T09:00:00Z", "event": "workflow_dispatch"},
                {"id": 5, "created_at": "2026-12-13T05:00:00Z", "event": "schedule"}]
        self.assertEqual(self.d(7, runs, self.NOW), "limit")

    def test_old_dispatch_does_not_block(self):
        runs = [{"id": 7, "created_at": "2026-12-12T20:00:00Z", "event": "workflow_dispatch"}]
        self.assertEqual(self.d(7, runs, self.NOW), "redispatch")


class FredWindow(unittest.TestCase):
    def test_cosd_in_url_and_slow_series_does_not_trip(self):
        urls = []
        def fake(url, timeout=60, tries=3):
            urls.append(url)
            if "T10YIE" in url:
                raise TimeoutError("slow")
            return "DATE,X\n2026-12-10,4.1\n2026-12-11,4.2\n"
        with mock.patch.object(cd, "http_get", fake):
            pts = cd.fred_series("DGS10")
            self.assertEqual(pts[-1][1], 4.2)
            self.assertRegex(urls[0], r"&cosd=\d{4}-\d{2}-\d{2}$")
            since = dt.date.fromisoformat(urls[0].split("cosd=")[1])
            self.assertGreaterEqual((dt.date.today() - since).days, 400)

    def test_conn_error_classification(self):
        import urllib.error
        self.assertFalse(cd.is_conn_error(TimeoutError("x")))
        self.assertFalse(cd.is_conn_error(urllib.error.URLError(TimeoutError("t"))))
        self.assertTrue(cd.is_conn_error(urllib.error.URLError(ConnectionRefusedError("r"))))
        self.assertTrue(cd.is_conn_error(ConnectionResetError("r")))



class FredDownRule(unittest.TestCase):
    def _run(self, exc_for):
        cfg = {"fred": {"a": "A1", "b": "B1", "c": "C1"}}
        def fake(url, timeout=60, tries=3):
            e = exc_for(url)
            if e:
                raise e
            return "DATE,X\n2026-12-10,4.1\n"
        with mock.patch.object(cd, "http_get", fake), mock.patch.object(cd, "treasury_curve", return_value={"curve": []}), \
             mock.patch.object(cd, "treasury_real10", side_effect=RuntimeError("x")):
            out, _ = cd.collect_rates(cfg, dt.date(2026, 12, 13))
        return out["fred"]

    def test_slow_series_do_not_skip_the_rest(self):
        f = self._run(lambda u: TimeoutError("slow") if ("A1" in u or "B1" in u) else None)
        self.assertIn("c", f)

    def test_connection_errors_trip(self):
        f = self._run(lambda u: ConnectionRefusedError("no") if ("A1" in u or "B1" in u) else None)
        self.assertNotIn("c", f)


class FredApi(unittest.TestCase):
    def test_api_used_when_key_present_and_csv_otherwise(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import fred
        seen = []

        def get(url, t):
            seen.append(url)
            if "api.stlouisfed.org" in url:
                return json.dumps({"observations": [{"date": "2026-12-10", "value": "2.3"}, {"date": "2026-12-11", "value": "."}]})
            return "observation_date,X\n2026-12-10,2.1\n"
        with mock.patch.dict(os.environ, {"FRED_API_KEY": "k"}):
            self.assertEqual(fred.rows("X", "2026-01-01", get=get), [("2026-12-10", "2.3"), ("2026-12-11", ".")])
            self.assertIn("api_key=k", seen[-1])
        with mock.patch.dict(os.environ, {"FRED_API_KEY": ""}):
            self.assertEqual(fred.rows("X", "2026-01-01", get=get), [("2026-12-10", "2.1")])
            self.assertIn("fredgraph.csv", seen[-1])


# ---- סימן אחרי המספר (bidi)
def test_trailing_sign_detection_and_no_false_positives():
    import auto_brief as B
    for t in ["פלנטיר ב־1.07%- עלתה", "עלייה של 4.68%− ביום", "ירד ב־2.03%‎- בשבוע", "המדד עלה ב-0.99+ אחוזים", "ב־1.73%+ עלו"]:
        assert B.trailing_sign_errors(t), t
    for t in ["בשנים 2024-2025", "טווח 1-2% בשנה", "5.08% + בטא 1.50", "עולות 20%+ ב-2027", "מ-5- עד 5+", "ירד ב־1.07%", "ל-37 – כ", "ב-‎−1.07%"]:
        assert not B.trailing_sign_errors(t), t


def test_trailing_sign_normalization():
    import auto_brief as B
    assert B.fix_trailing_signs("פלנטיר ב־1.07%- ו־IBM ב־1.73%+") == "פלנטיר ב־‎−1.07% ו־IBM ב־‎+1.73%"
    assert B.fix_trailing_signs("עלייה של 4.68%−") == "עלייה של ‎−4.68%"
    assert B.fix_trailing_signs("2024-2025 ו-1-2% ו-5.08% + בטא") == "2024-2025 ו-1-2% ו-5.08% + בטא"
    once = B.fix_trailing_signs("ב־1.07%-")
    assert B.fix_trailing_signs(once) == once
    assert B.fix_signs_obj({"a": ["x 3.5%-"]}) == {"a": ["x ‎−3.5%"]}


def test_weekday_next_to_a_date_is_corrected():
    # 22.12.2026: התדריך כתב "ביום שישי (21.12)" ו"ביום שני (22.12)"
    import auto_brief as B
    T = dt.date(2026, 12, 22)
    assert B.fix_weekdays("המדד עלה ביום שישי (21.12) ב-0.5%", T) == "המדד עלה ביום שני (21.12) ב-0.5%"
    assert B.fix_weekdays("ביום שני (22.12) נפתח", T) == "ביום שלישי (22.12) נפתח"
    assert B.fix_weekdays("22.12 (יום שני) היה", T) == "22.12 (יום שלישי) היה"
    for ok in ("ביום שני, 21.12, עלה", "יום חמישי ה-17.12", "ב-21.12 עלה", "ביום שישי עלה", "31.2 (יום שני)"):
        assert B.fix_weekdays(ok, T) == ok, ok
    assert B.fix_weekdays("ביום שני (30.12)", dt.date(2027, 1, 2)) == "ביום רביעי (30.12)"  # בלי שנה — השנה הקרובה להיום
    assert B.fix_signs_obj({"p": ["ביום שישי (21.12.2026)"]}) == {"p": ["ביום שני (21.12.2026)"]}


def test_sign_vs_data_and_verb_contradictions():
    import auto_brief as B
    facts = json.dumps({"PLTR": {"w_change_pct": 1.07}, "ANT": {"d1": 4.68}})
    assert any("סימן" in e for e in B.direction_errors("פלנטיר ב־1.07%-", facts))
    assert any("סימן" in e for e in B.direction_errors("ירידה של ‎−4.68%", facts)) or any("סתירה" in e for e in B.direction_errors("ירידה של ‎+4.68%", facts))
    assert any("סתירה" in e for e in B.direction_errors("עלייה של ‎−3.20%", "{}"))
    assert any("סתירה" in e for e in B.direction_errors("המניה ירדה ב־‎+2.50%", "{}"))
    assert not B.direction_errors("פלנטיר עלתה ב־‎+1.07%", facts)


def debt_fixture(scale=1.0):
    """companyfacts מדומה (ללא רשת): חוב, מזומן, ריבית, רווח תפעולי ולוח פירעונות."""
    def inst(v, end="2026-09-30"):
        return {"units": {"USD": [{"end": end, "val": v * scale, "form": "10-Q", "filed": "2026-10-30"}]}}

    def ann(v, end="2025-12-31"):
        return {"units": {"USD": [{"start": "2025-01-01", "end": end, "val": v * scale, "form": "10-K", "filed": "2026-02-01"}]}}
    g = {"LongTermDebt": inst(50e9), "LongTermDebtNoncurrent": inst(46e9), "LongTermDebtCurrent": inst(4e9),
         "CommercialPaper": inst(2e9), "SeniorNotes": inst(40e9), "LineOfCredit": inst(3e9),
         "OperatingLeaseLiability": inst(6e9),
         "CashAndCashEquivalentsAtCarryingValue": inst(20e9), "ShortTermInvestments": inst(10e9),
         "InterestExpense": ann(2e9), "OperatingIncomeLoss": ann(30e9), "DepreciationDepletionAndAmortization": ann(10e9),
         "DebtWeightedAverageInterestRate": {"units": {"pure": [{"end": "2026-09-30", "val": 0.041, "form": "10-Q", "filed": "2026-10-30"}]}}}
    for k, c in zip(("y1", "y2", "y3", "y4", "y5", "after"), (
            "InNextTwelveMonths", "InYearTwo", "InYearThree", "InYearFour", "InYearFive", "AfterYearFive")):
        g["LongTermDebtMaturitiesRepaymentsOfPrincipal" + c] = inst({"y1": 4e9, "y2": 5e9, "y3": 6e9, "y4": 7e9, "y5": 8e9, "after": 20e9}[k])
    return {"facts": {"us-gaap": g}}


class TestDebt(unittest.TestCase):
    def setUp(self):
        self.cd = load_module("collect_debt")

    def test_sec_full_coverage_and_numbers(self):
        rec = self.cd.build_company("XYZ", 123, debt_fixture(), None)
        self.assertEqual(rec["cov"], "full")
        d = rec["d"]
        self.assertEqual(d["total"], 52e9)            # חוב ארוך + ניירות מסחריים
        self.assertEqual(d["net"], 22e9)              # פחות מזומן והשקעות
        self.assertEqual(d["cover"], 15.0)            # 30/2
        self.assertEqual(d["net_ebitda"], 0.6)        # 22/(30+10)=0.55
        self.assertEqual(rec["items"]["mat"]["after"], 20e9)
        self.assertEqual(rec["items"]["cash"][1], "2026-09-30")   # לכל מספר תאריך
        self.assertIn("30.09.2026", rec["he"]["comp"])
        self.assertIn("מחזיקי אג״ח", rec["he"]["lenders"])
        self.assertIn("בנקים", rec["he"]["lenders"])
        self.assertIn("4.10%", rec["he"]["interest"])

    def _mod(self, add=None, drop=()):
        f = debt_fixture()
        g = f["facts"]["us-gaap"]
        for k in drop:
            g.pop(k)
        for k, v in (add or {}).items():
            g[k] = {"units": {"USD": [{"end": "2026-09-30", "val": v, "form": "10-Q", "filed": "2026-10-30"}]}}
        return self.cd.build_company("XYZ", 1, f, None)

    def test_total_no_double_count(self):
        # LongTermDebt כולל חלות שוטפת; DebtCurrent לא מתווסף; ShortTermBorrowings מתווסף, ו-CP לא כשיש אותו
        rec = self._mod({"DebtCurrent": 9e9, "ShortTermBorrowings": 1e9})
        self.assertEqual(rec["d"]["total"], 51e9)
        self.assertIn("הלוואות לזמן קצר", rec["he"]["formula"])
        self.assertNotIn("ניירות מסחריים", rec["he"]["formula"])
        self.assertTrue(rec["he"]["formula"].startswith("חוב כולל = "))

    def test_combined_amount_style(self):
        rec = self._mod({"DebtLongtermAndShorttermCombinedAmount": 55e9, "ShortTermBorrowings": 1e9, "FinanceLeaseLiability": 3e9})
        self.assertEqual(rec["d"]["total"], 55e9)      # הסכום המשולב כפי שדווח, בלי תוספות

    def test_noncurrent_plus_current_and_finance_lease(self):
        rec = self._mod({"FinanceLeaseLiability": 3e9}, drop=("LongTermDebt", "CommercialPaper"))
        self.assertEqual(rec["d"]["total"], 53e9)      # 46+4 + חכירה מימונית 3
        self.assertIn("חכירות מימוניות", rec["he"]["formula"])

    def test_lease_inclusive_tag_not_added_twice(self):
        rec = self._mod({"LongTermDebtAndCapitalLeaseObligations": 48e9, "FinanceLeaseLiability": 3e9},
                        drop=("LongTermDebt", "LongTermDebtNoncurrent", "CommercialPaper"))
        self.assertEqual(rec["d"]["total"], 52e9)      # 48+4, בלי חכירה נוספת

    TODAY = dt.date(2026, 12, 14)

    def _old_tag(self, extra=None):
        """חברה שעברה מ-LongTermDebt (2015) ל-LongTermDebtNoncurrent (2026): חייב לבחור את העדכני."""
        f = debt_fixture()
        g = f["facts"]["us-gaap"]
        g["LongTermDebt"] = {"units": {"USD": [{"end": "2015-03-31", "val": 31.8e9, "form": "10-K", "filed": "2015-05-01"}]}}
        g.pop("CommercialPaper")
        return f

    def test_latest_period_wins_over_stale_concept(self):
        rec = self.cd.build_company("MSFT", 1, self._old_tag(), None, today=self.TODAY)
        self.assertEqual(rec["asof"], "2026-09-30")
        self.assertEqual(rec["d"]["total"], 50e9)      # 46 + 4 מהתג העדכני, לא 31.8 מ-2015

    def test_stale_debt_tag_with_fresh_cash_is_rejected(self):
        f = self._old_tag()
        for k in ("LongTermDebtNoncurrent", "LongTermDebtCurrent"):
            f["facts"]["us-gaap"].pop(k)
        self.assertIsNone(self.cd.extract_sec(f, self.TODAY))   # תג החוב היחיד ישן מ-2015 -> אין SEC
        yf = lambda t: {"cur": "USD", "lt_total": [5e9, "2026-09-30"], "cash": [2e9, "2026-09-30"]}
        rec = self.cd.build_company("MSFT", 1, f, yf, today=self.TODAY)
        self.assertEqual((rec["src"], rec["cov"]), ("yf", "partial"))

    def test_all_old_period_is_none(self):
        self.assertEqual(self.cd.build_company("IBM", 1, debt_fixture(), None, today=dt.date(2028, 6, 1)), {"cov": "none"})

    def test_mixed_annual_periods_drop_mismatched_interest(self):
        f = debt_fixture()
        f["facts"]["us-gaap"]["OperatingIncomeLoss"] = {"units": {"USD": [
            {"start": "2024-07-01", "end": "2025-06-30", "val": 25e9, "form": "10-K", "filed": "2025-08-01"}]}}
        r = self.cd.extract_sec(f, self.TODAY)
        self.assertEqual(r["ebit"][1], "2025-06-30")
        self.assertNotIn("interest", r)                 # שנים שונות -> אין כיסוי מטעה

    def test_annual_too_old_dropped(self):
        f = debt_fixture()
        f["facts"]["us-gaap"]["InterestExpense"] = {"units": {"USD": [
            {"start": "2023-01-01", "end": "2023-12-31", "val": 2e9, "form": "10-K", "filed": "2024-02-01"}]}}
        self.assertNotIn("interest", self.cd.extract_sec(f, self.TODAY))

    def test_sanity_flags(self):
        g = debt_fixture()
        g["facts"]["us-gaap"]["OperatingIncomeLoss"] = {"units": {"USD": [
            {"start": "2025-01-01", "end": "2025-12-31", "val": -1e9, "form": "10-K", "filed": "2026-02-01"}]}}
        rec = self.cd.build_company("X", 1, g, None, today=self.TODAY)
        self.assertTrue(rec["d"]["neg_ebit"]); self.assertNotIn("cover", rec["d"])
        self.assertIn("שלילי", rec["he"]["interest"])
        nd = debt_fixture()
        for k in ("LongTermDebt", "LongTermDebtNoncurrent", "LongTermDebtCurrent", "CommercialPaper", "SeniorNotes", "LineOfCredit"):
            nd["facts"]["us-gaap"].pop(k, None)
        nd["facts"]["us-gaap"]["LongTermDebt"] = {"units": {"USD": [{"end": "2026-09-30", "val": 0, "form": "10-Q", "filed": "2026-10-30"}]}}
        rec = self.cd.build_company("SNDK", 1, nd, None, today=self.TODAY)
        self.assertTrue(rec["d"]["no_debt"]); self.assertNotIn("cover", rec["d"]); self.assertNotIn("eff_rate", rec["d"])
        self.assertIn("אין חוב פיננסי", rec["he"]["comp"])
        hi = debt_fixture()
        hi["facts"]["us-gaap"]["InterestExpense"] = {"units": {"USD": [{"start": "2025-01-01", "end": "2025-12-31", "val": 40e9, "form": "10-K", "filed": "2026-02-01"}]}}
        self.assertNotIn("eff_rate", self.cd.build_company("X", 1, hi, None, today=self.TODAY)["d"])  # >20%

    def test_unverified_yahoo_hidden_and_missing_fx(self):
        yf = lambda t: {"cur": "USD", "lt_total": [133e9, "2026-09-30"], "cash": [131e9, "2026-09-30"]}
        self.assertEqual(self.cd.build_company("ANT", None, None, yf, today=self.TODAY), {"cov": "none"})
        yk = lambda t: {"cur": "KRW", "lt_total": [1e12, "2026-09-30"]}
        self.assertEqual(self.cd.build_company("SKHY", None, None, yk, today=self.TODAY, fx=lambda c: None), {"cov": "none"})

    def test_site_single_source_and_names(self):
        html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
        self.assertIn("overlayDebt(B)", html)
        self.assertIn("byT[t.toLowerCase()]", html)
        qa = (ROOT / "scripts" / "qa_check.py").read_text(encoding="utf-8")
        self.assertIn("נתוני חוב ישנים", qa)

    def test_no_debt_concepts_is_none_and_no_invention(self):
        self.assertEqual(self.cd.build_company("XYZ", 1, {"facts": {"us-gaap": {}}}, None), {"cov": "none"})

    def test_yahoo_fallback_is_partial(self):
        yf = lambda t: {"cur": "TWD", "lt_total": [100e9, "2026-06-30"], "cash": [300e9, "2026-06-30"],
                        "interest": [1e9, "2025-12-31"], "ebit": [500e9, "2025-12-31"]}
        rec = self.cd.build_company("TSM", None, None, yf, fx=lambda c: 32.0)
        self.assertEqual((rec["cov"], rec["src"], rec["cur"]), ("partial", "yf", "USD"))
        self.assertEqual(rec["items"]["lt_total"][0], 100e9 / 32.0)   # הומר לדולר
        self.assertEqual(rec["loc"]["cur"], "TWD")
        self.assertNotIn("mat", rec["items"])
        self.assertIn("מזומן נטו", rec["he"]["net"])

    def test_main_keeps_last_good_and_writes_all(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        outp = tmp / "debt.json"
        cfg = json.loads((ROOT / "config" / "tickers.json").read_text(encoding="utf-8"))["portfolio"]
        first = list(cfg)[0]
        prev = {"tickers": {first: {"cov": "full", "marker": "old"}}}
        outp.write_text(json.dumps(prev), encoding="utf-8")
        cd2 = self.cd
        ciks = {t.upper(): i + 1 for i, t in enumerate(cfg)}

        def fake_get(url, headers, **k):
            if "CIK0000000001" in url:
                raise RuntimeError("403")
            return json.dumps(debt_fixture())
        # הרצה ישירה עם נתיב מוחלט (ROOT / absolute == absolute)
        with mock.patch.object(cd2.cr, "sec_cik_map", return_value=ciks), mock.patch.object(cd2.cr, "get", fake_get), \
                mock.patch.object(cd2, "yf_fetch", return_value=None), mock.patch.object(cd2.time, "sleep"), \
                mock.patch.object(sys, "argv", ["x", "--out", str(outp)]):
            self.assertEqual(cd2.main(), 0)
        out = json.loads(outp.read_text(encoding="utf-8"))["tickers"]
        self.assertEqual(len(out), len(cfg))
        self.assertEqual(out[first]["marker"], "old")          # נכשל — הערך הקודם נשמר
        self.assertEqual(out[list(cfg)[1]]["cov"], "full")

    def test_site_wiring(self):
        html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
        for needle in ("'debt', 'earnings_summaries']", "core: [0, 1, 2, 3, 6, 7, 8, 9, 17, 22, 24]", "dbSection('06ב')", "debtStock(c.t)", "id=\"b-debt\""):
            self.assertIn(needle, html)
        for wf in ("collect-data.yml", "pr-check.yml"):
            self.assertIn("collect_debt.py", (ROOT / ".github" / "workflows" / wf).read_text(encoding="utf-8"))


# ---- חברות מובילות באזורים (collect_regional) — בלי רשת
def _rg_raw(pb=1.5, fpe=10.0, **kw):
    info = {"currentPrice": 100.0, "currency": "JPY", "priceToBook": pb, "forwardPE": fpe, "trailingPE": 12.0, "returnOnEquity": 0.15,
            "trailingAnnualDividendYield": 0.03, "marketCap": 1e12, "beta": 1.0, "targetMeanPrice": 120.0}
    info.update(kw)
    hist = [(f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}", 80.0 + i * 0.1) for i in range(300)]
    return {"info": info, "hist": hist}


def test_regional_bank_fair_value_uses_justified_pb_and_scores():
    rc = load_module("collect_regional")
    rc._FX["JPY"] = 0.0065
    it = rc.build_item({"sym": "8306.T", "he": "בנק", "kind": "bank"}, _rg_raw(), 0.026)
    vs = rc.vs
    coe = max(0.026 + (0.67 * 1.0 + 0.33) * 0.055, vs.COE_MIN)
    exp = vs.justified_pb_value(100.0 / 1.5, 1.5 / 10.0, coe, min(vs.TG, 0.026))
    assert abs(it["fair"] - round(exp, 2)) < 0.01
    assert it["roe"] == 0.15 and it["mcap_usd"] == 1e12 * 0.0065 and it["y1"] is not None and it["d1"] is not None
    rc.add_score(it)
    assert it["rating"] in ("אטרקטיבית", "הוגנת", "פחות אטרקטיבית") and 0 <= it["score"] <= 100
    json.loads(rc.jsonsafe.dumps(it))


def test_regional_gates_drop_implausible_values_and_no_rf_skips_fair():
    rc = load_module("collect_regional")
    rc._FX["JPY"] = 0.0065
    e = {"sym": "X", "he": "x", "kind": "bank"}
    it = rc.build_item(e, _rg_raw(pb=40.0, returnOnEquity=float("nan"), forwardPE=None), 0.026)
    assert it["pb"] is None and it["roe"] is None and it["dy"] is None and it["fair"] is None
    it = rc.build_item(e, _rg_raw(), None)  # אין ריבית מקומית — בלי שווי הוגן
    assert it["fair"] is None and it["pb"] == 1.5
    assert rc.build_item(e, {"info": {}, "hist": []}, 0.02) is None
    raw = _rg_raw(); raw["info"]["targetMeanPrice"] = 900.0
    assert rc.build_item(e, raw, 0.026)["target"] is None


def test_regional_pence_currency_and_flagship_peer_median():
    rc = load_module("collect_regional")
    rc._FX["GBP"] = 1.3
    assert abs(rc.fx_usd("GBp") - 0.013) < 1e-9
    it = rc.build_item({"sym": "SHEL.L", "he": "של", "kind": "flagship"}, _rg_raw(currency="GBp", forwardPE=8.0), 0.04)
    assert it["mcap_usd"] == 1e12 * 0.013 and it["fair"] is None and it["ccy"] == "GBX"
    mk = lambda f: {"kind": "flagship", "_fpe": f}  # noqa: E731
    assert rc.flagship_fair({"a": [mk(10), mk(20)]}) is None
    assert rc.flagship_fair({"a": [mk(10), mk(20)], "b": [mk(30)]}) == 20


def test_regional_region_line_vs_israel_banks_and_config_matches_pages():
    rc = load_module("collect_regional")
    b = [{"pb": 1.0, "roe": 0.10}, {"pb": 2.0, "roe": 0.20}]
    assert rc.region_line(b, 1.45, 0.15, "אסיה") == "בנקי אסיה ברשימה: מכפיל הון חציוני 1.50 ו-ROE חציוני 15.0% — לעומת 1.45 ו-15.0% בבנקי ישראל."
    assert "לעומת" not in rc.region_line(b, None, None, "אירופה") and rc.region_line(b[:1], 1, 1, "x") is None
    isr = {"tickers": {"A": {"px": {"last": 20.0}}, "B": {"px": {"last": 30.0}}}}
    val = {"items": {"A": {"model": "bank", "bvps": 10.0, "roe": [0, 0.1, 0]}, "B": {"model": "bank", "bvps": 10.0, "roe": [0, 0.2, 0]}}}
    assert rc.israel_banks(isr, val) == (2.5, 0.15000000000000002) or abs(rc.israel_banks(isr, val)[1] - 0.15) < 1e-9
    cfg = json.loads((ROOT / "config/regional_companies.json").read_text(encoding="utf-8"))
    reg = json.loads((ROOT / "content/site/regions.json").read_text(encoding="utf-8"))
    ids = {c["id"] for r in reg.values() for c in r["countries"]}
    assert {k for k in cfg if k != "_doc"} <= ids and all(x["kind"] in ("bank", "insurer", "flagship") for k, v in cfg.items() if k != "_doc" for x in v)


def test_auto_pages_fin_facts_needs_two_financials():
    ap = load_module("auto_pages")
    row = lambda k, pb: {"he": "ה", "kind": k, "pb": pb, "roe": 0.1, "dy": 0.03, "upside": 0.2, "y1": -0.05}  # noqa: E731
    assert ap.fin_facts(None) is None and ap.fin_facts([row("bank", 1.0), row("flagship", 2.0)]) is None
    f = ap.fin_facts([row("bank", 1.0), row("insurer", 1.2), row("flagship", 3.0)])
    assert len(f) == 2 and f[0]["roe_pct"] == 10.0 and f[1]["upside_to_fair_value_pct"] == 20 and f[0]["change_1y_pct"] == -5
    assert f[0]["fair_value_vs_price"] == "השווי ההוגן גבוה ב-20% מהמחיר"


def test_regional_fair_blends_justified_with_own_median_pb_and_hide_rule():
    rc = load_module("collect_regional")
    rc._FX["JPY"] = 0.0065
    e = {"sym": "B", "he": "ב", "kind": "bank"}
    raw = _rg_raw(financialCurrency="JPY")
    raw["hist"] = [(f"{y}-12-31", 100.0) for y in (2022, 2023, 2024, 2025)] + [("2026-06-01", 100.0)]
    raw["bv"] = [("2025-12-31", 50.0), ("2024-12-31", 50.0), ("2023-12-31", 50.0)]  # P/B היסטורי 2.0
    assert rc.own_pb_median(raw) == 2.0
    base = rc.build_item(e, dict(raw, bv=[]), 0.026)["fair"]
    just = rc.vs.justified_pb_value(100 / 1.5, 0.15, 0.026 + 0.055, min(rc.vs.TG, 0.026))
    assert abs(base - just) < 0.01  # אין היסטוריה — מכפיל מוצדק בלבד
    blended = rc.build_item(e, raw, 0.026)["fair"]
    assert abs(blended - (0.5 * just + 0.5 * 2.0 * 100 / 1.5)) < 0.01
    assert rc.own_pb_median(dict(raw, info=dict(raw["info"], financialCurrency="CNY"))) is None  # מטבעות שונים — בלי עוגן
    it = {"sym": "X", "fair": 170.0, "upside": 0.7}
    assert rc.apply_hide(it) and it["fair"] is None and it["upside"] is None
    it = {"sym": "X", "fair": 150.0, "upside": 0.5}
    assert rc.apply_hide(it) is None and it["fair"] == 150.0
    k = _rg_raw(priceToBook=None, financialCurrency="JPY"); k["bv"] = [("2025-12-31", 50.0)]
    assert rc.build_item(e, k, 0.026)["pb"] == 2.0  # אין P/B מיאהו (קוריאה) — מחיר ÷ הון למניה


# ---- תיקון טקסט משובש (garble.py): מוחקים משפט, לא פוסלים טקסט שלם
def test_garble_detection_positives_and_negatives():
    g = load_module("garble")
    for t in ["בהתאmaplusך", "אנתropיק לוקחת", "לip-Bu Tan", "עבורCoreWeave", "הפed", "שלום worldב"]:
        assert g.has(t), t
    for t in ["לTSMC", "ב-iPhone", "לiPhone", "S&P 500", "מניית Apple עלתה", "ETF", "https://example.com/aב", "בNvidia", "ה-AI", "5x"]:
        assert not g.has(t), t


def test_garble_sentence_scrub_and_html():
    g = load_module("garble")
    g.drain()
    t = "<p>משפט תקין אחד כאן. משפט בהתאmaplusך רע. עוד משפט תקין.</p><p>רעmaplusך בלבד</p><p><b>כותרת</b> תקינה.</p>"
    out = g.scrub_text(t, "bonds.takeaways")
    assert "maplus" not in out and "משפט תקין אחד כאן. עוד משפט תקין." in out and "<p></p>" not in out and "כותרת" in out
    r = g.drain()
    assert r and r[0]["where"] == "bonds.takeaways" and r[0]["token"] == "maplus"
    assert g.scrub_text("כותרתmaplusךם") == ""  # אין משפט תקין — ריק
    assert g.scrub_text("טקסט נקי") == "טקסט נקי"
    assert g.scrub_obj({"a": ["x. בהתאmaplusך.", "תקין"], "n": 5})["a"] == ["x.", "תקין"]


def test_garble_parse_json_and_pages_fallback_to_previous():
    ab = load_module("auto_brief")
    out = ab.parse_json('{"headline": "כותרת תקינה", "points": [["נקודה", "מקור (א)"]], "x": "טוב. רע בהתאmaplusך. סוף."}')
    assert out["x"] == "טוב. סוף." and out["headline"] == "כותרת תקינה"
    ap = load_module("auto_pages")
    ap.KEY = "k"
    long_ok = "<p>" + "משפט תקין בעברית על השוק. " * 6 + "</p>"
    # טקסט עם משפט משובש אחד: המשפט נמחק, הטקסט מתפרסם (לא נפסל)
    ap.ask = lambda *a, **k: {"content": [{"type": "text", "text": long_ok.replace("</p>", " משפט בהתאmaplusך. </p>")}]}
    res = ap.write("bonds.takeaways", "x", {"a": 1})
    assert res and "maplus" not in res
    # טקסט שכולו משובש: מתקצר מתחת למינימום → נדחה → None (נשאר הטקסט הקודם בעמוד)
    ap.ask = lambda *a, **k: {"content": [{"type": "text", "text": "<p>בהתאmaplusך. עוד rעbד.</p>"}]}
    assert ap.write("bonds.takeaways", "x", {"a": 1}) is None


def test_garble_news_cache_scrubbed_and_company_weekly():
    na = load_module("news_ai")
    na.load = lambda p, d=None: {"1": {"he": "אנתropיק לוקחת", "why": "סיבה תקינה."}, "2": {"he": "כותרת", "why": "טוב. רעבהתאmaplusך."}}
    c = na.load_cache()
    assert c["1"]["he"] == "" and c["1"]["why"] == "" and c["2"]["why"] == "טוב." and c["2"]["he"] == "כותרת"
    cw = load_module("company_weekly")
    cw.ask = lambda *a, **k: {"content": [{"type": "text", "text": "סיכום שבועי תקין של החברה במהלך השבוע האחרון בבורסה. עוד משפט תקין ארוך שמתאר את הפעילות. משפט בהתאmaplusך. סוף טוב."}]}
    t, text, err = cw.write_one("AAA", {"a": 1}, "k", "m")
    assert text and "maplus" not in text and not err


def test_regional_dividend_yield_from_history_and_pence():
    rc = load_module("collect_regional")
    raw = {"hist": [("2026-12-01", 1000.0)], "div": [("2025-06-01", 99.0), ("2026-03-01", 30.0), ("2026-09-01", 33.0)]}
    assert abs(rc.div_yield(raw, 1000.0) - 0.063) < 1e-9  # פני לליש״ט: דיבידנד ומחיר באותה יחידה; התשלום מלפני 12 חודשים לא נספר
    assert rc.div_yield({"hist": raw["hist"], "div": [("2026-03-01", 300.0)]}, 1000.0) is None  # 30% — מחוץ לטווח
    assert rc.div_yield({"hist": raw["hist"], "div": []}, 1000.0) is None


def test_regional_roe_on_average_equity_and_bounds():
    rc = load_module("collect_regional")
    raw = {"ni": [35.0, 110.0, 90.0], "info": {"returnOnEquity": 0.9}}
    assert abs(rc.roe_of(raw, "flagship") - 0.35) < 1e-9 and rc.roe_of({"ni": [-30.0, 100.0, 100.0]}, "bank") is None
    assert rc.roe_of(raw, "bank") == 0.35
    assert rc.roe_of({"ni": [45.0, 110.0, 90.0]}, "bank") is None  # 45% לבנק — מחוץ ל-40%
    assert rc.roe_of({"info": {"returnOnEquity": 0.12}}, "insurer") == 0.12
    assert rc.roe_of({"info": {"returnOnEquity": 0.55}}, "insurer") is None and rc.roe_of({"info": {"returnOnEquity": 0.55}}, "flagship") == 0.55


def test_auto_pages_tidy_fin_prose():
    ap = load_module("auto_pages")
    t = ap.tidy_fin("עלתה ב־‎+51.00% ו-ב-+22.00% וSBI ו־SBI ו-LIC ל־+8.37% וS ו-12.0%")
    assert "+" not in t and "51%" in t and "22%" in t and "ו-SBI" in t and "וSBI" not in t and "ו-S " in t and "8.3%" in t
    assert ap.tidy_fin("בנק וה-HSBC וגם") == "בנק וה-HSBC וגם"
    f = ap.fin_facts([{"he": "ה", "kind": "bank", "pb": 1, "upside": -0.2, "y1": 0.5}, {"he": "ו", "kind": "bank", "pb": 1}])
    # ערכים עם סימן (16.12: ערך מוחלט + מילת כיוון גרמו להיפוך הכיוון בטקסט ולפסילת ירידות אמיתיות)
    assert f[0]["upside_to_fair_value_pct"] == -20 and f[0]["fair_value_vs_price"] == "השווי ההוגן נמוך ב-20% מהמחיר" and f[0]["change_1y_pct"] == 50
    ab = load_module("auto_brief")
    import json as _j
    assert ab.direction_errors("HDFC ירד ב-12% בשנה האחרונה.", _j.dumps({"companies": [{"change_1y_pct": -12}]}, ensure_ascii=False)) == []
    assert ab.direction_errors("HDFC עלה ב-12% בשנה האחרונה.", _j.dumps({"companies": [{"change_1y_pct": -12}]}, ensure_ascii=False))
    assert "−" not in ap.tidy_fin("HDFC בנק ירד ב-−11% והמניה נמוכה ב־‎−5%") and "ב-11%" in ap.tidy_fin("HDFC בנק ירד ב-−11%")


def test_trailing_sign_fixed_not_rejected():
    import auto_brief as B
    assert not B.direction_errors("המניה ב־4.28%-", json.dumps({"x": {"d1": -4.28}}))
    assert any("סימן" in e for e in B.direction_errors("המניה ב־4.28%-", json.dumps({"x": {"d1": 4.28}})))
    assert B.fix_signs_obj({"p": ["נקודה 4.28%-"]}) == {"p": ["נקודה ‎−4.28%"]}


# ---------- סיכום הדוח (8-K סעיף 2.02) ----------
def _es():
    sys.path.insert(0, str(ROOT / "scripts"))
    return load_module("earnings_summary")


ES_RELEASE = ("<html><head><style>x{}</style></head><body><p>Contoso Reports Third Quarter Results</p>"
              "<p>Revenue was $92.3 billion, up 19%. EPS was $4.92. Outlook: Q4 revenue $95.0 billion.</p></body></html>")
ES_GOOD = ("- ההכנסות הגיעו ל-92.3 מיליארד דולר, עלייה של 19%\n- הרווח למניה עמד על 4.92 דולר\n"
           "- ההנהלה צופה הכנסות של 95.0 מיליארד דולר ברבעון הבא\n- השווי ההוגן שלנו 461.99 דולר, פוטנציאל של +5.0%\n")


def _es_sub(today="2026-12-14"):
    return {"filings": {"recent": {
        "form": ["8-K", "8-K", "10-Q", "8-K"], "filingDate": [today, today, today, "2026-11-01"],
        "accessionNumber": ["0001-26-1", "0001-26-2", "0001-26-3", "0001-26-4"],
        "primaryDocument": ["a.htm", "b.htm", "c.htm", "d.htm"],
        "items": ["2.02,9.01", "5.02", "", "2.02"]}}}


def _es_getter(url, headers, **kw):
    if url.endswith("company_tickers.json"):
        return json.dumps({"0": {"ticker": "MSFT", "cik_str": 1}})
    if "submissions" in url:
        return json.dumps(_es_sub())
    if url.endswith("index.json"):
        return json.dumps({"directory": {"item": [{"name": "a.htm"}, {"name": "ex99-1.htm"}]}})
    return ES_RELEASE


class EarningsSummaryTest(unittest.TestCase):
    def setUp(self):
        self.m = _es()
        self.tmp = pathlib.Path(tempfile.mkdtemp()) / "es.json"
        self.cfg = {"MSFT": {}}
        self.now = dt.date(2026, 12, 14)
        # הבדיקה סגורה: לא קוראת את data/ החי (המחיר והשווי ההוגן שם משתנים מדי יום) — נתוני הערכה קבועים
        fixed = {"data/valuation.json": {"items": {"MSFT": {"price": 440.0, "fair": 461.99}}}}
        self.m.load = lambda p, d=None: fixed.get(p, {})

    def test_detects_only_recent_item_202_8k(self):
        r = self.m.find_results_8k(_es_sub(), 3, self.now)
        self.assertEqual([x["acc"] for x in r], ["0001-26-1"])

    def test_exhibit_pick_and_text(self):
        self.assertEqual(self.m.pick_exhibit(["a.htm", "ex99-1.htm", "ex10.htm"], "a.htm"), "ex99-1.htm")
        self.assertIsNone(self.m.pick_exhibit(["a.htm"], "a.htm"))
        t = self.m.html_to_text(ES_RELEASE)
        self.assertIn("$92.3 billion", t)
        self.assertNotIn("x{}", t)
        self.assertLessEqual(len(self.m.html_to_text("a" * 50000)), 12000)

    def _run(self, text, asker_calls=None, **kw):
        def asker(payload, key):
            if asker_calls is not None:
                asker_calls.append(payload)
            return {"content": [{"type": "text", "text": text}]}
        return self.m.run(self.cfg, {"MSFT": 1}, self.tmp, kw.pop("key", "k"), "haiku", today=self.now, getter=_es_getter, asker=asker, **kw)

    def test_good_summary_cached_once_append_only(self):
        calls = []
        self._run(ES_GOOD, calls)
        d = json.loads(self.tmp.read_text(encoding="utf-8"))
        self.assertEqual(list(d["items"]), ["0001-26-1"])
        self.assertEqual(len(d["items"]["0001-26-1"]["bullets"]), 4)
        self.assertTrue(d["items"]["0001-26-1"]["url"].startswith("https://www.sec.gov/Archives/edgar/data/1/000126"))
        self.assertEqual(len(calls), 1)
        d["items"]["old"] = {"t": "X", "bullets": ["נקודה ישנה מאוד ארוכה"]}
        self.tmp.write_text(json.dumps(d), encoding="utf-8")
        self._run(ES_GOOD, calls)  # אותו 8-K — לא נקרא שוב, והישן לא נמחק
        self.assertEqual(len(calls), 1)
        d2 = json.loads(self.tmp.read_text(encoding="utf-8"))
        self.assertIn("old", d2["items"])
        self.assertIn("0001-26-1", d2["items"])

    def test_unknown_number_rejected_twice_nothing_kept(self):
        calls = []
        bad = ES_GOOD.replace("92.3", "97.7")
        self._run(bad, calls)
        self.assertEqual(len(calls), 3)  # ניסיון + תיקון + ניסיון אחד במודל חזק (22.12); 3 נקודות תקינות בלבד — לא מספיק להצלה
        d = json.loads(self.tmp.read_text(encoding="utf-8"))
        self.assertEqual(d["items"], {})
        self.assertEqual(d["failed"]["0001-26-1"]["n"], 1)
        self.assertTrue(any("rejected" in e for e in d["errors"]))

    def test_direction_conflict_rejected(self):
        bad = ES_GOOD.replace("עלייה של 19%", "ירידה של 19%")
        self.assertTrue(self.m.check(self.m.parse_bullets(bad), {"a": {"rev_yoy_change": "+19%"}}, ES_RELEASE))

    def test_dry_and_no_key_never_call_model_or_write(self):
        calls = []
        r = self._run(ES_GOOD, calls, dry=True)
        self.assertEqual((len(calls), r["pending"]), (0, 1))
        self.assertFalse(self.tmp.exists())
        self._run(ES_GOOD, calls, key="")
        self.assertEqual(len(calls), 0)
        self.assertFalse(self.tmp.exists())


class TestConsistency(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / "scripts"))
        cls.c = load_module("consistency")

    def test_price(self):
        val = {"items": {"A": {"price": 101.0}, "B": {"price": 50.0, "pxDate": "01.12.2026"}}}
        st = {"tickers": {"A": {"px": {"last": 100.0}, "pxDate": "14.12.2026"}, "B": {"px": {"last": 50.0}, "pxDate": "14.12.2026"}}}
        crit, _ = self.c.price_check(val, st, {})
        self.assertEqual(len(crit), 2)

    def test_debt(self):
        d = {"tickers": {"A": {"asof": "2024-01-01", "cur": "ILS", "d": {"total": 5, "cover": -1, "eff_rate": 30}}}}
        crit, low = self.c.debt_check(d, dt.date(2026, 12, 14))
        self.assertEqual(len(crit), 3)
        self.assertEqual(len(low), 1)

    def test_regional(self):
        r = {"countries": {"x": [{"sym": "A", "dy": 0.3, "roe": 0.9, "upside": -0.8}, {"sym": "B", "dy": 0.03, "roe": 0.1, "upside": 0.1}]}}
        self.assertEqual(len(self.c.regional_check(r)[0]), 3)

    def test_valuation(self):
        v = {"items": {"A": {"fair": 300, "price": 100, "score": {"rating": "אטרקטיבית"}}, "B": {"fair": 300, "price": 100, "score": {"rating": "הוגנת"}}}}
        rs = {"tickers": {"A": {"ratings": {"sb": 1, "b": 1, "h": 0, "s": 0, "ss": 0, "n": 5}}}}
        h = {"rows": [["Goldman Sachs (John)"], ["goldman sachs"]]}
        crit, low = self.c.valuation_check(v, rs, h)
        self.assertEqual(len(crit), 1)
        self.assertEqual(len(low), 2)

    def test_text_and_json(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            (root / "content/site").mkdir(parents=True)
            (root / "data").mkdir()
            (root / "content/site/x.json").write_text(json.dumps({"a": "המדד ירד 1.07%- היום", "b": "הערך הוא NaN כאן בעברית", "c": "מניית אנבידיהNvdaX עלתה"}, ensure_ascii=False), encoding="utf-8")
            (root / "data/bad.json").write_text('{"v": NaN}')
            (root / "data/ok.json").write_text('{"v": 1}')
            r = self.c.text_check(root)
            self.assertEqual(len(r["סימן אחרי מספר"]), 1)
            self.assertEqual(len(r["NaN/undefined בטקסט"]), 1)
            self.assertEqual(len(r["לטינית בתוך עברית"]), 1)
            self.assertEqual(len(self.c.json_validity(root)), 1)
            c, _ = self.c.run(root)
            self.assertTrue(any("JSON" in x for x in c))


class TestPxTokens(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / "scripts"))
        cls.p = load_module("pxtokens")

    def test_classifier(self):
        c = self.p.classify
        self.assertEqual(c("גבוה בכ-60% מהמחיר (150.49$, סגירת 27.11)")[0][0], "current")
        self.assertEqual(c("ובסגירת 27.11 עמדה על 254.12$ — כ-6%")[0][0], "current")
        self.assertEqual(c("ל-84.29$, כ-17% פחות מסגירת 04.12.")[0][0], "historical")
        self.assertEqual(c("81.35$ בסגירת 20.11 (‎−16.07%) ביום")[0][0], "historical")
        self.assertEqual(c("ב-27.11 המניה ירדה ל-89$ אחרי הדוח"), [])

    def test_convert(self):
        out = self.p.convert("היעד (כ-242$) גבוה בכ-60% מהמחיר (150.49$, סגירת 27.11) — x", "NVDA")
        self.assertEqual(out, "היעד (כ-242$) {{hi:NVDA:242}} בכ-{{upa:NVDA:242}} מהמחיר ({{p:NVDA}}, סגירת {{d:NVDA}}) — x")
        out = self.p.convert("ל-150.49$ בסגירת 27.11, כ-38% מתחת לשיא של 243.37$ (06.10) ובמכפיל של כ-9 על הרווח הצפוי. ב-30.11", "NVDA")
        self.assertIn("{{p:NVDA}} בסגירת {{d:NVDA}}, כ-{{ab:NVDA:243.37}} {{dir:NVDA:243.37}} לשיא", out)
        self.assertIn("כ-{{pe:NVDA}} על", out)
        hist = "81.35$ בסגירת 20.11 (‎−16.07%) וכ-17% פחות מסגירת 04.12"
        self.assertEqual(self.p.convert(hist, "NBIS"), hist)
        self.assertFalse(self.p.has_current(out))

    def test_generator_output_converted(self):
        o = {"date": "x", "texts": {"AMZN": "היעד כ-326$, כ-28% מעל המחיר (254.12$, סגירת 27.11).", "IBM": "ב-27.11 ירדה ל-89$"}}
        r = self.p.convert_obj(o)
        self.assertIn("{{p:AMZN}}", r["texts"]["AMZN"])
        self.assertEqual(r["texts"]["IBM"], o["texts"]["IBM"])
        self.assertEqual(self.p.convert_obj({"t": "MU", "b": ["(646.95$, סגירת 27.11)"]})["b"][0], "({{p:MU}}, סגירת {{d:MU}})")

    def test_content_has_no_hardcoded_current(self):
        c = load_module("consistency")
        self.assertEqual(c.stale_prose(ROOT, None), [])
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "content/companies").mkdir(parents=True)
            (pathlib.Path(d) / "content/companies/X.json").write_text(json.dumps({"s": "מהמחיר (10$, סגירת 01.01)"}, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(len(c.stale_prose(pathlib.Path(d), None)), 1)

    def test_js_render_math(self):
        import shutil
        import subprocess
        import tempfile
        if not shutil.which("node"):
            self.skipTest("no node")
        src = (ROOT / "site/index.html").read_text(encoding="utf-8")
        a = src.index("function pxTok("); b = src.index("function takeFix(")
        js = ("var CH={px:{X:{last:100}}};function okN(v){return typeof v==='number'&&isFinite(v);}function pct(a,b){return (a/b-1)*100;}"
              "function vxF(v,s){return Math.round(v)+' '+s;}function CUR(){return '$';}function valItem(){return {eps1:10};}"
              "function pgClose(t,px){return t==='X'?{px:px,date:'11.12'}:{px:null,date:''};}" + src[a:b] +
              "console.log(JSON.stringify([pxTok('X','({{p:X}}, סגירת {{d:X}}) {{up:X:188}} {{upa:X:60}} {{ab:X:200}} {{pe:X}} {{dir:X:200}} {{dir:X:50}} {{hi:X:60}} {{ud:X:150}}'),"
              "pxTok('Y','מהמחיר ({{p:Y}}, סגירת {{d:Y}}) ובמכפיל של כ-{{pe:Y}} על הרווח הצפוי.')]));")
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
            f.write(js)
        r = json.loads(subprocess.check_output(["node", f.name]).decode())
        self.assertEqual(r[0], "(100 $, סגירת 11.12) +88% 40% 50% 10 מתחת מעל נמוך מעל")
        self.assertNotIn("סגירת", r[1]); self.assertNotIn("{{", r[1]); self.assertNotIn("\u0001", r[1])


# ---------- מצב המסחר (scripts/market_session.py): מסחר מוקדם / סשן שטרם נסגר ----------
class MarketSessionTest(unittest.TestCase):
    ms = load_module("market_session")
    U = lambda self, *a: dt.datetime(*a, tzinfo=dt.timezone.utc)  # noqa: E731

    def test_us_states_and_last_completed(self):
        s = self.ms.session
        mon = lambda h, m: s(self.U(2026, 12, 14, h, m), "us")  # חורף: ET = UTC-5
        self.assertEqual(mon(8, 0)["state"], "closed")        # 03:00 ET
        self.assertEqual(mon(10, 0)["state"], "premarket")    # 05:00 ET
        self.assertEqual(mon(14, 29)["state"], "premarket")
        self.assertEqual(mon(14, 58)["state"], "open")        # 09:58 ET — השעה שבה נאסף נר NVDA של 14.12
        self.assertEqual(mon(21, 0)["state"], "afterhours")   # 16:00 ET
        self.assertEqual(mon(1 + 24 - 24, 0)["state"], "closed")
        self.assertEqual(mon(10, 0)["last_completed"], dt.date(2026, 12, 11))
        self.assertEqual(mon(14, 58)["last_completed"], dt.date(2026, 12, 11))
        self.assertEqual(mon(21, 5)["last_completed"], dt.date(2026, 12, 14))
        self.assertEqual(s(self.U(2026, 12, 13, 15, 0), "us")["state"], "closed")  # שבת/ראשון
        self.assertEqual(s(self.U(2026, 12, 13, 15, 0), "us")["last_completed"], dt.date(2026, 12, 11))
        # חג (config/freshness.json calendar.us): 25.12.2026 סגור, הסשן האחרון 24.12
        self.assertEqual(s(self.U(2026, 12, 25, 15, 0), "us")["state"], "closed")

    def test_tase_hours_from_repo_calendar(self):
        s = self.ms.session
        self.assertEqual(s(self.U(2026, 12, 14, 9, 0), "il")["state"], "open")     # 11:00 שעון ישראל, יום שני
        self.assertEqual(s(self.U(2026, 12, 14, 9, 0), "il")["last_completed"], dt.date(2026, 12, 11))
        self.assertEqual(s(self.U(2026, 12, 14, 16, 0), "il")["state"], "closed")  # 18:00
        self.assertEqual(s(self.U(2026, 12, 14, 16, 0), "il")["last_completed"], dt.date(2026, 12, 14))
        self.assertEqual(s(self.U(2026, 12, 11, 12, 30), "il")["state"], "closed")  # שישי 14:30 — אחרי סגירה מקוצרת
        self.assertEqual(s(self.U(2026, 12, 12, 9, 0), "il")["state"], "closed")    # שבת

    def test_price_block_drops_open_session_bar_into_intraday(self):
        rows = [(dt.date(2026, 12, 10), 126.0, 128.0, 125.0, 127.0, 100), (dt.date(2026, 12, 11), 127.0, 129.0, 126.0, 128.0, 110),
                (dt.date(2026, 12, 14), 127.25, 129.67, 126.88, 128.07, 39400205)]
        b = cd.price_block(rows, 10, "NVDA", self.U(2026, 12, 14, 14, 58))
        self.assertEqual(b["pxDate"], "11.12.2026")
        self.assertEqual(b["px"]["last"], 128.0)
        self.assertEqual(b["cd"][-1][0], "11.12")
        self.assertEqual(b["intraday"], {"d": "14.12.2026", "t": "16:58", "p": 128.07, "o": 127.25, "h": 129.67, "l": 126.88, "v": 39400205})
        # אחרי הסגירה — הנר הוא סגירה מלאה
        b2 = cd.price_block(rows, 10, "NVDA", self.U(2026, 12, 14, 21, 30))
        self.assertEqual((b2["pxDate"], b2["px"]["last"]), ("14.12.2026", 128.07))
        self.assertNotIn("intraday", b2)
        # בלי symbol / שוק לא מוכר — לא משתנה
        self.assertEqual(cd.price_block(rows, 10)["pxDate"], "14.12.2026")
        self.assertEqual(cd.price_block(rows, 10, "000660.KS", self.U(2026, 12, 14, 14, 58))["pxDate"], "14.12.2026")
        # ת"א בזמן מסחר
        il = cd.price_block(rows, 10, "TEVA.TA", self.U(2026, 12, 14, 9, 0))
        self.assertEqual(il["pxDate"], "11.12.2026")
        self.assertEqual(il["intraday"]["t"], "11:00")

    def test_check_text_premarket(self):
        pre, reg = self.U(2026, 12, 14, 11, 0), self.U(2026, 12, 14, 16, 0)
        bad = "קורוויב, IREN ונביוס ירדו בחדות."
        self.assertTrue(self.ms.check_text(bad, pre, ["קורוויב"]))
        self.assertTrue(self.ms.check_text("מניות השבבים עלו בחדות.", pre))
        self.assertEqual(self.ms.check_text("קורוויב, IREN ונביוס ירדו בחדות במסחר המוקדם.", pre), [])
        self.assertEqual(self.ms.check_text("אנבידיה ירדה ב-11.12 אחרי הדוח.", pre), [])
        self.assertEqual(self.ms.check_text(bad, reg), [])  # באמצע המסחר הרגיל — תקין
        # 16–17.12: מדד ותשואה שנתית אינם תנועת מניה של היום; בסוף שבוע אין "לפני פתיחה"
        self.assertEqual(self.ms.check_text("מדד הפחד VIX ירד בחדות, אך נשאר גבוה ביחס לשנה.", pre), [])
        self.assertEqual(self.ms.check_text("במבט של שנה אחורה, מניית קאתיי פיננסי עלתה ב-41%.", pre), [])
        self.assertEqual(self.ms.check_text("בתשואה לשנה, מניות הבנקים עלו ב-18% עד 27%.", pre), [])
        self.assertEqual(self.ms.check_text(bad, self.U(2026, 12, 13, 7, 25), ["קורוויב"]), [])  # ראשון
        self.assertTrue(self.ms.check_text("אנבידיה ו-VIX ירדו בחדות.", pre, ["אנבידיה"]))
        # 18.12: נעילה מפורשת, והמשפט הבא באותה פסקה יורש את ההקשר; פסקה חדשה בלי הקשר — עדיין נבדקת
        self.assertEqual(self.ms.check_text("השוק ננעל בזינוק חד בעקבות מניות השבבים. מניות בתיק כמו אנבידיה ומיקרון זינקו.", pre, ["אנבידיה"]), [])
        self.assertTrue(self.ms.check_text("השוק ננעל בזינוק חד.\nאנבידיה ומיקרון זינקו.", pre, ["אנבידיה"]))
        # 23.12: "העלה את המלצתו" אינו תנועת מניה; "במסחר האמצעי" מציין סשן
        self.assertEqual(self.ms.check_text("הבנק ארסטה העלה את המלצתו על מניות ברודקום, ספייסX ואינדיטקס.", pre), [])
        self.assertEqual(self.ms.check_text("במסחר האמצעי מניות השבבים ירדו.", pre), [])
        self.assertTrue(self.ms.check_text("ומניות השבבים ירדו בחדות.", pre))
        # 23.12: משפט על שוק זר אינו תנועת מניה אמריקאית
        self.assertEqual(self.ms.check_text("מניות מדד FTSE 100 בלונדון זינקו בעקבות עליות בכורי המתכות.", pre), [])
        self.assertEqual(self.ms.check_text("מניות סעודיה ירדו בסיום המסחר בתדאול.", pre), [])
        self.assertEqual(self.ms.text_facts(pre)["us_session"], "premarket")
        self.assertEqual(self.ms.text_facts(pre)["us_last_close_date"], "11.12")

    def test_digest_retry_fixes_premarket_wording(self):
        cn, ab = load_module("collect_news"), load_module("auto_brief")
        mk = lambda k: {"title": f"S{k}", "link": f"L{k}", "title_he": f"סיפור {k}", "what": "קורוויב, IREN ונביוס בלטו.", "why": "משפיע על סנטימנט.", "ctx": {}}
        bad = "היום בבוקר נשלטו הידיעות על חברות תשתית הבינה המלאכותית: קורוויב, IREN ונביוס ירדו בחדות, והמשקיעים עוקבים אחר המשך היום ואחר ההשפעה על כלל מגזר הטכנולוגיה בוול סטריט."
        good = bad.replace("ירדו בחדות", "ירדו בחדות במסחר המוקדם")
        reply = lambda t: {"content": [{"type": "text", "text": json.dumps({"digest": t}, ensure_ascii=False)}]}
        prompts, log = [], {"errors": [], "rejected": []}
        replies = iter([reply(bad), reply(good)])
        def ask(payload, key):
            prompts.append(payload["messages"][0]["content"])
            return next(replies)
        pre = self.U(2026, 12, 14, 11, 0)
        out = cn.make_digest([mk(1), mk(2), mk(3)], "m", "k", ask, ab.parse_json, log, pre)
        self.assertEqual(out, good)
        self.assertEqual(len(prompts), 2)
        self.assertIn('"us_session": "premarket"', prompts[0])
        self.assertIn("במסחר המוקדם", prompts[0])  # הנחיה נוספת
        self.assertIn("תנועת מניה אמריקאית", prompts[1])  # סיבת הפסילה מוחזרת למודל

    def test_brief_and_pages_validators_flag_unqualified_move(self):
        ap = load_module("auto_pages")
        pre = self.U(2026, 12, 14, 11, 0)
        facts = {"x": 1}
        txt = "<p>" + "מניות הטכנולוגיה ירדו בחדות לפני פתיחת השבוע ומשקיעים עוקבים אחר הנתונים הבאים מהכלכלה האמריקאית והעולמית (יאהו פייננס).</p>"
        self.assertEqual([e for e in ap.check(txt, facts, "", None) if "מסחר" in e], [])
        self.assertTrue(any("מסחר" in e for e in ap.check(txt.replace("לפני פתיחת השבוע ", ""), facts, "", pre)))


# ---------- סבב א' (17.12): ציון NaN, תחזית רווח בשקלים, קישור שבור, כיוון רכיב השווי ----------
def test_val_score_nan_never_becomes_100():
    vs = load_module("val_score")
    assert vs.clamp(float("nan")) is None and vs.clamp(150) == 100
    v, ex = vs.value_score(-24.8, float("nan"), 0.09)
    assert ex is not None and ex < 0 and v == 0


def test_eps_in_price_currency_guard():
    vsn = load_module("val_scenarios")
    nwmd = {"sharesOutstanding": 1175829179, "totalRevenue": 919600000}
    teva = {"sharesOutstanding": 1166826784, "totalRevenue": 17230000128}
    assert vsn.eps_in_price_ccy(1.72, nwmd) is True     # 1.72$ × 1.18 מיליארד > ההכנסות → בשקלים
    assert vsn.eps_in_price_ccy(2.77, teva) is False    # תחזית בדולר
    assert vsn.eps_in_price_ccy(1.72, {}) is False


def test_consistency_flags_broken_url_and_inverted_value_score(tmp_path):
    cs = load_module("consistency")
    (tmp_path / "content/site").mkdir(parents=True)
    (tmp_path / "content/site/bonds.json").write_text(json.dumps({"a": {"src": "https://x.com/for-מעבדים גרפיים-Backed"}, "b": {"url": "https://ok.com/a"}}, ensure_ascii=False), encoding="utf-8")
    bad = cs.url_check(tmp_path)
    assert len(bad) == 1 and "bonds.json" in bad[0]
    val = {"items": {"TASE": {"fair": 118, "price": 139, "upside": -14.9, "score": {"value": 100, "ex": None, "rating": "אטרקטיבית"}},
                     "MSFT": {"fair": 450, "price": 420, "upside": 7.2, "score": {"value": 55, "ex": -1.2}}}}
    c, _ = cs.valuation_check(val, {}, {})
    assert len(c) == 1 and c[0].startswith("TASE")


# ---------- סבב ב' (17.12): שגיאות באיסוף שנמצאו בבדיקה המלאה ----------
def test_earnings_total_revenue_and_split_adjust():
    ce = load_module("collect_earnings")
    q = lambda s, e, v, f="2026-11-05": {"start": s, "end": e, "val": v, "filed": f, "form": "10-Q"}  # noqa: E731
    facts = {"facts": {"us-gaap": {
        "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": [q("2026-07-01", "2026-09-30", 163e6)]}},
        "RevenuesNetOfInterestExpense": {"units": {"USD": [q("2026-07-01", "2026-09-30", 1385e6)]}},
        "EarningsPerShareDiluted": {"units": {"USD/shares": [q("2026-07-04", "2026-10-02", 52.6, "2026-10-30")]}}}}}
    rows = ce.build_rows(facts, [], splits=[(dt.date(2026, 11, 19), 8.0)])
    assert rows[-1]["rev"] == 1385e6                      # SOFI: הכנסה כוללת, לא עמלות
    assert rows[0]["eps"] == 6.58                          # SNDK: 52.60 לפני פיצול 8:1
    ce2 = ce.build_rows(facts, [], yq={dt.date(2026, 12, 31): (2e9, None)})
    assert ce2[0]["q"] == "2026-12-31" and ce2[0]["src"] == "yahoo" and "eps" not in ce2[0]


def test_insiders_issuer_espp_dedup_and_split():
    ci = load_module("collect_insiders")
    x = lambda code, sh, px, after, note="": f"""<ownershipDocument><issuer><issuerCik>0002130357</issuerCik></issuer>
      <reportingOwner><reportingOwnerId><rptOwnerName>Doe John</rptOwnerName></reportingOwnerId><reportingOwnerRelationship><isDirector>1</isDirector></reportingOwnerRelationship></reportingOwner>
      <nonDerivativeTable><nonDerivativeTransaction><transactionDate><value>2026-11-10</value></transactionDate><transactionCoding><transactionCode>{code}</transactionCode></transactionCoding>
      <transactionAmounts><transactionShares><value>{sh}</value></transactionShares><transactionPricePerShare><value>{px}</value></transactionPricePerShare></transactionAmounts>
      <postTransactionAmounts><sharesOwnedFollowingTransaction><value>{after}</value></sharesOwnedFollowingTransaction></postTransactionAmounts>{'<footnoteId id="F1"/>' if note else ''}</nonDerivativeTransaction></nonDerivativeTable>
      <footnotes><footnote id="F1">{note}</footnote></footnotes></ownershipDocument>"""  # noqa: E731
    p = ci.parse_form4(x("P", 100, 80, 5000, "purchased by the administrator of the ESPP"))
    assert p["icik"] == 2130357 and p["tx"][0][6] is True
    a, b = ci.parse_form4(x("P", 18072, 83, 30622)), ci.parse_form4(x("P", 18072, 83, 18072))
    today = dt.date(2026, 12, 16)
    s = ci.summarize({"A1": {"t": "ANT", **a}, "A2": {"t": "ANT", **b}, "E": {"t": "ANT", **p}, "O": {"t": "ANT", "other": True, **a}}, "ANT", today)
    assert round(s["buy"]) == 2 * 18072 * 83              # שתי שורות (ישיר ועקיף) נספרות; ESPP ומנפיק אחר לא
    s2 = ci.summarize({"A1": {"t": "SNDK", **a}}, "SNDK", today, splits=[(dt.date(2026, 11, 19), 8.0)])
    assert round(s2["buy"]) == 18072 * 83                 # שווי לא משתנה בפיצול


def test_house_key_aliases_and_latest_per_house():
    vs = load_module("val_scenarios")
    assert vs.house_key("Jefferies (Sheila K)") == vs.house_key("ג'פריס") == "jef"
    assert vs.house_key("J.P. Morgan") == vs.house_key("ג'יי.פי. מורגן") == "jpm"
    L = vs.latest_per_house([{"house": "Jefferies", "date": "26.08.2026", "target": 150}, {"house": "ג'פריס", "date": "23.11.2026", "target": 215},
                             {"house": "BofA", "date": "20.04.2026", "target": 90}])
    assert sorted(n["target"] for n in L) == [90, 215]


def test_13f_values_in_thousands_scaled():
    f = load_module("collect_13f")
    xml = "<infoTable><nameOfIssuer>AMAZON.COM INC</nameOfIssuer><value>192493</value><shrsOrPrnAmt><sshPrnamt>772600</sshPrnamt></shrsOrPrnAmt></infoTable>"
    pats = {"AMZN": "^AMAZON[ .]?COM"}
    o = f.parse_infotable(xml, pats)
    assert o["AMZN"]["value"] == 192493000


# ---------- סבב ג' (17.12): לשון עתיד על תאריך שעבר ----------
def test_past_future_tense_detection():
    cs = load_module("consistency")
    t = dt.date(2026, 12, 16)
    assert cs.past_future("מדד המחירים לנובמבר יפורסם ב-15.12.", t) == ["יפורסם ב-15.12"]
    assert cs.past_future("והשוק מתמחר העלאה נוספת ב-09.12 בסבירות של 98%", t)
    assert cs.past_future("הדוח יפורסם ב-20.01.2027", t) == [] and cs.past_future("מדד דצמבר יפורסם ב-15.01", t) == []
    assert cs.past_future("המדד פורסם ב-15.12", t) == []


# ---------- סבב ד' (18.12): חדשות ----------
def test_news_round_d_filters():
    cn, na = load_module("collect_news"), load_module("news_ai")
    assert cn.allowed("Yahoo Finance", "https://247wallst.com/a") is False and cn.allowed("Yahoo Finance", "https://finance.yahoo.com/a")
    assert cn.allowed("Yahoo Finance", "https://www.reuters.com/a") and cn.allowed("Globes", "https://www.globes.co.il/a")
    assert not cn.relevant("כיל - כל הכתבות והמידע הקשורים לכיל - עמוד 106")
    t = dt.datetime(2026, 12, 16, 8, tzinfo=dt.timezone.utc)
    it = lambda title, pay=False: {"title": title, "src": "Reuters", "link": "https://www.reuters.com/" + str(abs(hash(title))), "t": t, "desc": "", **({"pay": True} if pay else {})}  # noqa: E731
    res = cn.top10([it("Nvidia shares fall after export news", pay=True), it("Fed raises rates again in December")])
    assert [r["title"] for r in res] == ["Fed raises rates again in December"]   # כתבה למנויים לא נכנסת (המשתמש, 17.12)
    assert na.same_story("סנדיסק ומיקרון מובילות צניחה במניות הזיכרון אחרי אזהרת ברנשטיין", "סנדיסק ומיקרון מובילות צניחה במניות הזיכרון אחרי אזהרה של ברנשטיין")
    assert not na.same_story("ברודקום מזנקת לאחר דוח רבעוני חזק", "אנבידיה צונחת בעקבות חקירה")


# ---------- בדיקת רינדור: פרק "מה יכול להזיז את המניה" נעלם בכוונה כשאין זרז בחלון 30 הימים ----------
class VerifyCatalystsGate(unittest.TestCase):
    def test_catalysts_section_required_only_with_catalyst(self):
        src = (ROOT / "scripts" / "verify.js").read_text(encoding="utf-8")
        # הפרק לא נדרש ללא תנאי: הדרישה מותנית בזרז (שינוי יעד בחלון 30 יום או אירוע)
        self.assertIn("catExpected", src)
        self.assertNotIn("'מה יכול להזיז את המניה','מחיר מול שווי הוגן'", src)
        # שחזור הכשל (22.12.2026): השינוי האחרון של Melius היה ב-22.11 ונפל מחוץ לחלון, ולכן אין זרז והפרק לא מוצג
        gen = dt.datetime(2026, 12, 22, 6, 40, tzinfo=dt.timezone.utc)
        note = dt.datetime(2026, 11, 22, tzinfo=dt.timezone.utc)
        self.assertLess(note, gen - dt.timedelta(days=30))


# ---------- ניתוח מעמיק של החדשות (22.12) ----------
def test_news_deep_pipeline_with_fake_model(tmp_path, monkeypatch):
    nd = load_module("news_deep")
    page = "<html><script type='application/ld+json'>" + json.dumps({"@type": "NewsArticle", "articleBody": "Nvidia said data center revenue rose 66% to $51.2 billion. " * 20}) + "</script></html>"
    assert "66%" in nd.article_text(page) and len(nd.article_text(page)) >= nd.MIN_BODY
    port = {"NVDA": {"he": "אנבידיה", "name": "NVIDIA"}, "MSFT": {"he": "מיקרוסופט", "name": "Microsoft"}}
    good = {"title_he": "אנבידיה: הכנסות מרכזי הנתונים עלו", "report": ["אנבידיה דיווחה שהכנסות מרכזי הנתונים עלו ב-66% ל-51.2 מיליארד דולר. " * 3] * 2,
            "behind": "הביקוש לשבבי בינה מלאכותית ממשיך.", "impacts": [{"t": "NVDA", "dir": "+", "str": 3, "why": "צמיחה מהירה בתחום המרכזי."}], "portfolio": "חשיפה גבוהה לבינה מלאכותית."}
    src = "Nvidia said data center revenue rose 66% to $51.2 billion."
    assert nd.check(good, port, src) == []
    bad = dict(good, report=good["report"] + ["המניה תעלה ב-40%."])
    assert any("מספרים" in e for e in nd.check(bad, port, src))
    assert any("המלצה" in e for e in nd.check(dict(good, portfolio="כדאי לקנות את המניה."), port, src))
    assert any("בתיק" in e for e in nd.check(dict(good, impacts=[{"t": "AAPL", "dir": "+", "str": 1, "why": "x"}]), port, src))
    net = nd.net_by_ticker([good, {"impacts": [{"t": "NVDA", "dir": "-", "str": 1, "why": "y"}, {"t": "MSFT", "dir": "+", "str": 2, "why": "z"}]}])
    assert net["NVDA"] == {"net": 2, "n": 2} and net["MSFT"]["net"] == 2


def test_salvage_drops_only_bad_sentences():
    """22.12: טקסט שנפסל לא נזרק — רק המשפט הפגום נמחק, והשאר עובר את הבדיקה המלאה."""
    sv = load_module("salvage")
    src = "S&P 500 rose 0.8% to 6,900. Nvidia gained 2.1%."
    text = "<p>מדד S&P 500 עלה ב-0.8% ל-6,900 (יאהו פייננס). אנבידיה עלתה ב-2.1%. המדד יגיע ל-8,000 נקודות.</p>"
    out, n = sv.drop_bad_sentences(text, src)
    assert n == 1 and "8,000" not in out and "0.8%" in out and "2.1%" in out and out.startswith("<p>") and out.endswith("</p>")
    # פסקה שכולה פגומה יורדת, השנייה נשארת
    out, n = sv.drop_bad_sentences("<p>מספר 77.7% לא קיים.</p><p>אנבידיה עלתה ב-2.1%.</p>", src)
    assert n == 1 and out == "<p>אנבידיה עלתה ב-2.1%.</p>"
    # בדיקה נוספת לפי משפט (ביטוי אסור)
    out, n = sv.drop_bad_sentences("אנבידיה עלתה ב-2.1%. כדאי לקנות.", src, extra=lambda t: ["אסור"] if "כדאי" in t else [])
    assert n == 1 and out == "אנבידיה עלתה ב-2.1%."
    obj, n = sv.salvage_obj({"headline": "עלייה של 2.1%. ירידה של 9.9%.", "points": [["א", "עלייה של 0.8%. ועוד 5.5%."]],
                             "sections": [{"id": "a", "html": "<p>עלייה של 0.8%. ירידה של 3.3%.</p>"}]},
                            ["headline", "points[][1]", "sections[].html"], src)
    assert n == 3 and "9.9" not in obj["headline"] and "5.5" not in obj["points"][0][1] and "3.3" not in obj["sections"][0]["html"]


def test_news_deep_repair_keeps_valid_parts():
    nd = load_module("news_deep")
    port = {"NVDA": {"he": "אנבידיה", "name": "NVIDIA"}}
    src = "Nvidia said data center revenue rose 66% to $51.2 billion."
    o = {"title_he": "אנבידיה: הכנסות מרכזי הנתונים עלו", "report": ["אנבידיה דיווחה שהכנסות מרכזי הנתונים עלו ב-66% ל-51.2 מיליארד דולר. " * 3, "הביקוש לשבבים נמשך לפי הכתבה, והחברה הרחיבה את הייצור. " * 3 + "המניה תעלה ב-40%."],
         "behind": "הביקוש לשבבים נמשך.", "impacts": [{"t": "NVDA", "dir": "+", "str": 3, "why": "צמיחה מהירה."}, {"t": "AAPL", "dir": "+", "str": 1, "why": "x"}],
         "portfolio": "חשיפה גבוהה לבינה מלאכותית."}
    assert nd.check(o, port, src)
    r = nd.repair(o, port, src)
    assert r and nd.check(r, port, src) == [] and "40%" not in r["summary"] and [x["t"] for x in r["impacts"]] == ["NVDA"]


def test_company_weekly_salvage_then_escalate(monkeypatch):
    cw = load_module("company_weekly")
    F = {"ticker": "NVDA", "d1": "+2.1%", "news": [{"title": "Nvidia revenue rose 66%"}]}
    calls = []

    def fake_ask(body, key):
        calls.append(body["model"])
        if len(calls) <= 2:
            return {"content": [{"type": "text", "text": "אנבידיה עלתה +2.1% השבוע, אחרי דיווח על צמיחה של 66% בהכנסות (רויטרס). היעד הבא הוא 999 דולר למניה."}]}
        return {"content": [{"type": "text", "text": "x"}]}
    monkeypatch.setattr(cw, "ask", fake_ask)
    t, text, err = cw.write_one("NVDA", F, "k", "claude-haiku-5-5")
    assert err is None and "999" not in text and "66%" in text and len(calls) == 2  # הצלה בלי מודל נוסף


def test_direction_quoted_from_source_not_rejected():
    """22.12: 'צפי ... ירד 6.0%' מצוטט מכותרת — לא נפסל כי מניה אחרת עלתה 6.0%; בלי ציטוט כזה — עדיין נפסל."""
    B = load_module("auto_brief")
    fj = json.dumps({"members": [{"ticker": "NVDA", "change_week": "+6.0%"}], "headlines": [{"title": "Micron next-year forecast fell 6.0%"}]})
    assert B.direction_errors("צפי מיקרון לשנה הבאה ירד 6.0%.", fj) == []
    assert B.direction_errors("אנבידיה ירדה 6.0% בשבוע.", json.dumps({"members": [{"change_week": "+6.0%"}]}))


def test_pages_clean_html_drops_heading_paragraph():
    ap = load_module("auto_pages")
    assert ap.clean_html("<p><b>התמונה האזורית.</b></p>\n<p>בוול סטריט ובוווול.</p>") == "<p>בוול סטריט ובוול.</p>"
    assert ap.clean_html("<p><b>השקלול כעת.</b> המניות עלו.</p>").startswith("<p><b>השקלול כעת.</b>")
    assert ap.clean_html("<p><b>התמונה האזורית.</b> מדדי המניות עלו.</p>") == "<p>מדדי המניות עלו.</p>"


def test_ai_budget_records_and_caps(tmp_path, monkeypatch):
    """22.12: מד עלות — כל קריאה נרשמת לפי המחירון; בתקרה — המודל נעצר ו-capped נרשם."""
    monkeypatch.setenv("AI_SPEND_FILE", str(tmp_path / "spend.json"))
    ab = load_module("ai_budget")
    monkeypatch.setattr(ab, "cfg", lambda: {"monthly_usd": 0.001, "prices": {"claude-haiku-5-5": {"in": 0.10, "out": 0.50}}})
    c = ab.record("claude-haiku-5-5-20261201", {"input_tokens": 1_000_000, "output_tokens": 0})
    assert abs(c - 0.10) < 1e-9
    assert ab.cost("claude-haiku-5-5", {"input_tokens": 0, "output_tokens": 2_000_000}) == 1.0
    assert ab.over()
    d = json.loads((tmp_path / "spend.json").read_text())
    m = d["months"][ab.month()]
    assert m["capped"] and m["calls"] == 1
    # מודל לא מוכר — מחיר גבוה (לא להמעיט)
    assert ab.cost("mystery", {"input_tokens": 1_000_000}) >= 2


def test_ask_blocked_when_budget_over(monkeypatch):
    B = load_module("auto_brief")
    monkeypatch.setattr(B.ai_budget, "over", lambda now=None: True)
    monkeypatch.setattr(B, "_post", lambda p, k: (_ for _ in ()).throw(AssertionError("must not call API")))
    try:
        B.ask({"model": "claude-haiku-5-5", "messages": []}, "k")
        assert False
    except B.CreditExhausted:
        pass


def test_news_explanation_reused_for_same_story(monkeypatch):
    """22.12: אותה ידיעה בקישור חדש (Google News → ישיר) לא מוסברת שוב — ההסבר הקיים עובר בדיקה ומשמש."""
    cn = load_module("collect_news")
    monkeypatch.setattr(cn, "portfolio_info", lambda: {"NVDA": "אנבידיה"})
    prev = {"title": "Nvidia shares rise 3% after new AI chip deal", "link": "https://news.google.com/x", "level": "עיקרי",
            "title_he": "מניית אנבידיה עולה 3% אחרי עסקת שבבים", "what": "אנבידיה עלתה 3% אחרי שהודיעה על עסקת שבבי בינה מלאכותית חדשה.",
            "why": "העסקה מחזקת את הביקוש לשבבים של החברה ואת מעמדה בשוק.", "tickers": [{"t": "NVDA", "how": "החברה עצמה."}], "xv": cn.XV}
    it = {"title": "Nvidia shares rise 3% after new AI chip deal", "link": "https://finance.yahoo.com/a", "ctx": {"alts": [], "descs": []}}
    got = cn.reuse_explained(it, [prev])
    assert got and got["what"] == prev["what"]
    other = {"title": "Micron falls 6% on weak PC demand outlook", "link": "https://x.com/b", "ctx": {"alts": [], "descs": []}}
    assert cn.reuse_explained(other, [prev]) is None


def test_news_deep_candidates_include_direct_pool():
    """22.12: רוב 10 החמות הן הפניות Google News — הניתוח המעמיק לוקח גם כתבות ישירות מהפידים שמזכירות מניה מהתיק."""
    nd = load_module("news_deep")
    port = {"NVDA": {"he": "אנבידיה", "name": "NVIDIA Corp"}}
    hot = {"days": [{"date": "22.12.2026", "items": [{"title": "Nvidia falls", "link": "https://news.google.com/rss/articles/x", "src": "Reuters"}]}],
           "direct_pool": [{"title": "Why Nvidia stock dropped today", "link": "https://www.fool.com/investing/2026/12/22/why-nvidia/", "src": "The Motley Fool", "date": "22.12.2026", "time": "18:00"},
                           {"title": "Costco earnings preview", "link": "https://www.fool.com/investing/2026/12/22/costco/", "src": "The Motley Fool", "date": "22.12.2026", "time": "17:00"}]}
    c = nd.candidates(hot, port, set(), "22.12.2026")
    assert [x["item"]["link"] for x in c] == ["https://www.fool.com/investing/2026/12/22/why-nvidia/"] and c[0]["tickers"] == ["NVDA"]


def test_us_hot_news_drops_local_israeli_items():
    """22.12: ידיעה מקומית ישראלית (וילנר, הכשרת הישוב) לא נכנסת ל-10 החמות של ארה״ב; ידיעה בעברית על וול סטריט — כן."""
    cn = load_module("collect_news")
    assert cn.il_local("מתקרב לנמרודי: מוריס וילנר רכש מניות הכשרת הישוב ב-110 מיליון שקל")
    assert not cn.il_local("וול סטריט ננעלה בירידה על רקע מניות השבבים")
    assert not cn.il_local("אנבידיה זינקה אחרי הדוח")
    assert not cn.il_local("Nvidia falls after export bill")

def _ideas_rows(n=300, start=50.0, step=0.4, d0=dt.date(2025, 10, 1)):
    rows, d, px = [], d0, start
    while len(rows) < n:
        if d.weekday() < 5:
            rows.append((d, px)); px += step
        d += dt.timedelta(days=1)
    return rows


def test_ideas_template_and_rs():
    """22.12: תבנית המגמה של מינרביני — מגמה עולה עוברת את 7 התנאים; יורדת — לא; עוצמה יחסית 1–99."""
    ib = load_module("ideas")
    up = ib.template(_ideas_rows())
    assert up and all(up["chk"].values())
    down = ib.template(_ideas_rows(start=200, step=-0.4))
    assert down and not any([down["chk"]["above_50"], down["chk"]["200_rising"], down["chk"]["near_high"] and down["chk"]["30pct_above_low"]])
    assert ib.template(_ideas_rows(n=100)) is None  # היסטוריה קצרה
    rs = ib.rs_ranks({"A": up, "B": down, "C": dict(up, rs_raw=up["rs_raw"] * 0.9)})
    assert rs["A"] == 99 and rs["B"] == 1 and 1 < rs["C"] < 99


def test_ideas_parse_nport():
    ib = load_module("ideas")
    xml = ("<invstOrSec><name>Aflac Inc</name><cusip>001055102</cusip><pctVal>0.07</pctVal><assetCat>EC</assetCat></invstOrSec>"  # בלי ISIN — לפי CUSIP
           "<invstOrSec><name>Cash</name><cusip>000000000</cusip><pctVal>0.1</pctVal><assetCat>STIV</assetCat></invstOrSec>")
    assert ib.parse_nport(xml) == [("Aflac Inc", "001055102", 0.07)]
    cache = ib.figi(["001055102", "BADCUSIP1"], {}, post=lambda body: json.dumps([{"data": [{"ticker": "AFL", "marketSector": "Equity", "exchCode": "US"}]}, {"error": "x"}]), pause=0)
    assert cache == {"001055102": "AFL"}  # שגיאה — לא נשמרת
    assert ib.figi(["BADCUSIP1"], {}, post=lambda b: json.dumps([{"warning": "No identifier found."}]), pause=0) == {"BADCUSIP1": None}
    xml2 = '<invstOrSec><name>Linde PLC</name><cusip>000000000</cusip><identifiers><isin value="IE000S9YS762"/></identifiers><pctVal>0.4</pctVal><assetCat>EC</assetCat></invstOrSec>'
    assert ib.parse_nport(xml2) == [("Linde PLC", "IE000S9YS762", 0.4)]
    assert ib.figi(["X1"], {}, post=lambda b: json.dumps([{"data": [{"ticker": "BRK/B", "marketSector": "Equity", "exchCode": "US"}]}]), pause=0)["X1"] == "BRK-B"


def test_ideas_run_paper_portfolio(tmp_path, monkeypatch):
    """רעיון חדש נכנס בסגירה הראשונה אחרי יום ההופעה, מול S&P 500 באותו יום; רעיון לא נמחק ולא מקבל 100$ פעמיים."""
    ib = load_module("ideas")
    monkeypatch.setattr(ib, "OUT", tmp_path / "ideas.json")
    monkeypatch.setattr(ib, "UNI", tmp_path / "universe.json")
    (tmp_path / "universe.json").write_text(json.dumps({"funds": {"SPY": {"acc": "a", "tickers": ["UPP", "DWN"]}}, "names": {"UPP": "Up Co"}}))
    sub = json.dumps({"filings": {"recent": {"form": ["NPORT-P"], "accessionNumber": ["a"], "filingDate": ["2026-11-25"], "primaryDocument": ["x"]}}})
    get = lambda url: sub if "submissions" in url else "{}"  # noqa: E731
    up, dn, sp = _ideas_rows(), _ideas_rows(start=200, step=-0.4), _ideas_rows(start=6000, step=1)
    s1 = ib.run(now=dt.datetime(2026, 12, 1, 22, tzinfo=dt.timezone.utc), get=get, prices={"UPP": up[:-1], "DWN": dn[:-1], "^GSPC": sp[:-1]}, cikmap={})
    i = [x for x in s1["ideas"] if x["t"] == "UPP"]
    assert len(i) == 1 and i[0]["triggers"][0]["k"] == "momentum" and i[0]["entry"] is None and not any(x["t"] == "DWN" for x in s1["ideas"])
    s2 = ib.run(now=dt.datetime(2026, 12, 2, 22, tzinfo=dt.timezone.utc), get=get, prices={"UPP": up, "DWN": dn, "^GSPC": sp}, cikmap={})
    i = [x for x in s2["ideas"] if x["t"] == "UPP"]
    assert len(i) == 1 and i[0]["entry"]["d"] == up[-1][0].isoformat() and i[0]["entry"]["px"] == round(up[-1][1], 4)
    assert i[0]["entry"]["spx"] == round(sp[-1][1], 4) and s2["book"]["n"] == 1 and s2["book"]["ret"] == 0


def test_ideas_figi_fallback_us_only():
    """22.12: מזהה שלא נמצא בבורסה האמריקאית — ניסיון שני: רק SYY* (רישום מקסיקני של המניה האמריקאית), לא סימול גרמני."""
    ib = load_module("ideas")
    calls = []

    def post(body):
        q = json.loads(body); calls.append(q)
        if "exchCode" in q[0]:
            return json.dumps([{"warning": "No identifier found."}] * len(q))
        return json.dumps([{"data": [{"ticker": "J4D", "exchCode": "GR", "marketSector": "Equity"}, {"ticker": "SYY*", "exchCode": "MM", "marketSector": "Equity"}]},
                           {"data": [{"ticker": "TE1", "exchCode": "GR", "marketSector": "Equity"}]}])
    assert ib.figi(["US8718291078", "US09073M1045"], {}, post=post, pause=0) == {"US8718291078": "SYY", "US09073M1045": None}


def test_ideas_universe_expansion_not_new_momentum(tmp_path, monkeypatch):
    """22.12: מניות שנכנסו עכשיו ליקום (הרחבה מ-22 ל-500) לא נחשבות "עברו לראשונה" — רק נכנסות לבסיס."""
    ib = load_module("ideas")
    monkeypatch.setattr(ib, "OUT", tmp_path / "ideas.json")
    monkeypatch.setattr(ib, "UNI", tmp_path / "universe.json")
    sub = json.dumps({"filings": {"recent": {"form": [], "accessionNumber": [], "filingDate": [], "primaryDocument": []}}})
    get = lambda url: sub if "submissions" in url else "{}"  # noqa: E731
    up, sp = _ideas_rows(), _ideas_rows(start=6000, step=1)
    (tmp_path / "universe.json").write_text(json.dumps({"funds": {"SPY": {"acc": "a", "tickers": ["AAA"]}}}))
    ib.run(now=dt.datetime(2026, 12, 1, 22, tzinfo=dt.timezone.utc), get=get, prices={"AAA": up, "^GSPC": sp}, cikmap={})
    (tmp_path / "universe.json").write_text(json.dumps({"funds": {"SPY": {"acc": "a", "tickers": ["AAA", "BBB"]}}}))
    s = ib.run(now=dt.datetime(2026, 12, 2, 22, tzinfo=dt.timezone.utc), get=get, prices={"AAA": up, "BBB": up, "^GSPC": sp}, cikmap={})
    assert not any(i["t"] == "BBB" for i in s["ideas"]) and "BBB" in s["prev_pass"]


def test_news_deep_resolves_google_news_to_direct():
    """23.12: ידיעה חמה שהיא הפניית Google News — נקראת מהקישור הישיר של אותה כתבה בפיד הפתוח של האתר; הכרטיס מקושר לפי הקישור החם."""
    nd = load_module("news_deep")
    port = {"NVDA": {"he": "אנבידיה", "name": "NVIDIA Corp"}}
    gn = "https://news.google.com/rss/articles/abc"
    hot = {"days": [{"date": "23.12.2026", "items": [{"title": "Why Nvidia Stock Dropped on Tuesday", "link": gn, "src": "The Motley Fool"}]}],
           "direct_pool": [{"title": "Why Nvidia Stock Dropped on Tuesday", "link": "https://www.fool.com/investing/2026/12/23/why-nvidia/", "src": "Yahoo Finance", "date": "23.12.2026", "time": "18:00"}]}
    c = nd.candidates(hot, port, set(), "23.12.2026")
    assert len(c) == 1 and c[0]["item"]["link"].startswith("https://www.fool.com/") and c[0]["hot_link"] == gn
    # מאקרו בלי מניה ספציפית — תקין כשיש משפט על התיק
    rep = ["הפד הותיר את הריבית ללא שינוי ברמה של 4.5% והודיע שימשיך לעקוב אחרי האינפלציה. " * 3] * 2
    assert nd.check({"title_he": "הפד", "report": rep, "impacts": [], "portfolio": "ריבית גבוהה לאורך זמן מכבידה על מניות הצמיחה בתיק."}, port, "Fed holds rates at 4.5%") == []


def test_news_deep_respects_robots():
    """23.12: כתבה באתר שה-robots.txt שלו אוסר — לא נקראת."""
    nd = load_module("news_deep")
    rules = {"https://a.example": "User-agent: *\nDisallow: /private/\n", "https://b.example": "User-agent: *\nDisallow: /\n"}
    get = lambda u: rules[u.rsplit("/robots.txt", 1)[0]]  # noqa: E731
    assert nd.robots_ok("https://a.example/news/x", get) and not nd.robots_ok("https://a.example/private/x", get)
    assert not nd.robots_ok("https://b.example/news/x", get)


def test_feedpool_search_and_refresh(tmp_path, monkeypatch):
    """23.12: החדשות מהאתרים עצמם — מאגר מצטבר מהפידים, וחיפוש במקום Google News (אותו מבנה תוצאה)."""
    monkeypatch.setenv("FEEDPOOL_FILE", str(tmp_path / "pool.json"))
    monkeypatch.delenv("USE_GOOGLE_NEWS", raising=False)
    fp = load_module("feedpool")
    rss = lambda items: "<rss><channel>" + "".join(f"<item><title>{t}</title><link>{l}</link><pubDate>{d}</pubDate><description>{x}</description></item>" for t, l, d, x in items) + "</channel></rss>"  # noqa: E731
    now = dt.datetime(2026, 12, 23, 12, tzinfo=dt.timezone(dt.timedelta(hours=2)))
    feed = rss([("Nvidia shares fall after export bill", "https://www.cnbc.com/2026/12/23/nvda.html", "Wed, 23 Dec 2026 08:00:00 GMT", "chips"),
                ("בנק לאומי מדווח על רווח שיא", "https://www.globes.co.il/news/article.aspx?did=1", "Wed, 23 Dec 2026 07:00:00 GMT", "")])
    monkeypatch.setattr(fp, "feeds", lambda: [("us", "CNBC", "https://x/feed", {})])
    fp._MEM["items"] = None
    fp.refresh(fetch=lambda u: feed, now=now)
    assert [x["link"] for x in fp.search('"Nvidia" OR "Microsoft"', 3, now=now)] == ["https://www.cnbc.com/2026/12/23/nvda.html"]
    assert [x["title"] for x in fp.search("בנק לאומי", 3, he=True, now=now)] == ["בנק לאומי מדווח על רווח שיא"]
    assert fp.search("Tesla", 3, now=now) == []
    # המאגר נשמר ומצטבר
    assert json.loads((tmp_path / "pool.json").read_text())["items"]


class CompanyData2(unittest.TestCase):
    """עמוד החברה (23.12): שורט, מוסדיים, תגובה לדוחות והיסטוריית צפי הרווח — מיאהו פייננס, בלי מודל."""

    def setUp(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        self.cr = load_module("collect_research")

    def test_short_block(self):
        b = self.cr.short_block({"sharesShort": 30_000_000, "sharesShortPriorMonth": 25_000_000, "shortRatio": 2.84, "shortPercentOfFloat": 0.0131, "dateShortInterest": 1765756800})
        self.assertEqual((b["sh"], b["prior"], b["days"], b["pf"], b["date"]), (30000000, 25000000, 2.8, 1.3, "15.12.2025"))
        self.assertIsNone(self.cr.short_block({}))

    def test_reactions_use_report_timing(self):
        import pandas as pd
        tz = "America/New_York"
        hist = pd.DataFrame({"Close": [100.0, 110.0, 99.0, 100.0, 90.0]},
                            index=pd.to_datetime(["2026-11-16", "2026-11-17", "2026-11-18", "2026-08-25", "2026-08-26"]).tz_localize(tz)).sort_index()
        ed = pd.DataFrame({"Reported EPS": [float("nan"), 2.68, 2.22, 1.0], "Surprise(%)": [float("nan"), 8.28, 6.16, 1.0]},
                          index=pd.to_datetime(["2027-02-24 16:00", "2026-11-17 16:00", "2026-08-26 07:00", "2026-05-01 00:00"]).tz_localize(tz))
        rx = self.cr.reactions(ed, hist)
        # אחרי הסגירה 17.11: 110 → 99 ; לפני הפתיחה 26.08: 100 → 90 ; בלי שעה — לא מחושב
        self.assertEqual(rx, [["17.11.2026", -10.0, "amc", 8.3], ["26.08.2026", -10.0, "bmo", 6.2]])

    def test_inst_block(self):
        import pandas as pd
        df = pd.DataFrame([{"Date Reported": pd.Timestamp("2026-09-30"), "Holder": "Vanguard Group Inc", "pctHeld": 0.0912, "Shares": 2_200_000_000, "Value": 1, "pctChange": 0.0123}])
        self.assertEqual(self.cr.inst_block(df), [["Vanguard Group Inc", 9.12, 2200000000, 1.2, "30.09.2026"]])

    def test_est_history_appends_one_point_per_day(self):
        import tempfile
        p = pathlib.Path(tempfile.mkdtemp()) / "est_hist.json"
        p.write_text(json.dumps({"NVDA": [["2026-12-20", 9.6, 16.5]], "OLD": [["2026-01-01", 1, 2]]}))
        res = {"NVDA": {"est": {"eps_y0": {"cur": 9.65}, "eps_y1": {"cur": 16.62}}}}
        self.cr.est_history(res, p, "2026-12-23")
        h = self.cr.est_history({"NVDA": {"est": {"eps_y0": {"cur": 9.7}, "eps_y1": {"cur": 16.7}}}}, p, "2026-12-23")
        self.assertEqual(h["NVDA"], [["2026-12-20", 9.6, 16.5], ["2026-12-23", 9.7, 16.7]])
        self.assertIn("OLD", h)  # לא נמחק


class NewsAiPrivate(unittest.TestCase):
    def test_private_company_claim_is_bad(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        na = load_module("news_ai")
        self.assertFalse(na.clean_bad("אנתרופיק היא חברה פרטית שמניותיה אינן נסחרות."))
        self.assertTrue(na.clean_bad("מניית אנתרופיק עלתה במסחר המוקדם."))


class SessionNarration(unittest.TestCase):
    def test_session_state_sentence_is_flagged(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        ap = load_module("auto_pages")
        self.assertTrue(ap.sentence_extra("השוק בטייוואן סגור כעת, ובוול סטריט המסחר במצב של סגירה."))
        self.assertEqual(ap.sentence_extra("הייצוא של טייוואן עלה בחדות בנובמבר."), [])

    def test_feed_fail_reason(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        cn = load_module("collect_news")
        import urllib.error
        self.assertEqual(cn.fail_reason(urllib.error.HTTPError("u", 403, "x", {}, None)), "fail: HTTP 403")
        self.assertTrue(cn.fail_reason(TimeoutError("timed out")).startswith("fail: TimeoutError"))

    def test_merge_day_keeps_existing_items(self):
        cn = load_module("collect_news")
        kept = [{"title": "Nvidia falls after export bill", "link": "a"}, {"title": "Micron raises guidance", "link": "b"}]
        fresh = [{"title": "Nvidia falls after export bill!", "link": "c"}, {"title": "Oracle wins contract", "link": "d"}]
        self.assertEqual([i["link"] for i in cn.merge_day(fresh, kept, 10)], ["c", "d", "b"])


class EventsAuto(unittest.TestCase):
    """עדכון אוטומטי של אירועים קריטיים (23.12): פרק בעמוד ישראל, ציר אירועים של חברה, תחזיות — רק אחרי בדיקה."""

    def setUp(self):
        import tempfile, shutil
        sys.path.insert(0, str(ROOT / "scripts"))
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        for p in ("content/site/ilmarket.json", "content/il/TEVA.json", "content/il-stocks/TEVA.json", "content/site/outlook.json",
                  "config/israel.json", "content/site/meta.json", "content/stocks/NVDA.json", "content/companies/NVDA.json"):
            (self.tmp / p).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / p, self.tmp / p)
        (self.tmp / "data").mkdir()
        self.day = "23.12.2026"
        il = {"days": [{"date": self.day, "items": [
            {"title": "Eisenkot sworn in as prime minister", "title_he": "איזנקוט הושבע לראש הממשלה", "what": "גדי איזנקוט הושבע ב-10.12 לראש הממשלה ה-15.",
             "why": "שינוי שלטוני.", "level": "עיקרי", "tickers": [], "link": "https://www.timesofisrael.com/x", "src": "Times of Israel"},
            {"title": "Teva workers halt production", "title_he": "עובדי טבע עצרו את הייצור", "what": "עובדי טבע בכפר סבא עצרו את ייצור האקמול בגלל סגירת מעבדות ופיטורי 150 עובדים.",
             "why": "סיכון תפעולי.", "level": "עיקרי", "tickers": [{"t": "TEVA", "how": "ישירות"}], "link": "https://www.walla.co.il/t", "src": "וואלה"}]}]}
        (self.tmp / "data/hotnews_il.json").write_text(json.dumps(il, ensure_ascii=False))
        (self.tmp / "data/hotnews.json").write_text(json.dumps({"days": []}))
        (self.tmp / "data/israel.json").write_text(json.dumps({"tickers": {"TEVA": {"cd": [["22.12", 1, 1, 1, 100.0, 1], ["23.12", 1, 1, 1, 101.0, 1]]}}}))
        self.ev = load_module("events")
        self.ev.ROOT = self.tmp
        import datetime as _dt
        self.now = _dt.datetime(2026, 12, 23, 20, 0, tzinfo=self.ev.TZ)

    def _ask(self, answers):
        ab = load_module("auto_brief")
        it = iter(answers)
        def fake(payload, key):
            a = next(it)
            return {"content": [{"type": "text", "text": json.dumps(a, ensure_ascii=False)}]}
        return mock.patch.dict(sys.modules, {"auto_brief": ab}), mock.patch.object(ab, "ask", side_effect=fake)

    def test_detect_and_update(self):
        geo = json.loads((self.tmp / "content/site/ilmarket.json").read_text())
        old = next(c for c in geo["chapters"] if c["id"] == "geo")["html"]
        new_geo = old.replace("<p>", "<p>גדי איזנקוט הושבע ב-10.12 לראש הממשלה ה-15 (Times of Israel, 23.12.2026). ", 1)
        teva = {"tl": [{"date": self.day, "text": "עובדי טבע בכפר סבא עצרו את ייצור האקמול בגלל סגירת מעבדות ופיטורי 150 עובדים", "cat": "strategy"}],
                "para": "<p>עובדי טבע בכפר סבא עצרו את ייצור האקמול בגלל סגירת מעבדות ופיטורי 150 עובדים (וואלה, 23.12.2026).</p>", "review": False}
        p1, p2 = self._ask([{"changed": True, "html": new_geo, "why": "ממשלה חדשה"}, teva])
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), p1, p2:
            log = self.ev.run(self.now)
        geo2 = json.loads((self.tmp / "content/site/ilmarket.json").read_text())
        self.assertIn("איזנקוט הושבע", next(c for c in geo2["chapters"] if c["id"] == "geo")["html"])
        tl = json.loads((self.tmp / "content/il-stocks/TEVA.json").read_text())["tl"][0]
        self.assertEqual((tl[0], tl[2], tl[3]), ("23.12.26", 1.0, "strategy"))
        self.assertTrue(json.loads((self.tmp / "content/il/TEVA.json").read_text())["s_market"].startswith('<p data-auto="events">'))
        st = json.loads((self.tmp / "data/events.json").read_text())
        self.assertEqual(len(st["done"]), 2)
        # ריצה שנייה — אותן ידיעות לא מטופלות שוב (בלי קריאות מודל)
        p1, p2 = self._ask([])
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), p1, p2:
            self.assertEqual(self.ev.run(self.now)["events"], 0)

    def test_manual_tl_date_does_not_crash(self):
        sp = self.tmp / "content/il-stocks/TEVA.json"
        st = json.loads(sp.read_text())
        st["tl"] = (st.get("tl") or []) + [["אחרי 30.12", "שורה ידנית", None, "strategy"]]
        sp.write_text(json.dumps(st, ensure_ascii=False))
        geo = json.loads((self.tmp / "content/site/ilmarket.json").read_text())
        old = next(c for c in geo["chapters"] if c["id"] == "geo")["html"]
        teva = {"tl": [{"date": self.day, "text": "עובדי טבע בכפר סבא עצרו את ייצור האקמול בגלל סגירת מעבדות ופיטורי 150 עובדים", "cat": "strategy"}], "para": "", "review": False}
        p1, p2 = self._ask([{"changed": False, "html": old}, teva])
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), p1, p2:
            self.ev.run(self.now)
        tl = json.loads(sp.read_text())["tl"]
        self.assertEqual(tl[0][0], "23.12.26")
        self.assertEqual(tl[-1][0], "אחרי 30.12")

    def test_invented_number_never_written_and_retried_later(self):
        bad = {"changed": True, "html": "<p>הריבית ירדה ל-2.75% (בנק ישראל).</p>"}
        p1, p2 = self._ask([bad, bad, bad, {"tl": []}])
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}), p1, p2:
            self.ev.run(self.now)
        geo = json.loads((self.tmp / "content/site/ilmarket.json").read_text())
        self.assertNotIn("2.75%", json.dumps(geo, ensure_ascii=False))

    def test_no_key_leaves_events_pending(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            self.ev.run(self.now)
        self.assertEqual(json.loads((self.tmp / "data/events.json").read_text())["done"], {})
class FeedpoolQuery(unittest.TestCase):
    def test_or_binds_adjacent_words_only(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        fp = load_module("feedpool")
        q = "EU Digital Markets Act Google OR Microsoft OR Amazon"
        self.assertFalse(fp.match("Judge blocks New York City delivery driver law in win for Amazon", q))
        self.assertTrue(fp.match("EU Digital Markets Act probe into Amazon marketplace", q))
        self.assertFalse(fp.match("Reuters: markets rally", "EU"))
        self.assertTrue(fp.match('בנק לאומי מעלה ריבית', 'בנק לאומי'))


class SessionStrictNews(unittest.TestCase):
    def test_foreign_stock_move_not_flagged_in_hot_news(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        ms = load_module("market_session")
        import datetime as _dt
        pre = _dt.datetime(2026, 12, 14, 11, 0, tzinfo=_dt.timezone.utc)
        self.assertEqual(ms.check_text("מניית ניסאן זינקה ב-13% לאחר דיווחים על מיזוג.", pre, ["אנבידיה", "NVDA"], strict=True), [])
        self.assertTrue(ms.check_text("מניית אנבידיה זינקה ב-3%.", pre, ["אנבידיה", "NVDA"], strict=True))
        self.assertTrue(ms.check_text("מניות וול סטריט ירדו בחדות.", pre, [], strict=True))


class SuperInvestorsFull(unittest.TestCase):
    """משקיעי-על (24.12): התיק המלא של כל קרן, המהלכים ברבעון והסיכום על פני הקרנות."""

    def x(self, rows):
        return "".join(f"<infoTable><nameOfIssuer>{n}</nameOfIssuer><cusip>{c}</cusip><value>{v}</value><shrsOrPrnAmt><sshPrnamt>{s}</sshPrnamt></shrsOrPrnAmt>{'<putCall>Put</putCall>' if p else ''}</infoTable>"
                       for n, c, v, s, p in rows)

    def test_portfolio_and_moves(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        c = load_module("collect_13f")
        cur = c.parse_full(self.x([("APPLE INC", "037833100", 600_000, 3000, 0), ("NEW CO", "111111111", 300_000, 1000, 0),
                                   ("APPLE INC", "037833100", 100_000, 500, 1), ("BANK", "222222222", 100_000, 900, 0)]))
        before = c.parse_full(self.x([("APPLE INC", "037833100", 500_000, 2000, 0), ("OLD CO", "333333333", 400_000, 100, 0),
                                      ("BANK", "222222222", 100_000, 1000, 0)]))
        p = c.portfolio(cur, before, {"037833100": "AAPL"})
        self.assertEqual((p["total"], p["n"]), (1_000_000, 3))
        self.assertEqual((p["top"][0]["t"], p["top"][0]["name"], p["top"][0]["w"], p["top"][0]["st"]), ("AAPL", "Apple Inc", 60.0, "added"))
        self.assertEqual([r["name"] for r in p["moves"]["new"]], ["New Co"])
        self.assertEqual([r["name"] for r in p["moves"]["exited"]], ["Old Co"])
        self.assertEqual([r["name"] for r in p["moves"]["cut"]], ["Bank"])
        agg = c.aggregate([{"he": "א", "port": p}, {"he": "ב", "port": p}])
        self.assertEqual((agg["buys"][0]["name"], len(agg["buys"][0]["funds"])), ("Apple Inc", 2))


class IdeasSpec(unittest.TestCase):
    """סוכן הרעיונות לפי ההגדרה (22.12): משקיעי-על בכל התיק, הפתעות בדוחות, העלאות דירוג, חוב בבדיקת העסק."""

    def setUp(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        self.i = load_module("ideas")
        import datetime as _dt
        self.today = _dt.date(2026, 12, 24)

    def test_full_13f_new_positions(self):
        full = {"funds": [{"cik": 1, "period": "2026-09-30", "filed": "2026-11-14", "he": "קרן", "quarter": "רבעון 3 2026", "stale": False,
                           "port": {"moves": {"new": [{"t": "ABT", "w": 2.5}, {"t": None, "w": 5}, {"t": "XYZ", "w": 0.3}]}}}]}
        seen = []
        out = self.i.signals_13f_full(full, seen, today=self.today)
        self.assertEqual([t for t, _ in out], ["ABT"])
        self.assertEqual(self.i.signals_13f_full(full, seen, today=self.today), [])  # אותו דוח — לא שוב

    def test_earnings_surprise(self):
        earn = {"tickers": {"MSFT": [{"rep_date": "2026-12-18", "eps_surprise": 8.1, "rev_yoy": 12.0}], "AAPL": [{"rep_date": "2026-12-18", "eps_surprise": 1.0, "rev_yoy": 5}]}}
        self.assertEqual([t for t, _ in self.i.signals_earnings(earn, self.today, [])], ["MSFT"])

    def test_upgrade_text_direction(self):
        res = {"tickers": {"NVDA": {"ud": [["22.12.2026", "Citi", "Hold", "Buy", "up", 0, 200]]}}}
        (_, x), = self.i.signals_upgrades(res, self.today, [])
        self.assertIn("מ-Hold ל-Buy", x["txt"])


class Rotation(unittest.TestCase):
    def test_rrg_quadrants(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        r = load_module("collect_rotation")
        import datetime as _dt
        days = [_dt.date(2026, 1, 1) + _dt.timedelta(days=i) for i in range(200)]
        spy = [(d, 100.0) for d in days]
        strong = [(d, 100.0 * (1.002 ** i)) for i, d in enumerate(days)]  # עולה מול השוק בקצב קבוע
        weak = [(d, 100.0 * (0.998 ** i)) for i, d in enumerate(days)]
        out = r.build({"SPY": spy, "XLK": strong, "XLE": weak, "XLF": strong, "XLV": weak, "XLI": strong, "XLU": weak})
        q = {s["t"]: s["q"] for s in out}
        self.assertEqual(q["XLE"] in ("lag", "weak", "improve"), True)
        self.assertTrue(next(s for s in out if s["t"] == "XLK")["ratio"] > 100)
        self.assertTrue(next(s for s in out if s["t"] == "XLE")["ratio"] < 100)
        self.assertEqual(len(next(s for s in out if s["t"] == "XLK")["trail"]), 6)


class IdeasV2(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        self.i = load_module("ideas")
        import datetime as _dt
        self.d = [_dt.date(2026, 1, 1) + _dt.timedelta(days=k) for k in range(260)]

    def test_regime(self):
        up = [(d, 100 + k * 0.5) for k, d in enumerate(self.d)]
        down = [(d, 300 - k * 0.5) for k, d in enumerate(self.d)]
        m = {"A": {"px": 10, "s50": 9, "s200": 8}, "B": {"px": 10, "s50": 9, "s200": 8}}
        self.assertEqual(self.i.regime(up, m)["state"], "up")
        self.assertEqual(self.i.regime(down, m)["state"], "down")
        self.assertEqual(self.i.regime(up, {"A": {"px": 8, "s50": 9, "s200": 7}})["state"], "caution")

    def test_exit_rule_and_scoreboard(self):
        rows = [(d, 100.0 + k if k < 200 else 300.0 - (k - 200) * 5) for k, d in enumerate(self.d)]
        ex = self.i.exit_rule(rows, self.d[150])
        self.assertTrue(ex and ex[0] > self.d[200])
        bench = [(d, 100.0) for d in self.d]
        ideas = [{"t": "X", "triggers": [{"k": "momentum"}], "entry": {"d": self.d[100].isoformat(), "px": 200.0, "spx": 100.0},
                  "last": {"ret": 10.0, "spx_ret": 0.0}}]
        sb = self.i.scoreboard(ideas, {"X": rows}, bench)
        self.assertEqual((sb["momentum"]["now"]["n"], sb["momentum"]["now"]["beat"], sb["momentum"]["m1"]["n"]), (1, 100, 1))

    def test_conviction(self):
        strong = {"triggers": [{"k": "momentum"}, {"k": "13f"}, {"k": "insider"}], "rs": 95, "now": {"pass": True, "rs": 95}, "sec": {"rev_yoy": 20, "ni_ttm_pos": True}, "ext": 8}
        weak = {"triggers": [{"k": "13f"}], "rs": 20, "now": {"pass": False}, "sec": {"rev_yoy": -5, "dil_yoy": 12, "ni_ttm_pos": False}, "ext": 40}
        self.assertGreater(self.i.conviction(strong), 80)
        self.assertLess(self.i.conviction(weak), 20)


class IdeasBacktestTest(unittest.TestCase):
    def test_run_bt_synthetic(self):
        import numpy as np
        import pandas as pd
        b = load_module("ideas_backtest")
        rng = np.random.default_rng(7)
        idx = pd.bdate_range("2022-01-03", periods=900)
        drift = np.linspace(-0.0005, 0.0015, 40)
        close = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(drift, 0.015, (900, 40)), axis=0)), index=idx, columns=[f"T{i}" for i in range(40)])
        bench = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.0004, 0.01, 900))), index=idx)
        trades, summ = b.run_bt(close, bench)
        self.assertTrue(trades)
        json.dumps({"s": summ, "r": trades})  # בלי טיפוסי numpy
        self.assertEqual(summ["n"], len(trades))
        per_day = {}
        for t in trades:
            per_day[t["d"]] = per_day.get(t["d"], 0) + 1
        self.assertLessEqual(max(per_day.values()), b.CAP_UP)
        self.assertTrue(all(t.get("exit_days", 0) <= 252 for t in trades))


class InsiderBuysTest(unittest.TestCase):
    def setUp(self):
        self.b = load_module("collect_insider_buys")

    def _doc(self, owner, icik, txs, title="Chief Financial Officer"):
        x = F4.replace("DOE JANE", owner).replace("Chief Financial Officer", title).replace("<ownershipDocument>", f"<ownershipDocument><issuer><issuerCik>{icik:010d}</issuerCik></issuer>", 1)
        return "<SEC-DOCUMENT>\n<XML>\n" + x.format("".join(txs)) + "\n</XML>\n</SEC-DOCUMENT>"

    def test_run_daily_index(self):
        idx = ("Form Type   Company Name   CIK   Date Filed   File Name\n----\n"
               "4                 ACME CORP                                                    111         20261222    edgar/data/111/0000000001-26-000001.txt\n"
               "4                 DOE JANE                                                     999         20261222    edgar/data/111/0000000001-26-000001.txt\n"
               "4                 ACME CORP                                                    111         20261222    edgar/data/111/0000000001-26-000002.txt\n"
               "4                 OTHER CO                                                     222         20261222    edgar/data/222/0000000001-26-000003.txt\n"
               "4/A               ACME CORP                                                    111         20261222    edgar/data/111/0000000001-26-000004.txt\n"
               "10-K              ACME CORP                                                    111         20261222    edgar/data/111/0000000001-26-000005.txt\n")
        docs = {"000001": self._doc("SMITH JOHN", 111, [f4tx("P", 1000, 50, "2026-12-19"), f4tx("S", 10, 50, "2026-12-19")]),
                "000002": self._doc("ROE RICHARD", 111, [f4tx("P", 3000, 50, "2026-12-18")], "Chief Executive Officer")}
        calls = []

        def get(url, _h):
            calls.append(url)
            if "form.20261222.idx" in url:
                return idx
            if "daily-index" in url:
                raise OSError("HTTP Error 404: Not Found")
            return docs[url.rsplit("-", 1)[-1].removesuffix(".txt")]
        with tempfile.TemporaryDirectory() as td:
            path = pathlib.Path(td) / "b.json"
            doc = self.b.run(dt.date(2026, 12, 24), {111: "ACME"}, getter=get, sleep=0, path=path)
            self.assertEqual(len(doc["buys"]), 2)
            self.assertEqual(sorted(b["v"] for b in doc["buys"]), [50000, 150000])  # רק P; המכירה לא
            self.assertEqual(doc["clusters"][0]["t"], "ACME")
            self.assertEqual(doc["clusters"][0]["n"], 2)
            self.assertIn("2026-12-22", doc["days_done"])
            n_forms = sum(1 for c in calls if "/Archives/edgar/data/" in c)
            self.assertEqual(n_forms, 2)  # אותה הגשה פעמיים באינדקס — נשלפת פעם אחת; מנפיק מחוץ ליקום — לא
            calls.clear()
            doc2 = self.b.run(dt.date(2026, 12, 24), {111: "ACME"}, getter=get, sleep=0, path=path)
            self.assertEqual(len(doc2["buys"]), 2)  # בלי כפילות, בלי שליפה חוזרת
            self.assertFalse([c for c in calls if "/Archives/edgar/data/" in c or "20261222" in c])

    def test_ideas_cluster_signal(self):
        i = load_module("ideas")
        ub = {"buys": [{"t": "ACME", "d": "2026-12-19", "who": "A", "role": "מנכ״ל", "v": 80000},
                       {"t": "ACME", "d": "2026-12-18", "who": "B", "role": "דירקטור", "v": 60000},
                       {"t": "SOLO", "d": "2026-12-18", "who": "C", "role": "דירקטור", "v": 500000},
                       {"t": "PLAN", "d": "2026-12-18", "who": "D", "role": "דירקטור", "v": 500000, "plan": True}]}
        ins = {"tickers": {"ACME": {"rows": [{"d": "2026-12-18", "who": "B", "role": "דירקטור", "k": "buy", "v": 60000}]}}}
        seen = []
        out = dict(i.signals_insiders(ins, dt.date(2026, 12, 24), seen, ub))
        self.assertEqual(out["ACME"]["cluster"], 2)
        self.assertIn("0.14", out["ACME"]["txt"])  # B פעם אחת, לא פעמיים
        self.assertNotIn("cluster", out["SOLO"])
        self.assertNotIn("PLAN", out)
        self.assertEqual(i.signals_insiders(ins, dt.date(2026, 12, 24), seen, ub), [])


class InvestorDetailTest(unittest.TestCase):
    def test_history_and_since(self):
        m = load_module("collect_13f")
        H = {}
        fl = [{"cik": 1, "acc": f"a{i}", "period": p} for i, p in enumerate(["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31"])]
        xml = {"a0": [("C1", 300), ("C2", 50)], "a1": [("C1", 200)], "a2": [("C2", 10)], "a3": [("C1", 100), ("C2", 10)]}
        mk = lambda rows: "".join(f"<infoTable><nameOfIssuer>X</nameOfIssuer><cusip>{c}</cusip><value>{s * 10}</value><shrsOrPrnAmt><sshPrnamt>{s}</sshPrnamt></shrsOrPrnAmt></infoTable>" for c, s in rows)  # noqa: E731
        n = m.fill_history(H, 1, fl, [10], fetch=lambda cik, acc: mk(xml[acc]))
        self.assertEqual(n, 4)
        self.assertEqual(m.fill_history(H, 1, fl, [10], fetch=lambda *a: 1 / 0), 0)  # כבר במטמון — בלי שליפה
        port = {"top": [{"cusip": "C1", "shares": 300}, {"cusip": "C2", "shares": 50}], "moves": {"new": [{"cusip": "C2", "shares": 50}]}}
        m.attach_history(port, H["1"], "2026-09-30")
        c1, c2 = port["top"]
        self.assertEqual(c1["since"], "2026-06-30")
        self.assertFalse(c1["before"])
        self.assertEqual(c2["since"], "2026-09-30")
        self.assertEqual([x[1] for x in c1["h"]], [100, 0, 200, 300])

    def test_map_missing(self):
        m = load_module("collect_13f")
        funds = [{"port": {"top": [{"t": None, "cusip": "X1"}, {"t": "AAPL", "cusip": "A"}], "moves": {}}}]
        extra = {}
        m.map_missing(funds, extra, figi=lambda cus, cache: cache.update({c: "XYZ" for c in cus}))
        self.assertEqual(funds[0]["port"]["top"][0]["t"], "XYZ")
        self.assertEqual(extra, {"X1": "XYZ"})

    def test_cards(self):
        import pandas as pd
        c = load_module("collect_cards")
        idx = pd.bdate_range("2025-01-01", "2026-12-23")
        s = pd.Series(range(1, len(idx) + 1), index=idx, dtype=float)
        calls = []

        def ask(payload, key):
            calls.append(1)
            return {"content": [{"type": "text", "text": '[{"t": "AAA", "he": "חברת תוכנה שמוכרת מנויים לעסקים."}, {"t": "BBB", "he": "נוסדה ב-1990."}]'}]}
        with tempfile.TemporaryDirectory() as td:
            path = pathlib.Path(td) / "c.json"
            r = c.run(dt.date(2026, 12, 24), {"AAA": "Aaa Inc", "BBB": ""}, {"AAA": s, "BBB": s},
                      lambda t: {"sector": "Technology", "recommendationKey": "buy", "targetMeanPrice": 10, "longBusinessSummary": "about", "revenueGrowth": 0.12},
                      key="k", ask=ask, path=path)
            d = json.loads(path.read_text(encoding="utf-8"))["cards"]
        self.assertEqual(r["desc"], 1)
        self.assertEqual(d["AAA"]["sector"], "טכנולוגיה")
        self.assertEqual(d["AAA"]["rev_g"], 12.0)
        self.assertIn("about", d["AAA"])
        self.assertNotIn("_sum", d["AAA"])
        self.assertNotIn("about", d["BBB"])  # מספר בתיאור — נדחה, ננסה שוב
        q = d["AAA"]["q"]["2026-09-30"]
        self.assertTrue(q[0] <= q[2] <= q[1])


class Rejects2512Test(unittest.TestCase):
    def test_teaser_title_via_aggregator_dropped(self):
        cn = load_module("collect_news")
        link = "https://www.fool.com/investing/2026/12/24/not-nvidia-not-broadcom-this-stock-gets-paid-either-way-in-the-ai-chip-war/?.tsrc=rss"
        self.assertFalse(cn.relevant("Not Nvidia. Not Broadcom. This Stock Gets Paid Either Way in the AI Chip War.", link, "Yahoo Finance"))
        self.assertTrue(cn.is_opinion("Fed holds rates steady", link, "Yahoo Finance"))
        for t in ("This stock market rally has legs, strategists say", "Nvidia stock jumps after earnings", "Fed cuts rates; stocks rally"):
            self.assertTrue(cn.relevant(t, "https://www.cnbc.com/2026/12/24/x.html", "CNBC"), t)

    def test_regulation_omission_is_not_an_error(self):
        r = load_module("collect_regulation")
        self.assertTrue(r.omission_only("המקור קובע שתקופת המעבר מסתיימת ב-1 בדצמבר 2028. התקציר משמיט את זה"))
        self.assertFalse(r.omission_only("התאריך שגוי: המקור אומר 26.02 ולא 26.03"))
        self.assertFalse(r.omission_only("התקציר משמיט את התנאי ולכן מטעה"))
        log = {"errors": []}
        pairs = [(0, {"text": "src", "kind": "Rule", "dates": []}, {"title_he": "", "what": "", "status": "", "dates": "", "impact": {}})]
        ans = '[{"i": 0, "error": true, "problem": "התקציר משמיט את תקופת המעבר"}]'
        with mock.patch.object(r, "ask", return_value={"content": [{"type": "text", "text": ans}]}):
            self.assertEqual(r.verify_reg(pairs, "m", "k", log), {})


class NewsDeepNotPortfolioTest(unittest.TestCase):
    def test_not_portfolio(self):
        nd = load_module("news_deep")
        self.assertTrue(nd.not_portfolio(["אין השפעה על אף מניה"]))
        self.assertTrue(nd.not_portfolio(["ניתוח חסר או קצר מדי", "אין השפעה על אף מניה"]))
        self.assertFalse(nd.not_portfolio(["ניתוח חסר או קצר מדי"]))
        self.assertFalse(nd.not_portfolio(["אין השפעה על אף מניה", "מספרים שלא במקור: 5%"]))


class BrokenDecimalTest(unittest.TestCase):
    def test_broken_decimal_in_source_counts(self):
        a = load_module("auto_brief")
        src = "Micron Technology (MU) reported record quarterly revenue of $63. 61 billion, but its shares fell 6."
        self.assertEqual(a.unknown_numbers("מיקרון דיווחה על הכנסות שיא של 63.61 מיליארד דולר", src), [])
        self.assertEqual(a.unknown_numbers("רכשה מניות ב-19.12 מיליארד דולר", "repurchased 25 million shares for $19. 12 billion in seven days"), [])
        self.assertEqual(a.unknown_numbers("הכנסות של 64.5 מיליארד", src), ["64.5"])  # מספר שלא במקור — עדיין נתפס


class OutlookSourceTest(unittest.TestCase):
    def test_outlook_url_must_be_an_event_link(self):
        ev = load_module("events")
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            (root / "content/site").mkdir(parents=True)
            (root / "content/site/outlook.json").write_text(json.dumps({"updated": "", "us": [], "eu": [], "asia": [], "il": []}), encoding="utf-8")
            ev.ROOT = root
            it = {"title": "Citi sets 2027 S&P 500 target at 8,300", "link": "https://www.cnbc.com/x", "_day": "20.12.2026", "src": "CNBC"}
            events = [(it, None)]
            good = {"region": "us", "house": "Citi", "index": "S&P 500", "target": 8300, "why": "<p>היעד 8,300.</p>", "date": "20.12.2026", "url": "https://www.cnbc.com/x"}
            bad = dict(good, house="Other", url="https://ceoeconomy.com/y")
            import datetime as _dt
            now = _dt.datetime(2026, 12, 21, 9, tzinfo=ev.TZ)
            with mock.patch.object(ev, "source_text", lambda it, dp: it["title"]), mock.patch.object(ev, "call", lambda *a, **k: {"items": [good, bad]}), mock.patch.object(ev, "html_errors", lambda *a, **k: []):
                ev.update_outlook(events, now, [5], {}, False)
            d = json.loads((root / "content/site/outlook.json").read_text(encoding="utf-8"))
            self.assertEqual([x["house"] for x in d["us"]], ["Citi"])


class Backtest13FTest(unittest.TestCase):
    def test_new_positions(self):
        import numpy as np
        import pandas as pd
        b = load_module("ideas_backtest")
        idx = pd.bdate_range("2025-01-01", periods=600)
        close = pd.DataFrame({"AAA": np.linspace(10, 30, 600), "BBB": np.linspace(30, 10, 600)}, index=idx)
        bench = pd.Series(np.linspace(100, 110, 600), index=idx)
        hist = {"1": {"2025-03-31": {"C1": 5}, "2025-06-30": {"C1": 5, "C2": 9}}, "2": {"2025-03-31": {}, "2025-06-30": {"C2": 3}}}
        r = b.bt_13f(close, bench, hist, {"C1": "AAA", "C2": "BBB"})
        self.assertEqual(r["n"], 1)  # BBB נפתחה אצל שתי קרנות באותו רבעון — עסקה אחת; AAA לא חדשה
        self.assertLess(r["m3"]["ret"], 0)
        self.assertEqual(r["m3"]["beat"], 0)


class AlertsNewKindsTest(unittest.TestCase):
    def test_superinv_cluster_idea(self):
        al = load_module("alerts")
        import datetime as _dt
        today = _dt.datetime.now(al.IL).date()
        iso = lambda n: (today - _dt.timedelta(days=n)).isoformat()  # noqa: E731
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            (root / "data").mkdir()
            (root / "content/companies").mkdir(parents=True)
            w = lambda p, o: (root / p).write_text(json.dumps(o, ensure_ascii=False), encoding="utf-8")  # noqa: E731
            w("data/stocks.json", {"tickers": {"AAA": {"px": {"d1": 1, "last": 10}, "pxDate": "01.01.2026"}}})
            w("data/research.json", {"tickers": {}})
            w("content/companies/AAA.json", {"he": "איי"})
            w("data/alerts_state.json", {"seen": {}})
            w("data/superinvestors.json", {"funds": [{"he": "קרן", "filed": iso(2)}], "by_ticker": {"AAA": [{"fund": "קרן", "quarter": "רבעון 3 2026", "status": "new"}]}})
            w("data/insider_buys.json", {"clusters": [{"t": "AAA", "n": 2, "v": 3e6, "d1": iso(5), "d2": iso(3)}, {"t": "ZZZ", "n": 2, "v": 1e6, "d1": iso(5), "d2": iso(3)}]})
            w("data/ideas.json", {"ideas": [{"t": "BBB", "name": "Bee", "score": 80, "date": iso(0), "triggers": [{"txt": "מומנטום"}]}, {"t": "CCC", "name": "Cee", "exit": {"d": iso(1), "why": "סגירה מתחת לממוצע 50 יום", "ret": -2, "spx_ret": 1}}]})
            al.ROOT = root
            al.main()
            kinds = sorted(a["kind"] for a in json.loads((root / "data/alerts.json").read_text(encoding="utf-8"))["items"])
        self.assertEqual(kinds, ["cluster", "idea", "idea", "superinv"])  # ZZZ (2 אנשים, מחוץ לתיק) — לא


class Rejects2812Test(unittest.TestCase):
    def test_topics_raised_is_not_a_price_move(self):
        ms = load_module("market_session")
        pre = dt.datetime(2026, 12, 28, 11, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(ms.check_text("נושאים נוספים שעלו הם מימון חברות הבינה המלאכותית ואנבידיה.", pre, ["אנבידיה"], strict=True), [])
        self.assertEqual(ms.check_text("שאלות על ההוצאות שעלו לדיון פגעו באנבידיה בעבר.", pre, ["אנבידיה"], strict=True), [])
        self.assertTrue(ms.check_text("מניות אנבידיה עלו בחדות.", pre, ["אנבידיה"], strict=True))  # תנועה אמיתית — עדיין נתפסת

    def test_model_refusal_is_meta(self):
        ap = load_module("auto_pages")
        txt = "כתיבת פסקה כזו עם מספרים הייתה דורשת להמציא אותם. לכן אני מחזיר ללא תוכן."
        self.assertTrue(ap.sentence_extra(txt))

    def test_no_market_job_for_country_without_index(self):
        src = (ROOT / "scripts/auto_pages.py").read_text(encoding="utf-8")
        self.assertIn('if cc.get("index"):', src)
        cfg = json.loads((ROOT / "config/pages.json").read_text(encoding="utf-8"))
        self.assertFalse(cfg["countries"]["north-korea"].get("index"))
        reg = (ROOT / "content/site/regions.json").read_text(encoding="utf-8")
        self.assertNotIn("אני מחזיר", reg)

    def test_events_call_retries_on_no_json(self):
        ev = load_module("events")
        import auto_brief
        calls = []

        def fake_ask(body, key):
            calls.append(body["max_tokens"])
            return {"content": [{"type": "text", "text": "אין לי" if len(calls) == 1 else '{"ok": 1}'}]}
        old, auto_brief.ask = auto_brief.ask, fake_ask
        had = os.environ.get("ANTHROPIC_API_KEY")  # ב-CI של בקשת מיזוג המשתנה קיים וריק
        os.environ["ANTHROPIC_API_KEY"] = had or "x"
        try:
            log = {}
            B = type("B", (), {"left": 3})()
            self.assertEqual(ev.call("p", "m", B, log, 1000), {"ok": 1})
            self.assertEqual(calls, [1000, 2000])
            self.assertFalse(log.get("errors"))
        finally:
            auto_brief.ask = old
            if had is None:
                os.environ.pop("ANTHROPIC_API_KEY", None)
            else:
                os.environ["ANTHROPIC_API_KEY"] = had

    def test_main_news_numbers_from_hebrew_summary(self):
        src = (ROOT / "scripts/news_ai.py").read_text(encoding="utf-8")
        self.assertIn('x["title"] + " " + (x.get("he") or "")', src)
        self.assertIn("main item not portfolio", src)


class Feeds2812Test(unittest.TestCase):
    def test_every_direct_feed_is_an_allowed_free_source(self):
        cn = load_module("collect_news")
        for src, url, *_ in cn.DIRECT_IL + cn.DIRECT_VC:
            self.assertTrue(cn.allowed(src, url), src)
        self.assertGreaterEqual(len(cn.DIRECT_IL), 14)
        self.assertGreaterEqual(len(cn.DIRECT_VC), 8)
        self.assertFalse(any("RssFeedsKalkala" in u for _, u, *_ in cn.DIRECT_IL))  # הכתובת הישנה — חדשות כלליות


class BriefPublic2812Test(unittest.TestCase):
    def test_market_state_internal_terms_and_source_tag(self):
        a = load_module("auto_brief")
        self.assertTrue(a.session_state("השוק האמריקאי סגור ליום שני, והמדדים עלו"))
        self.assertTrue(a.session_state("בישראל המסחר סגור והמדדים יציבים"))
        self.assertFalse(a.session_state("וול סטריט סגורה היום לרגל חג המולד"))
        self.assertFalse(a.session_state("המדד נסגר בעלייה של 0.7%"))
        self.assertTrue(a.INTERNAL.search("כלל היציאה הופעל במניות"))
        self.assertEqual(a.public_text("הדאו ב-50,539.15 (+0.86%) (נתוני שוק)."), "הדאו ב-50,539.15 (+0.86%).")
        self.assertEqual(a.public_text("שאלות על מימון (נתוני שוק; Yahoo Finance)."), "שאלות על מימון (Yahoo Finance).")
        self.assertEqual(a.public_text("ידיעה (CNBC)."), "ידיעה (CNBC).")

    def test_published_brief_is_clean(self):
        b = json.loads((ROOT / "content/site/brief.json").read_text(encoding="utf-8"))
        txt = b["headline"] + " ".join(p[0] + p[1] for p in b["points"])
        self.assertNotIn("נתוני שוק", txt)
        self.assertNotIn("התראות מערכת", txt)
        self.assertNotIn("כלל היציאה", txt)

    def test_alert_text_is_public(self):
        src = (ROOT / "scripts/alerts.py").read_text(encoding="utf-8")
        self.assertNotIn('f"כלל היציאה הופעל', src)
        self.assertIn("הגיע לנקודת יציאה", src)


class Rejects3012Test(unittest.TestCase):
    def test_deal_terms_undisclosed_is_a_fact_not_meta(self):
        cn = load_module("collect_news")
        self.assertIsNone(cn.meta_hit("החברה נרכשה על ידי קרן פרטית; סכום העסקה לא פורט."))
        self.assertIsNone(cn.meta_hit("תנאי העסקה לא פורסמו."))
        self.assertTrue(cn.meta_hit("הכותרת אינה מפרטת את הסכום."))
        self.assertTrue(cn.meta_hit("הסיבה לא פורטה בידיעה, כנראה בגלל..."))

    def test_long_explanation_is_trimmed_not_rejected(self):
        cn = load_module("collect_news")
        long = "ישראכרט רוכשת את בנק וואן זירו. " * 20
        t = cn.fit_len(long, 420)
        self.assertLessEqual(len(t), 420)
        self.assertTrue(t.endswith("."))
        it = {"title": "Isracard buying One Zero Bank", "ctx": {}}
        o2 = cn.salvage_explained({"what": long, "why": "משפט קצר על ההשלכות לענף הבנקאות בישראל.", "tickers": []}, it)
        self.assertIsNotNone(o2)
        self.assertLessEqual(len(o2["what"]), 420)

    def test_json_with_raw_newline_in_string(self):
        a = load_module("auto_brief")
        self.assertEqual(a._parse_json('{"a": "שורה\nשנייה"}'), {"a": "שורה\nשנייה"})


class TitleNumbersHe3012Test(unittest.TestCase):
    def test_approx_prefix_and_construct_forms(self):
        cn = load_module("collect_news")
        en = "Two Koi founders leave Palo Alto 8 months after acquisition"
        self.assertEqual(cn.lost_title_numbers(en, "שני מייסדי קוי עוזבים את פאלו אלטו כשמונה חודשים אחרי הרכישה"), [])
        self.assertEqual(cn.lost_title_numbers("8 key takeaways", "שמונת הלקחים המרכזיים"), [])
        self.assertEqual(cn.lost_title_numbers(en, "שני מייסדי קוי עוזבים את פאלו אלטו חודשים אחרי הרכישה"), ["8"])  # חסר באמת — עדיין נתפס


class RegStatus3112Test(unittest.TestCase):
    def test_status_outside_list_is_mapped_not_rejected(self):
        r = load_module("collect_regulation")
        self.assertEqual(r.norm_status("טיוטת תקנות"), "הצעה")
        self.assertEqual(r.norm_status("הנחיה"), "הודעה")
        self.assertEqual(r.norm_status("אכיפה"), "חקירה/תביעה")
        self.assertEqual(r.norm_status("נכנס לתוקף"), "בתוקף")
        self.assertEqual(r.norm_status("כלל סופי"), "כלל סופי")
        self.assertEqual(r.norm_status(None), "הודעה")


class Clamp52Test(unittest.TestCase):
    def test_price_above_stale_high_extends_range(self):
        cc = load_module("collect_cards")
        self.assertEqual(cc.clamp52({"px": 137.38, "hi52": 133.97, "lo52": 72.8})["hi52"], 137.38)
        self.assertEqual(cc.clamp52({"px": 58.55, "hi52": 165.3, "lo52": 60.12})["lo52"], 58.55)
        self.assertEqual(cc.clamp52({"px": 100, "hi52": 120, "lo52": 80}), {"px": 100, "hi52": 120, "lo52": 80})


class TopicsTest(unittest.TestCase):
    def test_hebrew_word_start_and_themes(self):
        T = load_module("topics")
        self.assertEqual(T.match("הזכויות לא מסתכמות בקצבאות ביטוח לאומי"), [])
        self.assertIn("geopolitics", T.match("הצבא האמריקאי תקף"))
        self.assertIn("memory", T.match("Micron sold out of HBM for 2027"))
        self.assertIn("tariffs", T.match("טראמפ מטיל מכס של 15% על נחושת"))
        self.assertNotIn("ai_credit", T.match("Oracle bond sale"))  # חוב בלי AI — לא בנושא
        self.assertIn("ai_credit", T.match("Oracle bond sale to fund OpenAI chips"))

    def test_build_counts_history_and_fair_change(self):
        T = load_module("topics")
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            (root / "data").mkdir(); (root / "content/site").mkdir(parents=True)
            (root / "content/site/meta.json").write_text(json.dumps({"portfolio": ["MU"]}), encoding="utf-8")
            now = dt.datetime(2026, 12, 31, 12, tzinfo=dt.timezone(dt.timedelta(hours=2)))
            items = []
            for k in range(14):
                d = (now.date() - dt.timedelta(days=k)).isoformat()
                for j in range(10):
                    items.append({"title": ("Micron HBM" if (k < 7 or j < 2) else "Other news") + f" {k}-{j}", "link": f"https://x/{k}/{j}", "t": d + "T10:00+02:00"})
            items.append(dict(items[0]))  # כפילות — נספרת פעם אחת
            (root / "data/feedpool.json").write_text(json.dumps({"items": items}), encoding="utf-8")
            (root / "data/company_news.json").write_text(json.dumps({"tickers": {"MU": {"direct": [["31.12.2026", "מיקרון מכרה את כל ה-HBM", "", "pos", 2, "CNBC", "https://x/a", "", "Micron HBM sold out", ""]]}}}), encoding="utf-8")
            T.ROOT = root
            out = T.build(now)
            m = next(x for x in out["themes"] if x["id"] == "memory")
            self.assertEqual(m["n7"], 70)
            self.assertEqual(m["p7"], 14)
            self.assertEqual(m["chg"], 400)  # 100% מהחדשות מול 20% — חלק מכלל החדשות
            self.assertEqual([list(x) for x in m["tickers"]], [["MU", 1]])
            self.assertEqual(m["tone"], {"pos": 1})
            (root / "data/topics.json").write_text(json.dumps(out), encoding="utf-8")
            (root / "data/feedpool.json").write_text(json.dumps({"items": items[:10]}), encoding="utf-8")  # הימים הישנים יצאו מהמאגר
            out2 = T.build(now)
            m2 = next(x for x in out2["themes"] if x["id"] == "memory")
            self.assertEqual(m2["n7"], 70)  # ההיסטוריה לא נמחקה


class NewYear0101Test(unittest.TestCase):
    def test_treasury_new_year_file_missing_uses_last_year(self):
        cd = load_module("collect_data")
        csv_txt = "Date,3 Mo,6 Mo,1 Yr,2 Yr,5 Yr,10 Yr,30 Yr\n12/31/2026,3.6,3.55,3.5,3.4,3.6,4.1,4.7\n12/30/2026,3.6,3.55,3.5,3.4,3.6,4.1,4.7\n"

        def fake(url, *a, **k):
            if "/2027/" in url:
                raise OSError("HTTP Error 404: Not Found")
            return csv_txt
        old = cd.http_get
        cd.http_get = fake
        try:
            out = cd.treasury_curve(dt.date(2027, 1, 1))
        finally:
            cd.http_get = old
        self.assertTrue(out)

    def test_13f_does_not_go_back_to_older_report(self):
        src = (ROOT / "scripts/collect_13f.py").read_text(encoding="utf-8")
        self.assertIn('fl[0]["period"] < old["period"]', src)
        cfg = json.loads((ROOT / "config/superinvestors.json").read_text(encoding="utf-8"))
        ps = next(f for f in cfg["funds"] if f["cik"] == 1336528)
        self.assertIn(2026053, ps.get("ciks", []))


class VcNotRelevant0101Test(unittest.TestCase):
    def test_not_relevant_without_text_is_not_rejected(self):
        cn = load_module("collect_news")
        cn.MARKET = "vc"
        try:
            it = {"title": "מסיבה לא ברורה מכונות קפה ומעברי חצייה עושים לכם את זה", "he": True, "ctx": {}}
            errs, v = cn.check_explained({"title_he": "", "what": "", "why": "", "tickers": [], "level": "לא רלוונטי"}, it, {})
            self.assertFalse(any("אורך" in e for e in errs), errs)
            self.assertEqual(v["level"], "לא רלוונטי")
            errs, _ = cn.check_explained({"title_he": "", "what": "", "why": "", "tickers": [], "level": "משני"}, it, {})
            self.assertTrue(any("אורך" in e for e in errs))  # ידיעה רלוונטית חייבת הסבר
        finally:
            cn.MARKET = "us"
