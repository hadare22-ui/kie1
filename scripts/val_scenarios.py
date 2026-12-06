"""מודל הערכת שווי בשלושה תרחישים (פסימי / ריאלי / אופטימי) לכל מניה באתר, והשוואה ליעדי האנליסטים.
טיוטה לניתוח (עדיין לא באתר). נתונים: יאהו פייננס (תחזיות רווח והכנסות — נמוך/ממוצע/גבוה, מכפילים, יעדים); כללים: config/valuation.json.

שיטות (לכל תרחיש אותן שיטות, עם ההנחות של התרחיש):
  eps_dcf  — היוון תזרים לבעלי המניות: רווח צפוי לשנה הבאה × יחס המרה לתזרים, 5 שנות צמיחה + 5 שנות דעיכה, ערך סופי.
  peg      — מכפיל רווח מותאם צמיחה: PEG של המתחרות (רבעון תחתון/חציון/עליון) × צמיחת הרווח של החברה × רווח צפוי.
  pe       — מכפיל רווח צפוי של המתחרות (רבעון תחתון/חציון/עליון) × רווח צפוי (נמוך/ממוצע/גבוה).
  bank     — מכפיל הון מוצדק מתשואה צפויה על ההון (רווח צפוי ÷ הון למניה) + מכפיל ההון של המתחרות.
  evs      — לחברות בלי רווח: שווי לפי מכירות צפויות × מכפיל מכירות של המתחרות מותאם לצמיחה, פחות חוב נטו.
  nav      — נדל״ן מניב: שווי נכסי נטו (ידני, content/val/AZRG.json).
פלט: /tmp/.../scratchpad/scenarios.json
"""
import json
import math
import pathlib
import statistics
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config" / "valuation.json").read_text(encoding="utf-8"))
OUT = pathlib.Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else ROOT / "data" / "valuation.json"
TG = 0.025
EXTRA = {"LUMI": {"model": "bank", "src": "LUMI.TA", "peers": ["POLI.TA", "MZTF.TA", "DSCT.TA", "FIBI.TA"]},
         "ESLT": {"model": "dcf", "src": "ESLT", "peers": ["LMT", "NOC", "GD", "RTX", "RHM.DE", "BA.L", "LDO.MI"]},
         "AZRG": {"model": "nav", "src": "AZRG.TA"}}
USD_REPORTERS = {"NICE", "TEVA", "ICL", "ESLT", "NWMD"}
_C = {}
try:
    ANALYSTS = json.loads((ROOT / "content" / "val" / "analysts.json").read_text(encoding="utf-8"))
except Exception:  # noqa: BLE001
    ANALYSTS = {}
LABEL = {"eps_dcf": "היוון תזרים לפי תחזית הרווח", "pe": "מכפיל רווח צפוי מול המתחרות", "bank": "מכפיל הון מוצדק",
         "pb": "מכפיל הון מול המתחרות", "nav": "שווי נכסי נטו (EPRA)", "an": "טווח יעדי האנליסטים"}


def f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def Y(sym):
    import yfinance as yf
    if sym not in _C:
        t = yf.Ticker(sym)
        i = t.info or {}
        try:
            ee = t.earnings_estimate
        except Exception:  # noqa: BLE001
            ee = None
        try:
            re_ = t.revenue_estimate
        except Exception:  # noqa: BLE001
            re_ = None
        try:
            cf = t.quarterly_cashflow
            fcf = sum(f(x) for x in cf.loc["Free Cash Flow"].iloc[:4]) if cf is not None and "Free Cash Flow" in cf.index else None
        except Exception:  # noqa: BLE001
            fcf = None
        _C[sym] = (i, ee, re_, fcf)
    return _C[sym]


def est(df, row, col):
    try:
        return f(df.loc[row, col])
    except Exception:  # noqa: BLE001
        return None


def trio_from(df, row):
    a, lo, hi = est(df, row, "avg"), est(df, row, "low"), est(df, row, "high")
    if a is None:
        return None
    if lo is None or hi is None or abs(hi - lo) < 1e-9 * max(1, abs(a)):  # אנליסט אחד — טווח ±10%
        lo, hi = a - abs(a) * 0.1, a + abs(a) * 0.1
    return [lo, a, hi]


def q3(xs):
    xs = sorted(xs)
    if len(xs) < 3:
        return None
    q = statistics.quantiles(xs, n=4, method="inclusive")
    return [q[0], statistics.median(xs), q[2]]


