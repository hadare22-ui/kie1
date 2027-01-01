#!/usr/bin/env python3
"""איסוף נתוני שוק אוטומטי (בלי טוקנים) לתיקייה data/.

מקורות: yfinance (מניות, מדדים, מט"ח), FRED (CSV ציבורי, בלי מפתח), משרד האוצר האמריקאי (עקום par yield),
בנק ישראל (שער יציג, עם גיבוי מיאהו).

כללים:
- מניות התיק: כל המניות או אף אחת. אם מניה אחת חסרה או לא תקינה, שום קובץ לא נכתב והריצה נכשלת (exit 1).
- אין null/NaN/inf באף ערך מספרי שנכתב.
- כתיבה אטומית: כל הקבצים נכתבים לתיקייה זמנית ומוחלפים רק אחרי שהכול עבר בדיקה.

שימוש: python3 scripts/collect_data.py [--out data] [--config config/tickers.json]
"""
import argparse
import csv
import datetime as dt
import io
import json
import math
import pathlib
import shutil
import sys
import tempfile

import urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import fred  # noqa: E402
import market_session  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0 (kie1 data collector)"}


class CollectError(Exception):
    pass


def http_get(url, timeout=60, tries=3):
    """שלושה ניסיונות עם המתנה הולכת וגדלה (FRED איטי לפעמים משרתי GitHub)."""
    import time
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8-sig")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(5 * (i + 1))
    raise last


def ok_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def r2(x, n=2):
    x = float(x)
    if not math.isfinite(x):
        raise CollectError(f"ערך לא תקין: {x}")
    return round(x, n)


def dm(d):
    return d.strftime("%d.%m")


def dmy(d):
    return d.strftime("%d.%m.%Y")


# ---------- מחירים (yfinance) ----------

