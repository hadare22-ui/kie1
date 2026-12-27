#!/usr/bin/env python3
"""בדיקה לאחור של סוכן הרעיונות (24.12.2026) → data/ideas_backtest.json. בלי מודל.

אותם כללים כמו ב-scripts/ideas.py, על 3 השנים האחרונות:
  - כל יום מסחר: מניה שעוברת לראשונה את 7 תנאי תבנית המגמה של מינרביני + עוצמה יחסית ≥ 70 (אחוזון ביקום) = רעיון;
  - מסנן מצב השוק: S&P 500 מתחת לממוצע 200 יום — אין רעיונות; מתחת לממוצע 50 — עד 2 ביום; אחרת עד 5 ביום (החזקים קודם);
  - כניסה בסגירה של יום המסחר הבא; מדידה אחרי חודש (21 ימים), 3 חודשים (63) ושנה (252) מול S&P 500 באותם ימים;
  - גרסה עם כלל יציאה: יוצאים בסגירה הראשונה מתחת לממוצע 50 יום (עד שנה).
מגבלות שמוצגות באתר: היקום הוא המניות של S&P 500 ונאסד״ק 100 היום (הטיית שורדים — מניות שיצאו מהמדד לא נבדקות),
בלי עמלות, מסים ודיבידנדים. רץ פעם בשבוע (קובץ חדש מ-6 ימים — דילוג).
"""
import datetime as dt
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data/ideas_backtest.json"
YEARS, RS_MIN, CAP_UP, CAP_CAUTION = 3, 70, 5, 2
H = (("m1", 21), ("m3", 63), ("m12", 252))


def run_bt(close, bench):
    """close: DataFrame (תאריכים × מניות) של סגירות; bench: Series של S&P 500. מחזיר (trades, summary)."""
    import numpy as np
    import pandas as pd
    close = close.sort_index()
    bench = bench.reindex(close.index).ffill()
    s50, s150, s200 = close.rolling(50).mean(), close.rolling(150).mean(), close.rolling(200).mean()
    s200_prev = s200.shift(22)
    hi, lo = close.rolling(252).max(), close.rolling(252).min()
    ok = (close > s150) & (close > s200) & (s150 > s200) & (s200 > s200_prev) & (s50 > s150) & (s50 > s200) & (close > s50) & (close >= 1.3 * lo) & (close >= 0.75 * hi)
    rs_raw = 0.4 * close / close.shift(63) + 0.2 * close / close.shift(126) + 0.2 * close / close.shift(189) + 0.2 * close / close.shift(252)
    rs = rs_raw.rank(axis=1, pct=True) * 98 + 1
    passing = ok & (rs >= RS_MIN)
    new = passing & ~passing.shift(1, fill_value=False)
    b50, b200 = bench.rolling(50).mean(), bench.rolling(200).mean()
    start = close.index[-1] - pd.Timedelta(days=365 * YEARS)
    idx = list(close.index)
    trades = []
    for k, d in enumerate(idx):
        if d < start or k + 1 >= len(idx) or pd.isna(b200.iloc[k]):
            continue
        cap = 0 if bench.iloc[k] < b200.iloc[k] else CAP_CAUTION if bench.iloc[k] < b50.iloc[k] else CAP_UP
        if not cap:
            continue
        row = new.iloc[k]
        cands = [t for t in row.index[row.values] if not np.isnan(rs.iloc[k][t])]
        cands = sorted(cands, key=lambda t: -rs.iloc[k][t])[:cap]
        for t in cands:
            e_i = k + 1
            e_px, e_b = close.iloc[e_i][t], bench.iloc[e_i]
            if np.isnan(e_px):
                continue
            tr = {"t": t, "d": idx[e_i].date().isoformat()}
            for h, n in H:
                j = e_i + n
                if j < len(idx) and not np.isnan(close.iloc[j][t]):
                    tr[h] = round(float((close.iloc[j][t] / e_px - 1) * 100), 2)
                    tr[h + "_spx"] = round(float((bench.iloc[j] / e_b - 1) * 100), 2)
            # כלל יציאה: סגירה ראשונה מתחת לממוצע 50, עד שנה
            seg_c, seg_s = close[t].iloc[e_i + 1:e_i + 253], s50[t].iloc[e_i + 1:e_i + 253]
            below = seg_c[seg_c < seg_s]
            if len(below):
                xd = below.index[0]
                tr["exit"] = round(float((below.iloc[0] / e_px - 1) * 100), 2)
                tr["exit_spx"] = round(float((bench.loc[xd] / e_b - 1) * 100), 2)
                tr["exit_days"] = int(idx.index(xd) - e_i)
            elif e_i + 252 < len(idx):
                tr["exit"], tr["exit_spx"], tr["exit_days"] = tr.get("m12"), tr.get("m12_spx"), 252
            trades.append(tr)
    return trades, summarize(trades)


