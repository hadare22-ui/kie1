#!/usr/bin/env python3
"""איסוף מחקר אוטומטי (בלי טוקנים) -> data/research.json.

לכל מניה בתיק (config/tickers.json → portfolio):
- targets  — יעדי אנליסטים (ממוצע/חציון/גבוה/נמוך) — yfinance (יאהו פייננס)
- ratings  — התפלגות המלצות לחודש הנוכחי (קנייה חזקה … מכירה חזקה) — yfinance
- earnings — מועד הדוח הבא ו-8 הדוחות האחרונים (צפי מול בפועל) — yfinance
- sec      — דיווחים ל-SEC מהימים האחרונים (8-K / 6-K / 10-Q …) עם סוג האירוע — data.sec.gov (רשמי, חינמי)
- news     — חדשות על החברה מ-10 הימים האחרונים, רק מהאתרים ב-config/sources.json — Google News RSS

שונה מ-collect_data.py: כאן כישלון במניה אחת לא מפיל את כל הריצה — כל שדה שנכשל פשוט לא נכתב ונרשם ב-errors.
שימוש: python3 scripts/collect_research.py [--out data/research.json]
"""
import argparse
import datetime as dt
import email.utils
import html
import json
import math
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request
import gzip
import os
import zlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import paywall  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
TZ = dt.timezone(dt.timedelta(hours=2))  # שעון ישראל (חורף) — לתצוגה בלבד
# SEC חוסמת (403) בקשות בלי "שם + כתובת מייל אמיתית" ב-User-Agent, ומבקשת gzip. המייל נלקח ממשתנה המאגר SEC_CONTACT.
SEC_UA = {"User-Agent": f"kie1 personal research {os.environ.get('SEC_CONTACT') or 'hadare22-ui@users.noreply.github.com'}",
          "Accept-Encoding": "gzip, deflate"}
WEB_UA = {"User-Agent": "Mozilla/5.0 (kie1 research collector)"}

ITEMS_HE = {
    "1.01": "הסכם מהותי", "1.02": "סיום הסכם מהותי", "1.05": "אירוע סייבר", "2.01": "השלמת רכישה/מכירה",
    "2.02": "תוצאות כספיות", "2.03": "התחייבות פיננסית / חוב", "2.05": "עלויות ארגון מחדש", "2.06": "ירידת ערך",
    "3.01": "מחיקה / אי-עמידה בכללי רישום", "3.02": "מכירת מניות לא רשומה", "3.03": "שינוי בזכויות בעלי מניות",
    "4.01": "החלפת רואה חשבון", "4.02": "אי-הסתמכות על דוחות קודמים", "5.01": "שינוי שליטה",
    "5.02": "שינוי בהנהלה / בדירקטוריון", "5.03": "שינוי בתקנון", "5.07": "הצבעת בעלי מניות",
    "7.01": "גילוי נאות (Reg FD)", "8.01": "אירוע אחר", "9.01": "דוחות ונספחים",
}
FORMS_HE = {"10-Q": "דוח רבעוני", "10-K": "דוח שנתי", "20-F": "דוח שנתי (חברה זרה)", "6-K": "דיווח שוטף (חברה זרה)",
            "SC 13D": "החזקה מהותית (13D)", "S-1": "תשקיף", "424B4": "תשקיף סופי"}


def load(p):
    return json.loads((ROOT / p).read_text(encoding="utf-8"))


def get(url, headers, timeout=30, tries=2):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                elif r.headers.get("Content-Encoding") == "deflate":
                    raw = zlib.decompress(raw)
                return raw.decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise last


def num(x, n=2):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return round(v, n) if math.isfinite(v) else None


def dmy(d):
    return d.strftime("%d.%m.%Y")


# ---------- yfinance: יעדים, המלצות, דוחות ----------

