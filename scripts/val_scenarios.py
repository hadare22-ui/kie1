"""מודל הערכת שווי בשלושה תרחישים (פסימי / ריאלי / אופטימי) לכל מניה באתר, והשוואה ליעדי האנליסטים.
טיוטה לניתוח (עדיין לא באתר). נתונים: יאהו פייננס (תחזיות רווח והכנסות — נמוך/ממוצע/גבוה, מכפילים, יעדים); כללים: config/valuation.json.

שיטות (לכל תרחיש אותן שיטות, עם ההנחות של התרחיש):
  fcf_dcf  — היוון תזרים חופשי לבעלי המניות (שלב 2): תזרים מפעילות פחות השקעות הון פחות תגמול במניות (ממוצע משוקלל של 3 שנים), צמיחה לפי התרחיש
             (5 שנים + 5 שנות דעיכה לצמיחה סופית), היוון בעלות ההון, ועוד מזומן נטו למניה. בבנקים/ביטוח — מכפיל הון מוצדק.
  eps_dcf  — גיבוי בלבד כשאין תזרים חופשי תקין: רווח צפוי × יחס המרה לתזרים, אותה מתכונת היוון.
  peg      — מכפיל רווח מותאם צמיחה: PEG של המתחרות (רבעון תחתון/חציון/עליון) × צמיחת הרווח של החברה × רווח צפוי.
  pe       — מכפיל רווח צפוי של המתחרות (רבעון תחתון/חציון/עליון) × רווח צפוי (נמוך/ממוצע/גבוה).
  bank     — מכפיל הון מוצדק מתשואה צפויה על ההון (רווח צפוי ÷ הון למניה) + מכפיל ההון של המתחרות.
  evs      — לחברות בלי רווח: שווי לפי מכירות צפויות × מכפיל מכירות של המתחרות מותאם לצמיחה, פחות חוב נטו.
  nav      — נדל״ן מניב: שווי נכסי נטו (ידני, content/val/AZRG.json).
פלט: /tmp/.../scratchpad/scenarios.json
"""
import json
import jsonsafe  # noqa: E402
import math
import re
import pathlib
import statistics
import sys
from datetime import date as dt_date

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
# ---- שלב 2: שווי הוגן משוקלל-הסתברות ----------------------------------------------------------------------------
#  * לכל שיטה: תוחלת E = 0.25·פסימי + 0.5·ריאלי + 0.25·אופטימי (probs ב-config/val_weights.json).
#  * שיטות מאוחדות במשקלים לפי המודל (config/val_weights.json; ברירת מחדל: pe 0.5, fcf_dcf 0.3, houses 0.2 — בנקים: bank/pb 0.4+0.4, houses 0.2;
#    growth: an 0.6, pe/fcf 0.4). שיטה חסרה → המשקלים של השאר מנורמלים. houses = חציון יעדי בתי ההשקעות מ-120 הימים האחרונים,
#    אחרי המרת דולר/אגורות למטבע המסחר וסינון חריגים 0.25x–6x; בארה״ב — הקונצנזוס; אין כלל → ממשיכים בלי.
#  * fair = תוחלת הערבוב, והוא מתייחס ל-12 החודשים הקרובים (ev12 = fair; אותו מספר בכל מקום). upside = fair ÷ מחיר − 1.
#  * implied_g: צמיחת התזרים (או הרווח) ל-5 שנים שהמחיר הנוכחי מגלם, בהינתן עלות ההון והצמיחה הסופית; sens: טבלת רגישות 3×3 לשיטה המובילה.
# שער איכות (validate) לפני כתיבה: כישלון → נשמר התרחיש התקין הקודם והסיבה נכנסת ל-warnings.
K_EPS, K_MULT, K_GROWTH, K_PB = 0.7, 0.5, 0.6, 0.5
TODAY = None  # בבדיקות — תאריך קבוע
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
try:
    WCFG = json.loads((ROOT / "config" / "val_weights.json").read_text(encoding="utf-8"))