def dcf_ps(c1, g, r, years=5, fade=5):
    if r <= TG + 0.01:
        r = TG + 0.01
    pv, c = 0.0, c1
    rates = [None] + [g] * (years - 1) + [g + (TG - g) * k / (fade + 1) for k in range(1, fade + 1)]
    for y, gy in enumerate(rates, 1):
        if gy is not None:
            c *= 1 + gy
        pv += c / (1 + r) ** y
    return pv + c * (1 + TG) / (r - TG) / (1 + r) ** len(rates)


def model_of(cfg):
    return cfg.get("model")


def company(t, cfg, market, site_px, rf_us, rf_il, usdils):
    info, ee, re_, fcf = Y(cfg["src"])
    p_src = f(info.get("currentPrice") or info.get("regularMarketPrice"))
    if cfg["src"].endswith(".TA") and info.get("currency") in ("ILA", "ILS") and p_src and p_src > site_px * 20:
        p_src /= 100  # אגורות
    r = site_px / p_src if p_src else 1.0  # מטבע הדוחות/המקור → מטבע המסחר באתר (דואליות: ≈ שער הדולר)
    usd_tase = cfg["src"].endswith(".TA") and info.get("financialCurrency") == "USD"
    if usd_tase:
        r = usdils  # רווח בדולר, מחיר בשקלים
    rep_usd = (info.get("financialCurrency") or "USD") == "USD"
    rf = rf_us if rep_usd else rf_il
    erp = 0.045 if rep_usd else 0.055
    beta = 0.67 * min(max(f(info.get("beta")) or 1.0, 0.5), 2.0) + 0.33  # בטא מתוקנת (בלום) — נוטה ל-1
    coe = rf + beta * erp
    eps1, eps0 = trio_from(ee, "+1y"), est(ee, "0y", "avg")
    if not eps1 and f(info.get("trailingEps")) and f(info.get("trailingEps")) > 0 and model_of(cfg) not in ("growth",):
        te = f(info.get("trailingEps"))
        eps1 = [te * 0.9, te, te * 1.1]
        res_note = "אין תחזית אנליסטים — רווח 12 החודשים האחרונים ±10%"
    else:
        res_note = None
    rev1 = trio_from(re_, "+1y")
    g_eps = (eps1[1] / eps0 - 1) if eps1 and eps0 and eps0 > 0 and eps1[1] > 0 else None
    g_rev = est(re_, "+1y", "growth")
    res = {"t": t, "market": market, "price": site_px, "sym": "₪" if market == "il" else "$", "methods": {}, "notes": []}
    M = res["methods"]
    if g_eps is not None and g_rev is not None:
        g_real = (g_eps + 2 * g_rev) / 3  # הכנסות במשקל כפול — רווח של שנה אחת קופצני
    else:
        g_real = g_eps if g_eps is not None else g_rev if g_rev is not None else 0.05
    g_real = min(max(g_real, 0.02), 0.30)
    gsc = [max(g_real * 0.5, 0.0), g_real, min(g_real * 1.4, 0.40)]
    res["g"] = [round(x, 3) for x in gsc]
    model = cfg["model"]
    if res_note:
        res["notes"].append(res_note)
    if model == "nav":
        nav = json.loads((ROOT / "content" / "val" / "AZRG.json").read_text(encoding="utf-8"))
        nrv = nav["methods"][0]["p"]["nav_ps"]
        nta = nav["methods"][1]["p"]["nav_ps"]
        M["nav"] = [nta * 0.9, (nrv + nta) / 2, nrv * 1.1]
        res["notes"].append("נדל״ן מניב: פסימי = EPRA NTA בהנחה של 10%; ריאלי = ממוצע NRV ו-NTA; אופטימי = NRV בפרמיה של 10%")
    elif model in ("bank", "insurer"):
        bv = f(info.get("bookValue"))
        if bv and eps1 and eps1[1] > 0:
            roe = [e / bv for e in eps1]
            c3 = [coe + 0.01, coe, coe - 0.01] if rep_usd else [0.105, 0.10, 0.095]
            M["bank"] = [bv * r * max(roe[i] - TG, 0.0) / (c3[i] - TG) for i in range(3)]
            res["bvps"] = round(bv * r, 2)
            res["coe3"] = c3
            res["roe"] = [round(x, 3) for x in roe]
        pbs = [f(Y(p)[0].get("priceToBook")) for p in cfg.get("peers", [])]
        q = q3([x for x in pbs if x and 0.2 < x < 6])
        if q and bv:
            M["pb"] = [bv * r * x for x in q]
    else:
        if eps1 and eps1[0] > 0:
            conv = [0.7, 0.85, 1.0]  # המרת רווח לתזרים לטווח ארוך (השקעות ההון מתנרמלות) — הנחה לפי תרחיש
            c3 = [coe + 0.01, coe, coe - 0.01]
            base = eps1
            if model == "cyclical":  # רווח שיא מחזור → רווח ממוצע מחזור; בלי צמיחה מעבר לטווח הארוך
                base = [eps1[1] * 0.4, eps1[1] * 0.6, eps1[1] * 0.9]
                gsc[:] = [0.0, TG, 0.04]
                res["g"] = gsc[:]
                res["notes"].append("חברה מחזורית: רווח ממוצע מחזור = 40%/60%/90% מהרווח הצפוי לשנה הבאה")
            ni = f(info.get("netIncomeToCommon"))
            if fcf is not None and ni and ni > 0 and fcf < 0.5 * ni:  # השקעות הון חריגות — תזרים לא מייצג, בלי היוון
                res["notes"].append("השקעות הון חריגות (תזרים חופשי נמוך ממחצית הרווח) — בלי היוון תזרים")
            else:
                M["eps_dcf"] = [dcf_ps(base[i] * conv[i], gsc[i], c3[i]) * r for i in range(3)]
            res["coe"] = round(coe, 3)
            pes, pegs = [], []
            for p in cfg.get("peers", []):
                pi = Y(p)[0]
                pe = f(pi.get("forwardPE"))
                if pe and 3 < pe < 120:
                    pes.append(pe)
                    res.setdefault("peers", []).append([pi.get("shortName") or p, round(pe, 1)])
                peg = f(pi.get("pegRatio") or pi.get("trailingPegRatio"))
                if peg and 0.2 < peg < 5:
                    pegs.append(peg)
            q = q3(pes)
            own = (site_px / (eps1[1] * r)) if eps1[1] > 0 else None  # המכפיל שהשוק נותן היום על התחזית הממוצעת (באותו מטבע)
            if q:
                if own and 3 < own < 150 and model != "cyclical":
                    # כמו אנליסטים: מכפיל היעד בין המכפיל של החברה היום לחציון המתחרות — השוק כבר מגלם סיכון ספציפי
                    mq = [min(own, q[0]), (own + q[1]) / 2, max(own, q[2])]
                    res["own_pe"] = round(own, 1)
                else:
                    mq = q
                res["pe_mult"] = [round(x, 1) for x in mq]
                M["pe"] = [(base[i] if model == "cyclical" else eps1[i]) * mq[i] * r for i in range(3)]
                res["eps"] = [round((base[i] if model == "cyclical" else eps1[i]) * r, 3) for i in range(3)]

        elif False:
            sh = f(info.get("sharesOutstanding") or info.get("impliedSharesOutstanding"))
            nd = (f(info.get("totalDebt")) or 0) - (f(info.get("totalCash")) or 0)
            ratios = []
            for p in cfg.get("peers", []):
                pi = Y(p)[0]
                mc, rv = f(pi.get("marketCap")), f(pi.get("totalRevenue"))
                g = f(pi.get("revenueGrowth"))
                if mc and rv and g and g > 0.02:
                    ev = mc + (f(pi.get("totalDebt")) or 0) - (f(pi.get("totalCash")) or 0)
                    ratios.append(ev / rv / (g * 100))  # מכפיל מכירות לכל נקודת צמיחה
            q = q3(ratios)
            gr = min(max(g_rev or 0.2, 0.05), 0.6)  # צמיחה מעל 60% לא מתורגמת ליניארית למכפיל
            if q and sh:
                M["evs"] = [max((rev1[i] * q[i] * gr * 100 - nd) / sh, 0.0) * r for i in range(3)]
                res["notes"].append(f"בלי רווח צפוי: מכפיל מכירות מותאם לצמיחה ({gr*100:.0f}% צמיחת הכנסות צפויה)")
    AN = ANALYSTS.get(t) or {}
    cons = AN.get("consensus") or {}
    ck = r if (market == "il" and not cfg["src"].endswith(".TA")) else 1.0  # יעדי הסימול בארה״ב (דולר) → שקלים
    if model == "growth" and cons.get("low") and cons.get("avg") and cons.get("high"):
        named = [n["target"] for n in AN.get("notes") or [] if isinstance(n.get("target"), (int, float))]
        lo_, hi_ = (min(named), max(named)) if len(named) >= 2 else (cons["low"], cons["high"])
        M["an"] = [lo_ * ck, cons["avg"] * ck, hi_ * ck]  # קצוות — היעד הנמוך והגבוה של בתים מזוהים
        res["notes"].append("חברה בלי רווח צפוי: אין מודל אמין — התרחישים לפי טווח יעדי האנליסטים")
    if AN:
        res["ai"] = {"he": AN.get("he") or {}, "notes": [n for n in (AN.get("notes") or []) if isinstance(n.get("target"), (int, float))][:12],
                     "multiples": AN.get("multiples") or [], "ms": AN.get("ms")}
    res["fxr"] = round(r, 4)  # יחס מחיר באתר ÷ מחיר הסימול (יעדים בדולר לסימול בנאסד״ק → שקלים)
    if cons.get("avg"):
        res["cons"] = {k: (round(cons[k] * ck, 2) if isinstance(cons.get(k), (int, float)) and k in ("avg", "high", "low") else cons.get(k))
                       for k in ("n", "avg", "high", "low", "ratings", "src", "date", "url")}
        res["cons"]["usd"] = ck != 1.0
    for k, v in list(M.items()):
        v = sorted(v)
        if v[1] <= 0 or not 0.05 < v[1] / site_px < 20:
            res["notes"].append(f"{k} נפסל (שווי {v[1]:.1f} מול מחיר {site_px:.1f})")
            del M[k]
        else:
            M[k] = [round(x, 2) for x in v]
    if M:
        core = {k: v for k, v in M.items() if k != "eps_dcf"} or M  # היוון — בדיקה נוספת, לא בממוצע התרחישים
        res["scen"] = [round(statistics.mean(v[i] for v in core.values()), 2) for i in range(3)]
        res["fair"] = res["scen"]
        res["upside"] = round((res["scen"][1] / site_px - 1) * 100, 1)
        res["methods"] = [{"kind": k, "label": LABEL.get(k, k) + (" (בדיקה נוספת)" if k == "eps_dcf" and len(core) < len(M) else ""), "v": v} for k, v in M.items()]
    lo, mean, hi, n = (f(info.get(k)) for k in ("targetLowPrice", "targetMeanPrice", "targetHighPrice", "numberOfAnalystOpinions"))
    if mean:  # יעדים במטבע הסימול: בת״א באגורות → שקלים; דואליות בדולר → שקלים לפי יחס המחירים
        ta = cfg["src"].endswith(".TA")
        k = 0.01 if ta and (info.get("currency") == "ILA" or mean > site_px * 20) else (1.0 if ta else r)
        res["an"] = [round(x * k, 2) if x else None for x in (lo, mean, hi)]
        res["an_n"] = int(n) if n else None
    return res