def yf_block(symbol, n_hist):
    import yfinance as yf
    t = yf.Ticker(symbol)
    out, errs = {}, []
    try:
        pt = t.analyst_price_targets or {}
        tg = {k: num(pt.get(k)) for k in ("mean", "median", "high", "low", "current")}
        tg = {k: v for k, v in tg.items() if v is not None}
        if tg.get("mean"):
            out["targets"] = tg
    except Exception as e:  # noqa: BLE001
        errs.append(f"targets: {e}")
    try:
        rs = t.recommendations_summary
        if rs is not None and not rs.empty:
            row = rs[rs["period"] == "0m"].iloc[0] if "period" in rs and (rs["period"] == "0m").any() else rs.iloc[0]
            r = {k: int(row.get(c, 0) or 0) for k, c in (("sb", "strongBuy"), ("b", "buy"), ("h", "hold"), ("s", "sell"), ("ss", "strongSell"))}
            if sum(r.values()):
                r["n"] = sum(r.values())
                out["ratings"] = r
    except Exception as e:  # noqa: BLE001
        errs.append(f"ratings: {e}")
    try:
        ed = t.get_earnings_dates(limit=n_hist + 4)
        if ed is not None and not ed.empty:
            now = dt.datetime.now(dt.timezone.utc)
            hist, nxt = [], None
            for idx, row in ed.sort_index().iterrows():
                d = idx.to_pydatetime()
                est, rep = num(row.get("EPS Estimate")), num(row.get("Reported EPS"))
                sur = num(row.get("Surprise(%)"), 1)
                if d > now and rep is None:
                    nxt = nxt or d
                elif rep is not None:
                    hist.append([dmy(d), est, rep, sur])
            e = {"history": hist[-n_hist:][::-1]}
            if nxt:
                e["next"] = dmy(nxt)
            if e["history"] or nxt:
                out["earnings"] = e
    except Exception as e:  # noqa: BLE001
        errs.append(f"earnings: {e}")
    return out, errs


# ---------- yfinance: מכפילים, תחזיות, שדרוגים/הורדות, בעלי עניין, דוחות כספיים ----------

def _pct(v, n=1):
    v = num(v, 6)
    return round(v * 100, n) if v is not None else None


def _ttm(df, names):
    """סכום 4 הרבעונים האחרונים של השורה הראשונה שקיימת מתוך names (None אם חסר רבעון)."""
    if df is None or df.empty:
        return None
    for n in names:
        if n in df.index:
            vals = [num(df.at[n, c], 4) for c in list(df.columns)[:4]]
            if len(vals) == 4 and all(v is not None for v in vals):
                return sum(vals)
    return None


def complete_val(t, i, val, fcur, pcur, mixed):
    """מכפילים שיאהו לא מחזירה — מחושבים מהדוחות הרבעוניים (4 רבעונים אחרונים), עם המרת מטבע כשצריך.
    מכפיל רווח רק כשהרווח חיובי; מכפיל EBITDA רק כשה-EBITDA חיובי."""
    import yfinance as yf
    out = {}
    mcap = num(i.get("marketCap"), 0)
    price = num(i.get("currentPrice") or i.get("regularMarketPrice"), 4)
    fx = 1.0
    if mixed:
        h = yf.Ticker(f"{fcur}{pcur}=X").history(period="5d")
        fx = float(h["Close"].dropna().iloc[-1]) if h is not None and not h.empty else None
        if not fx:
            return out
    q = t.quarterly_income_stmt
    rev = _ttm(q, ["Total Revenue"])
    if mcap and rev and val.get("ps") is None:
        out["ps"] = round(mcap / (rev * fx), 1)
    if val.get("pe") is None and price and not mixed:
        eps = _ttm(q, ["Diluted EPS", "Basic EPS"])
        if eps and eps > 0:
            out["pe"] = round(price / eps, 1)
    if val.get("pe") is None and "pe" not in out and mcap:
        ni = _ttm(q, ["Net Income Common Stockholders", "Net Income"])
        if ni and ni > 0:
            out["pe"] = round(mcap / (ni * fx), 1)
    if val.get("ev_ebitda") is None and mcap and i.get("sector") != "Financial Services":  # בבנקים וברוקרים המכפיל לא משמעותי
        ebitda = _ttm(q, ["EBITDA", "Normalized EBITDA"])
        b = t.quarterly_balance_sheet
        if ebitda and ebitda > 0 and b is not None and not b.empty:
            c0 = b.columns[0]
            g = lambda n: num(b.at[n, c0], 0) if n in b.index else None  # noqa: E731
            debt = g("Total Debt") or 0
            cash = g("Cash Cash Equivalents And Short Term Investments") or g("Cash And Cash Equivalents") or 0
            ev = mcap + (debt - cash) * fx
            if ev > 0:
                out["ev_ebitda"] = round(ev / (ebitda * fx), 1)
    return out


