#!/usr/bin/env python3
"""רוטציה בין סקטורים (24.12.2026) → data/rotation.json. בלי מודל.

11 קרנות הסקטורים של S&P 500 (SPDR) מול SPY, בשיטת "גרף הסיבוב היחסי" (RRG):
  עוצמה יחסית = מחיר הסקטור / SPY;
  RS-Ratio  = 100 × עוצמה יחסית / הממוצע שלה ב-RATIO_N ימים (מעל 100 — הסקטור חזק מהשוק);
  RS-Momentum = 100 × RS-Ratio / הממוצע שלו ב-MOM_N ימים (מעל 100 — העוצמה היחסית משתפרת).
ארבעה רבעים: מובילים (חזק ומשתפר), נחלשים (חזק אבל מאבד תאוצה), מפגרים, משתפרים.
לכל סקטור: הנקודה של היום ו-TRAIL נקודות שבועיות קודמות (השובל בגרף), ותשואה חודשית ו-3 חודשים.
מקור: יאהו פייננס (yfinance). שימוש: python3 scripts/collect_rotation.py
"""
import datetime as dt
import json
import math
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data/rotation.json"
SECTORS = [("XLK", "טכנולוגיה"), ("XLC", "תקשורת"), ("XLY", "צריכה מחזורית"), ("XLP", "צריכה בסיסית"), ("XLF", "פיננסים"),
           ("XLV", "בריאות"), ("XLI", "תעשייה"), ("XLE", "אנרגיה"), ("XLB", "חומרים"), ("XLU", "תשתיות"), ("XLRE", "נדל״ן")]
BENCH = "SPY"
RATIO_N, MOM_N, TRAIL = 50, 10, 5


def sma(a, n, i):
    return sum(a[i - n + 1:i + 1]) / n if i >= n - 1 else None


def rrg(px, bench):
    """px, bench: [(date, close)] על אותם ימים. מחזיר [(date, ratio, mom)]."""
    b = dict(bench)
    rows = [(d, c / b[d]) for d, c in px if b.get(d)]
    rs = [r for _, r in rows]
    ratio = [100 * rs[i] / sma(rs, RATIO_N, i) if sma(rs, RATIO_N, i) else None for i in range(len(rs))]
    out = []
    for i in range(len(rows)):
        win = [x for x in ratio[max(0, i - MOM_N + 1):i + 1] if x is not None]
        if ratio[i] is None or len(win) < MOM_N:
            continue
        out.append((rows[i][0], round(ratio[i], 2), round(100 * ratio[i] / (sum(win) / len(win)), 2)))
    return out


def quadrant(r, m):
    return "lead" if r >= 100 and m >= 100 else "weak" if r >= 100 else "lag" if m < 100 else "improve"


def build(prices):
    bench = prices.get(BENCH) or []
    out = []
    for t, he in SECTORS:
        px = prices.get(t) or []
        pts = rrg(px, bench)
        if len(pts) < 5 * TRAIL:
            continue
        trail = pts[::-5][:TRAIL + 1][::-1]  # נקודה בשבוע (5 ימי מסחר), מהישנה לחדשה
        c = [x for _, x in px]
        ret = lambda n: round((c[-1] / c[-1 - n] - 1) * 100, 2) if len(c) > n else None  # noqa: E731
        d, r, m = pts[-1]
        out.append({"t": t, "he": he, "ratio": r, "mom": m, "q": quadrant(r, m), "m1": ret(21), "m3": ret(63),
                     "trail": [[x[0].isoformat(), x[1], x[2]] for x in trail]})
    return out


def download(tickers):
    import yfinance as yf
    df = yf.download(tickers, period="14mo", interval="1d", auto_adjust=True, group_by="ticker", threads=True, progress=False)
    out = {}
    for t in tickers:
        try:
            s = df[t]["Close"]
        except Exception:  # noqa: BLE001
            continue
        out[t] = [(i.date(), float(v)) for i, v in s.items() if v is not None and math.isfinite(float(v)) and float(v) > 0]
    return out


def main():
    prices = download([t for t, _ in SECTORS] + [BENCH])
    secs = build(prices)
    if len(secs) < 6:
        print("FAIL: rotation — too few sectors", len(secs), file=sys.stderr)
        return 1
    OUT.write_text(json.dumps({"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
                               "asof": max(s["trail"][-1][0] for s in secs), "src": "יאהו פייננס — קרנות הסקטורים של S&P 500 מול SPY",
                               "sectors": secs}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print("rotation:", [(s["t"], s["q"]) for s in secs])
    return 0


if __name__ == "__main__":
    sys.exit(main())
