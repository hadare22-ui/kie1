"""בודק נתונים — רץ אחרי האיסוף ולפני שמירה ופרסום. נתון שלא עובר — לא עולה לאתר: מוחזר הערך התקין האחרון
(מהגרסה הקודמת ב-git), והבעיה נרשמת ב-.run_problems.json לתיקון אוטומטי.

בדיקות:
  מניות — מחיר חיובי; הסגירה האחרונה בנרות = המחיר; השינוי היומי = שתי הסגירות האחרונות; המחיר בתוך טווח 52 השבועות;
          תאריך המחיר לא ישן ביותר מ-4 ימים מהמניה העדכנית ביותר.
  מדדים ותשואות — השוואה למקור שני רשמי (FRED) באותו תאריך: S&P 500, נאסד״ק, דאו, VIX, תשואת 10 שנים.
שימוש: python3 scripts/audit.py [--data data] [--no-fred]   → יציאה 0 תמיד (מתקן ורושם); מדפיס סיכום.
"""
import argparse
import csv
import datetime as dt
import io
import json
import pathlib
import subprocess
import sys
import urllib.request

TOL_PX = 0.011        # דולר/יחידה — עיגול
TOL_D1 = 0.06         # נקודות אחוז
TOL_FRED = {"SPX": ("SP500", 0.003), "DJI": ("DJIA", 0.003), "COMP": ("NASDAQCOM", 0.003), "VIX": ("VIXCLS", 0.02)}
TOL_10Y = 0.06        # נקודות אחוז


def pdate(s):
    return dt.datetime.strptime(s, "%d.%m.%Y").date()


def check_stock(t, s):
    """רשימת בעיות במניה אחת (ריקה = תקין)."""
    bad = []
    px = (s.get("px") or {}).get("last")
    if not isinstance(px, (int, float)) or px <= 0:
        return [f"{t}: מחיר לא תקין ({px})"]
    cd = s.get("cd") or []
    if cd and abs(cd[-1][4] - px) > max(TOL_PX, px * 0.0005):
        bad.append(f"{t}: הסגירה בנרות ({cd[-1][4]}) שונה מהמחיר ({px})")
    d1 = (s.get("px") or {}).get("d1")
    if len(cd) >= 2 and isinstance(d1, (int, float)) and cd[-2][4] > 0:
        calc = (cd[-1][4] / cd[-2][4] - 1) * 100
        if abs(calc - d1) > TOL_D1:
            bad.append(f"{t}: שינוי יומי {d1}% לא תואם לנרות ({calc:.2f}%)")
    w = s.get("w52")
    if w and not (w[0] * 0.995 <= px <= w[1] * 1.005):
        bad.append(f"{t}: המחיר {px} מחוץ לטווח 52 השבועות {w}")
    return bad


FRED_DOWN = False


def fred_last(sid):
    """חודש אחרון בלבד (הסדרה המלאה כבדה ואיטית). FRED לא עונה פעם אחת — מדלגים על כל ההשוואה בריצה הזו."""
    global FRED_DOWN
    if FRED_DOWN:
        raise RuntimeError("FRED לא זמין")
    since = (dt.date.today() - dt.timedelta(days=35)).isoformat()
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={since}"
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (kie1-audit)"}), timeout=20)
    except Exception:
        FRED_DOWN = True
        raise
    with r:
        rows = list(csv.reader(io.StringIO(r.read().decode())))
    out = {}
    for row in rows[1:]:
        try:
            out[dt.date.fromisoformat(row[0])] = float(row[1])
        except (ValueError, IndexError):
            continue
    return out


def check_vs_fred(indices, rates, fetch=fred_last):
    """השוואה ל-FRED באותו תאריך בלבד (FRED מתעדכן ביום עסקים אחד באיחור — אם אין תאריך משותף, מדלגים)."""
    bad, checked = [], 0
    for k, (sid, tol) in TOL_FRED.items():
        it = indices.get(k)
        if not it:
            continue
        try:
            ser = fetch(sid)
        except Exception:  # noqa: BLE001 — המקור השני לא זמין: לא נכשלים בגללו
            continue
        spark = it.get("spark") or []
        d = pdate(it["date"])
        # בודקים את הסגירה של היום הקודם מהסדרה (spark[-2]) מול FRED, ואת היום האחרון אם כבר קיים ב-FRED
        pairs = [(d, it["px"]["last"])]
        if it.get("prevDate") and len(spark) >= 2:  # FRED מתעדכן באיחור — בריצת הלילה רק היום הקודם כבר קיים בו
            pairs.append((pdate(it["prevDate"]), spark[-2]))
        for day, val in pairs:
            if day in ser and val:
                checked += 1
                if abs(val / ser[day] - 1) > tol:
                    bad.append(f"{k}: {val} מול FRED {ser[day]} ב-{day:%d.%m}")
    y = ((rates.get("us_live") or {}).get("UST10Y") or {})
    if y.get("v") is not None and y.get("date"):
        try:
            ser = fetch("DGS10")
            day = pdate(y["date"])
            if day in ser:
                checked += 1
                if abs(y["v"] - ser[day]) > TOL_10Y:
                    bad.append(f"UST10Y: {y['v']} מול FRED {ser[day]} ב-{day:%d.%m}")
        except Exception:  # noqa: BLE001
            pass
    return bad, checked