def short_block(i):
    """מניות בשורט (יאהו, לפי דיווח הבורסה פעמיים בחודש): כמות, החודש הקודם, ימים לכיסוי, אחוז מהמניות הצפות, תאריך הדיווח."""
    sh = num(i.get("sharesShort"), 0)
    if not sh:
        return None
    d = i.get("dateShortInterest")
    out = {"sh": sh, "prior": num(i.get("sharesShortPriorMonth"), 0), "days": num(i.get("shortRatio"), 1),
           "pf": _pct(i.get("shortPercentOfFloat")), "po": _pct(i.get("sharesPercentSharesOut")),
           "date": dmy(dt.datetime.fromtimestamp(int(d), dt.timezone.utc)) if isinstance(d, (int, float)) and d > 0 else None}
    return {k: v for k, v in out.items() if v is not None}


def inst_block(df, n=10):
    """10 המוסדיים הגדולים (יאהו, מדוחות 13F): [שם, אחוז מהמניות, מניות, שינוי באחוזים מהדוח הקודם, תאריך הדיווח]."""
    if df is None or df.empty:
        return None
    rows = []
    for _, r in df.head(n).iterrows():
        d = r.get("Date Reported")
        pct, chg = r.get("pctHeld"), r.get("pctChange")
        rows.append([str(r.get("Holder", "")), round(float(pct) * 100, 2) if pct == pct and pct is not None else None,
                     int(r.get("Shares") or 0), round(float(chg) * 100, 1) if chg == chg and chg is not None else None,
                     dmy(d) if d is not None and hasattr(d, "year") else None])
    return [r for r in rows if r[0]] or None


def reactions(ed, hist, n=12):
    """תגובת המניה לדוחות: דוח לפני הפתיחה — מהסגירה שלפני לסגירה של יום הדוח; אחרי הסגירה — מסגירת יום הדוח לסגירה שאחריו.
    [תאריך, תנועה %, 'bmo'/'amc', הפתעה ברווח %]. בלי שעה ידועה — לא מחושב (לא מנחשים)."""
    if ed is None or ed.empty or hist is None or hist.empty:
        return None
    closes = [(ix.date(), float(c)) for ix, c in hist["Close"].dropna().items()]
    days = [d for d, _ in closes]
    import bisect
    out = []
    for ix, r in ed.sort_index(ascending=False).iterrows():
        rep = r.get("Reported EPS")
        if rep is None or rep != rep:
            continue  # דוח עתידי
        d, hr = ix.date(), ix.hour
        if hr == 0:
            continue  # בלי שעת פרסום — לא יודעים איזה יום מסחר הגיב
        k = bisect.bisect_left(days, d)
        if k >= len(days) or days[k] != d or k == 0:
            continue
        a, b = (k - 1, k) if hr < 12 else (k, k + 1)
        if b >= len(closes):
            continue
        sp = r.get("Surprise(%)")
        out.append([dmy(dt.datetime(d.year, d.month, d.day)), round((closes[b][1] / closes[a][1] - 1) * 100, 2), "bmo" if hr < 12 else "amc",
                    round(float(sp), 1) if sp is not None and sp == sp else None])
        if len(out) >= n:
            break
    return out or None


def inst_history(res, path):
    """בעלות מוסדית לאורך רבעונים (מצטבר, לא נמחק): {t: {yyyy-mm-dd של הדוח: {"inst": % מוסדיים, "top": {מחזיק: %}}}}.
    יאהו מחזירה רק את הרבעון האחרון — ההיסטוריה נבנית מהאיסוף לאורך הזמן."""
    try:
        h = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        h = {}
    for t, r in res.items():
        rows = r.get("inst") or []
        dates = [x[4] for x in rows if x[4]]
        if not dates:
            continue
        dd = max(set(dates), key=dates.count)  # תאריך הדוח הנפוץ (רוב המחזיקים מדווחים לאותו רבעון)
        iso = f"{dd[6:10]}-{dd[3:5]}-{dd[0:2]}"
        h.setdefault(t, {})[iso] = {"inst": (r.get("own") or {}).get("inst"), "top": {x[0]: x[1] for x in rows if x[1] is not None}}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(h, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)
    return h


def est_history(res, path, today=None):
    """היסטוריית צפי הרווח למניה (קונצנזוס) — נקודה ליום לכל מניה, מצטברת (לא נמחקת): {t: [[yyyy-mm-dd, צפי השנה, צפי השנה הבאה]]}."""
    today = today or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    try:
        h = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        h = {}
    for t, r in res.items():
        e = r.get("est") or {}
        y0, y1 = (e.get("eps_y0") or {}).get("cur"), (e.get("eps_y1") or {}).get("cur")
        if y0 is None and y1 is None:
            continue
        rows = [x for x in h.get(t, []) if x[0] != today]
        rows.append([today, y0, y1])
        h[t] = sorted(rows)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(h, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)
    return h


