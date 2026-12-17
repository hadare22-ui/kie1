"""ציון אטרקטיביות 0–100 לכל מניה (שווי 40 · איכות 25 · מגמה 20 · סיכון 15) — נכתב ל-data/valuation.json תחת items[T].score.
רצה אחרי val_scenarios.py. נתונים: השווי ההוגן מ-valuation.json, דוחות ומחירים מיאהו פייננס, data/earnings.json (הפתעות), content/val/analysts.json (שינויי יעדים).
שימוש: python3 scripts/val_score.py [--cache raw.json]   (--cache: שומר/טוען את הנתונים הגולמיים — לא פונים שוב ליאהו לסימול שכבר נשמר)"""
import datetime as dt
import json
import jsonsafe  # noqa: E402
import math
import pathlib
import statistics
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
SC = json.loads((ROOT / "config" / "val_score.json").read_text(encoding="utf-8"))
VAL = ROOT / "data" / "valuation.json"
HE_DIM = {"value": "שווי", "quality": "איכות", "trend": "מגמה", "risk": "סיכון"}
RATING = {"hi": "אטרקטיבית", "mid": "הוגנת", "lo": "פחות אטרקטיבית"}
CONF = {"hi": "גבוהה", "mid": "בינונית", "lo": "נמוכה"}
STRONG = {"value": "המניה נסחרת במחיר אטרקטיבי מול השווי ההוגן", "quality": "איכות עסקית גבוהה", "trend": "מגמת ההערכות והדוחות חיובית", "risk": "פרופיל סיכון נמוך יחסית"}
WEAK = {"value": "הפוטנציאל לשווי ההוגן מוגבל מול עלות ההון", "quality": "האיכות העסקית חלשה יחסית", "trend": "מגמת ההערכות והדוחות שלילית", "risk": "התנודתיות והסיכון גבוהים"}


# ---- פונקציות טהורות (נבדקות בלי רשת) ---------------------------------------------------------------------------
def clamp(x, lo=0.0, hi=100.0):
    if x is None or not math.isfinite(x):  # NaN → None (לא 100: כך IBM/TASE קיבלו "אטרקטיבית" כשיאהו החזירה סגירה ריקה, 16–17.12)
        return None
    return max(lo, min(hi, x))


def band(x, a, b):
    """מיפוי ליניארי: a → 0, b → 100 (a יכול להיות גדול מ-b — ירידה), עם חיתוך."""
    if x is None or a == b:
        return None
    return clamp((x - a) / (b - a) * 100)


def pctile(x, arr):
    """אחוזון (0–100) של x בתוך arr (קשרים — אמצע)."""
    a = [v for v in arr if v is not None]
    if x is None or not a:
        return None
    lt, eq = sum(1 for v in a if v < x), sum(1 for v in a if v == x)
    return 100.0 * (lt + 0.5 * eq) / len(a)