def previous_version(path):
    """הגרסה השמורה האחרונה של הקובץ (git HEAD) — הערך התקין האחרון."""
    try:
        return json.loads(subprocess.run(["git", "show", f"HEAD:{path}"], capture_output=True, text=True, check=True).stdout)
    except Exception:  # noqa: BLE001
        return None


def record(problems):
    p = pathlib.Path(".run_problems.json")
    items = json.loads(p.read_text(encoding="utf-8")).get("items", []) if p.exists() else []
    items.append({"step": "בודק הנתונים (audit)", "rc": 0, "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                  "tail": "\n".join(problems)[-4000:]})
    p.write_text(json.dumps({"items": items}, ensure_ascii=False, indent=1), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data")
    ap.add_argument("--no-fred", action="store_true")
    a = ap.parse_args()
    D = pathlib.Path(a.data)
    S = json.loads((D / "stocks.json").read_text(encoding="utf-8"))
    I = json.loads((D / "indices.json").read_text(encoding="utf-8"))
    R = json.loads((D / "rates.json").read_text(encoding="utf-8")) if (D / "rates.json").exists() else {}
    problems, restored = [], []

    stocks = S.get("tickers", {})
    newest = max(pdate(s["pxDate"]) for s in stocks.values())
    prev = (previous_version(f"{a.data}/stocks.json") or {}).get("tickers", {})
    for t, s in list(stocks.items()):
        bad = check_stock(t, s)
        if (newest - pdate(s["pxDate"])).days > 4:
            bad.append(f"{t}: תאריך המחיר {s['pxDate']} ישן מ-{newest:%d.%m.%Y}")
        if bad:
            problems += bad
            if prev.get(t) and not check_stock(t, prev[t]):
                stocks[t] = prev[t]
                restored.append(t)
    # מניות עמוד ישראל — אותן בדיקות; מניה שנכשלה חוזרת לערך התקין האחרון, ואם אין — יוצאת מהקובץ
    il_restored = []
    IL = json.loads((D / "israel.json").read_text(encoding="utf-8")) if (D / "israel.json").exists() else None
    if IL and IL.get("tickers"):
        il = IL["tickers"]
        il_newest = max(pdate(s["pxDate"]) for s in il.values())
        il_prev = (previous_version(f"{a.data}/israel.json") or {}).get("tickers", {})
        for t, s in list(il.items()):
            bad = check_stock(t, s)
            pp = ((il_prev.get(t) or {}).get("px") or {}).get("last")
            if isinstance(pp, (int, float)) and pp > 0 and not 0.5 <= s["px"]["last"] / pp <= 2:  # למשל אגורות שלא הומרו (פי 100)
                bad.append(f"{t}: המחיר {s['px']['last']} רחוק מהמחיר הקודם {pp}")
            if (il_newest - pdate(s["pxDate"])).days > 4:
                bad.append(f"{t}: תאריך המחיר {s['pxDate']} ישן מ-{il_newest:%d.%m.%Y}")
            if bad:
                problems += [f"ישראל {b}" for b in bad]
                if il_prev.get(t) and not check_stock(t, il_prev[t]):
                    il[t] = il_prev[t]
                else:
                    del il[t]
                il_restored.append(t)
        if il_restored:
            (D / "israel.json").write_text(json.dumps(IL, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            restored += [f"ישראל {t}" for t in il_restored]
    fb, n = ([], 0) if a.no_fred else check_vs_fred(I.get("items", {}), R)
    if fb:
        problems += fb
        prev_i = (previous_version(f"{a.data}/indices.json") or {}).get("items", {})
        for line in fb:
            k = line.split(":")[0]
            if k in I.get("items", {}) and k in prev_i:
                I["items"][k] = prev_i[k]
                restored.append(k)
            elif k in I.get("items", {}):
                del I["items"][k]
    if restored:
        (D / "stocks.json").write_text(json.dumps(S, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        (D / "indices.json").write_text(json.dumps(I, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if problems:
        record(problems + [f"הוחזר הערך התקין האחרון: {', '.join(restored) or '—'}"])
    print(json.dumps({"audit": "problems" if problems else "ok", "stocks": len(stocks), "fred_checked": n,
                      "problems": problems[:20], "restored": restored}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