def fund_block(symbol, ud_days=60, ins_days=90):
    import yfinance as yf
    t = yf.Ticker(symbol)
    out, errs = {}, []
    try:
        i = t.info or {}
        val = {"pe": num(i.get("trailingPE"), 1), "fpe": num(i.get("forwardPE"), 1),
               "ps": num(i.get("priceToSalesTrailing12Months"), 1), "ev_ebitda": num(i.get("enterpriseToEbitda"), 1),
               "peg": num(i.get("trailingPegRatio") or i.get("pegRatio"), 2), "mcap": num(i.get("marketCap"), 0)}
        fcur, pcur = i.get("financialCurrency"), i.get("currency")
        mixed = bool(fcur and pcur and fcur != pcur)
        if mixed:
            val.pop("ps", None)  # יאהו מערבבת מטבעות (למשל TSM: מחיר בדולר, הכנסות בדולר טייוואני) — מחושב מחדש למטה
            val.pop("ev_ebitda", None)
        try:
            val.update({k: v for k, v in complete_val(t, i, val, fcur, pcur, mixed).items() if val.get(k) is None})
        except Exception as e:  # noqa: BLE001
            errs.append(f"val-calc: {e}")
        val = {k: v for k, v in val.items() if v is not None and v > 0}
        if val:
            out["val"] = val
        prof = {"gm": _pct(i.get("grossMargins")), "om": _pct(i.get("operatingMargins")), "nm": _pct(i.get("profitMargins")),
                "rev_g": _pct(i.get("revenueGrowth")), "roe": _pct(i.get("returnOnEquity")), "fcf": num(i.get("freeCashflow"), 0)}
        prof = {k: v for k, v in prof.items() if v is not None}
        if prof:
            out["prof"] = prof
        sb = short_block(i)
        if sb:
            out["short"] = sb
        own = {"ins": _pct(i.get("heldPercentInsiders")), "inst": _pct(i.get("heldPercentInstitutions"))}
        own = {k: v for k, v in own.items() if v is not None}
        if own:
            out["own"] = own
    except Exception as e:  # noqa: BLE001
        errs.append(f"info: {e}")
    try:
        est = {}
        tr, rv = t.eps_trend, t.eps_revisions
        for per in ("0q", "+1q", "0y", "+1y"):
            e = {}
            if tr is not None and not tr.empty and per in tr.index:
                r = tr.loc[per]
                e.update({"cur": num(r.get("current")), "d7": num(r.get("7daysAgo")), "d30": num(r.get("30daysAgo")), "d90": num(r.get("90daysAgo"))})
            if rv is not None and not rv.empty and per in rv.index:
                r = rv.loc[per]
                e.update({"up30": int(r.get("upLast30days") or 0), "dn30": int(r.get("downLast30days") or 0)})
            e = {k: v for k, v in e.items() if v is not None}
            if e:
                est["eps_" + {"0q": "q0", "+1q": "q1", "0y": "y0", "+1y": "y1"}[per]] = e
        re_ = t.revenue_estimate
        if re_ is not None and not re_.empty:
            for per in ("0y", "+1y"):
                if per in re_.index:
                    r = re_.loc[per]
                    v = {"avg": num(r.get("avg"), 0), "g": _pct(r.get("growth")), "n": int(r.get("numberOfAnalysts") or 0)}
                    if v["avg"]:
                        est["rev_" + ("y0" if per == "0y" else "y1")] = v
        if est:
            out["est"] = est
    except Exception as e:  # noqa: BLE001
        errs.append(f"estimates: {e}")
    try:
        ud = t.upgrades_downgrades
        if ud is not None and not ud.empty:
            since = dt.datetime.now() - dt.timedelta(days=ud_days)
            rows = []
            for idx, r in ud.sort_index(ascending=False).iterrows():
                d = idx.to_pydatetime().replace(tzinfo=None)
                if d < since:
                    break
                rows.append([dmy(d), str(r.get("Firm", "")), str(r.get("FromGrade", "") or ""), str(r.get("ToGrade", "") or ""),
                             str(r.get("Action", "") or ""), num(r.get("priorPriceTarget")), num(r.get("currentPriceTarget"))])
            if rows:
                out["ud"] = rows[:12]
    except Exception as e:  # noqa: BLE001
        errs.append(f"upgrades: {e}")
    try:
        it = t.insider_transactions
        if it is not None and not it.empty:
            since = dt.datetime.now() - dt.timedelta(days=ins_days)
            rows, buy, sell, nb, ns = [], 0.0, 0.0, 0, 0
            for _, r in it.iterrows():
                d = r.get("Start Date")
                if d is None or d.to_pydatetime().replace(tzinfo=None) < since:
                    continue
                txt = str(r.get("Text", "") or "")
                kind = "buy" if txt.startswith("Purchase") else "sell" if txt.startswith("Sale") else "other"
                v = num(r.get("Value"), 0) or 0
                if kind == "buy":
                    buy += v; nb += 1
                elif kind == "sell":
                    sell += v; ns += 1
                if kind != "other":
                    rows.append([dmy(d), str(r.get("Insider", "")).title(), str(r.get("Position", "")), kind, int(r.get("Shares") or 0), v])
            out["ins"] = {"days": ins_days, "buy": buy, "sell": sell, "nb": nb, "ns": ns, "rows": rows[:8]}
    except Exception as e:  # noqa: BLE001
        errs.append(f"insiders: {e}")
    try:
        ih = inst_block(t.institutional_holders)
        if ih:
            out["inst"] = ih
    except Exception as e:  # noqa: BLE001
        errs.append(f"institutions: {e}")
    try:
        rx = reactions(t.get_earnings_dates(limit=16), t.history(period="5y", auto_adjust=False))
        if rx:
            out["react"] = rx
    except Exception as e:  # noqa: BLE001
        errs.append(f"reactions: {e}")
    try:
        q = t.quarterly_income_stmt
        if q is not None and not q.empty and "Total Revenue" in q.index:
            rows = []
            for col in list(q.columns)[:6]:
                rev = num(q.at["Total Revenue", col], 0)
                if not rev:
                    continue
                gp = num(q.at["Gross Profit", col], 0) if "Gross Profit" in q.index else None
                op = num(q.at["Operating Income", col], 0) if "Operating Income" in q.index else None
                rows.append([dmy(col), rev, round(gp / rev * 100, 1) if gp else None, round(op / rev * 100, 1) if op else None])
            if rows:
                out["fin"] = rows[:5]
    except Exception as e:  # noqa: BLE001
        errs.append(f"financials: {e}")
    return out, errs