except Exception:  # noqa: BLE001
    WCFG = {"probs": [0.25, 0.5, 0.25], "house_max_age_days": 120, "weights": {"default": {"pe": 0.5, "fcf_dcf": 0.3, "eps_dcf": 0.15, "houses": 0.2}}}
PROBS = WCFG.get("probs") or [0.25, 0.5, 0.25]
COE_MIN = 0.08
FCF_EPS_MAX = 2.5  # יחס מקסימלי בין בסיס התזרים לבסיס הרווח — מעבר לזה התזרים לא מייצג, מוותרים על fcf_dcf
SBC_FALLBACK = 0.03  # אין נתון תגמול במניות — מנכים 3% מהתזרים כדילול
LABEL = {"fcf_dcf": "היוון תזרים חופשי", "houses": "יעדי בתי ההשקעות", "eps_dcf": "היוון תזרים לפי תחזית הרווח", "pe": "מכפיל רווח צפוי מול המתחרות", "bank": "מכפיל הון מוצדק",
         "pb": "מכפיל הון מול המתחרות", "nav": "שווי נכסי נטו (EPRA)", "an": "טווח יעדי האנליסטים"}


def justified_pb_value(bv, roe, coe, g=None):
    """מכפיל הון מוצדק: P/B* = (ROE − g)/(coe − g); השווי = הון למניה × P/B* (ROE ≤ g → 0). משותף לבנקים בישראל ולעמודי האזורים."""
    g = TG if g is None else g
    return bv * max(roe - g, 0.0) / (coe - g)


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


def CF(sym):
    """דוח תזרים שנתי (עד 4 שנים) של הסימול, או None."""
    import yfinance as yf
    try:
        d = yf.Ticker(sym).cashflow
        return d if d is not None and not d.empty else None
    except Exception:  # noqa: BLE001
        return None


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


def _cf_row(cf, names):
    for n in names:
        try:
            if n in cf.index:
                return cf.loc[n]
        except Exception:  # noqa: BLE001
            return None
    return None


def fcf_ccy_ok(pcur, fcur):
    """אפשר להמיר את תזרים הדוחות למטבע המסחר: אותו מטבע, אגורות↔שקלים, או דוחות בדולר (נסחר בשקלים — לפי שער הדולר)."""
    if not fcur or fcur == pcur:
        return True
    return (fcur == "ILS" and pcur == "ILA") or fcur == "USD" and pcur in ("ILA", "ILS", "USD")


