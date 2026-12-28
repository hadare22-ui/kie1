"""מצב המסחר לפי שוק (ארה"ב / ת"א) ברגע נתון — מקור אחד לכל האיסוף, הטקסטים והבדיקות.

מצבים: premarket / open / afterhours / closed. last_completed = יום המסחר האחרון שנסגר.
ארה"ב: NYSE 09:30–16:00 ET, מסחר מוקדם 04:00–09:30, מאוחר 16:00–20:00 (שעון ניו יורק, כולל מעבר שעון קיץ).
ת"א: ימי מסחר ב'–ו' (כמו Calendar ב-freshness.py), 09:59–17:25 (שישי עד 14:00). חגים — config/freshness.json calendar.us / calendar.il.
ברירות מחדל ניתנות לדריסה ב-config/freshness.json תחת "sessions". ימי מסחר מקוצרים (למשל ערב חג) לא מטופלים בנפרד."""
import datetime as dt
import json
import pathlib
from zoneinfo import ZoneInfo

import freshness

ROOT = pathlib.Path(__file__).resolve().parent.parent
NY = ZoneInfo("America/New_York")
IL = ZoneInfo("Asia/Jerusalem")
DEFAULTS = {
    "us": {"tz": "America/New_York", "pre": "04:00", "open": "09:30", "close": "16:00", "after": "20:00"},
    "il": {"tz": "Asia/Jerusalem", "open": "09:59", "close": "17:25", "close_fri": "14:00"},
}
_CACHE = {}


def now_utc():
    """השעה הנוכחית (UTC). משתנה הסביבה MARKET_SESSION_NOW (ISO, למשל 2026-12-14T11:00:00+00:00) קובע שעון קבוע — לבדיקות."""
    import os
    v = os.environ.get("MARKET_SESSION_NOW")
    if v:
        d = dt.datetime.fromisoformat(v)
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    return dt.datetime.now(dt.timezone.utc)


