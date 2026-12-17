"""חברות מובילות (בנקים, ביטוח ודגלים) לפי מדינה בעמודי אסיה ואירופה → data/regional.json.
רשימה: config/regional_companies.json. לכל חברה: מחיר (מטבע מקומי) ותאריך, שינוי יומי/שבועי/שנתי, מכפיל הון, מכפיל רווח, ROE, תשואת דיבידנד, שווי שוק בדולר, שווי הוגן ויעד אנליסטים.
שווי הוגן: בנקים וביטוח — אותו מכפיל הון מוצדק של הבנקים בישראל (val_scenarios.justified_pb_value: (ROE−g)/(coe−g)), coe = ריבית 10 שנים מקומית (data/macro_world.json) + בטא × 5.5%;
  אין ריבית מקומית — בלי שווי הוגן. דגלים — מכפיל רווח צפוי חציוני של כל הדגלים ברשימה × הרווח הצפוי של החברה (פשוט; דורש לפחות 3 דגלים עם נתון).
ציון: רכיב השווי של val_score (פוטנציאל + דיבידנד − עלות ההון) בלבד, כשיש שווי הוגן. שער איכות: ערכים מחוץ לטווח סביר נושרים; בלי NaN."""
import json
import math
import pathlib
import statistics
import sys
import time
import datetime as dt

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import jsonsafe  # noqa: E402
import val_scenarios as vs  # noqa: E402
import val_score as vsc  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
ERP = 0.055
MAX_UPSIDE = 0.6
W_JUST = 0.5  # משקל המכפיל המוצדק; השאר — מכפיל ההון ההיסטורי של החברה
RANGES = {"pb": (0.05, 15), "pe": (1, 200), "fpe": (2, 150), "roe": (-0.5, 0.6), "dy": (0, 0.2), "mcap": (1e8, 1e13), "fair": (0.4, 2.5), "target": (0.3, 3.0), "chg": (-0.9, 3.0)}
SCALE = {"GBp": ("GBP", 0.01), "GBX": ("GBP", 0.01), "ZAc": ("ZAR", 0.01)}
_FX = {}


def num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def inr(v, key):
    lo, hi = RANGES[key]
    return v if v is not None and lo <= v <= hi else None


def fx_usd(ccy, getter=None):
    """כמה דולר שווה יחידה אחת של המטבע (אגורות — מומרות)."""
    if not ccy:
        return None
    base, k = SCALE.get(ccy, (ccy, 1.0))
    if base == "USD":
        return k
    if base not in _FX:
        try:
            _FX[base] = (getter or _yf_fx)(base)
        except Exception:  # noqa: BLE001
            _FX[base] = None
    return _FX[base] * k if _FX[base] else None


def _yf_fx(base):
    import yfinance as yf
    h = yf.Ticker(f"{base}USD=X").history(period="5d")["Close"].dropna()
    return float(h.iloc[-1])


def fetch(sym):
    import yfinance as yf
    t = yf.Ticker(sym)
    info = t.info or {}
    h = t.history(period="5y")["Close"].dropna()
    bv = []
    try:  # הון עצמי ומספר מניות שנתיים — עוגן היסטורי למכפיל ההון ומכפיל הון כשיאהו לא מחזירה
        bs = t.balance_sheet
        for col in bs.columns[:4]:
            e, n = num(bs.loc["Stockholders Equity", col]), num(bs.loc["Ordinary Shares Number", col])
            if e and n and e > 0 and n > 0:
                bv.append((col.strftime("%Y-%m-%d"), e / n))
    except Exception:  # noqa: BLE001
        pass
    ni = None
    try:  # רווח נקי שנתי אחרון והון עצמי (סוף שנה אחרונה וקודמתה) — ROE על הון ממוצע
        n = t.financials.loc["Net Income Common Stockholders"].dropna()
        e = t.balance_sheet.loc["Stockholders Equity"].dropna()
        ni = [float(n.iloc[0]), float(e.iloc[0]), float(e.iloc[1])] if len(n) and len(e) > 1 else None
    except Exception:  # noqa: BLE001
        pass
    try:  # דיבידנדים בשנה האחרונה, באותה יחידה של המחיר (פני לליש״ט)
        dv = [(i.strftime("%Y-%m-%d"), float(v)) for i, v in t.dividends.items()]
    except Exception:  # noqa: BLE001
        dv = []
    return {"info": info, "hist": [(i.strftime("%Y-%m-%d"), float(v)) for i, v in h.items()], "bv": bv, "ni": ni, "div": dv}


def chg(hist, back):
    if len(hist) <= back:
        return None
    return inr(hist[-1][1] / hist[-1 - back][1] - 1, "chg")


def div_yield(raw, px):
    """תשואת דיבידנד = דיבידנדים ב-12 החודשים האחרונים (באותה יחידה של המחיר) ÷ מחיר. 0–15% אחרת — מוסתר."""
    dv, hist = raw.get("div") or [], raw.get("hist") or []
    if not dv or not hist or not px:
        return None
    end = dt.date.fromisoformat(hist[-1][0])
    lo = (end - dt.timedelta(days=365)).isoformat()
    tot = sum(v for d, v in dv if lo < d <= end.isoformat())
    return inr(tot / px, "dy") if tot > 0 else None


