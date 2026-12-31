#!/usr/bin/env python3
"""כרטיס מניה לכל מניה שמופיעה אצל משקיעי-העל, בסוכן הרעיונות ובקניות המנהלים → data/cards.json (24.12.2026).

בכל ריצה (מחירים, יאהו פייננס, הורדה אחת לכל המניות): מחיר, תשואה בחודש / 3 חודשים / שנה, ולכל רבעון ב-9 הרבעונים האחרונים —
המחיר הנמוך, הגבוה והממוצע (סגירות), כדי להעריך באיזה מחיר קרן קנתה או מכרה ברבעון שבו דיווחה.
פעם בשבוע לכל מניה (עד INFO_MAX לריצה): סקטור, שווי שוק, מכפילים, הערכות אנליסטים (המלצה, מחיר יעד, מספר אנליסטים), הדוח הבא.
תיאור החברה בעברית — פעם אחת לכל מניה (Haiku, עד DESC_MAX לריצה), בלי מספרים.
"""
import datetime as dt
import json
import os
import pathlib
import re
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data/cards.json"
INFO_DAYS, INFO_MAX, DESC_MAX, NQ = 7, 110, 150, 9
CARD_V = 3  # 3: דוחות רבעוניים (הכנסות ורווח למניה) והיסטוריית דוחות מול צפי. 2: 2: דיבידנד באחוזים ותאריך הדוח הבא/האחרון — כרטיס בגרסה ישנה נשלף מחדש
SECT_HE = {"Technology": "טכנולוגיה", "Healthcare": "בריאות", "Financial Services": "פיננסים", "Consumer Cyclical": "צריכה מחזורית",
           "Consumer Defensive": "צריכה בסיסית", "Communication Services": "תקשורת", "Industrials": "תעשייה", "Energy": "אנרגיה",
           "Utilities": "תשתיות", "Real Estate": "נדל״ן", "Basic Materials": "חומרי גלם"}
REC_HE = {"strong_buy": "קנייה חזקה", "buy": "קנייה", "hold": "החזק", "underperform": "תשואת חסר", "sell": "מכירה", "none": None}


def load(p, default):
    try:
        return json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def wanted():
    """הסימולים מכל המקורות, והשם הידוע לכל אחד."""
    names = {"SPY": "S&P 500 (SPY)"}  # להשוואה: S&P 500 מאז סוף הרבעון
    inv = load(ROOT / "data/investors.json", {})
    for f in inv.get("funds") or []:
        P = f.get("port") or {}
        for r in (P.get("top") or []) + [x for v in (P.get("moves") or {}).values() for x in v]:
            if r.get("t"):
                names.setdefault(r["t"], r.get("name") or "")
    for i in load(ROOT / "data/ideas.json", {}).get("ideas") or []:
        names.setdefault(i["t"], i.get("name") or "")
    ub = load(ROOT / "data/insider_buys.json", {})
    for b in ub.get("buys") or []:
        names.setdefault(b["t"], (ub.get("names") or {}).get(b["t"], ""))
    return names


