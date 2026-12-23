"""מבט על התיק: חשיפות, ציון ממוצע, פוטנציאל, תנודתיות וקורלציות. דטרמיניסטי, בלי מודל.
משקל שווה כברירת מחדל; אם יש config/portfolio_weights.json ({"MSFT": 10, ...}) — לפיו (מנורמל)."""
import datetime as dt
import json
import math
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
MIN_DAYS = 60


def load(p, default=None):
    try:
        return json.loads((ROOT / p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def weights(tickers, cfg):
    """(משקלים מנורמלים, equal?). קובץ לא תקין או בלי מניות מהתיק → משקל שווה."""
    if isinstance(cfg, dict):
        w = {t: float(cfg[t]) for t in tickers if isinstance(cfg.get(t), (int, float)) and cfg[t] > 0}
        s = sum(w.values())
        if s > 0:
            return {t: w.get(t, 0.0) / s for t in tickers}, False
    return {t: 1.0 / len(tickers) for t in tickers}, True


def wavg(pairs):
    """ממוצע משוקלל על מי שיש לו ערך (המשקלים מנורמלים מחדש). [(w, v)] → (avg, n)"""
    pairs = [(w, v) for w, v in pairs if v is not None and w > 0]
    s = sum(w for w, _ in pairs)
    return (sum(w * v for w, v in pairs) / s, len(pairs)) if s else (None, 0)


def bucket(items, w):
    """[(מפתח)] לפי משקל → רשימה ממוינת [{k, w}]."""
    acc = {}
    for t, k in items:
        if k:
            acc[k] = acc.get(k, 0.0) + w[t]
    return [{"k": k, "w": round(v, 4)} for k, v in sorted(acc.items(), key=lambda z: -z[1]) if v > 0]


def closes(cd):
    """[[dd.mm, o, h, l, c, v], ...] → {dd.mm: close}"""
    return {r[0]: r[4] for r in cd or [] if len(r) > 4 and isinstance(r[4], (int, float)) and r[4] > 0}


def rets(series, dates):
    return [series[b] / series[a] - 1 for a, b in zip(dates, dates[1:])]


def stdev(x):
    m = sum(x) / len(x)
    return math.sqrt(sum((v - m) ** 2 for v in x) / (len(x) - 1))


def corr(a, b):
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    sa, sb = stdev(a), stdev(b)
    if not sa or not sb:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (len(a) - 1) / (sa * sb)


def build(tickers, comps, sectors, val, stocks, indices, wcfg, today=None):
    """tickers: [T]; comps: {T: {he, sector, country}}; sectors: {id: שם}; val: items; stocks: {T: {cd}}; indices: items."""
    if not tickers:
        return None
    w, equal = weights(tickers, wcfg)
    held = [t for t in tickers if w[t] > 0]
    out = {"generated": (today or dt.date.today()).isoformat(), "equal": equal, "n": len(held)}
    out["sectors"] = [{"k": sectors.get(x["k"], x["k"]), "w": x["w"]} for x in bucket([(t, (comps.get(t) or {}).get("sector")) for t in held], w)]
    ctry = lambda t: ((comps.get(t) or {}).get("country") or "").split("(")[0].strip()  # noqa: E731
    out["countries"] = bucket([(t, ctry(t)) for t in held], w)
    sc = {t: ((val.get(t) or {}).get("score") or {}) for t in held}
    sc = {t: s for t, s in sc.items() if isinstance(s.get("total"), (int, float)) and s.get("rating")}
    avg, n = wavg([(w[t], s["total"]) for t, s in sc.items()])
    if n:
        dist = {}
        for t, s in sc.items():
            dist[s["rating"]] = dist.get(s["rating"], 0.0) + w[t]
        tot = sum(dist.values())
        out["score"] = {"avg": round(avg), "n": n, "dist": [{"k": k, "w": round(v / tot, 4)} for k, v in sorted(dist.items(), key=lambda z: -z[1])]}
        rank = sorted(sc, key=lambda t: (-sc[t]["total"], t))
        row = lambda t: {"t": t, "he": (comps.get(t) or {}).get("he") or t, "score": sc[t]["total"], "rating": sc[t]["rating"]}  # noqa: E731
        k = min(5, len(rank) // 2)
        if k:
            out["top"], out["bottom"] = [row(t) for t in rank[:k]], [row(t) for t in rank[::-1][:k]]
    ups = []
    for t in held:
        v = val.get(t) or {}
        f = v.get("fair")
        f = f[1] if isinstance(f, list) and len(f) == 3 else f
        p = v.get("price")
        ups.append((w[t], f / p - 1 if isinstance(f, (int, float)) and isinstance(p, (int, float)) and p > 0 and f > 0 else None))
    ua, un = wavg(ups)
    if un:
        out["upside"] = {"avg": round(ua * 100, 1), "n": un}
    # תנודתיות וקורלציה — רק עם ≥60 סגירות יומיות
    ser = {t: closes((stocks.get(t) or {}).get("cd")) for t in held}
    ok = [t for t in held if len(ser[t]) >= MIN_DAYS]
    if ok:
        dates = [d for d in ser[ok[0]] if all(d in ser[t] for t in ok)]
        if len(dates) >= MIN_DAYS:
            r = {t: rets(ser[t], dates) for t in ok}
            ws = sum(w[t] for t in ok)
            bk = [sum(w[t] / ws * r[t][i] for t in ok) for i in range(len(dates) - 1)]
            vol = {"days": len(dates), "basket": round(stdev(bk) * math.sqrt(252) * 100, 1), "n": len(ok)}
            for key, name in (("SPX", "S&P 500"), ("TA35", "ת״א 35")):
                sp = (indices.get(key) or {}).get("spark")
                if isinstance(sp, list) and len(sp) >= MIN_DAYS and all(isinstance(x, (int, float)) and x > 0 for x in sp):
                    sp = sp[-len(dates):]  # אותה תקופה כמו התיק
                    ir = [b / a - 1 for a, b in zip(sp, sp[1:])]
                    vol.setdefault("idx", []).append({"k": name, "v": round(stdev(ir) * math.sqrt(252) * 100, 1)})
            out["vol"] = vol
            if len(ok) >= 3:
                out["corr"] = {"t": ok, "m": [[None if i == j else (None if (c := corr(r[a], r[b])) is None else round(c, 2)) for j, b in enumerate(ok)]
                                              for i, a in enumerate(ok)]}
                out["corr"]["m"] = [[1.0 if i == j else v for j, v in enumerate(row)] for i, row in enumerate(out["corr"]["m"])]
    return out


def main():
    cfg = load("config/tickers.json", {})
    # רק מניות שיש להן עמוד חברה: מניה שנוספה לאיסוף לפני שעמוד החברה שלה נכתב לא נכנסת למבט על התיק (קישור שבור)
    tickers = [t for t in (cfg.get("portfolio") or {}) if (ROOT / "content" / "companies" / f"{t}.json").exists()]
    comps = {t: load(f"content/companies/{t}.json", {}) for t in tickers}
    sectors = {s["id"]: s.get("short") or s["name"] for s in (load("content/site/sectors.json", {}) or {}).get("list", [])}
    doc = build(tickers, comps, sectors, (load("data/valuation.json", {}) or {}).get("items", {}),
                (load("data/stocks.json", {}) or {}).get("tickers", {}), (load("data/indices.json", {}) or {}).get("items", {}),
                load("config/portfolio_weights.json"))
    if doc:
        (ROOT / "data/portfolio_overview.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"portfolio overview: {doc['n']} stocks, equal={doc['equal']}")


if __name__ == "__main__":
    main()