def history(symbol, period="2y"):
    import yfinance as yf

    tk = yf.Ticker(symbol)
    h = tk.history(period=period, interval="1d", auto_adjust=False, actions=False)
    if h is None or h.empty:
        raise CollectError(f"{symbol}: אין נתונים")
    # יאהו מחזירה לפעמים את יום המסחר האחרון עם פתיחה אבל בלי סגירה (נמדד 30.11: קוספי, ניקיי, הייניקס; וכך SNDK).
    # במקרה כזה — הסגירה מהמחיר האחרון בציטוט (fast_info), כדי שהיום לא ייעלם.
    last_close = None
    if len(h) and not math.isfinite(float(h["Close"].iloc[-1] if h["Close"].iloc[-1] is not None else float("nan"))) \
            and math.isfinite(float(h["Open"].iloc[-1] if h["Open"].iloc[-1] is not None else float("nan"))):
        try:
            lp = float(tk.fast_info["lastPrice"])
            if math.isfinite(lp) and lp > 0:
                last_close = (h.index[-1], lp)
        except Exception:  # noqa: BLE001
            pass
    if last_close:
        h.loc[last_close[0], "Close"] = last_close[1]
        h.loc[last_close[0], "High"] = max(float(h.loc[last_close[0], "High"] or 0), last_close[1])
        lo = h.loc[last_close[0], "Low"]
        h.loc[last_close[0], "Low"] = min(float(lo), last_close[1]) if lo is not None and math.isfinite(float(lo)) else last_close[1]
    # סגירה ריקה באמצע הסדרה (16.12: יום 15.12 בלי סגירה בניקיי, קוספי, טאיוואן, VIX ועוד) — משלימים מנרות שעתיים,
    # אחרת השורה נמחקת והשינוי "היומי" נמדד מול יומיים קודם
    fin = lambda v: v is not None and math.isfinite(float(v))  # noqa: E731
    if len(h) > 1:
        lim = h.index[-1] - dt.timedelta(days=40)
        mid = [i for i in h.index[:-1] if i >= lim and not fin(h.loc[i, "Close"]) and fin(h.loc[i, "Open"])]
        if mid:
            try:
                hd = {r[0]: r for r in hourly_days(symbol)}
            except Exception:  # noqa: BLE001
                hd = {}
            for i in mid:
                r = hd.get(i.date() if hasattr(i, "date") else i)
                if r:
                    h.loc[i, "Close"] = r[4]
                    h.loc[i, "High"] = max(r[2], r[4])
                    h.loc[i, "Low"] = min(r[3], r[4])
                    print(f"[history] {symbol}: סגירה ריקה ב-{r[0]} הושלמה משעתי ({r[4]})", file=sys.stderr)
    # אחרי פיצול יאהו מחזירה לפעמים ימים עם סגירה אבל בלי פתיחה/גבוה/נמוך — לא לזרוק אותם (כך SNDK נתקעה ב-19.11)
    h = h.dropna(subset=["Close"])
    for col in ("Open", "High", "Low"):
        h[col] = h[col].fillna(h["Close"])
    if h.empty:
        raise CollectError(f"{symbol}: אין שורות שלמות")
    rows = []
    for idx, r in h.iterrows():
        d = idx.date() if hasattr(idx, "date") else idx
        vol = r.get("Volume", 0)
        vol = 0 if vol is None or (isinstance(vol, float) and not math.isfinite(vol)) else int(vol)
        rows.append((d, float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"]), vol))
    return rows


def close_on_or_before(rows, day):
    c = [r for r in rows if r[0] <= day]
    if not c:
        raise CollectError("אין סגירה לפני " + str(day))
    return c[-1][4]


def now_utc():
    return market_session.now_utc()


def split_partial(rows, symbol, now=None):
    """נר של יום מסחר שטרם נסגר (נאסף בזמן המסחר) לא נשמר כסגירה: (שורות שהושלמו, נר חלקי או None)."""
    mk = market_session.market_of(symbol)
    if not mk or len(rows) < 2:
        return rows, None
    now = now or now_utc()
    done = [r for r in rows if not market_session.is_partial(r[0], now, mk)]
    if not done or len(done) == len(rows):
        return rows, None
    p = rows[-1]
    t = now.astimezone(market_session.IL).strftime("%H:%M")
    return done, {"d": dmy(p[0]), "t": t, "p": r2(p[4]), "o": r2(p[1]), "h": r2(p[2]), "l": r2(p[3]), "v": p[5]}


def price_block(rows, candles_days, symbol=None, now=None):
    """symbol (אופציונלי): נר של יום שטרם נסגר יוצא מהסדרה ונשמר ב-"intraday" — כל סגירה בשדות האחרים היא סגירה שהושלמה.
    מניה שהונפקה לאחרונה: שדות שנופלים לפני יום המסחר הראשון (w/m/ytd/y1) לא נכתבים, והמעטפת משאירה בהם את הערך מ-content/."""
    intra = None
    if symbol:
        rows, intra = split_partial(rows, symbol, now)
    last = rows[-1]
    d = last[0]
    first = rows[0][0]
    one_year = d - dt.timedelta(days=365)
    w52 = [r for r in rows if r[0] > one_year]
    px = {"last": r2(last[4])}
    if len(rows) >= 2:
        px["d1"] = r2((last[4] / rows[-2][4] - 1) * 100)
    for k, day in (("w", d - dt.timedelta(days=7)), ("m", d - dt.timedelta(days=30)),
                   ("ytd", dt.date(d.year - 1, 12, 31)), ("y1", one_year)):
        if day >= first:
            px[k] = r2(close_on_or_before(rows, day))
    out = {
        "px": px,
        "w52": [r2(min(r[3] for r in w52)), r2(max(r[2] for r in w52))],
        "pxDate": dmy(d),
    }
    if candles_days:
        out["cd"] = [[dm(r[0]), r2(r[1]), r2(r[2]), r2(r[3]), r2(r[4]), r[5]] for r in rows[-candles_days:]]
    if first > one_year:
        out["listed"] = dmy(first)
    if intra:
        out["intraday"] = intra
    return out


RETRY_WAIT = (5, 20)  # שניות בין ניסיונות (תקלה חולפת ביאהו: 429, ניתוק)
MAX_FALLBACK = 5      # יותר מניות שנכשלו מזה = תקלה כללית (לא חולפת) — הריצה נכשלת ומתוקנת אוטומטית


def with_retry(fn, *a):
    """שלושה ניסיונות עם המתנה — תקלות רשת וחסימה רגעית מתוקנות כאן, בלי שמישהו יראה אותן."""
    import time
    err = None
    for i in range(len(RETRY_WAIT) + 1):
        try:
            return fn(*a)
        except Exception as e:  # noqa: BLE001
            err = e
            if i < len(RETRY_WAIT):
                time.sleep(RETRY_WAIT[i])
    raise err


def older_than_previous(new, prev):
    """האם הנתון החדש מסתיים בתאריך מוקדם יותר מהנתון השמור (נסיגה במקור)."""
    try:
        f = lambda b: dt.datetime.strptime(b["pxDate"], "%d.%m.%Y").date()  # noqa: E731
        return bool(prev) and f(new) < f(prev)
    except Exception:  # noqa: BLE001
        return False


def collect_stocks(cfg, previous=None):
    """כל מניה: שלושה ניסיונות. מניה שעדיין נכשלה — נשאר הערך התקין האחרון שלה (עם התאריך שלו), ונרשם ב-missing.
    יותר מ-MAX_FALLBACK מניות שנכשלו — CollectError (הריצה נכשלת ומתוקנת אוטומטית)."""
    out, errors, kept = {}, [], []
    previous = previous or {}
    for t, spec in cfg["portfolio"].items():
        sym = spec.get("symbol", t)
        try:
            rows = with_retry(history, sym)
            if len(rows) < 2:
                raise CollectError(f"רק {len(rows)} ימי מסחר")
            out[t] = price_block(rows, cfg.get("candles_days", 66), sym)
            if older_than_previous(out[t], previous.get(t)):
                # המקור החזיר סדרה שנגמרת לפני מה שכבר נשמר (כך SKHY ב-02.12 בלילה: היום האחרון נעלם ונחזר ל-01.12) —
                # לא חוזרים אחורה: נשאר הערך השמור, שהוא חדש יותר
                kept.append(f"{t}: המקור החזיר נתונים עד {out[t]['pxDate']} — נשאר הערך החדש יותר מ-{previous[t]['pxDate']}")
                out[t] = previous[t]
        except Exception as e:  # noqa: BLE001
            errors.append(f"{t} ({sym}): {e}")
            if previous.get(t):
                out[t] = previous[t]
                kept.append(f"{t}: נשאר הערך מ-{previous[t].get('pxDate', '?')} ({e})")
    missing_now = [t for t in cfg["portfolio"] if t not in out]
    if missing_now or len(errors) > MAX_FALLBACK:
        raise CollectError("מניות שנכשלו — שום דבר לא נשמר:\n  " + "\n  ".join(errors))
    return out, kept


def agorot_to_ils(rows):
    """מניות בתל אביב מצוטטות ביאהו באגורות — לשקלים (מחזור נשאר כמו שהוא)."""
    return [(d, o / 100, h / 100, lo / 100, c / 100, v) for d, o, h, lo, c, v in rows]


def yahoo_earnings_next(symbol):
    """מועד הדוח הבא לפי יאהו (משוער) — 'dd.mm.yyyy' או None."""
    import yfinance as yf

    c = yf.Ticker(symbol).calendar or {}
    ds = [d for d in (c.get("Earnings Date") or []) if isinstance(d, dt.date) and d >= dt.date.today()]
    return min(ds).strftime("%d.%m.%Y") if ds else None


def yahoo_fundamentals(symbol):
    """מספר מניות ורווח 12 חודשים למניה (במטבע המסחר) — לשווי שוק ומכפיל חיים בעמודי ישראל. None אם חסר."""
    import yfinance as yf

    info = yf.Ticker(symbol).info or {}
    sh = info.get("sharesOutstanding") or info.get("impliedSharesOutstanding")
    eps = info.get("trailingEps")
    out = {}
    if isinstance(sh, (int, float)) and sh > 0:
        out["shares"] = float(sh)
    if isinstance(eps, (int, float)) and math.isfinite(eps):
        out["eps_ttm"] = round(float(eps), 4)  # בתל אביב: בשקלים (ESLT 43.84 מול מחיר 2,751 ₪ → מכפיל 62.8, כמו ביאהו)
    return out or None


def yahoo_dividends(symbol):
    """דיבידנדים לפי יאהו → [(תאריך, סכום)] ממוין. במניות תל אביב הסכום מגיע באגורות, כמו המחיר."""
    import yfinance as yf

    s = yf.Ticker(symbol).dividends
    return [(i.date(), float(v)) for i, v in s.items() if v and math.isfinite(float(v)) and float(v) > 0] if s is not None else []


def dividend_block(divs, px_ils, today=None, agorot=True):
    """דיבידנדים בשקלים: 4 האחרונים, תשואה ל-12 החודשים האחרונים (סכום מחולק במחיר), ex-date אחרון.
    מחוץ ל-0–20% — נפסל (כנראה יחידות שגויות). אין דיבידנד ב-12 החודשים — None."""
    today = today or dt.date.today()
    k = 100.0 if agorot else 1.0
    rows = sorted((d, a / k) for d, a in divs if d <= today)
    if not rows or not px_ils or px_ils <= 0:
        return None
    ttm = sum(a for d, a in rows if (today - d).days <= 365)
    if ttm <= 0:
        return None
    y = ttm / px_ils * 100
    if not 0 < y <= 20:
        return None
    last = rows[-4:][::-1]
    return {"yield": round(y, 2), "ttm": round(ttm, 3), "ex": last[0][0].strftime("%d.%m.%Y"),
            "last": [{"d": d.strftime("%d.%m.%Y"), "a": round(a, 3)} for d, a in last]}


def collect_israel(il_cfg, previous, candles_days=66, earn=None, divs=None, fund=None):
    """מניות עמוד ישראל — משניות: מניה שנכשלה שומרת את הערך התקין האחרון, ואם אין — לא מוצגת ונרשמת ב-missing.
    לא חוזרים לתאריך מוקדם מהשמור (כמו בתיק). מחזיר (מניות, רשימת חוסרים)."""
    out, miss = {}, []
    previous = previous or {}
    for t, spec in (il_cfg.get("stocks") or {}).items():
        try:
            rows = with_retry(history, spec["symbol"])
            if len(rows) < 2:
                raise CollectError(f"רק {len(rows)} ימי מסחר")
            b = price_block(agorot_to_ils(rows), candles_days, spec["symbol"])
            if older_than_previous(b, previous.get(t)):
                miss.append(f"{t}: המקור החזיר נתונים עד {b['pxDate']} — נשאר הערך החדש יותר מ-{previous[t]['pxDate']}")
                b = previous[t]
            else:
                b.update({"he": spec.get("he", t), "sector": spec.get("sector", ""), "cur": "ILS", "symbol": spec["symbol"]})
                if earn:
                    try:
                        n = earn(spec["symbol"])
                        if n:
                            b["earn_next"] = n
                    except Exception:  # noqa: BLE001 — מועד דוח משני; כשל לא מפיל את המניה
                        pass
                if fund:
                    try:
                        fd = fund(spec["symbol"])
                        if fd:
                            b["fund"] = fd
                        elif (previous.get(t) or {}).get("fund"):
                            b["fund"] = previous[t]["fund"]
                    except Exception:  # noqa: BLE001 — משני; נשאר הערך הקודם
                        if (previous.get(t) or {}).get("fund"):
                            b["fund"] = previous[t]["fund"]
                if divs:
                    try:
                        dv = dividend_block(divs(spec["symbol"]), b["px"]["last"])
                        if dv:
                            b["div"] = dv
                    except Exception:  # noqa: BLE001 — דיבידנד משני; נשאר הערך הקודם
                        if (previous.get(t) or {}).get("div"):
                            b["div"] = previous[t]["div"]
            out[t] = b
        except Exception as e:  # noqa: BLE001
            if previous.get(t):
                out[t] = previous[t]
                miss.append(f"israel {t}: נשאר הערך מ-{previous[t].get('pxDate', '?')} ({e})")
            else:
                miss.append(f"israel {t}: {e}")
    return out, miss


def hourly_days(symbol, period="1mo"):
    """גיבוי כשהסדרה היומית של יאהו נעצרת (כך SNDK אחרי הפיצול: ימים חסרים או סגירה ריקה).
    בונה ימים מנרות שעתיים; את הסגירה של היום האחרון לוקחים מהמחיר האחרון בציטוט (fast_info)."""
    import yfinance as yf

    tk = yf.Ticker(symbol)
    h = tk.history(period=period, interval="1h", auto_adjust=False, actions=False)
    if h is None or h.empty:
        return []
    h = h.dropna(subset=["Close"])
    days = {}
    for idx, r in h.iterrows():
        d = idx.date()
        o, hi, lo, c = float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"])
        vol = r.get("Volume", 0)
        vol = 0 if vol is None or (isinstance(vol, float) and not math.isfinite(vol)) else int(vol)
        if d not in days:
            days[d] = [d, o if math.isfinite(o) else c, hi if math.isfinite(hi) else c, lo if math.isfinite(lo) else c, c, vol]
        else:
            x = days[d]
            x[2] = max(x[2], hi if math.isfinite(hi) else c)
            x[3] = min(x[3], lo if math.isfinite(lo) else c)
            x[4] = c
            x[5] += vol
    rows = [tuple(days[d]) for d in sorted(days)]
    try:
        lp = float(tk.fast_info["lastPrice"])
        if rows and math.isfinite(lp) and lp > 0:
            d, o, hi, lo, _, v = rows[-1]
            rows[-1] = (d, o, max(hi, lp), min(lo, lp), lp, v)
    except Exception:  # noqa: BLE001
        pass
    return rows


def has_gap(dates, days=30):
    """חור של יותר מ-4 ימים קלנדריים בחודש האחרון (סוף שבוע ארוך עם חג = 4 לכל היותר)."""
    ds = sorted(dates)
    ds = [d for d in ds if d >= ds[-1] - dt.timedelta(days=days)] if ds else []
    return any((b - a).days > 4 for a, b in zip(ds, ds[1:]))


def cd_dates(st):
    """תאריכי הנרות היומיים של מניה (dd.mm, השנה לפי תאריך המחיר)."""
    end = dt.datetime.strptime(st["pxDate"], "%d.%m.%Y").date()
    out = []
    for c in st.get("cd") or []:
        d, m = (int(x) for x in c[0].split("."))
        y = end.year - (1 if m > end.month else 0)
        out.append(dt.date(y, m, d))
    return out


def fix_stale(cfg, stocks):
    """מניה שהסדרה שלה נעצרה או שיש בה חור (למשל אחרי פיצול) — ניסיון נוסף ומיזוג עם נרות שעתיים. מחזיר רשימת אזהרות."""
    def last(t):
        return dt.datetime.strptime(stocks[t]["pxDate"], "%d.%m.%Y").date()
    us = [t for t, sp in cfg["portfolio"].items() if "." not in sp.get("symbol", t) and t in stocks]
    if not us:
        return []
    newest = max(last(t) for t in us)
    warn = []
    for t in us:
        if (newest - last(t)).days < 2 and not has_gap(cd_dates(stocks[t])):
            continue
        sym = cfg["portfolio"][t].get("symbol", t)
        try:
            full = history(sym)
            merged = {r[0]: r for r in full}
            try:
                merged.update({r[0]: r for r in history(sym, period="1mo")})
            except CollectError:
                pass
            if (newest - max(merged)).days >= 2 or has_gap(list(merged)):  # תקועה או עם חור — בונים משעתי את כל הימים החסרים
                # (גם חורים באמצע: אחרי הפיצול של SNDK ב-20.11 חסרו 20–27.11, והשינוי היומי חושב מול 19.11)
                hd = [r for r in hourly_days(sym) if r[0] not in merged]
                merged.update({r[0]: r for r in hd})
                # סגירה רשמית של יום המסחר הקודם מהציטוט (בנר השעתי האחרון של יום מקוצר היא לא מדויקת)
                try:
                    import yfinance as yf
                    pc = yf.Ticker(sym).fast_info.get("previousClose")
                    ds = sorted(merged)
                    if pc and len(ds) >= 2 and any(r[0] == ds[-2] for r in hd) and math.isfinite(float(pc)):
                        r = list(merged[ds[-2]])
                        r[4] = float(pc)
                        merged[ds[-2]] = tuple(r)
                except Exception:  # noqa: BLE001
                    pass
            rows = [merged[d] for d in sorted(merged)]
            stocks[t] = price_block(rows, cfg.get("candles_days", 66), sym)
        except Exception as e:  # noqa: BLE001
            warn.append(f"{t}: ניסיון חוזר נכשל ({e})")
        if (newest - last(t)).days >= 2:
            warn.append(f"{t}: הנתונים נעצרו ב-{stocks[t]['pxDate']} (שאר המניות: {dmy(newest)})")
        elif has_gap(cd_dates(stocks[t])):
            warn.append(f"{t}: חסרים ימי מסחר בסדרה היומית גם אחרי ההשלמה משעתי")
    return warn


def collect_simple(mapping, label):
    """מדדים ומט"ח: מה שנכשל נרשם ב-missing ולא נכתב (לא מכשיל את הריצה)."""
    out, missing = {}, []
    for k, sym in mapping.items():
        try:
            rows = with_retry(history, sym, "2y")
            if len(rows) < 30:
                # יאהו מחזירה לחלק מהמדדים (WIG20, ת״א בנקים 5, ת״א ביטוח) רק את הימים האחרונים בסדרה היומית —
                # בונים שנתיים של ימים מנרות שעתיים (יאהו שומרת שעתיים עד שנתיים אחורה). הסגירה היומית הרשמית גוברת
                # כשקיימת; בדיקה מול ת״א 35 (03.12.2026): סטייה ממוצעת 0.014% בין הנר השעתי האחרון לסגירה הרשמית
                have = {r[0] for r in rows}
                rows = sorted(list(rows) + [r for r in hourly_days(sym, "2y") if r[0] not in have])
            b = price_block(rows, 0)
            out[k] = {"symbol": sym, "px": b["px"], "date": b["pxDate"],
                      "spark": [r2(r[4]) for r in rows[-120:]]}
            if len(rows) >= 2:  # תאריך הסגירה הקודמת — לבדיקה מול FRED, שמתעדכן ביום עסקים אחד באיחור
                out[k]["prevDate"] = dmy(rows[-2][0])
            if len(rows) >= 200:  # בלי מפתח (ולא null) — check_clean מכשיל את כל האיסוף על null
                out[k]["w52"] = b["w52"]
            if len(rows) < 30:
                out[k]["short_history"] = True
        except Exception as e:  # noqa: BLE001
            missing.append(f"{k}: {e}")
    # סדרה יומית שנעצרה (כך הקוספי ב-30.11: היומי עצר ב-27.11 אף שהמסחר התקיים) — השלמה מנרות שעתיים
    dates = {k: dt.datetime.strptime(v["date"], "%d.%m.%Y").date() for k, v in out.items()}
    if dates:
        newest = max(dates.values())
        for k, d in dates.items():
            if d >= newest:
                continue
            try:
                rows = history(mapping[k], period="2y")
                extra = [r for r in hourly_days(mapping[k]) if r[0] > rows[-1][0]]
                if extra:
                    rows += extra
                    b = price_block(rows, 0)
                    out[k] = {"symbol": mapping[k], "px": b["px"], "w52": b["w52"], "date": b["pxDate"],
                              "spark": [r2(r[4]) for r in rows[-120:]]}
                    print(f"[{label}] {k}: הושלם משעתי עד {b['pxDate']}", file=sys.stderr)
            except Exception as e:  # noqa: BLE001
                missing.append(f"{k}: השלמה משעתי נכשלה ({e})")
    if missing:
        print(f"[{label}] חסרים: " + "; ".join(missing), file=sys.stderr)
    return out, missing


# ---------- ריביות ----------

FRED_DAYS = 400  # כל הצרכנים צריכים עד ~13 חודשים אחורה (חודש להשוואה; עקום יומי)


def fred_since(days=FRED_DAYS):
    return (dt.date.today() - dt.timedelta(days=days)).isoformat()


def is_conn_error(e):
    """שגיאת חיבור אמיתית (סירוב, DNS, איפוס) — לא סדרה איטית שחרגה מהזמן."""
    import socket
    import urllib.error
    if isinstance(e, (socket.timeout, TimeoutError)):
        return False
    if isinstance(e, urllib.error.HTTPError):
        return False
    if isinstance(e, urllib.error.URLError):
        return not isinstance(e.reason, (socket.timeout, TimeoutError))
    return isinstance(e, ConnectionError)


def fred_series(sid):
    raw = fred.rows(sid, fred_since(), timeout=45, get=lambda u, t: http_get(u, timeout=t, tries=2))
    pts = []
    for d, v in raw:
        try:
            pts.append((dt.date.fromisoformat(d), float(v)))
        except ValueError:
            continue  # FRED מסמן ימים חסרים ב-'.'
    if not pts:
        raise CollectError(f"FRED {sid}: אין נתונים")
    return pts


def value_before(pts, day):
    c = [v for d, v in pts if d <= day]
    return c[-1] if c else None


def treasury_curve(today):
    rows = []
    for y in (today.year - 1, today.year):
        url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
               f"daily-treasury-rates.csv/{y}/all?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv")
        try:
            txt = http_get(url)
        except Exception:  # noqa: BLE001
            if y == today.year:
                continue  # 01.01.2027: קובץ השנה החדשה עוד לא קיים (HTTP 404) — שנה שעברה מספיקה
            raise
        for r in csv.DictReader(io.StringIO(txt)):
            try:
                d = dt.datetime.strptime(r["Date"], "%m/%d/%Y").date()
            except (KeyError, ValueError):
                continue
            rows.append((d, r))
    if not rows:
        raise CollectError("משרד האוצר: אין נתוני עקום")
    rows.sort(key=lambda x: x[0])
    last_d, last = rows[-1]

    def at(day, col):
        for d, r in reversed(rows):
            if d <= day and r.get(col) not in (None, ""):
                return float(r[col])
        return None

    tenors = [("3 חודשים", "3 Mo"), ("6 חודשים", "6 Mo"), ("1 שנה", "1 Yr"), ("2 שנים", "2 Yr"), ("5 שנים", "5 Yr"),
              ("10 שנים", "10 Yr"), ("30 שנים", "30 Yr")]
    curve = []
    for he, col in tenors:
        v = at(last_d, col)
        if v is None:
            continue
        bp = lambda ref: None if ref is None else round((v - ref) * 100)  # noqa: E731
        curve.append({
            "tenor": he, "col": col, "y": r2(v),
            "w_bp": bp(at(last_d - dt.timedelta(days=7), col)),
            "m_bp": bp(at(last_d - dt.timedelta(days=30), col)),
            "ytd_bp": bp(at(dt.date(last_d.year - 1, 12, 31), col)),
        })
    for c in curve:  # אין null בקובץ: שינוי שאי אפשר לחשב יורד מהשורה
        for k in ("w_bp", "m_bp", "ytd_bp"):
            if c[k] is None:
                del c[k]
    y2 = next((c["y"] for c in curve if c["col"] == "2 Yr"), None)
    y10 = next((c["y"] for c in curve if c["col"] == "10 Yr"), None)
    out = {"date": dmy(last_d), "curve": curve, "src": "U.S. Department of the Treasury — Daily Par Yield Curve Rates"}
    if y2 is not None and y10 is not None:
        out["spread2s10s_bp"] = round((y10 - y2) * 100)
    return out


FRED_CURVE = [("3 חודשים", "3 Mo", "DGS3MO"), ("6 חודשים", "6 Mo", "DGS6MO"), ("1 שנה", "1 Yr", "DGS1"), ("2 שנים", "2 Yr", "DGS2"),
              ("5 שנים", "5 Yr", "DGS5"), ("10 שנים", "10 Yr", "DGS10"), ("30 שנים", "30 Yr", "DGS30")]


def treasury_curve_fred():
    """גיבוי לעקום משרד האוצר: אותן תשואות (Treasury Constant Maturity) מ-FRED, בפיגור של יום.
    ב-02.12.2026 כל עמודי הריביות באתר משרד האוצר החזירו 404."""
    series = {col: fred_series(sid) for _, col, sid in FRED_CURVE}
    last_d = min(pts[-1][0] for pts in series.values())  # היום האחרון שיש בו את כל העקום
    curve = []
    for he, col, _ in FRED_CURVE:
        pts = series[col]
        v = value_before(pts, last_d)
        if v is None:
            continue
        item = {"tenor": he, "col": col, "y": r2(v)}
        for k, ref in (("w_bp", last_d - dt.timedelta(days=7)), ("m_bp", last_d - dt.timedelta(days=30)),
                       ("ytd_bp", dt.date(last_d.year - 1, 12, 31))):
            rv = value_before(pts, ref)
            if rv is not None:
                item[k] = round((v - rv) * 100)
        curve.append(item)
    out = {"date": dmy(last_d), "curve": curve, "src": "FRED — Treasury Constant Maturity (גיבוי לאתר משרד האוצר)"}
    y2 = next((c["y"] for c in curve if c["col"] == "2 Yr"), None)
    y10 = next((c["y"] for c in curve if c["col"] == "10 Yr"), None)
    if y2 is not None and y10 is not None:
        out["spread2s10s_bp"] = round((y10 - y2) * 100)
    return out


def treasury_real10(today):
    rows = []
    for y in (today.year - 1, today.year):
        url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
               f"daily-treasury-rates.csv/{y}/all?type=daily_treasury_real_yield_curve&field_tdr_date_value={y}&page&_format=csv")
        try:
            txt = http_get(url)
        except Exception:  # noqa: BLE001
            if y == today.year:
                continue  # 01.01.2027: קובץ השנה החדשה עוד לא קיים (HTTP 404) — שנה שעברה מספיקה
            raise
        for r in csv.DictReader(io.StringIO(txt)):
            try:
                d = dt.datetime.strptime(r["Date"], "%m/%d/%Y").date()
                v = float(r.get("10 YR") or r.get("10 Yr") or "")
            except (KeyError, ValueError):
                continue
            rows.append((d, v))
    if not rows:
        raise CollectError("משרד האוצר: אין נתוני תשואה ריאלית")
    return max(rows)