def _cfg():
    if "c" not in _CACHE:
        try:
            _CACHE["c"] = json.loads((ROOT / "config/freshness.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            _CACHE["c"] = {}
    return _CACHE["c"]


def _hm(s):
    h, m = s.split(":")
    return dt.time(int(h), int(m))


def _spec(market):
    d = dict(DEFAULTS[market])
    d.update((_cfg().get("sessions") or {}).get(market, {}))
    return d


def market_of(symbol):
    """'us' לסימול אמריקאי, 'il' ל-.TA, None לכל השאר (שוק אחר — בלי התאמות)."""
    s = str(symbol or "")
    if s.endswith(".TA"):
        return "il"
    if s and "." not in s and not s.startswith("^") and not s.endswith("=X") and not s[0].isdigit():
        return "us"
    return None


def session(now, market, cfg=None):
    """now: datetime עם tz (או naive = UTC). מחזיר dict: state, last_completed (date), local (datetime), today (date)."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.timezone.utc)
    sp = _spec(market)
    cal = freshness.Calendar(cfg or _cfg())
    loc = now.astimezone(ZoneInfo(sp["tz"]))
    today, t = loc.date(), loc.time()
    trading = cal.is_trading(today, market)
    if market == "us":
        o, c = _hm(sp["open"]), _hm(sp["close"])
        if not trading or t < _hm(sp["pre"]) or t >= _hm(sp["after"]):
            state = "closed"
        elif t < o:
            state = "premarket"
        elif t < c:
            state = "open"
        else:
            state = "afterhours"
    else:
        c = _hm(sp["close_fri"] if today.weekday() == 4 else sp["close"])
        state = "open" if trading and _hm(sp["open"]) <= t < c else "closed"
    done = trading and t >= c
    last = today if done else cal.last_before(today, market)
    return {"market": market, "state": state, "last_completed": last, "today": today, "local": loc, "trading": trading}


def is_partial(bar_date, now, market):
    """האם נר יומי של bar_date שייך ליום מסחר שטרם נסגר."""
    return bar_date > session(now, market)["last_completed"]


def facts(now, markets=("us", "il")):
    """עובדות לטקסטים: us_session / us_last_close_date (dd.mm) וכו'."""
    out = {}
    for m in markets:
        s = session(now, m)
        out[f"{m}_session"] = s["state"]
        out[f"{m}_last_close_date"] = s["last_completed"].strftime("%d.%m")
    return out


# ---------------------------------------------------------------- טקסטים: עובדות, הנחיה ובדיקה
import re  # noqa: E402

SESSION_PROMPT = (
    "\nהנחיה נוספת — מצב המסחר (עובדות ב-market_session): us_session הוא premarket/open/afterhours/closed ו-us_last_close_date הוא יום המסחר הרגיל האחרון שנסגר. "
    "תנועת מניה אמריקאית שדווחה לפני פתיחת המסחר הרגיל היא תנועה \"במסחר המוקדם\"; אחרי הסגירה — \"במסחר המאוחר\". "
    "כשהשוק הוא premarket אל תכתוב שמניה ירדה או עלתה (ירדו, עלו, צנחו, זינקו) בלי לציין \"במסחר המוקדם\" או את תאריך הסשן שבו התנועה התרחשה. "
    "לעולם אל תתאר תנועה במסחר מוקדם או מאוחר כתנועה במסחר הרגיל, ואל תכתוב \"נסגרה\" על מניה שטרם נסגרה.\n")

# 23.12: "הבנק העלה את המלצתו" נפסל כתנועת מניה — "עלה" בתוך "העלה". פועל תנועה = מילה שלמה (אפשר עם ו/ש/כ/כש לפניה)
MOVE_RX = re.compile(r"(?<![\u0590-\u05FF])(?:[ושכ]|כש|וכש)?(?:ירד(?:ה|ו)?\b|עלת(?:ה)?\b|עלו\b|עלה\b|צנח(?:ה|ו)\b|זינק(?:ה|ו)\b|נפל(?:ה|ו)\b|קרס(?:ה|ו)\b|קפצ(?:ה|ו)\b|התרסק(?:ה|ו)\b|הידרדר(?:ה|ו)\b)")
QUAL_RX = re.compile(r"מסחר(?: ה)?מוקדם|פרה-?מרקט|פרמרקט|premarket|pre-market|מסחר(?: ה)?מאוחר|אפטר|אחרי (?:ה)?סגירה|לפני (?:ה)?פתיחה|בחוזים|חוזים|אתמול|שלשום|"
                     r"ביום (?:שני|שלישי|רביעי|חמישי|שישי|ראשון)|בסשן|בסגירה|בסיום המסחר|בשבוע|\d{1,2}\.\d{1,2}|"
                     # תקופה ולא תנועה של היום: תשואה שנתית/חודשית/מתחילת השנה (כך נפסלו בטעות פסקאות בנקי אסיה, 16.12)
                     r"בשנה|לשנה|שנה אחורה|בשנה האחרונה|השנה|מתחילת השנה|ב-?12 החודשים|בחודש|בחודשים|בשבועות|ב-?52 השבועות|בתשואה|בטווח של|מאז|"
                     # סשן שנסגר: "השוק ננעל בזינוק..." (18.12: התדריך נפל על משפט שכבר מציין את הנעילה)
                     r"ננעל(?:ה|ו)?|נסגר(?:ה|ו)?|בנעילה|בסיום|בסוף המסחר|בסוף היום|הסשן האחרון|יום המסחר האחרון|"
                     # 23.12: "Stock Market Midday" — "במסחר האמצעי" מציין סשן מוגדר
                     r"מסחר(?: ה)?אמצעי|באמצע (?:ה)?מסחר|באמצע היום|אמצע יום המסחר")
STOCK_RX = re.compile(r"\b[A-Z]{2,5}\b|מניית|מניות|וול[ -]סטריט|נאסד|S&P|ענקיות|חברות הטכנולוגיה")
# ראשי תיבות שאינם מניה אמריקאית: מדדים, מדדי שוק זרים, מונחים פיננסיים ובנקים זרים (כך "מדד הפחד VIX ירד" הפיל את התדריך, 17.12)
NOT_STOCK = set("VIX VXN MOVE ROE ROA EPS CEO CFO CTO ETF IPO GDP CPI PPI PCE FOMC FED ECB BOJ BOE BOI PBOC IMF OECD BIS AI USD EUR GBP JPY ILS NIS KRW "
                 "TWD HKD CNY INR PLN OAS HY IG YTD ESG NAV TTM DCF PEG CET API ICBC CCB SBI HDFC LIC KB PKO PZU BNP HSBC CTBC SPX NDX "
                 "COMP DJI RUT SOX TWII KOSPI NIFTY SSE HSI DAX CAC FTSE STOXX TA".split())


# 23.12: "מניות מדד FTSE 100 בלונדון זינקו" נפסל כתנועת מניה אמריקאית — משפט על שוק זר (בלי מניה מהתיק) לא נבדק
FOREIGN_RX = re.compile(r"לונדון|בריטני|אירופ|גרמני|צרפת|פריז|פרנקפורט|FTSE|DAX|CAC|STOXX|טוקיו|יפן|ניקיי|Nikkei|סיאול|קוריאה|קוספי|KOSPI|"
                        r"הונג[ -]?קונג|האנג סנג|שנגחאי|סין|טייוואן|הודו|סעודי|תדאול|Tadawul|מפרץ|דובאי|אבו דאבי|קטאר|אוסטרלי|קנדה|טורונטו|ברזיל|מקסיקו|תל[ -]אביב|ת״א")


# 28.12: "נושאים נוספים שעלו הם..." — "עלו" במובן "הועלו/צצו", לא תנועת מחיר
TOPIC_RX = re.compile(r"(?:נושא(?:ים)?|שאל(?:ה|ות)|סוגי(?:ה|ות)|טענ(?:ה|ות)|חשש(?:ות)?|דיווח(?:ים)?|שמות|הצע(?:ה|ות)|רעיונות|תהיות|ספקות)(?:\s+\S+){0,2}\s+ש?עלו\b|"
                      r"ש?על(?:ו|ה|תה)\s+(?:לדיון|לכותרות|על הפרק|בדיון|לסדר היום|בשיחה|בשיחות|בכנס|לראשונה בדיון)")


US_MKT = re.compile(r"וול[ -]סטריט|נאסד|S&P|ענקיות הטכנולוגיה|חברות הטכנולוגיה האמריקאיות|דאו ג׳ונס|הדאו")


def _names_stock(sen, names, strict=False):
    if any(n and n in sen for n in names):
        return True
    if strict:  # 24.12: בחדשות החמות — רק מניה מהתיק או השוק האמריקאי עצמו ("מניית ניסאן זינקה" נפסלה כאילו היא אמריקאית)
        return bool(US_MKT.search(sen))
    for m in STOCK_RX.finditer(sen):
        tok = m.group(0)
        if not (tok.isascii() and tok.isalpha() and tok.isupper()) or tok not in NOT_STOCK:
            return True
    return False


def text_facts(now):
    """בלוק עובדות למודל: מצב המסחר בארה״ב ובישראל וסשן הסגירה האחרון (dd.mm)."""
    f = facts(now)
    return {"us_session": f["us_session"], "us_last_close_date": f["us_last_close_date"],
            "il_session": f["il_session"], "il_last_close_date": f["il_last_close_date"],
            "us_quoted_moves_basis": {"premarket": "מסחר מוקדם", "afterhours": "מסחר מאוחר", "open": "מסחר רגיל (תוך-יומי)",
                                      "closed": "הסשן האחרון שנסגר"}[f["us_session"]]}


def check_text(text, now, names=(), strict=False):
    """תנועה בלשון עבר במניה אמריקאית 'היום' בלי ציון סשן, כשהמסחר הרגיל טרם נפתח — רשימת שגיאות (ריקה = תקין)."""
    s = session(now, "us")
    # לפני פתיחה רק ביום מסחר: בסוף שבוע ובחג אין "היום" שטרם נפתח, והתנועה האחרונה היא של הסשן שנסגר
    pre_open = s["state"] == "premarket" or (s.get("trading", True) and s["state"] == "closed" and s["last_completed"] < s["today"]
                                            and s["local"].time() < _hm(_spec("us")["open"]))
    if not pre_open:
        return []
    errs = []
    for para in re.split(r"\n+|</p>|<br\s*/?>", str(text or "")):
        ctx = False  # משפט שמציין את הסשן ("השוק ננעל אתמול...") חל גם על המשפטים שאחריו באותה פסקה
        for sen in re.split(r"(?<=[.!?])\s+", para):
            if QUAL_RX.search(sen):
                ctx = True
            elif MOVE_RX.search(TOPIC_RX.sub(" ", sen)) and _names_stock(sen, names, strict) and not ctx and not (FOREIGN_RX.search(sen) and not any(n and n in sen for n in names)):
                errs.append("תנועת מניה אמריקאית בלי ציון \"במסחר המוקדם\" או הסשן (המסחר הרגיל טרם נפתח): " + sen.strip()[:60])
    return errs[:3]