# ---------- ציון כמותי (יחסית לתיק) ----------

def quant_scores(res, stocks):
    """לכל גורם — אחוזון בתוך התיק (0–100). שווי: מכפיל עתידי נמוך = טוב; צמיחה: צפי הכנסות;
    רווחיות: שולי רווח תפעולי; מומנטום: תשואה 3 חודשים ומרחק מהשיא; תחזיות: שינוי צפי הרווח ל-90 יום ויחס העלאות/הורדות."""
    def mom(t):
        s = stocks.get(t) or {}
        cd, px, w = s.get("cd") or [], (s.get("px") or {}).get("last"), s.get("w52")
        if not px or len(cd) < 40:
            return None
        r3 = px / cd[-63 if len(cd) >= 63 else 0][4] - 1
        hi = (px / w[1] - 1) if w and w[1] else 0
        return r3 * 0.6 + hi * 0.4

    def rev(t):
        e = (res[t].get("est") or {}).get("eps_y1") or {}
        parts = []
        if e.get("cur") is not None and e.get("d90") and abs(e["d90"]) >= 0.25:
            parts.append(max(-0.5, min(0.5, (e["cur"] - e["d90"]) / abs(e["d90"]))))
        if (e.get("up30", 0) + e.get("dn30", 0)) > 0:
            parts.append((e["up30"] - e["dn30"]) / (e["up30"] + e["dn30"]) * 0.2)
        return sum(parts) if parts else None

    raw = {
        "value": {t: -(r.get("val") or {}).get("fpe") for t, r in res.items() if 0 < ((r.get("val") or {}).get("fpe") or 0) < 300},
        "growth": {t: g for t, r in res.items() for g in [((r.get("est") or {}).get("rev_y1") or {}).get("g") or (r.get("prof") or {}).get("rev_g")] if g is not None},
        "profit": {t: (r.get("prof") or {}).get("om") for t, r in res.items() if (r.get("prof") or {}).get("om") is not None},
        "momentum": {t: m for t in res for m in [mom(t)] if m is not None},
        "revisions": {t: v for t in res for v in [rev(t)] if v is not None},
    }
    pct = {}
    for f, d in raw.items():
        ks = sorted(d, key=d.get)
        n = len(ks)
        for i, t in enumerate(ks):
            pct.setdefault(t, {})[f] = round(i / (n - 1) * 100) if n > 1 else 50

    def grade(v):
        return "A" if v >= 80 else "B" if v >= 60 else "C" if v >= 40 else "D" if v >= 20 else "F"
    for t, f in pct.items():
        if len(f) < 3:
            continue
        tot = round(sum(f.values()) / len(f))
        res[t]["quant"] = {"total": tot, "grade": grade(tot), "f": {k: [v, grade(v)] for k, v in f.items()}}