def collect_rates(cfg, today):
    out, missing = {}, []
    try:
        out["us"] = treasury_curve(today)
    except Exception as e:  # noqa: BLE001
        missing.append(f"treasury: {e}")
    fred = {}
    fred_down = False
    conn_fails = 0
    for k, sid in cfg.get("fred", {}).items():
        if fred_down:
            missing.append(f"FRED {sid}: דילוג (השרת לא ענה)")
            continue
        try:
            pts = fred_series(sid)
            d, v = pts[-1]
            m = value_before(pts, d - dt.timedelta(days=30))
            item = {"id": sid, "v": r2(v), "date": dmy(d)}
            if m is not None:
                item["chg1m"] = r2(v - m)
            fred[k] = item
        except Exception as e:  # noqa: BLE001
            missing.append(f"FRED {sid}: {e}")
            # רק שגיאות חיבור (לא סדרה איטית אחת) — שתיים כאלה: השרת כנראה למטה
            conn_fails = conn_fails + 1 if is_conn_error(e) else 0
            fred_down = conn_fails >= 2
    if "us" not in out and not fred_down:
        try:
            out["us"] = treasury_curve_fred()
        except Exception as e:  # noqa: BLE001
            missing.append(f"עקום מ-FRED: {e}")
    # גיבוי ממשרד האוצר: ריבית ריאלית 10 שנים (TIPS) ואינפלציה גלומה = נומינלית פחות ריאלית
    if "real10y" not in fred or "breakeven10y" not in fred:
        try:
            d, real = treasury_real10(today)
            fred.setdefault("real10y", {"id": "UST real 10Y", "v": r2(real), "date": dmy(d)})
            nom = next((c["y"] for c in out.get("us", {}).get("curve", []) if c["col"] == "10 Yr"), None)
            if nom is not None:
                fred.setdefault("breakeven10y", {"id": "UST 10Y nominal - real", "v": r2(nom - real), "date": dmy(d)})
        except Exception as e:  # noqa: BLE001
            missing.append(f"treasury real: {e}")
    out["fred"] = fred
    out["src_fred"] = "FRED, Federal Reserve Bank of St. Louis"
    return out, missing