def roe_of(raw, kind):
    """ROE = רווח נקי שנתי ÷ ממוצע ההון (דוחות שנתיים, אותו מטבע); בהיעדרו — returnOnEquity של יאהו. פיננסיים: −20%..40%, דגלים: −20%..60%."""
    ni = raw.get("ni")
    v = ni[0] / ((ni[1] + ni[2]) / 2) if ni and ni[1] + ni[2] > 0 else num((raw.get("info") or {}).get("returnOnEquity"))
    hi = 0.4 if kind in ("bank", "insurer") else 0.6
    return v if v is not None and -0.2 <= v <= hi else None


def own_pb_median(raw, px_scale=1.0):
    """חציון מכפיל ההון של החברה עצמה בסוף 3 השנים האחרונות (מחיר סוף שנה ÷ הון למניה שנתי). מטבע הדוחות שונה ממטבע המסחר — None."""
    info, hist, bv = raw.get("info") or {}, raw.get("hist") or [], raw.get("bv") or []
    ccy, fin = info.get("currency"), info.get("financialCurrency")
    if not hist or len(bv) < 2 or (fin and SCALE.get(ccy, (ccy, 1.0))[0] != fin):
        return None
    k = SCALE.get(ccy, (ccy, 1.0))[1]
    out = []
    for d, b in bv[:3]:
        prior = [p for dd, p in hist if dd <= d]
        if prior and hist[0][0] <= d:
            out.append(inr(prior[-1] * k / b, "pb"))
    out = [x for x in out if x]
    return statistics.median(out) if len(out) >= 2 else None


def apply_hide(it):
    """שווי הוגן ודירוג מוצגים רק כשהפוטנציאל עד ±60%; מעבר לכך מוסתרים (המדדים נשארים) ונרשם אזהרה."""
    if it.get("upside") is not None and abs(it["upside"]) > MAX_UPSIDE:
        it["fair"] = it["upside"] = None
        return f"{it['sym']}: פוטנציאל מעל {int(MAX_UPSIDE * 100)}% — שווי הוגן הוסתר"
    return None


def build_item(entry, raw, rf, fxg=None):
    """פריט אחד מנתוני יאהו (או None אם אין מחיר). בלי רשת — נבדק עם נתונים מדומים."""
    info, hist = raw.get("info") or {}, raw.get("hist") or []
    px = num(info.get("currentPrice") or info.get("regularMarketPrice")) or (hist[-1][1] if hist else None)
    if not px or px <= 0:
        return None
    ccy = info.get("currency")
    d = dt.date.fromisoformat(hist[-1][0]) if hist else None
    rmt = info.get("regularMarketTime")
    if isinstance(rmt, (int, float)) and rmt > 0 and (info.get("currentPrice") or info.get("regularMarketPrice")):
        dq = dt.datetime.fromtimestamp(rmt, dt.timezone.utc).date()
        if d is None or dq > d:
            d = dq  # המחיר הוא מהציטוט — התאריך שלו, לא של השורה האחרונה בסדרה (16.12: מחירי 15.12 תויגו 14.12)
    pb = inr(num(info.get("priceToBook")), "pb")
    if pb is None and raw.get("bv") and (not info.get("financialCurrency") or SCALE.get(ccy, (ccy, 1.0))[0] == info.get("financialCurrency")):
        pb = inr(px * SCALE.get(ccy, (ccy, 1.0))[1] / raw["bv"][0][1], "pb")  # יאהו לא מחזירה מכפיל הון — מחיר ÷ הון למניה בדוח האחרון
    fpe = inr(num(info.get("forwardPE")), "fpe")
    pe = inr(num(info.get("trailingPE")), "pe")
    roe = roe_of(raw, entry["kind"])
    dy = div_yield(raw, px)
    fx = fx_usd(ccy, fxg)
    mc = num(info.get("marketCap"))
    mcap = inr(mc * fx, "mcap") if mc and fx else None
    beta = 0.67 * min(max(num(info.get("beta")) or 1.0, 0.5), 2.0) + 0.33
    coe = max(rf + beta * ERP, vs.COE_MIN) if rf else None
    tg = num(info.get("targetMeanPrice"))
    tg = tg if tg and RANGES["target"][0] <= tg / px <= RANGES["target"][1] else None
    fair = None
    if entry["kind"] in ("bank", "insurer") and pb and roe is not None and coe:
        g = min(vs.TG, rf)
        fair = vs.justified_pb_value(px / pb, roe, coe, g)
        own = own_pb_median(raw)
        if own:
            fair = W_JUST * fair + (1 - W_JUST) * own * px / pb
        if not (RANGES["fair"][0] <= fair / px <= RANGES["fair"][1]):
            fair = None
    r = lambda v, n=2: None if v is None else round(v, n)  # noqa: E731
    return {"sym": entry["sym"], "he": entry["he"], "kind": entry["kind"], "ccy": {"GBp": "GBX"}.get(ccy, ccy), "px": r(px), "date": d.strftime("%d.%m.%Y") if d else None,
            "d1": r(chg(hist, 1), 4), "w1": r(chg(hist, 5), 4), "y1": r(chg(hist, 252) if len(hist) > 252 else None, 4),
            "pb": r(pb), "pe": r(pe, 1), "fpe": r(fpe, 1), "roe": r(roe, 4), "dy": r(dy, 4), "mcap_usd": r(mcap, 0),
            "fair": r(fair), "upside": r(fair / px - 1, 4) if fair else None, "target": r(tg), "coe": r(coe, 4), "_fpe": fpe}


