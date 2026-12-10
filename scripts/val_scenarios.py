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
PEERS_FILE = ROOT / "config" / "val_peers.json"
EXTRA = {"LUMI": {"model": "bank", "src": "LUMI.TA", "peers": ["POLI.TA", "MZTF.TA", "DSCT.TA", "FIBI.TA"]},
         "ESLT": {"model": "dcf", "src": "ESLT", "peers": ["LMT", "NOC", "GD", "RTX", "RHM.DE", "BA.L", "LDO.MI"]},
         "AZRG": {"model": "nav", "src": "AZRG.TA"}}
USD_REPORTERS = {"NICE", "TEVA", "ICL", "ESLT", "NWMD"}

# ---- כלל התרחישים (v2) -------------------------------------------------------------------------------------------
# כל תרחיש עקבי פנימית ומתון — לא מצרפים קצוות (רווח נמוך × מכפיל נמוך × היוון גבוה), שמנפחים את הטווח פי 4–5:
#  * רווח: ממוצע האנליסטים + K_EPS מהמרחק לתחזית הנמוכה/הגבוהה (הקצוות הם לרוב אנליסט בודד — מקטינים אותם ל-70%).
#  * מכפיל: מכפיל הבסיס (ממוצע המכפיל של החברה והחציון של המתחרות) + K_MULT מהמרחק לרבעון התחתון/העליון
#    של המתחרות (או למכפיל של החברה אם הוא חורג מהם), ואז חיתוך ל-MULT_BAND סביב הבסיס. כך פסימי
#    = רווח נמוך × מכפיל מעט נמוך, ואופטימי = רווח גבוה × מכפיל מעט גבוה.
#  * היוון: בכל תרחיש אותו רווח מוקטן, צמיחה ×[0.8,1,1.2] (תקרה G_CAP), היוון ±0.5%, צמיחה סופית ≤ min(TG, ריבית חסרת סיכון), דעיכה ל-5 שנים.
#  * חברות "growth" (בלי רווח צפוי): ממוצע יעדי האנליסטים ± K_GROWTH מהמרחק ליעד הנמוך/הגבוה של בתי השקעות מזוהים.
# שער איכות (validate) לפני כתיבה: כישלון → נשמר התרחיש התקין הקודם והסיבה נכנסת ל-warnings.
K_EPS, K_MULT, K_GROWTH, K_PB = 0.7, 0.5, 0.6, 0.5
USDILS = 3.3  # מתעדכן ב-main משער הדולר
MULT_BAND = (0.85, 1.20)
G_CAP = 0.18
PE_CAP = 80.0
RATIO_MAX = {"default": 2.5, "bank": 2.5, "insurer": 2.5, "cyclical": 3.5, "growth": 3.5, "nav": 1.6}
OWN_PE_TOL = 0.05
_C = {}
CURATED = {}  # מתמלא ב-main מ-config/val_peers.json
try:
    ANALYSTS = json.loads((ROOT / "content" / "val" / "analysts.json").read_text(encoding="utf-8"))
except Exception:  # noqa: BLE001
    ANALYSTS = {}
LABEL = {"eps_dcf": "היוון תזרים לפי תחזית הרווח", "pe": "מכפיל רווח צפוי מול המתחרות", "bank": "מכפיל הון מוצדק",
         "pb": "מכפיל הון מול המתחרות", "nav": "שווי נכסי נטו (EPRA)", "an": "טווח יעדי האנליסטים"}


def load_curated_peers(path=None):
    """מתחרות שנבחרו ידנית: {טיקר: [סימולים]}. חסר/שגוי → ריק (חוזרים לרשימה האוטומטית)."""
    try:
        d = json.loads((path or PEERS_FILE).read_text(encoding="utf-8")).get("peers") or {}
        return {k: [x for x in v if isinstance(x, str)] for k, v in d.items() if isinstance(v, list)}
    except Exception:  # noqa: BLE001
        return {}


def peers_for(t, cfg, curated):
    return curated.get(t) or cfg.get("peers") or []