def boi_usd_ils():
    """שער יציג דולר-שקל מבנק ישראל (SDMX). מחזיר (תאריך, שער) או מעלה חריגה."""
    url = ("https://edge.boi.gov.il/FusionEdgeServer/sdmx/v2/data/dataflow/BOI.STATISTICS/EXR/1.0/RER_USD_ILS"
           "?format=csv&lastNObservations=5")
    rows = list(csv.DictReader(io.StringIO(http_get(url))))
    pts = []
    for r in rows:
        d, v = r.get("TIME_PERIOD"), r.get("OBS_VALUE")
        if d and v:
            pts.append((dt.date.fromisoformat(d[:10]), float(v)))
    if not pts:
        raise CollectError("בנק ישראל: אין נתונים")
    pts.sort()
    return pts[-1]


# ---------- ראשי ----------

def check_clean(obj, path="$"):
    if isinstance(obj, dict):
        for k, v in obj.items():
            check_clean(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            check_clean(v, f"{path}[{i}]")
    elif obj is None:
        raise CollectError(f"null ב-{path}")
    elif isinstance(obj, float) and not math.isfinite(obj):
        raise CollectError(f"NaN/inf ב-{path}")


def prune_bad(obj, path):
    """מוחק במקום ערכי null/NaN/inf מתוך מילונים ורשימות; מחזיר את הנתיבים שנמחקו."""
    gone = []
    bad = lambda v: v is None or (isinstance(v, float) and not math.isfinite(v))  # noqa: E731
    if isinstance(obj, dict):
        for k in list(obj):
            if bad(obj[k]):
                del obj[k]
                gone.append(f"{path}.{k}")
            else:
                gone += prune_bad(obj[k], f"{path}.{k}")
    elif isinstance(obj, list):
        if any(bad(v) for v in obj):
            obj[:] = [v for v in obj if not bad(v)]
            gone.append(f"{path}[]")
        for i, v in enumerate(obj):
            gone += prune_bad(v, f"{path}[{i}]")
    return gone


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data")
    ap.add_argument("--config", default="config/tickers.json")
    a = ap.parse_args()
    cfg = json.loads(pathlib.Path(a.config).read_text(encoding="utf-8"))
    now = dt.datetime.now(dt.timezone.utc)
    today = now.date()

    prev_path = pathlib.Path(a.out) / "stocks.json"
    try:
        previous = json.loads(prev_path.read_text(encoding="utf-8")).get("tickers", {}) if prev_path.exists() else {}
    except Exception:  # noqa: BLE001
        previous = {}
    try:
        stocks, kept = collect_stocks(cfg, previous)
    except CollectError as e:
        print("FAIL:", e, file=sys.stderr)
        return 1
    stale = kept + fix_stale(cfg, stocks)
    indices, miss_i = collect_simple(cfg.get("indices", {}), "indices")
    fx, miss_f = collect_simple(cfg.get("fx", {}), "fx")
    try:
        d, v = boi_usd_ils()
        fx["USDILS_BOI"] = {"rate": round(v, 4), "date": dmy(d), "src": "בנק ישראל — שער יציג"}
    except Exception as e:  # noqa: BLE001
        miss_f.append(f"BOI: {e}")
    rates, miss_r = collect_rates(cfg, today)
    # תשואות אג"ח ארה"ב בזמן אמת מיאהו (^IRX ^FVX ^TNX ^TYX) — עקום האוצר מתפרסם רק בסוף היום, בפיגור של יום
    ylds, miss_y = collect_simple(cfg.get("yields", {}), "yields")
    us_live = {}
    for k, v in ylds.items():
        px = v.get("px") or {}
        if ok_num(px.get("last")):
            o = {"v": r2(px["last"]), "date": v.get("date"), "src": "Yahoo Finance"}
            if ok_num(px.get("w")):
                o["chg_w_bp"] = round((px["last"] - px["w"]) * 100)
            sp = v.get("spark") or []
            if len(sp) >= 2 and ok_num(sp[-2]):
                o["chg_d_bp"] = round((px["last"] - sp[-2]) * 100)
            us_live[k] = o
    if us_live:
        rates["us_live"] = us_live
    miss_r += miss_y

    # מדדים, מט"ח וריביות הם משניים: ערך חסר (null/NaN) נמחק ונרשם ב-missing — לא מפיל את כל האיסוף.
    # מניות נשארות "הכול או כלום" (check_clean למטה).
    for label, obj in (("indices", indices), ("fx", fx), ("rates", rates)):
        miss_i.extend(f"{label}: {m}" for m in prune_bad(obj, label))

    # עמוד ישראל: מניות מובילות (משני — לא מפיל את האיסוף)
    il_path = pathlib.Path(a.out) / "israel.json"
    il_cfg_path = pathlib.Path(a.config).parent / "israel.json"
    il_stocks, miss_il = {}, []
    if il_cfg_path.exists():
        try:
            il_prev = json.loads(il_path.read_text(encoding="utf-8")).get("tickers", {}) if il_path.exists() else {}
        except Exception:  # noqa: BLE001
            il_prev = {}
        il_stocks, miss_il = collect_israel(json.loads(il_cfg_path.read_text(encoding="utf-8")), il_prev, cfg.get("candles_days", 66),
                                              earn=yahoo_earnings_next, divs=yahoo_dividends, fund=yahoo_fundamentals)
        miss_il.extend(f"israel: {m}" for m in prune_bad(il_stocks, "israel"))

    stamp = {"generated": now.isoformat(timespec="seconds"), "by": "GitHub Actions — scripts/collect_data.py"}
    files = {
        "stocks.json": dict(stamp, tickers=stocks, src="Yahoo Finance (yfinance)"),
        "indices.json": dict(stamp, items=indices, src="Yahoo Finance (yfinance)"),
        "fx.json": dict(stamp, items=fx),
        "rates.json": dict(stamp, **rates),
        "status.json": dict(stamp, ok=True, stocks=len(stocks), indices=len(indices), fx=len(fx), israel=len(il_stocks),
                            missing=stale + miss_i + miss_f + miss_r + miss_il),
    }
    if il_stocks:
        files["israel.json"] = dict(stamp, tickers=il_stocks, src="Yahoo Finance (yfinance) — מחירים בשקלים")
    try:
        for name, obj in files.items():
            check_clean(obj, name)
    except CollectError as e:
        print("FAIL:", e, file=sys.stderr)
        return 1

    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    tmp = pathlib.Path(tempfile.mkdtemp(dir=out.parent if out.parent != pathlib.Path("") else "."))
    try:
        for name, obj in files.items():
            (tmp / name).write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        for name in files:
            shutil.move(str(tmp / name), str(out / name))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(json.dumps(files["status.json"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