def q_end(d):
    """סוף הרבעון של התאריך."""
    m = ((d.month - 1) // 3 + 1) * 3
    nxt = dt.date(d.year + (m == 12), m % 12 + 1, 1)
    return nxt - dt.timedelta(days=1)


def clamp52(c):
    px = c.get("px")
    if not px:
        return c
    if c.get("hi52") and px > c["hi52"]:
        c["hi52"] = px
    if c.get("lo52") and px < c["lo52"]:
        c["lo52"] = px
    return c


def price_block(s, today):
    """s: Series של סגירות (אינדקס תאריכים). מחזיר {px, d, r1m, r3m, r12m, q:{סוף רבעון: [נמוך, גבוה, ממוצע, סגירה]}}."""
    s = s.dropna()
    if len(s) < 30:
        return None
    px = float(s.iloc[-1])
    out = {"px": round(px, 2), "d": s.index[-1].date().isoformat()}
    for k, n in (("r1m", 21), ("r3m", 63), ("r12m", 252)):
        if len(s) > n:
            out[k] = round((px / float(s.iloc[-1 - n]) - 1) * 100, 1)
    q = {}
    ends = sorted({q_end(x.date()) for x in s.index})[-NQ:]
    for e in ends:
        st = dt.date(e.year, e.month - 2, 1)
        w = s[(s.index.date >= st) & (s.index.date <= e)]
        if len(w) >= 15:
            q[e.isoformat()] = [round(float(w.min()), 2), round(float(w.max()), 2), round(float(w.mean()), 2), round(float(w.iloc[-1]), 2)]
    out["q"] = q
    mon = {}
    for x, v in zip(s.index, s.values):  # מחיר סוף חודש, 24 החודשים האחרונים — לגרף בכרטיס המניה
        mon[x.strftime("%Y-%m")] = round(float(v), 2)
    out["m"] = [[k, mon[k]] for k in sorted(mon)][-24:]
    return out


def info_block(i):
    """Ticker.info (יאהו) → השדות לכרטיס. בלי ערך — לא נשמר."""
    def n(k, r=2):
        v = i.get(k)
        try:
            v = float(v)
        except (TypeError, ValueError):
            return None
        return round(v, r) if v == v and abs(v) != float("inf") else None
    # 27.12: earningsTimestamp הוא לפעמים הדוח האחרון (GRMN: "הדוח הבא 28.10") — הבא רק אם הוא בעתיד, אחרת "האחרון"
    today = dt.date.today().isoformat()
    ds = sorted({dt.datetime.fromtimestamp(v, dt.timezone.utc).date().isoformat() for v in (i.get(k) for k in ("earningsTimestamp", "earningsTimestampStart", "earningsTimestampEnd")) if isinstance(v, (int, float)) and v > 0})
    nxt = next((d for d in ds if d >= today), None)
    last = next((d for d in reversed(ds) if d < today), None)
    out = {"name": i.get("longName") or i.get("shortName"), "sector": SECT_HE.get(i.get("sector")),
           "mcap": n("marketCap", 0), "pe": n("trailingPE", 1), "fpe": n("forwardPE", 1), "ps": n("priceToSalesTrailing12Months", 1),
           "dy": n("dividendYield", 2), "rev_g": n("revenueGrowth", 3), "nm": n("profitMargins", 3), "beta": n("beta", 2),
           "rec": REC_HE.get(i.get("recommendationKey")), "rec_m": n("recommendationMean", 2), "an": n("numberOfAnalystOpinions", 0),
           "tg": n("targetMeanPrice", 2), "tg_hi": n("targetHighPrice", 2), "tg_lo": n("targetLowPrice", 2),
           "hi52": n("fiftyTwoWeekHigh", 2), "lo52": n("fiftyTwoWeekLow", 2), "next_er": nxt, "last_er": last,
           "_sum": (i.get("longBusinessSummary") or "")[:1200]}
    if out["rev_g"] is not None:
        out["rev_g"] = round(out["rev_g"] * 100, 1)
    if out["nm"] is not None:
        out["nm"] = round(out["nm"] * 100, 1)
    # 27.12: dividendYield של יאהו כבר באחוזים (META 0.3 = 0.3%, לא 30%)
    if out["an"] is not None:
        out["an"] = int(out["an"])
    return {k: v for k, v in out.items() if v not in (None, "")}


def fin_block(tk):
    """8 הרבעונים האחרונים: הכנסות ורווח למניה מדולל (quarterly_income_stmt), ו-8 הדוחות האחרונים מול הצפי (get_earnings_dates)."""
    out = {}
    try:
        q = tk.quarterly_income_stmt
        if q is not None and not q.empty:
            rows = []
            for col in sorted(q.columns)[-8:]:
                rev = q.at["Total Revenue", col] if "Total Revenue" in q.index else None
                eps = q.at["Diluted EPS", col] if "Diluted EPS" in q.index else None
                rev = float(rev) if rev is not None and rev == rev else None
                eps = float(eps) if eps is not None and eps == eps else None
                if rev or eps is not None:
                    rows.append([str(col)[:10], round(rev) if rev else None, round(eps, 2) if eps is not None else None])
            if rows:
                out["fin"] = rows
    except Exception as e:  # noqa: BLE001
        print(f"cards: income: {str(e)[:100]}", file=sys.stderr)
    try:
        ed = tk.get_earnings_dates(limit=12)
        if ed is not None and not ed.empty:
            er = []
            for idx, row in ed.sort_index().iterrows():
                est, rep, sur = row.get("EPS Estimate"), row.get("Reported EPS"), row.get("Surprise(%)")
                if rep == rep and rep is not None:
                    er.append([idx.date().isoformat(), None if est != est else round(float(est), 2), round(float(rep), 2), None if sur != sur else round(float(sur), 1)])
            if er:
                out["er"] = er[-8:]
    except Exception as e:  # noqa: BLE001
        print(f"cards: earnings: {str(e)[:100]}", file=sys.stderr)
    return out


def describe(cards, todo, key, ask=None):
    """תיאור קצר בעברית (שני משפטים, בלי מספרים) מהתיאור של יאהו. מחזיר כמה נכתבו."""
    if not todo or not key:
        return 0
    sys.path.insert(0, str(ROOT / "scripts"))
    from auto_brief import ask as _ask, parse_json
    ask = ask or _ask
    n = 0
    for i in range(0, len(todo), 15):
        part = todo[i:i + 15]
        facts = [{"t": t, "name": cards[t].get("name"), "about": cards[t]["_sum"]} for t in part]
        prompt = ("לכל חברה כתוב 'he': תיאור בעברית פשוטה בשני משפטים קצרים — מה החברה עושה ומאיפה היא מרוויחה. "
                  "בלי מספרים, בלי שנים, בלי שבחים ובלי הערכה. שם החברה באנגלית כמו שהוא.\n"
                  "החזר JSON בלבד: רשימה של {\"t\", \"he\"}.\n\n" + json.dumps(facts, ensure_ascii=False))
        try:
            res = ask({"model": os.environ.get("BRIEF_MODEL") or "claude-haiku-5-5", "max_tokens": 3000,
                       "messages": [{"role": "user", "content": prompt}]}, key)
            out = parse_json("".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"))
        except Exception as e:  # noqa: BLE001
            print(f"cards: describe: {str(e)[:150]}", file=sys.stderr)
            break
        for o in out if isinstance(out, list) else []:
            t, he = str(o.get("t") or ""), str(o.get("he") or "").strip()[:400]
            bare = he.replace(str(cards.get(t, {}).get("name") or ""), "").replace(t, "")
            if t in part and he and re.search(r"[\u0590-\u05FF]", he) and not re.search(r"\d", bare):
                cards[t]["about"] = he
                n += 1
    return n


def run(today, names, closes, info_get, key=None, ask=None, path=OUT, fin_get=None):
    old = load(path, {})
    cards = old.get("cards") or {}
    for t, nm in names.items():
        c = cards.setdefault(t, {})
        if nm and not c.get("name"):
            c["name"] = nm
        s = closes.get(t)
        if s is not None:
            pb = price_block(s, today)
            if pb:
                c.update(pb)
    stale = sorted([t for t in names if (cards[t].get("upd") or "") < (today - dt.timedelta(days=INFO_DAYS)).isoformat() or cards[t].get("v") != CARD_V],
                   key=lambda t: cards[t].get("upd") or "")[:INFO_MAX]
    nerr = 0
    for t in stale:
        try:
            ib = info_block(info_get(t) or {})
        except Exception as e:  # noqa: BLE001
            nerr += 1
            print(f"cards: {t}: {str(e)[:120]}", file=sys.stderr)
            continue
        if len(ib) > 2:
            cards[t].update(ib)
            if fin_get:
                try:
                    cards[t].update({k: v for k, v in (fin_get(t) or {}).items() if v})
                except Exception as e:  # noqa: BLE001
                    print(f"cards: fin {t}: {str(e)[:120]}", file=sys.stderr)
            cards[t]["upd"], cards[t]["v"] = today.isoformat(), CARD_V
            if "next_er" not in ib:
                cards[t].pop("next_er", None)
            if cards[t].get("dy") and "dy" not in ib:
                cards[t].pop("dy", None)
    for c in cards.values():  # 31.12: שיא/שפל 52 שבועות מתעדכנים שבועית והמחיר יומית — מחיר מעל השיא הציג "+2.5% מהשיא"
        clamp52(c)
    todo = [t for t in names if cards[t].get("_sum") and not cards[t].get("about")][:DESC_MAX]
    nd = describe(cards, todo, key, ask)
    for c in cards.values():
        if c.get("about"):
            c.pop("_sum", None)  # הטקסט באנגלית נחוץ רק עד שנכתב התיאור בעברית
    out = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"), "src": "יאהו פייננס",
           "cards": {t: {k: v for k, v in c.items()} for t, c in sorted(cards.items())}}
    pathlib.Path(path).write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return {"n": len(names), "info": len(stale) - nerr, "err": nerr, "desc": nd}


def main():
    import yfinance as yf
    names = wanted()
    syms = sorted(names)
    closes = {}
    start = (dt.date.today() - dt.timedelta(days=NQ * 92 + 40)).isoformat()
    for i in range(0, len(syms), 200):
        try:
            df = yf.download(syms[i:i + 200], start=start, interval="1d", auto_adjust=False, progress=False, threads=True)["Close"]
        except Exception as e:  # noqa: BLE001
            print(f"cards: download: {e}", file=sys.stderr)
            continue
        if hasattr(df, "columns"):
            for t in df.columns:
                closes[str(t)] = df[t]
        else:
            closes[syms[i]] = df

    def info_get(t):
        time.sleep(0.3)
        return yf.Ticker(t).info

    def fin_get(t):
        return fin_block(yf.Ticker(t))

    r = run(dt.date.today(), names, closes, info_get, os.environ.get("ANTHROPIC_API_KEY", "").strip(), fin_get=fin_get)
    print(f"cards: {r['n']} stocks, prices {len(closes)}, info {r['info']} (errors {r['err']}), descriptions {r['desc']}")
    if not closes:
        print("FAIL: cards — no prices", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