def peer_fpe(info, ee=None, usdils=None, cap=PE_CAP):
    """מכפיל רווח צפוי של מתחרה, באותה הגדרה כמו של החברה עצמה: מחיר ÷ רווח ממוצע של השנה הבאה (+1y), באותו מטבע; חיובי בלבד ועד cap.
    מחיר באגורות (ILA) מומר לשקלים; דוחות בדולר מול מחיר בשקלים — לפי שער הדולר. מטבעות שלא ניתן ליישב, או חוסר תחזית: forwardPE של יאהו
    (עם אותו תיקון אגורות/דולר) רק כשמטבע המחיר = מטבע הדוחות או בנסיבות ILA."""
    px = f(info.get("currentPrice") or info.get("regularMarketPrice"))
    pcur, fcur = info.get("currency"), info.get("financialCurrency")
    if pcur == "ILA" and px:
        px, pcur = px / 100, "ILS"
    eps, ecur = est(ee, "+1y", "avg"), None
    try:
        ecur = ee.loc["+1y", "currency"] if ee is not None and "currency" in ee.columns else None
    except Exception:  # noqa: BLE001
        ecur = None
    ecur = ecur if isinstance(ecur, str) else fcur
    pe = None
    if px and eps and eps > 0 and ecur:
        if pcur == ecur:
            pe = px / eps
        elif pcur == "ILS" and ecur == "USD" and usdils:
            pe = px / usdils / eps
    if pe is None:
        y = f(info.get("forwardPE"))
        if y and info.get("currency") == "ILA" and fcur == "USD" and usdils:
            y = y / usdils
        elif y and info.get("currency") not in ("ILA",) and pcur != fcur:
            y = None
        pe = y
    return pe if pe and 3 < pe <= cap else None


def own_pe_calc(price, eps_avg):
    """המכפיל הנוכחי = מחיר ÷ רווח צפוי ממוצע, שניהם במטבע המסחר באתר."""
    return price / eps_avg if price and eps_avg and eps_avg > 0 else None


def shrink3(t3, k=K_EPS):
    """[נמוך, ממוצע, גבוה] → הקצוות מוקטנים לכיוון הממוצע."""
    lo, a, hi = t3
    return [a + k * (lo - a), a, a + k * (hi - a)]


def mult_scen(own, q, k=K_MULT, band=MULT_BAND):
    """שלושה מכפילים עקביים: בסיס = ממוצע (מכפיל החברה, חציון המתחרות); קצוות = k מהדרך לרבעונים, חתוך ל-band×בסיס."""
    q1, med, q3 = q
    ok = bool(own and 3 < own < 150)
    base = (own + med) / 2 if ok else med
    lo_ext, hi_ext = (min(own, q1), max(own, q3)) if ok else (q1, q3)
    lo = min(max(base + k * (lo_ext - base), base * band[0]), base)
    hi = max(min(base + k * (hi_ext - base), base * band[1]), base)
    return [lo, base, hi]


def growth_scen(avg, lo, hi, k=K_GROWTH):
    return [avg + k * (lo - avg), avg, avg + k * (hi - avg)]


def compress(v, cap):
    """אם יחס אופטימי/פסימי חורג מהתקרה — מקטינים את הסטייה מהבסיס באותו יחס לוגריתמי (לא משנים את הבסיס)."""
    lo, b, hi = v
    if lo <= 0 or lo > b or b > hi or hi / lo <= cap:
        return v
    k = math.log(cap * 0.98) / math.log(hi / lo)
    return [b * (lo / b) ** k, b, b * (hi / b) ** k]


def clean_targets(named, avg):
    """יעדים בעליל שגויים (טעות הקלדה: מעל פי 6 מהממוצע או מתחת לרבע) לא נכנסים לטווח."""
    return [x for x in named if avg and 0.25 * avg <= x <= 6 * avg]


def validate(res, model=None):
    """שער איכות: מחזיר רשימת כשלים (ריקה = תקין)."""
    errs = []
    sc = res.get("scen")
    if not sc or len(sc) != 3:
        return ["אין תרחישים"]
    if not all(isinstance(x, (int, float)) and x > 0 for x in sc):
        errs.append(f"ערך לא חיובי {sc}")
    elif not sc[0] <= sc[1] <= sc[2]:
        errs.append(f"סדר לא תקין {sc}")
    else:
        cap = RATIO_MAX.get(model or res.get("model"), RATIO_MAX["default"])
        if sc[2] / sc[0] > cap:
            errs.append(f"טווח רחב מדי {sc[2] / sc[0]:.2f} > {cap}")
    for m in res.get("methods") or []:
        v = m.get("v") or []
        if len(v) != 3 or not all(x > 0 for x in v) or not v[0] <= v[1] <= v[2]:
            errs.append(f"שיטה {m.get('kind')} לא תקינה {v}")
    own, e1, px = res.get("own_pe"), res.get("eps1"), res.get("price")
    if own and e1 and px:
        calc = px / e1
        if abs(own / calc - 1) > OWN_PE_TOL:
            errs.append(f"own_pe {own} לא תואם מחיר/רווח {calc:.2f}")
    return errs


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