def avg(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def value_score(upside, div_yield, coe, cfg=None):
    """תשואה צפויה ל-12 חודשים (באחוזים) = פוטנציאל + דיבידנד − עלות ההון → 0–100. מחזיר (ציון, תשואה עודפת)."""
    c = (cfg or SC)["value"]
    if upside is None:
        return None, None
    coe = c["coe_default"] if coe is None else coe
    dy = div_yield if isinstance(div_yield, (int, float)) and math.isfinite(div_yield) else 0
    ex = upside + dy * 100 - coe * 100
    return band(ex, c["lo"], c["hi"]), ex


def fin_kind(model):
    return model if model in ("bank", "insurer") else None


def quality_score(model, raw, uni, cfg=None):
    """מחזיר (ציון, מדדים שנמצאו, מדדים צפויים). פיננסים — טווחים מוחלטים; אחרות — אחוזון ביקום (uni: {מדד: [ערכים]})."""
    cfg = cfg or SC
    k = fin_kind(model)
    if k:
        b = cfg["quality"]["fin_bands"][k]
        parts = [band(raw.get("roe"), *b["roe"]), band(raw.get("eq_assets"), *b["eq_assets"])]
        return avg(parts), sum(p is not None for p in parts), len(parts)
    mn = cfg["quality"]["min_universe"]

    def P(name, x, invert=False):
        a = [v for v in uni.get(name, []) if v is not None]
        if x is None or len(a) < mn:
            return None
        p = pctile(x, a)
        return 100 - p if invert else p
    trend = None
    if raw.get("opm") is not None and raw.get("opm_old") is not None:
        trend = raw["opm"] - raw["opm_old"]
    parts = [P("roe", raw.get("roe")), P("opm", raw.get("opm")), P("opm_trend", trend), P("lev", raw.get("lev"), True), P("fcf_conv", raw.get("fcf_conv"))]
    return avg(parts), sum(p is not None for p in parts), len(parts)


def revisions_score(rev, cfg=None):
    lo, hi = (cfg or SC)["trend"]["rev_range"]
    return band(avg([(rev or {}).get("d30"), (rev or {}).get("d90")]), lo, hi)


def surprise_score(rows, cfg=None):
    """אחוז הרבעונים (עד 4 אחרונים) שבהם הרווח היה מעל התחזית; נדרשים לפחות 2."""
    n = (cfg or SC)["trend"]["surprise_quarters"]
    s = [r.get("eps_surprise") for r in (rows or [])[:n] if r.get("eps_surprise") is not None]
    if len(s) < 2:
        return None
    return 100.0 * sum(1 for x in s if x > 0) / len(s)


def house_change_score(notes, today, cfg=None):
    """הרמות מול הורדות יעד ב-90 הימים האחרונים (יעד מול הקודם): עליות ÷ (עליות+הורדות). מחזיר (ציון, מספר שינויים)."""
    days = (cfg or SC)["trend"]["house_days"]
    up = dn = 0
    for n in notes or []:
        d = _pd(n.get("date"))
        t, p = n.get("target"), n.get("prev")
        if d is None or not 0 <= (today - d).days <= days or not isinstance(t, (int, float)) or not isinstance(p, (int, float)) or p <= 0:
            continue
        up += t > p
        dn += t < p
    return (100.0 * up / (up + dn) if up + dn else None), up + dn


def trend_score(rev, rows, notes, today, cfg=None):
    hs, _ = house_change_score(notes, today, cfg)
    parts = [revisions_score(rev, cfg), surprise_score(rows, cfg), hs]
    return avg(parts), sum(p is not None for p in parts), len(parts)


def risk_score(model, raw, cfg=None):
    r = (cfg or SC)["risk"]
    lev = band(raw.get("eq_assets"), *r["fin_eq_assets"]) if fin_kind(model) else band(raw.get("lev"), *r["lev"])
    b = raw.get("beta")
    b = None if b is None or b < r["beta_min"] else min(b, r["beta_max"])  # בטא חסרה/נמוכה מדי לא אמינה — מתעלמים ומשקללים מחדש
    parts = [band(raw.get("vol"), *r["vol"]), band(raw.get("mdd"), *r["mdd"]), band(b, *r["beta"]), lev]
    return avg(parts), sum(p is not None for p in parts), len(parts)


def total_score(subs, cfg=None):
    """ממוצע משוקלל של הרכיבים הקיימים; בלי שווי או עם פחות משני רכיבים — None."""
    W = (cfg or SC)["weights"]
    have = {k: v for k, v in subs.items() if v is not None}
    if subs.get("value") is None or len(have) < 2:
        return None
    return sum(W[k] * v for k, v in have.items()) / sum(W[k] for k in have)


def is_wide(price, fair, cfg=None):
    """שווי הוגן רחוק מהמחיר (מעל פי 2 או מתחת למחצית) — ההערכה לא אמינה מספיק להצגה כנקודה בודדת."""
    w = (cfg or SC).get("wide") or {"hi": 2.0, "lo": 0.5}
    if not isinstance(price, (int, float)) or not isinstance(fair, (int, float)) or price <= 0 or fair <= 0:
        return False
    return fair / price > w["hi"] or fair / price < w["lo"]


def rating_of(score, cfg=None):
    r = (cfg or SC)["rating"]
    return RATING["hi"] if score >= r["attractive"] else RATING["mid"] if score >= r["fair"] else RATING["lo"]


def confidence(kinds, n_recent_notes, n_warn, coverage, cfg=None):
    """kinds: שיטות השווי שנכנסו לממוצע. נקודות: שיטות (0–2), בתי השקעות טריים (0–2), אזהרות (0–1), כיסוי מדדים (0–2).
    שווי שנשען על שיטה אחת או רק על בתי השקעות/טווח אנליסטים — לכל היותר 'נמוכה'."""
    c = (cfg or SC)["confidence"]
    kinds = set(kinds or [])
    core = kinds - {"houses", "an"}
    pts = (2 if len(kinds) >= 3 else 1 if len(kinds) == 2 else 0) + (2 if n_recent_notes >= 3 else 1 if n_recent_notes >= 1 else 0) \
        + (1 if n_warn == 0 else 0) + (2 if coverage >= 0.8 else 1 if coverage >= 0.6 else 0)
    lab = "hi" if pts >= c["high_points"] else "mid" if pts >= c["mid_points"] else "lo"
    if len(kinds) <= 1 or not core:
        lab = "lo"
    return CONF[lab]


def sentence(subs):
    """משפט אחד בעברית מהרכיב החזק והחלש ביותר (תבנית, בלי מודל)."""
    have = {k: v for k, v in subs.items() if v is not None}
    if len(have) < 2:
        return ""
    hi, lo = max(have, key=have.get), min(have, key=have.get)
    if have[hi] - have[lo] < 15:
        return "פרופיל מאוזן — אין רכיב שבולט לטובה או לרעה."
    if have[hi] >= 60 and have[lo] <= 40:
        return f"{STRONG[hi]}, אך {WEAK[lo]}."
    if have[lo] > 40:
        return f"{STRONG[hi]}; גם הרכיב החלש ביותר, {HE_DIM[lo]}, אינו בעייתי."
    return f"{WEAK[lo]}; הרכיב החזק ביותר הוא {HE_DIM[hi]}."


def _pd(s):
    try:
        d, m, y = (int(x) for x in str(s).split("."))
        return dt.date(y, m, d)
    except Exception:  # noqa: BLE001
        return None


def score_item(t, item, raw, uni, earn_rows, notes, warns, today, cfg=None):
    """item: פריט מ-valuation.json. מחזיר dict ציון או None (אין נתונים מספיקים)."""
    cfg = cfg or SC
    model = item.get("model")
    coe = item.get("coe")
    if coe is None and isinstance(item.get("coe3"), list) and item["coe3"]:
        coe = item["coe3"][len(item["coe3"]) // 2]
    v, ex = value_score(item.get("upside"), raw.get("div_yield"), coe, cfg)
    wide = is_wide(item.get("price"), item.get("fair"), cfg)
    if wide and v is not None:
        v = min(v, cfg["value"].get("single_method_cap", 60))  # שווי רחוק מהמחיר — אותו חיתוך כמו שיטה בודדת
    kinds = [m["kind"] for m in item.get("methods") or [] if m.get("w", 1) > 0]
    if v is not None and (len(set(kinds)) <= 1 or not set(kinds) - {"houses", "an"}):
        v = min(v, cfg["value"].get("single_method_cap", 60))  # שווי שנשען על שיטה אחת / בתי השקעות בלבד
    q, qn, qt = quality_score(model, raw, uni, cfg)
    tr, tn, tt = trend_score(raw.get("rev"), earn_rows, notes, today, cfg)
    rk, rn, rt = risk_score(model, raw, cfg)
    subs = {"value": v, "quality": q, "trend": tr, "risk": rk}
    tot = total_score(subs, cfg)
    if tot is None:
        return None
    cov = (qn + tn + rn) / max(1, qt + tt + rt)
    n_recent = 0
    for n in notes or []:
        d = _pd(n.get("date"))
        if d and 0 <= (today - d).days <= cfg["confidence"]["recent_note_days"] and n.get("target"):
            n_recent += 1

    def r(x):
        return None if x is None else round(x)
    conf = confidence(kinds, n_recent, len(warns), cov, cfg)
    shown = round(tot)
    if wide:
        shown = min(shown, cfg["rating"]["attractive"] - 1)  # שווי רחוק מהמחיר — לא מדורגים "אטרקטיבית" ממנו
        conf = CONF["lo"]
    # הדירוג לפי אותו ציון מעוגל שמוצג — 44.6 מוצג 45 ולכן "הוגנת"
    hs, hn = house_change_score(notes, today, cfg)
    sur = surprise_score(earn_rows, cfg)
    rv = raw.get("rev") or {}
    keep = {k: round(float(raw[k]), 4) for k in ("roe", "opm", "opm_old", "lev", "fcf_conv", "eq_assets", "vol", "mdd", "beta", "div_yield") if isinstance(raw.get(k), (int, float))}
    for k in ("d30", "d90"):
        if isinstance(rv.get(k), (int, float)):
            keep["rev_" + k] = round(float(rv[k]), 4)
    if sur is not None:
        keep["surprise_hit"] = round(sur)
    if hn:
        keep["house_changes"] = hn
        keep["house_up_share"] = round(hs)
    return {"total": shown, "rating": rating_of(shown, cfg), "conf": conf, "wide": wide, "value": r(v), "quality": r(q), "trend": r(tr), "risk": r(rk),
            "txt": sentence(subs), "ex": None if ex is None else round(ex, 1), "raw": keep,
            "w": dict(cfg["weights"]), "th": [cfg["rating"]["attractive"], cfg["rating"]["fair"]]}


# ---- איסוף מיאהו (עם המתנה מדורגת ב-429) ------------------------------------------------------------------------
def _retry(fn, tries=4, base=15):
    last = None
    for i in range(tries):
        try:
            r = fn()
            if r is not None and not (hasattr(r, "empty") and r.empty) and not (isinstance(r, dict) and not r):
                return r
        except Exception as e:  # noqa: BLE001
            last = e
        if i < tries - 1:
            time.sleep(base * 2 ** i)
    if last:
        print("  נכשל:", str(last)[:80])
    return None


def _row(df, names, i=0):
    if df is None:
        return None
    for n in names:
        if n in df.index:
            try:
                v = float(df.loc[n].iloc[i])
                if math.isfinite(v):
                    return v
            except Exception:  # noqa: BLE001
                continue
    return None


def raw_from_statements(inc, bs, cf):
    """מדדי איכות מדוחות שנתיים (עמודות: שנה אחרונה ראשונה) — עמיד יותר מ-info של יאהו."""
    o = {}
    ni, eq, ta = _row(inc, ["Net Income", "Net Income Common Stockholders"]), _row(bs, ["Stockholders Equity", "Common Stock Equity"]), _row(bs, ["Total Assets"])
    eq1 = _row(bs, ["Stockholders Equity", "Common Stock Equity"], 1)
    if ni is not None and eq:
        e = (eq + eq1) / 2 if eq1 else eq
        if e > 0:
            o["roe"] = ni / e
    if eq is not None and ta:
        o["eq_assets"] = eq / ta
    rev0, oi0 = _row(inc, ["Total Revenue", "Operating Revenue"]), _row(inc, ["Operating Income"])
    if rev0 and oi0 is not None:
        o["opm"] = oi0 / rev0
    if inc is not None and inc.shape[1] >= 3:
        rev2, oi2 = _row(inc, ["Total Revenue", "Operating Revenue"], 2), _row(inc, ["Operating Income"], 2)
        if rev2 and oi2 is not None:
            o["opm_old"] = oi2 / rev2
    debt, cash, ebitda = _row(bs, ["Total Debt"]), _row(bs, ["Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"]), _row(inc, ["EBITDA", "Normalized EBITDA"])
    if debt is not None and ebitda is not None:
        nd = debt - (cash or 0)
        o["lev"] = nd / ebitda if ebitda > 0 else (99.0 if nd > 0 else 0.0)
    fcf = _row(cf, ["Free Cash Flow"])
    if fcf is not None and ni and ni > 0:
        o["fcf_conv"] = min(fcf / ni, 3.0)
    return o


def eps_revisions(df):
    """שינוי יחסי בתחזית הרווח לשנה הבאה (+1y): היום מול לפני 30 / 90 יום."""
    try:
        row = df.loc["+1y"]
        cur = float(row["current"])
        o = {}
        for k, col in (("d30", "30daysAgo"), ("d90", "90daysAgo")):
            a = float(row[col])
            if math.isfinite(a) and math.isfinite(cur) and abs(a) > 1e-6:
                o[k] = max(-1.0, min(1.0, (cur - a) / abs(a)))
        return o or None
    except Exception:  # noqa: BLE001
        return None


def risk_from_closes(closes):
    """תנודתיות שנתית (סטיית תקן של תשואות יומיות × √252) וירידה מקסימלית משיא."""
    c = [x for x in closes if x and x > 0]
    if len(c) < 40:
        return {}
    rets = [math.log(c[i] / c[i - 1]) for i in range(1, len(c))]
    peak, mdd = c[0], 0.0
    for x in c:
        peak = max(peak, x)
        mdd = max(mdd, 1 - x / peak)
    return {"vol": statistics.pstdev(rets) * math.sqrt(252), "mdd": mdd}


def fetch_raw(sym, site_closes=None):
    import yfinance as yf
    t = yf.Ticker(sym)
    raw = raw_from_statements(_retry(lambda: t.income_stmt), _retry(lambda: t.balance_sheet), _retry(lambda: t.cashflow))
    try:
        info = t.info or {}
    except Exception:  # noqa: BLE001
        info = {}
    for k_raw, k_info in (("roe", "returnOnEquity"), ("opm", "operatingMargins")):
        if info.get(k_info) is not None and raw.get(k_raw) is None:
            raw[k_raw] = float(info[k_info])
    if info.get("beta") is not None:
        raw["beta"] = float(info["beta"])
    h = _retry(lambda: t.history(period="1y", auto_adjust=True))
    closes = [float(x) for x in h["Close"].tolist()] if h is not None else (site_closes or [])
    closes = [c for c in closes if math.isfinite(c) and c > 0]  # יאהו מחזירה לפעמים יום עם סגירה ריקה
    raw.update(risk_from_closes(closes))
    try:
        d = t.dividends
        if d is not None and len(d) and closes:
            cut = d.index.max() - dt.timedelta(days=365)
            raw["div_yield"] = float(d[d.index > cut].sum()) / closes[-1]
    except Exception:  # noqa: BLE001
        pass
    rev = eps_revisions(_retry(lambda: t.eps_trend, tries=2))
    if rev:
        raw["rev"] = rev
    return raw


# ---- הרצה -------------------------------------------------------------------------------------------------------
def load(p, default=None):
    try:
        return json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def universe(raws, models):
    uni = {"roe": [], "opm": [], "opm_trend": [], "lev": [], "fcf_conv": []}
    for t, r in raws.items():
        if fin_kind(models.get(t)):
            continue
        for k in ("roe", "opm", "lev", "fcf_conv"):
            uni[k].append(r.get(k))
        uni["opm_trend"].append(r["opm"] - r["opm_old"] if r.get("opm") is not None and r.get("opm_old") is not None else None)
    return uni


def main():
    cache_p = pathlib.Path(sys.argv[sys.argv.index("--cache") + 1]) if "--cache" in sys.argv else None
    sys.path.insert(0, str(ROOT / "scripts"))
    import val_scenarios as VS
    V = load(VAL)
    items = V["items"]
    earn = (load(ROOT / "data" / "earnings.json", {}) or {}).get("tickers", {})
    an = load(ROOT / "content" / "val" / "analysts.json", {}) or {}
    stocks = (load(ROOT / "data" / "stocks.json", {}) or {}).get("tickers", {})
    il = (load(ROOT / "data" / "israel.json", {}) or {}).get("tickers", {})
    raws = (load(cache_p, {}) if cache_p else {}) or {}
    for t, it in items.items():
        if t in raws and raws[t]:
            continue
        cfg = VS.EXTRA.get(t) or VS.CFG[it["market"]].get(t) or {}
        sym = cfg.get("src")
        if not sym:
            continue
        site = (il if it["market"] == "il" else stocks).get(t, {})
        print("איסוף", t, sym, flush=True)
        raws[t] = fetch_raw(sym, [c[4] for c in site.get("cd", [])])
        if cache_p:
            cache_p.write_text(json.dumps(raws), encoding="utf-8")
        time.sleep(2)
    for t in items:  # תשואת דיבידנד בישראל מ-israel.json (גם כשהאיסוף נטען מקובץ)
        div = (il.get(t) or {}).get("div") or {}
        if t in raws and div.get("yield") is not None:
            raws[t]["div_yield"] = div["yield"] / 100
    models = {t: it.get("model") for t, it in items.items()}
    uni = universe(raws, models)
    today = dt.date.today()
    warns_all = V.get("warnings") or []
    n_ok = 0
    for t, it in items.items():
        it.pop("score", None)
        if not raws.get(t):
            continue
        s = score_item(t, it, raws[t], uni, earn.get(t), (an.get(t) or {}).get("notes"), [w for w in warns_all if w.startswith(t + ":")], today)
        if s:
            it["score"] = s
            n_ok += 1
    VAL.write_text(jsonsafe.dumps(V, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print("T,score,rating,conf,value,quality,trend,risk,excess")
    for t, it in items.items():
        s = it.get("score")
        print(",".join(str(x) for x in ([t, s["total"], s["rating"], s["conf"], s["value"], s["quality"], s["trend"], s["risk"], s["ex"]] if s else [t, "-"])))
    print("scored", n_ok, "of", len(items))


if __name__ == "__main__":
    main()