def main():
    il = json.loads((ROOT / "data" / "israel.json").read_text(encoding="utf-8"))["tickers"]
    us = json.loads((ROOT / "data" / "stocks.json").read_text(encoding="utf-8"))["tickers"]
    mac = json.loads((ROOT / "data" / "israel_macro.json").read_text(encoding="utf-8"))["items"]
    rates = json.loads((ROOT / "data" / "rates.json").read_text(encoding="utf-8"))
    fx = json.loads((ROOT / "data" / "fx.json").read_text(encoding="utf-8"))["items"]["USDILS"]["px"]["last"]
    rf_us = next(c["y"] for c in rates["us"]["curve"] if c["col"] == "10 Yr") / 100
    rf_il = mac["il_10y"]["v"] / 100
    out = {}
    for market, src in (("il", il), ("us", us)):
        for t, cfg in CFG[market].items():
            cfg = EXTRA.get(t, cfg)
            if cfg.get("model") == "multiples":
                cfg = dict(cfg, model="dcf")
            try:
                out[t] = company(t, cfg, market, src[t]["px"]["last"], rf_us, rf_il, fx)
            except Exception as e:  # noqa: BLE001
                out[t] = {"t": t, "error": str(e)[:200]}
    import datetime as dt
    ok = {t: v for t, v in out.items() if v.get("scen")}
    OUT.write_text(json.dumps({"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "usdils": fx, "rf_us": rf_us, "rf_il": rf_il,
                               "items": ok, "missing": [f"{t}: {v.get('error') or '; '.join(v.get('notes', []))}" for t, v in out.items() if t not in ok]},
                              ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    for t, v in out.items():
        print(t, v.get("price"), v.get("scen"), v.get("an"), v.get("an_n"), [(m["kind"], m["v"][1]) for m in (v.get("methods") or [])], v.get("error", ""), v.get("notes", []))


if __name__ == "__main__":
    main()