def dcf_ps(c1, g, r, years=5, fade=5, tg=None):
    TG_ = TG if tg is None else tg
    if r <= TG_ + 0.01:
        r = TG_ + 0.01
    pv, c = 0.0, c1
    rates = [None] + [g] * (years - 1) + [g + (TG_ - g) * k / (fade + 1) for k in range(1, fade + 1)]
    for y, gy in enumerate(rates, 1):
        if gy is not None:
            c *= 1 + gy
        pv += c / (1 + r) ** y
    return pv + c * (1 + TG_) / (r - TG_) / (1 + r) ** len(rates)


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
    fe_, te_ = f(info.get("forwardEps")), f(info.get("trailingEps"))
    if not eps1 and ((fe_ and fe_ > 0) or (te_ and te_ > 0)) and model_of(cfg) not in ("growth",):
        te = fe_ if fe_ and fe_ > 0 else te_  # אין טבלת תחזיות: הרווח הצפוי של יאהו, ובהיעדרו הרווח האחרון
        eps1 = [te * 0.9, te, te * 1.1]
        res_note = "אין תחזית אנליסטים מפורטת — " + ("רווח צפוי" if te == fe_ else "רווח 12 החודשים האחרונים") + " ±10%"
    else:
        res_note = None
    es = shrink3(eps1) if eps1 else None  # רווח לתרחישים: קצוות מוקטנים (K_EPS)
    rev1 = trio_from(re_, "+1y")
    g_eps = (eps1[1] / eps0 - 1) if eps1 and eps0 and eps0 > 0 and eps1[1] > 0 else None
    g_rev = est(re_, "+1y", "growth")
    res = {"t": t, "market": market, "model": model_of(cfg), "price": site_px, "sym": "₪" if market == "il" else "$", "methods": {}, "notes": []}
    M = res["methods"]
    if g_eps is not None and g_rev is not None:
        g_real = (g_eps + 2 * g_rev) / 3  # הכנסות במשקל כפול — רווח של שנה אחת קופצני
    else:
        g_real = g_eps if g_eps is not None else g_rev if g_rev is not None else 0.05
    g_real = min(max(g_real, 0.02), 0.30)
    g_real = min(g_real, G_CAP) if model_of(cfg) != "growth" else g_real
    gsc = [g_real * 0.8, g_real, g_real * 1.2]  # צמיחה עקבית לתרחיש (לא ×0.5 / ×1.4)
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
        if bv and eps1 and eps1[1] > 0 and es[0] > 0:
            roe = [e / bv for e in es]
            c3 = [coe + 0.005, coe, coe - 0.005] if rep_usd else [0.1025, 0.10, 0.0975]
            M["bank"] = [bv * r * max(roe[i] - TG, 0.0) / (c3[i] - TG) for i in range(3)]
            res["bvps"] = round(bv * r, 2)
            res["coe3"] = c3
            res["roe"] = [round(x, 3) for x in roe]
        pbs = [f(Y(p)[0].get("priceToBook")) for p in peers_for(t, cfg, CURATED)]
        q = q3([x for x in pbs if x and 0.2 < x < 6])
        if q and bv:
            M["pb"] = [bv * r * (q[1] + K_PB * (x - q[1])) for x in q]  # חציון ± חצי מהדרך לרבעונים
    else:
        if eps1 and es[0] > 0:
            conv = 0.85  # המרת רווח לתזרים לטווח ארוך (השקעות ההון מתנרמלות) — קבועה בכל התרחישים
            c3 = [coe + 0.005, coe, coe - 0.005]
            base = es
            if model == "cyclical":  # רווח שיא מחזור → רווח ממוצע מחזור; בלי צמיחה מעבר לטווח הארוך
                base = [eps1[1] * 0.5, eps1[1] * 0.65, eps1[1] * 0.85]
                gsc[:] = [0.0, TG, 0.04]
                res["g"] = gsc[:]
                res["notes"].append("חברה מחזורית: רווח ממוצע מחזור = 50%/65%/85% מהרווח הצפוי לשנה הבאה")
            ni = f(info.get("netIncomeToCommon"))
            if fcf is not None and ni and ni > 0 and fcf < 0.5 * ni:  # השקעות הון חריגות — תזרים לא מייצג, בלי היוון
                res["notes"].append("השקעות הון חריגות (תזרים חופשי נמוך ממחצית הרווח) — בלי היוון תזרים")
            else:
                tg = min(TG, rf)  # צמיחה סופית לא עולה על הריבית חסרת הסיכון
                M["eps_dcf"] = [dcf_ps(base[i] * conv, gsc[i], c3[i], tg=tg) * r for i in range(3)]
            res["coe"] = round(coe, 3)
            pes, pegs = [], []
            for p in peers_for(t, cfg, CURATED):
                pi = Y(p)[0]
                pe = peer_fpe(pi, Y(p)[1], USDILS)
                if pe:
                    pes.append(pe)
                    res.setdefault("peers", []).append([pi.get("shortName") or p, round(pe, 1)])
                peg = f(pi.get("pegRatio") or pi.get("trailingPegRatio"))
                if peg and 0.2 < peg < 5:
                    pegs.append(peg)
            if len(pes) < 3:  # מעט מתחרות מתחת לתקרה (מכפילי צמיחה גבוהים) — מרחיבים את התקרה ורושמים אזהרה
                pes = []
                for p in peers_for(t, cfg, CURATED):
                    pe = peer_fpe(Y(p)[0], Y(p)[1], USDILS, cap=150.0)
                    if pe:
                        pes.append(pe)
                res.setdefault("warn", []).append(f"פחות מ-3 מתחרות עד {PE_CAP:.0f} — תקרה הורחבה ל-150 ({len(pes)} מתחרות)")
            q = q3(pes)
            # המכפיל שהשוק נותן היום על התחזית הממוצעת: מחיר באתר ÷ (רווח ממוצע × יחס מטבע) — באותו מטבע. לא נחתך ולא מעוגל מעבר לתצוגה.
            res["eps1"] = round(eps1[1] * r, 4)
            own = own_pe_calc(site_px, eps1[1] * r)
            if own:
                res["own_pe"] = round(own, 1)
                yf_fpe = f(info.get("forwardPE"))
                if yf_fpe and usd_tase:
                    yf_fpe /= usdils
                if yf_fpe and abs(yf_fpe / own - 1) > 0.25:
                    res.setdefault("warn", []).append(f"מכפיל יאהו {yf_fpe:.1f} שונה ממחיר÷רווח {own:.1f}")
            if not q and own and model != "cyclical":  # אין קבוצת השוואה — מכפיל החברה עצמה ±, כדי לא לאבד את השיטה
                q = [own * 0.85, own, own * 1.2]
                res.setdefault("warn", []).append("אין מספיק מתחרות תקינות — מכפיל לפי החברה עצמה")
            if q:
                # כמו אנליסטים: מכפיל הבסיס בין המכפיל של החברה היום לחציון המתחרות — השוק כבר מגלם סיכון ספציפי
                mq = mult_scen(None if model == "cyclical" else own, q)
                res["pe_mult"] = [round(x, 1) for x in mq]
                eb = base if model == "cyclical" else es
                M["pe"] = [eb[i] * mq[i] * r for i in range(3)]
                res["eps"] = [round(eb[i] * r, 3) for i in range(3)]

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
        named = clean_targets([n["target"] for n in AN.get("notes") or [] if isinstance(n.get("target"), (int, float))], cons["avg"])
        lo_, hi_ = (min(named), max(named)) if len(named) >= 2 else (cons["low"], cons["high"])
        M["an"] = [x * ck for x in growth_scen(cons["avg"], lo_, hi_)]  # ממוצע ± K_GROWTH מהדרך ליעד הנמוך/הגבוה של בתים מזוהים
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
    for k_ in [k_ for k_ in M if k_ != "eps_dcf"]:
        M[k_] = compress(sorted(M[k_]), RATIO_MAX.get(model, RATIO_MAX["default"]))
    d = M.get("eps_dcf")
    if d and (min(d) <= 0 or max(d) / min(d) > RATIO_MAX.get(model, RATIO_MAX["default"])):
        res["notes"].append("היוון נפסל (טווח רחב מדי)")
        del M["eps_dcf"]
    if M:
        core = {k: v for k, v in M.items() if k != "eps_dcf"} or M  # היוון — בדיקה נוספת, לא בממוצע התרחישים
        res["scen"] = [round(statistics.mean(v[i] for v in core.values()), 2) for i in range(3)]
        res["fair"] = res["scen"]
        res["spread"] = round(res["scen"][2] / res["scen"][0], 2) if res["scen"][0] > 0 else None
        res["upside"] = round((res["scen"][1] / site_px - 1) * 100, 1)
        res["methods"] = [{"kind": k, "label": LABEL.get(k, k) + (" (בדיקה נוספת)" if k == "eps_dcf" and len(core) < len(M) else ""), "v": v} for k, v in M.items()]
    lo, mean, hi, n = (f(info.get(k)) for k in ("targetLowPrice", "targetMeanPrice", "targetHighPrice", "numberOfAnalystOpinions"))
    if mean:  # יעדים במטבע הסימול: בת״א באגורות → שקלים; דואליות בדולר → שקלים לפי יחס המחירים
        ta = cfg["src"].endswith(".TA")
        k = 0.01 if ta and (info.get("currency") == "ILA" or mean > site_px * 20) else (1.0 if ta else r)
        res["an"] = [round(x * k, 2) if x else None for x in (lo, mean, hi)]
        res["an_n"] = int(n) if n else None
    return res