def fcf_series(cf):
    """תזרים חופשי שנתי לבעלי המניות (הכול, לא למניה), מהחדש לישן, עד 3 שנים: תזרים מפעילות + השקעות הון (שלילי) − תגמול במניות.
    חסר נתון תגמול → מנכים SBC_FALLBACK מהתזרים החיובי (דילול). חסר תזרים מפעילות/השקעות → שורת Free Cash Flow של יאהו."""
    if cf is None:
        return []
    try:
        cols = list(cf.columns)
    except Exception:  # noqa: BLE001
        return []
    ocf, cap, fr, sb = _cf_row(cf, ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"]), _cf_row(cf, ["Capital Expenditure"]), \
        _cf_row(cf, ["Free Cash Flow"]), _cf_row(cf, ["Stock Based Compensation"])
    out = []
    for c in cols[:3]:
        o, k = f(ocf[c]) if ocf is not None else None, f(cap[c]) if cap is not None else None
        if o is not None and k is not None:
            v = o - abs(k)
        else:
            v = f(fr[c]) if fr is not None else None
        if v is None:
            continue
        s = f(sb[c]) if sb is not None else None
        v = v - abs(s) if s is not None else (v * (1 - SBC_FALLBACK) if v > 0 else v)
        out.append(v)
    return out


def fcf_normalize(series, cyclical=False):
    """תזרים בסיס מנורמל מסדרה (חדש→ישן): ממוצע משוקלל 50/30/20 (חברה מחזורית: ממוצע פשוט). השנה האחרונה שלילית, או בסיס ≤0 → None (מדלגים על השיטה).
    תנודתי (סטיית תקן > 60% מהממוצע) ולא עולה בעקביות → הנמוך מבין הממוצע המשוקלל, הפשוט והחציון."""
    xs = [x for x in series if x is not None]
    if not xs or xs[0] <= 0:
        return None
    w = [1.0] * len(xs) if cyclical else [0.5, 0.3, 0.2][:len(xs)]
    base = sum(a * b for a, b in zip(xs, w)) / sum(w)
    mean = sum(xs) / len(xs)
    if not cyclical and len(xs) >= 2 and all(xs[i] >= xs[i + 1] for i in range(len(xs) - 1)):
        return xs[0]  # תזרים עולה בעקביות — הממוצע המשוקלל מפגר אחרי הצמיחה; לוקחים את השנה האחרונה
    if len(xs) >= 2 and mean > 0:
        cv = statistics.pstdev(xs) / abs(mean)
        rising = all(xs[i] >= xs[i + 1] for i in range(len(xs) - 1))
        if cv > 0.6 and not rising:
            base = min(base, mean, statistics.median(xs))
    return base if base > 0 else None


def fcf_dcf_scen(base_ps, gsc, c3, tg, netcash_ps=0.0, r=1.0):
    """[פסימי, ריאלי, אופטימי] — היוון תזרים חופשי למניה: שנה 1 = בסיס × (1+g), צמיחה g בשנים 2–5, דעיכה ל-tg, ערך סופי, ועוד מזומן נטו."""
    return [(dcf_ps(base_ps * (1 + gsc[i]), gsc[i], c3[i], tg=tg) + netcash_ps) * r for i in range(3)]


def implied_growth(price_ps, c0, coe, tg, netcash_ps=0.0, lo=-0.5, hi=1.0):
    """צמיחה שנתית (שנים 1–5, אחר כך דעיכה ל-tg) שהמחיר מגלם: פותר dcf_ps(c0·(1+g), g, coe, tg) + מזומן נטו = מחיר, בחיתוך חצייה. מחוץ לטווח → None."""
    if not price_ps or not c0 or c0 <= 0:
        return None
    tgt = price_ps - netcash_ps
    val = lambda g: dcf_ps(c0 * (1 + g), g, coe, tg=tg)  # noqa: E731
    if tgt <= 0 or val(lo) > tgt or val(hi) < tgt:
        return None
    a, b = lo, hi
    for _ in range(80):
        m = (a + b) / 2
        if val(m) < tgt:
            a = m
        else:
            b = m
    g = (a + b) / 2
    return None if g - lo < 0.002 or hi - g < 0.002 else g  # נצמד לגבול הפותר — לא אמין


def expected(v, probs=None):
    p = probs or PROBS
    return sum(p[i] * v[i] for i in range(3))


def weights_for(model, cfg=None):
    W = (cfg or WCFG).get("weights") or {}
    return W.get(model) or W.get("default") or {}


def blend_methods(M, model, cfg=None):
    """M: {שיטה: [פסימי, ריאלי, אופטימי]} → (תרחישים משוקללים, שווי הוגן, משקלים מנורמלים). שיטה בלי משקל במודל לא נכנסת; אין כלום → None."""
    w = {k: x for k, x in weights_for(model, cfg).items() if k in M and x > 0}
    tot = sum(w.values())
    if not tot:
        return None
    w = {k: x / tot for k, x in w.items()}
    scen = [sum(w[k] * M[k][i] for k in w) for i in range(3)]
    return scen, expected(scen, (cfg or WCFG).get("probs")), w


def parse_date(s):
    import datetime as dt
    try:
        d, m, y = (int(x) for x in str(s).split("."))
        return dt.date(y, m, d)
    except Exception:  # noqa: BLE001
        return None


RECENT_DAYS = 60
RECENT_MIN = 3


def recent_notes(notes, today, days=RECENT_DAYS):
    """יעדים תקפים (ייחודיים לפי תאריך+יעד) שפורסמו ב-days הימים האחרונים."""
    seen, out = set(), []
    for n in notes or []:
        t, dd = n.get("target"), parse_date(n.get("date"))
        if not isinstance(t, (int, float)) or t <= 0 or dd is None or not 0 <= (today - dd).days <= days:
            continue
        key = (n.get("date"), round(float(t), 1))
        if key not in seen:
            seen.add(key)
            out.append(n)
    return out


HOUSE_ALIAS = [("bofa", r"בנק אוף אמריקה|bank of america|bofa|merrill"), ("jpm", r"גיי פי מורגן|j ?p ?morgan"), ("ms", r"מורגן סטנלי|morgan stanley"),
               ("jef", r"גפריס|jefferies"), ("barc", r"ברקליס|barclays"), ("citizens", r"citizens|סיטיזנס"), ("citi", r"^(סיטי|citi|citigroup|סיטיגרופ)( |$)"),
               ("ubs", r"ubs|יו בי אס"), ("gs", r"goldman|גולדמן"), ("oppen", r"oppenheimer|אופנהיימר"), ("bern", r"bernstein|ברנשטיין"),
               ("mizuho", r"mizuho|מיזוחו"), ("poalim", r"הפועלים|poalim"), ("ibi", r"^(ibi|איי בי איי)( |$)"), ("leumi", r"לאומי|leumi")]


def house_key(h):
    """שם בית השקעות מנורמל (כמו vxHouseKey באתר): Jefferies ו"ג'פריס" הם אותו בית (16.12: TASE ו-ESLT נספרו פעמיים)."""
    t = re.sub(r"\([^)]*\)", " ", str(h or "")).lower()
    t = re.sub(r"['׳\"״]", "", t)
    t = re.sub(r"\s+", " ", re.sub(r"[.,&\-]", " ", t)).strip()
    for k, rx in HOUSE_ALIAS:
        if re.search(rx, t):
            return k
    return t


def latest_per_house(notes):
    """יעד אחד לכל בית — האחרון (יעד שבית עדכן מאז לא נספר; הראל: Jefferies 150 הישן לצד 215 החדש, 16.12)."""
    best = {}
    for n in notes or []:
        d = parse_date(n.get("date"))
        if d is None or not isinstance(n.get("target"), (int, float)) or n["target"] <= 0:
            continue
        k = house_key(n.get("house")) or f"#{len(best)}"  # בלי שם בית — כל יעד בפני עצמו
        if k not in best or d > parse_date(best[k].get("date")):
            best[k] = n
    return list(best.values())


def houses_component(notes, cons, px, today, market, src_ta, usdils, fx_us=1.0, max_age=None, prefer_cons=False):
    """רכיב 'בתי השקעות': [נמוך, חציון, גבוה] סימטרי סביב החציון (כך שהתוחלת = החציון) במטבע המסחר, או None.
    notes: יעדים עם תאריך dd.mm.yyyy; רק מ-max_age הימים האחרונים. ישראל: סימול דולרי (src לא .TA) → כל היעדים בדולר ומוכפלים ב-fx_us; סימול .TA: יעד עם usd=True
    מוכפל בשער הדולר, ויעד גדול פי 20+ מהמחיר נחשב אגורות (÷100). סינון חריגים 0.25x–6x מהקונצנזוס (או מהחציון). קונצנזוס (כבר במטבע המסחר) — כשאין יעדים טריים
    (בארה״ב קודם כל קונצנזוס)."""
    if max_age is None and len(recent_notes(notes, today)) >= RECENT_MIN:
        # גל עדכוני יעדים: הקונצנזוס מתעכב — חציון היעדים מ-60 הימים האחרונים במקום ממוצע הקונצנזוס
        h = houses_component(recent_notes(notes, today), cons, px, today, market, src_ta, usdils, fx_us, max_age=RECENT_DAYS, prefer_cons=False)
        if h:
            return h
    max_age = max_age or WCFG.get("house_max_age_days", 120)

    def fresh(d):
        dd = parse_date(d)
        return dd is None or (today - dd).days <= max_age

    def sym(lo, med, hi):
        d = min(med - lo, hi - med) if hi > lo else 0
        d = d if d > 0 else 0.1 * med
        return [med - d, med, med + d]

    def from_cons():
        if cons and cons.get("avg") and fresh(cons.get("date")):
            lo, hi = cons.get("low") or cons["avg"], cons.get("high") or cons["avg"]
            return sym(lo, cons["avg"], hi)
        return None

    if prefer_cons:
        c = from_cons()
        if c:
            return c
    seen, vals = set(), []
    for n in latest_per_house(notes):
        t = n.get("target")
        if not isinstance(t, (int, float)) or t <= 0 or not fresh(n.get("date")) or parse_date(n.get("date")) is None:
            continue
        key = (n.get("date"), round(float(t), 1))
        if key in seen:
            continue
        seen.add(key)
        if market == "il":
            if not src_ta:
                t = t * fx_us
            elif n.get("usd"):
                t = t * usdils
            elif px and t > 20 * px:
                t = t / 100  # אגורות
            elif px and t < 0.5 * px and 0.4 <= t * usdils / px <= 2.5:
                t = t * usdils  # יעד בדולר בלי סימון (אלביט: JPMorgan 900$ מול מחיר 2,767 ₪)
        vals.append(float(t))
    if vals:
        ref = (cons or {}).get("avg") or statistics.median(vals)
        vals = clean_targets(vals, ref)
    if vals:
        med = statistics.median(vals)
        return sym(min(vals), med, max(vals)) if len(vals) >= 2 else [med * 0.9, med, med * 1.1]
    return from_cons() if not prefer_cons else None


def sens_grid(kind, g, p):
    """טבלת רגישות 3×3 לשיטה המובילה: שורות = צמיחה (בסיס ±3 נק׳ אחוז), עמודות = מכפיל (×0.85/1/1.15) או היוון (±1%).
    p: pe → {eps, mult, r}; fcf_dcf/eps_dcf → {base_ps, coe, tg, netcash_ps, r}; bank → {bv, roe, coe}. התא האמצעי = שווי הבסיס של השיטה."""
    gs = [max(g - 0.03, -0.05), g, g + 0.03]
    if kind == "pe":
        cols = [p["mult"] * k for k in (0.85, 1.0, 1.15)]
        v = [[p["eps"] * (1 + x) / (1 + g) * m * p["r"] for m in cols] for x in gs]
        ck, cl = "mult", [round(c, 1) for c in cols]
    elif kind in ("fcf_dcf", "eps_dcf"):
        cols = [p["coe"] - 0.01, p["coe"], p["coe"] + 0.01]
        v = [[(dcf_ps(p["base_ps"] * (1 + x), x, c, tg=p["tg"]) + p.get("netcash_ps", 0.0)) * p["r"] for c in cols] for x in gs]
        ck, cl = "disc", [round(c * 100, 1) for c in cols]
    elif kind == "bank":
        cols = [p["coe"] - 0.01, p["coe"], p["coe"] + 0.01]
        v = [[p["bv"] * max(p["roe"] * (1 + x) / (1 + g) - TG, 0.0) / (max(c, TG + 0.01) - TG) for c in cols] for x in gs]
        ck, cl = "disc", [round(c * 100, 1) for c in cols]
    else:
        return None
    if not all(isinstance(x, float) and math.isfinite(x) and x > 0 for row in v for x in row):
        return None
    return {"kind": kind, "ck": ck, "rows": [round(x * 100, 1) for x in gs], "cols": cl, "v": [[round(x, 2) for x in row] for row in v]}


def model_of(cfg):
    return cfg.get("model")


def eps_in_price_ccy(eps, info, max_margin=0.9):
    """תחזית רווח למניה שלא יכולה להיות בדולרים: רווח × מניות גבוה מ-90% מההכנסות (בדולר) — אז היא במטבע המסחר (שקלים)."""
    sh, rev = f(info.get("sharesOutstanding")), f(info.get("totalRevenue"))
    if not (eps and eps > 0 and sh and rev and rev > 0):
        return False
    return eps * sh > max_margin * rev


def company(t, cfg, market, site_px, rf_us, rf_il, usdils):
    info, ee, re_, fcf = Y(cfg["src"])
    p_src = f(info.get("currentPrice") or info.get("regularMarketPrice"))
    if cfg["src"].endswith(".TA") and info.get("currency") in ("ILA", "ILS") and p_src and p_src > site_px * 20:
        p_src /= 100  # אגורות
    if not p_src:
        raise ValueError("אין מחיר מהמקור (כשל זמני בנתוני יאהו)")
    r = site_px / p_src  # מטבע הדוחות/המקור → מטבע המסחר באתר (דואליות: ≈ שער הדולר)
    usd_tase = cfg["src"].endswith(".TA") and info.get("financialCurrency") == "USD"
    if usd_tase:
        r = usdils  # רווח בדולר, מחיר בשקלים
    rep_usd = (info.get("financialCurrency") or "USD") == "USD"
    rf = rf_us if rep_usd else rf_il
    erp = 0.045 if rep_usd else 0.055
    beta = 0.67 * min(max(f(info.get("beta")) or 1.0, 0.5), 2.0) + 0.33  # בטא מתוקנת (בלום) — נוטה ל-1
    coe = max(rf + beta * erp, COE_MIN)  # רצפה — בטא נמוכה מאוד (NICE ~0.04) נותנת היוון נמוך מדי
    eps1, eps0 = trio_from(ee, "+1y"), est(ee, "0y", "avg")
    fe_, te_ = f(info.get("forwardEps")), f(info.get("trailingEps"))
    if not eps1 and ((fe_ and fe_ > 0) or (te_ and te_ > 0)) and model_of(cfg) not in ("growth",):
        te = fe_ if fe_ and fe_ > 0 else te_  # אין טבלת תחזיות: הרווח הצפוי של יאהו, ובהיעדרו הרווח האחרון
        eps1 = [te * 0.9, te, te * 1.1]
        res_note = "אין תחזית אנליסטים מפורטת — " + ("רווח צפוי" if te == fe_ else "רווח 12 החודשים האחרונים") + " ±10%"
    else:
        res_note = None
    eps_ils = False
    if usd_tase and eps1 and eps_in_price_ccy(eps1[1], info):
        # מניה בת"א שמדווחת בדולר, אבל תחזית הרווח של יאהו כבר בשקלים (NWMD: 1.72 ₪) — מעבירים לדולר כדי שלא תוכפל בשער פעמיים (16.12)
        eps1 = [e / usdils for e in eps1]
        eps0 = eps0 / usdils if eps0 else eps0
        eps_ils = True
    es = shrink3(eps1) if eps1 else None  # רווח לתרחישים: קצוות מוקטנים (K_EPS)
    rev1 = trio_from(re_, "+1y")
    g_eps = (eps1[1] / eps0 - 1) if eps1 and eps0 and eps0 > 0 and eps1[1] > 0 else None
    g_rev = est(re_, "+1y", "growth")
    res = {"t": t, "market": market, "model": model_of(cfg), "price": site_px, "sym": "₪" if market == "il" else "$", "methods": {}, "notes": []}
    M = res["methods"]
    SENS = {}  # פרמטרים לטבלת הרגישות לפי שיטה
    if g_eps is not None and g_rev is not None:
        g_real = (g_eps + 2 * g_rev) / 3  # הכנסות במשקל כפול — רווח של שנה אחת קופצני
    else:
        g_real = g_eps if g_eps is not None else g_rev if g_rev is not None else 0.05
    g_real = min(max(g_real, 0.02), 0.30)
    g_pre = g_real  # צמיחה צפויה לפני תקרת G_CAP — להשוואה מול הצמיחה שהמחיר מגלם
    g_real = min(g_real, G_CAP) if model_of(cfg) != "growth" else g_real
    gsc = [g_real * 0.8, g_real, g_real * 1.2]  # צמיחה עקבית לתרחיש (לא ×0.5 / ×1.4)
    res["g"] = [round(x, 3) for x in gsc]
    model = cfg["model"]
    if res_note:
        res["notes"].append(res_note)
    if eps_ils:
        res.setdefault("warn", []).append("תחזית הרווח של יאהו במטבע המסחר (שקלים) — הומרה לדולר לפני החישוב")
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
            M["bank"] = [justified_pb_value(bv * r, roe[i], c3[i]) for i in range(3)]
            res["bvps"] = round(bv * r, 2)
            res["coe3"] = c3
            res["roe"] = [round(x, 3) for x in roe]
            SENS["bank"] = {"bv": bv * r, "roe": roe[1], "coe": c3[1]}
            e0 = est(ee, "0y", "avg")
            c0 = e0 if e0 and e0 > 0 else eps1[1] / (1 + gsc[1])
            ig = implied_growth(site_px / r, c0 * 0.85, c3[1], min(TG, rf))
            res["implied_g"] = round(ig, 4) if ig is not None else None
            res["g_base"] = round(g_pre, 4)
            res["impl_basis"] = "eps"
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
            tg = min(TG, rf)  # צמיחה סופית לא עולה על הריבית חסרת הסיכון
            sh = f(info.get("impliedSharesOutstanding")) or f(info.get("sharesOutstanding"))
            if not fcf_ccy_ok(info.get("currency"), info.get("financialCurrency")):
                sh = None  # דוחות במטבע שלישי (למשל TWD מול מחיר בדולר) — אין המרה אמינה, בלי היוון תזרים
            ser = fcf_series(CF(cfg["src"])) if sh else []
            base_fcf = fcf_normalize(ser, cyclical=(model == "cyclical")) if ser else None
            nc_ps = ((f(info.get("totalCash")) or 0) - (f(info.get("totalDebt")) or 0)) / sh if sh else 0.0
            e0 = est(ee, "0y", "avg")
            c0 = e0 if e0 and e0 > 0 else eps1[1] / (1 + gsc[1])
            if base_fcf and eps1[1] > 0:
                rr = eps1[1] / (base_fcf / sh * (1 + gsc[1]))
                if rr > FCF_EPS_MAX or rr < 1 / FCF_EPS_MAX:
                    res.setdefault("warn", []).append(f"בסיס התזרים החופשי רחוק פי {max(rr, 1 / rr):.1f} מבסיס הרווח — הוסר היוון התזרים")
                    base_fcf = None
            if base_fcf:
                M["fcf_dcf"] = fcf_dcf_scen(base_fcf / sh, gsc, c3, tg, nc_ps, r)
                SENS["fcf_dcf"] = {"base_ps": base_fcf / sh, "coe": coe, "tg": tg, "netcash_ps": nc_ps, "r": r}
                ig = implied_growth(site_px / r, base_fcf / sh, coe, tg, nc_ps)
                res["impl_basis"] = "fcf"
            else:
                if not ser:  # אין נתוני תזרים בכלל — גיבוי: היוון לפי הרווח. תזרים שלילי/תנודתי מדי — מדלגים על השיטה
                    M["eps_dcf"] = [dcf_ps(base[i] * conv, gsc[i], c3[i], tg=tg) * r for i in range(3)]
                    SENS["eps_dcf"] = {"base_ps": c0 * conv, "coe": coe, "tg": tg, "netcash_ps": 0.0, "r": r}
                ig = implied_growth(site_px / r, c0 * conv, coe, tg)
                res["impl_basis"] = "eps"
            res["implied_g"] = round(ig, 4) if ig is not None else None
            res["g_base"] = round(gsc[1] if model == "cyclical" else g_pre, 4)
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
                SENS["pe"] = {"eps": eb[1], "mult": mq[1], "r": r}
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
    cap_ = RATIO_MAX.get(model, RATIO_MAX["default"])
    for k_ in [k_ for k_ in M if k_ not in ("eps_dcf", "fcf_dcf")]:
        M[k_] = compress(sorted(M[k_]), cap_)
    for k_ in ("fcf_dcf", "eps_dcf"):
        d = M.get(k_)
        if d and (min(d) <= 0 or max(d) / min(d) > cap_):
            res["notes"].append("היוון נפסל (טווח רחב מדי)")
            del M[k_]
    if "fcf_dcf" in M:
        M.pop("eps_dcf", None)  # גיבוי רק כשאין תזרים חופשי
    hz = houses_component(AN.get("notes"), res.get("cons"), site_px, TODAY or dt_date.today(), market, cfg["src"].endswith(".TA"), usdils, fx_us=r,
                          prefer_cons=(market == "us"))
    if hz and 0.05 < hz[1] / site_px < 20:
        M["houses"] = [round(x, 2) for x in hz]
    bl = blend_methods(M, model)
    if bl:
        scen, fair, w = bl
        res["scen"] = [round(x, 2) for x in scen]
        res["fair"] = round(fair, 2)  # שווי הוגן ל-12 החודשים הקרובים (תוחלת משוקללת)
        res["ev12"] = res["fair"]
        res["upside"] = round((fair / site_px - 1) * 100, 1)
        res["spread"] = round(res["scen"][2] / res["scen"][0], 2) if res["scen"][0] > 0 else None
        res["weights"] = {k: round(x, 3) for k, x in w.items()}
        res["methods"] = [{"kind": k, "label": LABEL.get(k, k), "v": v, "e": round(expected(v), 2), "w": round(w.get(k, 0), 3)} for k, v in M.items() if k in w]
        main = max((k for k in ("fcf_dcf", "pe", "bank", "eps_dcf") if k in w and k in SENS), key=lambda k: w[k], default=None)
        if main:
            sg = sens_grid(main, gsc[1], SENS[main])
            if sg:
                res["sens"] = sg
    lo, mean, hi, n = (f(info.get(k)) for k in ("targetLowPrice", "targetMeanPrice", "targetHighPrice", "numberOfAnalystOpinions"))
    if mean:  # יעדים במטבע הסימול: בת״א באגורות → שקלים; דואליות בדולר → שקלים לפי יחס המחירים
        ta = cfg["src"].endswith(".TA")
        k = 0.01 if ta and (info.get("currency") == "ILA" or mean > site_px * 20) else (1.0 if ta else r)
        res["an"] = [round(x * k, 2) if x else None for x in (lo, mean, hi)]
        res["an_n"] = int(n) if n else None
    return res


def usable_prev(old):
    """תרחיש קודם שאפשר לחזור אליו: בפורמט הנוכחי (fair סקלרי) בלבד — פורמט ישן (fair רשימה) מתעלמים."""
    return bool(old) and bool(old.get("scen")) and not isinstance(old.get("fair"), (list, tuple))


def gate_all(out, prev, warnings):
    """שער איכות לכל מניה. נכשלה → התרחיש התקין הקודם (אם עובר את השער) והסיבה ל-warnings; ההערות הפנימיות (warn) עוברות ל-warnings."""
    for t, v in list(out.items()):
        for w in v.pop("warn", None) or []:
            warnings.append(f"{t}: {w}")
        if not v.get("scen"):
            continue
        errs = validate(v)
        if not errs and isinstance(v.get("fair"), (int, float)) and v.get("price") and not 0.4 <= v["fair"] / v["price"] <= 2.5:
            warnings.append(f"{t}: שווי הוגן {v['fair']} רחוק מהמחיר {v['price']} (פי {v['fair'] / v['price']:.2f})")
        if not errs:
            continue
        old = prev.get(t)
        keep = usable_prev(old) and not validate(old)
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
                out[t] = prev.get(t) if usable_prev(prev.get(t)) else {"t": t, "error": str(e)[:200]}  # כשל זמני — נשמר התרחיש הקודם
                if out[t].get("scen"):
                    warnings.append(f"{t}: {str(e)[:80]} — נשמר התרחיש הקודם")
    import datetime as dt
    out = gate_all(out, prev, warnings)
    ok = {t: v for t, v in out.items() if v.get("scen")}
    OUT.write_text(jsonsafe.dumps({"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "usdils": fx, "rf_us": rf_us, "rf_il": rf_il,
                               "version": 3, "warnings": warnings, "items": ok, "missing": [f"{t}: {v.get('error') or '; '.join(v.get('notes', []))}" for t, v in out.items() if t not in ok]},
                              ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    for w in warnings:
        print("WARN", w)
    for t, v in out.items():
        print(t, v.get("price"), v.get("scen"), v.get("an"), v.get("an_n"), [(m["kind"], m["v"][1]) for m in (v.get("methods") or [])], v.get("error", ""), v.get("notes", []))


if __name__ == "__main__":
    main()