def summarize(trades):
    def agg(rows, k):
        xs = [r for r in rows if r.get(k) is not None]
        if not xs:
            return None
        ret = float(sum(r[k] for r in xs) / len(xs))
        spx = float(sum(r[k + "_spx"] for r in xs) / len(xs))
        return {"n": len(xs), "ret": round(ret, 2), "spx": round(spx, 2), "beat": round(sum(1 for r in xs if r[k] > r[k + "_spx"]) / len(xs) * 100),
                "win": round(sum(1 for r in xs if r[k] > 0) / len(xs) * 100), "med": round(float(sorted(r[k] for r in xs)[len(xs) // 2]), 2)}
    out = {"all": {h: agg(trades, h) for h, _ in H}, "exit": agg(trades, "exit")}
    years = sorted({r["d"][:4] for r in trades})
    out["by_year"] = {y: {h: agg([r for r in trades if r["d"].startswith(y)], h) for h, _ in H} for y in years}
    out["n"] = len(trades)
    xd = [r["exit_days"] for r in trades if r.get("exit_days") is not None]
    if xd:
        out["exit_days"] = round(sum(xd) / len(xd))
    return out


def bt_13f(close, bench, hist, cmap, lag_days=46, min_shares=1):
    """בדיקה לאחור לאות 'פוזיציה חדשה של משקיע-על' (27.12): לכל קרן ורבעון — מניה שלא הוחזקה ברבעון הקודם.
    כניסה בסגירה הראשונה אחרי סוף הרבעון + lag_days (המועד האחרון להגשת דוח 13F), מדידה אחרי 3 חודשים ושנה מול S&P 500."""
    import pandas as pd
    close = close.sort_index()
    bench = bench.reindex(close.index).ffill()
    idx = close.index
    trades = []
    for cik, per in (hist or {}).items():
        ps = sorted(per)
        for a, b in zip(ps, ps[1:]):
            prev, cur = per[a], per[b]
            for cu, sh in cur.items():
                if sh < min_shares or prev.get(cu):
                    continue
                t = cmap.get(cu)
                if not t or t not in close.columns:
                    continue
                d0 = pd.Timestamp(b) + pd.Timedelta(days=lag_days)
                j = idx.searchsorted(d0)
                if j >= len(idx) or pd.isna(close[t].iloc[j]):
                    continue
                e_px, e_b = float(close[t].iloc[j]), float(bench.iloc[j])
                tr = {"t": t, "d": idx[j].date().isoformat(), "fund": cik, "q": b}
                for h, n in (("m3", 63), ("m12", 252)):
                    k = j + n
                    if k < len(idx) and not pd.isna(close[t].iloc[k]):
                        tr[h] = round(float((close[t].iloc[k] / e_px - 1) * 100), 2)
                        tr[h + "_spx"] = round(float((bench.iloc[k] / e_b - 1) * 100), 2)
                trades.append(tr)
    seen, uniq = set(), []
    for tr in sorted(trades, key=lambda x: x["d"]):
        k = (tr["t"], tr["q"])  # אותה מניה שכמה קרנות פתחו באותו רבעון — עסקה אחת
        if k in seen:
            continue
        seen.add(k)
        uniq.append(tr)

    def agg(rows, k):
        xs = [r for r in rows if r.get(k) is not None]
        if not xs:
            return None
        return {"n": len(xs), "ret": round(sum(r[k] for r in xs) / len(xs), 2), "spx": round(sum(r[k + "_spx"] for r in xs) / len(xs), 2),
                "beat": round(sum(1 for r in xs if r[k] > r[k + "_spx"]) / len(xs) * 100), "win": round(sum(1 for r in xs if r[k] > 0) / len(xs) * 100)}
    return {"n": len(uniq), "m3": agg(uniq, "m3"), "m12": agg(uniq, "m12"), "from": uniq[0]["d"] if uniq else None}


def main():
    try:
        old = json.loads(OUT.read_text(encoding="utf-8"))
        if (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(old["generated"])).days < 6:
            print("backtest: fresh, skip")
            return 0
    except Exception:  # noqa: BLE001
        pass
    import yfinance as yf
    uni = json.loads((ROOT / "data/universe.json").read_text(encoding="utf-8")).get("tickers") or []
    period = f"{YEARS + 2}y"
    frames = []
    for i in range(0, len(uni), 200):
        df = yf.download(uni[i:i + 200], period=period, interval="1d", auto_adjust=True, progress=False, threads=True)["Close"]
        frames.append(df)
    import pandas as pd
    close = pd.concat(frames, axis=1)
    close = close.loc[:, ~close.columns.duplicated()].dropna(axis=1, thresh=300)
    bench = yf.download("^GSPC", period=period, interval="1d", auto_adjust=True, progress=False)["Close"]
    if hasattr(bench, "columns"):
        bench = bench.iloc[:, 0]
    trades, summ = run_bt(close, bench)
    if not trades:
        print("FAIL: backtest — no trades", file=sys.stderr)
        return 1
    sig13 = None
    try:
        hist = json.loads((ROOT / "data/13f_hist.json").read_text(encoding="utf-8"))
        U = json.loads((ROOT / "data/universe.json").read_text(encoding="utf-8")).get("cusip", {})
        cmap = {(k[2:11] if len(k) == 12 else k): t for k, t in U.items() if t}
        try:
            cmap.update({k: t for k, t in json.loads((ROOT / "data/cusip_extra.json").read_text(encoding="utf-8")).items() if t})
        except Exception:  # noqa: BLE001
            pass
        need = sorted({cmap[cu] for per in hist.values() for q in per.values() for cu in q if cu in cmap} - set(close.columns))
        if need:
            ex = yf.download(need[:400], period=period, interval="1d", auto_adjust=True, progress=False, threads=True)["Close"]
            if hasattr(ex, "columns"):
                close = pd.concat([close, ex.loc[:, [c for c in ex.columns if c not in close.columns]]], axis=1)
        sig13 = bt_13f(close, bench, hist, cmap)
    except Exception as e:  # noqa: BLE001
        print(f"backtest 13F: {e}", file=sys.stderr)
    out = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"), "years": YEARS, "universe": int(close.shape[1]), "sig13f": sig13,
           "from": trades[0]["d"], "to": trades[-1]["d"], "summary": summ, "recent": trades[-30:],
           "note": "היקום: המניות של S&P 500 ונאסד״ק 100 היום (הטיית שורדים); בלי עמלות, מסים ודיבידנדים.", "src": "יאהו פייננס"}
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print("backtest:", summ["n"], summ["all"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