def gate_all(out, prev, warnings):
    """שער איכות לכל מניה. נכשלה → התרחיש התקין הקודם (אם עובר את השער) והסיבה ל-warnings; ההערות הפנימיות (warn) עוברות ל-warnings."""
    for t, v in list(out.items()):
        for w in v.pop("warn", None) or []:
            warnings.append(f"{t}: {w}")
        if not v.get("scen"):
            continue
        errs = validate(v)
        if not errs:
            continue
        old = prev.get(t)
        keep = old is not None and not validate(old)
        warnings.append(f"{t}: {'; '.join(errs)} — " + ("נשמר התרחיש הקודם" if keep else "אין תרחיש קודם תקין, הוסר"))
        if keep:
            out[t] = old
        else:
            out[t] = {"t": t, "error": "; ".join(errs)}
    return out


def main():
    il = json.loads((ROOT / "data" / "israel.json").read_text(encoding="utf-8"))["tickers"]
    us = json.loads((ROOT / "data" / "stocks.json").read_text(encoding="utf-8"))["tickers"]
    mac = json.loads((ROOT / "data" / "israel_macro.json").read_text(encoding="utf-8"))["items"]
    rates = json.loads((ROOT / "data" / "rates.json").read_text(encoding="utf-8"))
    fx = json.loads((ROOT / "data" / "fx.json").read_text(encoding="utf-8"))["items"]["USDILS"]["px"]["last"]
    rf_us = next(c["y"] for c in rates["us"]["curve"] if c["col"] == "10 Yr") / 100
    rf_il = mac["il_10y"]["v"] / 100
    try:
        prev = json.loads(OUT.read_text(encoding="utf-8")).get("items") or {}
    except Exception:  # noqa: BLE001
        prev = {}
    CURATED.update(load_curated_peers())
    global USDILS
    USDILS = fx
    out, warnings = {}, []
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
    out = gate_all(out, prev, warnings)
    ok = {t: v for t, v in out.items() if v.get("scen")}
    OUT.write_text(json.dumps({"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "usdils": fx, "rf_us": rf_us, "rf_il": rf_il,
                               "version": 2, "warnings": warnings, "items": ok, "missing": [f"{t}: {v.get('error') or '; '.join(v.get('notes', []))}" for t, v in out.items() if t not in ok]},
                              ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    for w in warnings:
        print("WARN", w)
    for t, v in out.items():
        print(t, v.get("price"), v.get("scen"), v.get("an"), v.get("an_n"), [(m["kind"], m["v"][1]) for m in (v.get("methods") or [])], v.get("error", ""), v.get("notes", []))


if __name__ == "__main__":
    main()