def flagship_fair(items):
    """דגלים: חציון המכפיל הצפוי של כל הדגלים ברשימה (לפחות 3) × הרווח הצפוי של החברה."""
    fl = [i for c in items.values() for i in c if i["kind"] == "flagship" and i.get("_fpe")]
    if len(fl) < 3:
        return None
    return statistics.median(i["_fpe"] for i in fl)


def add_score(it):
    if it.get("upside") is None:
        return
    s, _ = vsc.value_score(it["upside"] * 100, it.get("dy"), it.get("coe"))
    if s is not None:
        it["score"] = round(s)
        it["rating"] = vsc.rating_of(s)


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if len(xs) >= 2 else None


def israel_banks(isr, val):
    pbs, roes = [], []
    for t, v in (val.get("items") or {}).items():
        px = ((isr.get("tickers") or {}).get(t) or {}).get("px", {}).get("last")
        if v.get("model") == "bank" and v.get("bvps") and px and v.get("roe"):
            pbs.append(px / v["bvps"])
            roes.append(v["roe"][1])
    return med(pbs), med(roes)


def region_line(banks, il_pb, il_roe, name):
    pb, roe = med([b["pb"] for b in banks]), med([b["roe"] for b in banks])
    if pb is None or roe is None:
        return None
    s = f"בנקי {name} ברשימה: מכפיל הון חציוני {pb:.2f} ו-ROE חציוני {roe * 100:.1f}%"
    if il_pb and il_roe:
        s += f" — לעומת {il_pb:.2f} ו-{il_roe * 100:.1f}% בבנקי ישראל"
    return s + "."


def main():
    cfg = json.loads((ROOT / "config" / "regional_companies.json").read_text(encoding="utf-8"))
    cfg.pop("_doc", None)
    try:
        mw = json.loads((ROOT / "data" / "macro_world.json").read_text(encoding="utf-8")).get("countries", {})
    except Exception:  # noqa: BLE001
        mw = {}
    items, warns = {}, []
    for cid, lst in cfg.items():
        rf = ((mw.get(cid) or {}).get("y10") or {}).get("v")
        rf = rf / 100 if rf else None
        items[cid] = []
        for e in lst:
            it = None
            for k in range(2):
                try:
                    it = build_item(e, fetch(e["sym"]), rf)
                    break
                except Exception as ex:  # noqa: BLE001
                    if k == 0:
                        time.sleep(3)
                    else:
                        warns.append(f"{e['sym']}: {str(ex)[:80]}")
            if it:
                items[cid].append(it)
            else:
                warns.append(f"{e['sym']}: אין נתונים — הסימול הושמט")
    m = flagship_fair(items)
    for c in items.values():
        for it in c:
            if it["kind"] == "flagship" and m and it.get("_fpe") and it.get("px"):
                f = it["px"] * m / it["_fpe"]
                if RANGES["fair"][0] <= f / it["px"] <= RANGES["fair"][1]:
                    it["fair"], it["upside"] = round(f, 2), round(f / it["px"] - 1, 4)
            w = apply_hide(it)
            if w:
                warns.append(w)
            add_score(it)
            it.pop("_fpe", None)
    try:
        il_pb, il_roe = israel_banks(json.loads((ROOT / "data/israel.json").read_text(encoding="utf-8")), json.loads((ROOT / "data/valuation.json").read_text(encoding="utf-8")))
    except Exception:  # noqa: BLE001
        il_pb = il_roe = None
    regions = {}
    for rg, ids, name in (("asia", ["japan", "china", "india", "south-korea", "taiwan"], "אסיה"), ("europe", ["uk", "france", "poland"], "אירופה")):
        ln = region_line([i for c in ids for i in items.get(c, []) if i["kind"] == "bank"], il_pb, il_roe, name)
        if ln:
            regions[rg] = ln
    out = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "countries": {k: v for k, v in items.items() if v}, "regions": regions, "warnings": warns[:40]}
    (ROOT / "data" / "regional.json").write_text(jsonsafe.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: len(v) for k, v in items.items()}, ensure_ascii=False), "warnings", len(warns))
    return 0


if __name__ == "__main__":
    sys.exit(main())