# ---------- SEC ----------

def splits_of(sym, getter=None, years=2):
    """פיצולי מניה מיאהו (chart events=split): [(תאריך, יחס)] — 8:1 → 8.0. כשל → []."""
    try:
        raw = (getter or get)(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range={years}y&interval=1mo&events=split",
                              {"User-Agent": "Mozilla/5.0"})
        ev = ((json.loads(raw).get("chart", {}).get("result") or [{}])[0].get("events") or {}).get("splits") or {}
        out = []
        for s in ev.values():
            num, den = float(s.get("numerator") or 0), float(s.get("denominator") or 0)
            if num > 0 and den > 0 and num != den:
                out.append((dt.datetime.fromtimestamp(int(s["date"]), dt.timezone.utc).date(), num / den))
        return sorted(out)
    except Exception:  # noqa: BLE001
        return []


def sec_cik_map():
    data = json.loads(get("https://www.sec.gov/files/company_tickers.json", SEC_UA))
    return {v["ticker"].upper(): int(v["cik_str"]) for v in data.values()}


def sec_form4(cik, days=90, max_filings=30):
    """בעלי עניין ישירות מטופסי 4 ב-SEC — כשיאהו לא מחזירה (מניה חדשה כמו ANT, או פיגור בעדכון)."""
    import xml.etree.ElementTree as ET  # noqa: N817
    sub = json.loads(get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", SEC_UA))
    r = sub.get("filings", {}).get("recent", {})
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    rows, buy, sell, nb, ns, n = [], 0.0, 0.0, 0, 0, 0
    seen = {}
    for i, form in enumerate(r.get("form", [])):
        if r["filingDate"][i] < since:
            break
        if form != "4" or n >= max_filings:
            continue
        n += 1
        acc, doc = r["accessionNumber"][i].replace("-", ""), r["primaryDocument"][i].split("/")[-1]
        try:
            x = ET.fromstring(get(f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}", SEC_UA))
        except Exception:  # noqa: BLE001
            continue
        time.sleep(0.12)
        who = (x.findtext(".//reportingOwner/reportingOwnerId/rptOwnerName") or "").title()
        rel = x.find(".//reportingOwner/reportingOwnerRelationship")
        pos = ""
        if rel is not None:
            pos = rel.findtext("officerTitle") or ("Director" if (rel.findtext("isDirector") or "") in ("1", "true") else
                                                   "10% Owner" if (rel.findtext("isTenPercentOwner") or "") in ("1", "true") else "")
        for t in x.findall(".//nonDerivativeTable/nonDerivativeTransaction"):
            code = t.findtext("transactionCoding/transactionCode") or ""
            if code not in ("P", "S"):
                continue
            sh = num(t.findtext("transactionAmounts/transactionShares/value"), 0) or 0
            px = num(t.findtext("transactionAmounts/transactionPricePerShare/value"), 4) or 0
            d = t.findtext("transactionDate/value") or r["filingDate"][i]
            v = round(sh * px)
            kind = "buy" if code == "P" else "sell"
            key = (d[:10], who, kind, int(sh), v, num(px, 4))
            if key in seen and seen[key] != acc:  # אותה עסקה בשני טפסים נפרדים (מגישים משותפים) — נספרת פעם אחת
                continue
            seen[key] = acc
            if kind == "buy":
                buy += v; nb += 1
            else:
                sell += v; ns += 1
            rows.append([dmy(dt.date.fromisoformat(d[:10])), who, pos, kind, int(sh), v])
    if not n:
        return None
    rows.sort(key=lambda z: dt.datetime.strptime(z[0], "%d.%m.%Y"), reverse=True)
    return {"days": days, "buy": buy, "sell": sell, "nb": nb, "ns": ns, "rows": rows[:8], "src": "SEC — טופסי 4"}


def sec_block(cik, days, forms):
    sub = json.loads(get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", SEC_UA))
    r = sub.get("filings", {}).get("recent", {})
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    out = []
    for i, form in enumerate(r.get("form", [])):
        fd = r["filingDate"][i]
        if fd < since:
            break
        if form not in forms:
            continue
        acc = r["accessionNumber"][i].replace("-", "")
        doc = r["primaryDocument"][i]
        items = [x.strip() for x in (r.get("items", [""] * (i + 1))[i] or "").split(",") if x.strip()]
        what = "; ".join(ITEMS_HE.get(x, x) for x in items if x != "9.01") or FORMS_HE.get(form, form)
        y, m, d = fd.split("-")
        out.append([f"{d}.{m}.{y}", form, what, f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"])
        time.sleep(0.12)  # SEC: עד 10 בקשות בשנייה
    return out[:15]


# ---------- חדשות לכל מניה ----------

def allowed_fn():
    s = load("config/sources.json")
    exact = {x.lower() for x in s["exact"]}
    contains = [x.lower() for x in s["contains"]]
    pay = [x.lower() for x in s.get("paywall", []) + s.get("opinion_sources", [])]  # חדשות חברה: בלי חומת תשלום ובלי אתרי דעה/המלצות
    def sub(a, s):  # גבולות מילה למילים לועזיות: "globes" לא יתאים ל-"Globest"
        return re.search(r"(?<![a-z])" + re.escape(a) + r"(?![a-z])", s) is not None if re.search(r"[a-z]", a) else a in s
    def ok(src, link=""):
        v = (src or "").strip().lower()
        if paywall.host_pay(link):  # חומת תשלום לפי מארח הקישור
            return False
        if v in pay or any(sub(a, v) for a in pay if len(a) > 3):  # חומת תשלום
            return False
        return v in exact or any(sub(a, v) for a in contains)
    return ok


def tag(block, t):
    m = re.search(rf"<{t}[^>]*>([\s\S]*?)</{t}>", block)
    if not m:
        return ""
    s = re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", m.group(1))
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html.unescape(s))).strip()


def gnews(q, days, he):
    import feedpool  # 23.12 (המשתמש): מהאתרים עצמם — Google News אוסר על תוכנות (robots.txt)
    if not feedpool.use_google():
        return [{"title": x["title"], "link": x["link"], "src": x["src"], "t": x["t"].astimezone(TZ), "he": he}
                for x in feedpool.search(q, days, he=he)]
    loc = "hl=he&gl=IL&ceid=IL:he" if he else "hl=en-US&gl=US&ceid=US:en"
    xml = get(f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}+when:{days}d&{loc}", WEB_UA)
    out = []
    for b in re.findall(r"<item[\s>][\s\S]*?</item>", xml):
        title, link, src = tag(b, "title"), tag(b, "link"), tag(b, "source")
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        try:
            t = email.utils.parsedate_to_datetime(tag(b, "pubDate")).astimezone(TZ)
        except Exception:  # noqa: BLE001
            continue
        if title and link.startswith("http"):
            out.append({"title": title, "link": link, "src": src, "t": t, "he": he})
    return out


def words(s):
    return {w for w in re.sub(r"[^֐-׿A-Za-z0-9 ]", " ", s).lower().split() if len(w) > 2}


def news_block(name_en, name_he, days, n, ok):
    items = []
    for q, he in ((f'"{name_en}"', False), (name_he, True)):
        if not q:
            continue
        try:
            items += gnews(q, days, he)
        except Exception:  # noqa: BLE001
            pass
    junk = re.compile(r"stock price, news, quote|quote & history|stock quote|price today|\| (?:stock|share) price", re.I)
    items = [i for i in items if ok(i["src"], i.get("link", "")) and not junk.search(i["title"])]
    items.sort(key=lambda i: i["t"], reverse=True)
    picked = []
    for it in items:
        w = words(it["title"])
        if any(len(w & words(p["title"])) / max(1, min(len(w), len(words(p["title"])))) >= 0.5 for p in picked):
            continue
        picked.append(it)
        if len(picked) >= n:
            break
    return [[p["t"].strftime("%d.%m.%Y"), p["t"].strftime("%H:%M"), p["title"], p["src"], p["link"], p["he"]] for p in picked]


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/research.json")
    a = ap.parse_args()
    tickers = load("config/tickers.json")["portfolio"]
    cfg = load("config/research.json")
    ov = cfg.get("overrides", {})
    ok = allowed_fn()
    errors, res = [], {}
    try:
        ciks = sec_cik_map()
    except Exception as e:  # noqa: BLE001
        ciks = {}
        errors.append(f"SEC ticker map: {e}")
    for t, spec in tickers.items():
        sym = spec.get("symbol", t)
        o = ov.get(t, {})
        try:
            comp = load(f"content/companies/{t}.json")
        except Exception:  # noqa: BLE001
            comp = {}
        block = {}
        y, errs = yf_block(sym, cfg.get("earnings_history", 8))
        if o.get("earnings", True) is False:
            y.pop("earnings", None)
        elif o.get("earnings") == "next" and y.get("earnings"):
            # מניות בסיאול: נתוני הרווח למניה של יאהו לא אמינים, אבל מועד הדוח הבא כן
            nx = y["earnings"].get("next")
            y["earnings"] = {"history": [], "next": nx} if nx else None
            if not nx:
                y.pop("earnings", None)
        block.update(y)
        errors += [f"{t} {e}" for e in errs]
        try:
            fb, ferrs = fund_block(sym)
            block.update(fb)
            errors += [f"{t} {e}" for e in ferrs]
        except Exception as e:  # noqa: BLE001
            errors.append(f"{t} fundamentals: {e}")
        us = (o.get("us_symbol") or "").upper()  # מניה זרה שנסחרת גם בנאסד״ק (ADR), למשל SK hynix → SKHY
        if us:
            try:
                ub, uerrs = fund_block(us)
                if ub.get("ud") and not block.get("ud"):
                    # יעדי המחיר כאן בדולר לתעודת ADR (לא בוון) — האתר מציג אותם עם $ ו"לתעודה"
                    block["ud"] = ub["ud"]
                    block["ud_src"] = f"Yahoo Finance ({us}, נאסד״ק)"
                errors += [f"{t}/{us} {e}" for e in uerrs if "upgrades" in e]
            except Exception as e:  # noqa: BLE001
                errors.append(f"{t}/{us} fundamentals: {e}")
        sec_t = us or t.upper()
        if (o.get("sec", True) or us) and sec_t in ciks:
            try:
                s = sec_block(ciks[sec_t], cfg.get("sec_days", 45), set(cfg.get("sec_forms", [])))
                if s:
                    block["sec"] = s
            except Exception as e:  # noqa: BLE001
                errors.append(f"{t} sec: {e}")
            if "ins" not in block and not us:  # למנפיק זר (ADR) אין חובת טופס 4
                try:
                    f4 = sec_form4(ciks[sec_t])
                    if f4:
                        block["ins"] = f4
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{t} form4: {e}")
        try:
            name_en = o.get("news_query") or re.sub(r"\s*\(.*?\)", "", comp.get("name", t))
            nb = news_block(name_en, comp.get("he"), cfg.get("news_days", 10), cfg.get("news_per_ticker", 6), ok)
            if nb:
                block["news"] = nb
        except Exception as e:  # noqa: BLE001
            errors.append(f"{t} news: {e}")
        if block:
            res[t] = block
    try:
        quant_scores(res, load("data/stocks.json").get("tickers", {}))
    except Exception as e:  # noqa: BLE001
        errors.append(f"quant: {e}")
    try:
        inst_history(res, ROOT / "data/inst_hist.json")
    except Exception as e:  # noqa: BLE001
        errors.append(f"inst_hist: {e}")
    try:
        est_history(res, ROOT / "data/est_hist.json")
    except Exception as e:  # noqa: BLE001
        errors.append(f"est_hist: {e}")
    if len(res) < len(tickers) / 2:
        print("FAIL: too little collected", len(res), errors[:10], file=sys.stderr)
        return 1
    out = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "by": "GitHub Actions — scripts/collect_research.py",
           "src": {"targets": "Yahoo Finance (yfinance)", "ratings": "Yahoo Finance (yfinance)", "earnings": "Yahoo Finance (yfinance)",
                   "sec": "SEC EDGAR", "val/est/ud/ins/fin/short/own/inst/react": "Yahoo Finance (yfinance)",
                   "quant": "חישוב בקוד — אחוזון בתוך התיק", "news": "Google News — רק אתרים מ-config/sources.json"},
           "tickers": res, "errors": errors[:60]}
    p = ROOT / a.out
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(p)
    print({t: sorted(v) for t, v in res.items()}, "errors:", len(errors))
    return 0


if __name__ == "__main__":
    sys.exit(main())
