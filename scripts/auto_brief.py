#!/usr/bin/env python3
"""תדריך יומי אוטומטי: נתונים מ-data/ -> תדריך בעברית (brief + MARKET_NOTE + statusNote).

הזרימה:
1. בונה "חבילת עובדות" מ-data/ בלבד (מחירים, מדדים, יעדים, דוחות, חדשות מהאתרים המותרים).
2. אם יש ANTHROPIC_API_KEY: מבקש ממודל קטן לנסח כותרת, נקודות ו"מילה על השוק", רק מתוך העובדות.
3. בודק בקוד (validate): כל מספר בטקסט קיים בעובדות, יש מקור בכל נקודה, אין ביטויים אסורים, האורך סביר.
   אם הבדיקה נכשלת: ניסיון תיקון אחד; אם גם הוא נכשל, או שאין מפתח, נוצר תדריך מתבנית (בלי מודל).
4. טבלת המחירים בתדריך תמיד מחושבת בקוד מהנתונים (לא מהמודל).

מצבים:
  --mode draft  (ברירת מחדל): כותב רק data/brief_draft.json. האתר לא משתנה.
  --mode live:  כותב גם content/site/brief.json ו-content/site/meta.json (MARKET_NOTE, statusNote, updated).
"""
import argparse
import datetime as dt
import html
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import api_credit  # noqa: E402
IL = ZoneInfo("Asia/Jerusalem")
DAYS = ["שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון"]
IDX_HE = {
    "SPX": "אס-אנד-פי 500", "NDX": "נאסד״ק 100", "COMP": "נאסד״ק", "DJI": "דאו", "RUT": "ראסל 2000",
    "SOX": "מדד השבבים", "VIX": "מדד הפחד", "TA35": "ת״א 35", "N225": "ניקיי", "KOSPI": "קוספי",
    "TWII": "טייווקס", "STOXX50": "יורו סטוקס 50", "DAX": "דאקס", "FTSE": "פוטסי",
    "CAC": "קאק 40", "WIG20": "WIG20 פולין", "SSE": "שנגחאי", "HSI": "האנג סנג", "NIFTY": "ניפטי 50", "TA125": "ת״א 125",
    "TA90": "ת״א 90", "TABANKS": "ת״א בנקים 5", "TAINS": "ת״א ביטוח",
    "TATECH": "ת״א טק-עילית", "TAFIN": "ת״א פיננסים", "TAREAL": "ת״א נדל״ן 15", "TADEF": "ת״א ביטחוניות", "TABIO": "ת״א ביומד",
    "TACLEAN": "ת״א קלינטק", "TACONS": "ת״א בנייה", "TASME": "ת״א SME60", "TELBOND20": "תל בונד 20", "ALLBOND": "כל-בונד כללי",
}
FORBIDDEN = [
    "מומלץ לקנות", "מומלץ למכור", "כדאי לקנות", "כדאי למכור", "המלצתנו", "אנו ממליצים", "אני ממליץ",
    "קנו את", "מכרו את", "בטוח יעלה", "בטוח ירד", "כמודל שפה", "as an ai", "i cannot", "lorem",
    # הערות של המודל על הנתונים עצמם — אסור באתר ציבורי
    "שברשותי", "שנמסרו לי", "שנמסר לי", "שסופקו לי", "שסופק לי", "בנתונים שבידי", "אין בידי", "העובדות שקיבלתי",
    "לפי הנתונים שקיבלתי", "אינו מופיע בנתונים", "לא נכלל בנתונים",
]


def load(name):
    p = ROOT / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def pct(a, b):
    try:
        return (a / b - 1) * 100 if a and b else None
    except Exception:
        return None


def f2(x):
    return f"{x:,.2f}"


def sp(x):
    return f"{x:+.2f}%"


def ddmm(s):  # '27.11.2026' -> '27.11'
    return ".".join(str(s).split(".")[:2]) if s else ""


# ---------------------------------------------------------------- פס המדדים בראש האתר
BAR_IDX = [("SPX", "אס-אנד-פי 500"), ("COMP", "נאסד״ק"), ("DJI", "דאו"), ("SOX", "מדד השבבים"), ("VIX", "מדד הפחד"),
           ("N225", "ניקיי"), ("KOSPI", "קוספי"), ("TA35", "ת״א 35")]


def status_bar(old_bar, today):
    """meta.charts.bar מתוך data/ בלבד (היה נכתב ביד ונתקע). רשומה שאין לה נתון — לא מוצגת."""
    idx = load("data/indices.json").get("items", {})
    rates = load("data/rates.json")
    bar = []
    for k, name in BAR_IDX:
        px = (idx.get(k) or {}).get("px") or {}
        if isinstance(px.get("last"), (int, float)):
            d1 = px.get("d1")
            bar.append([name, f2(px["last"]), sp(d1) if isinstance(d1, (int, float)) else ddmm(idx[k].get("date"))])
        if k == "VIX":
            y = (rates.get("us_live") or {}).get("UST10Y") or {}
            if isinstance(y.get("v"), (int, float)):
                ch = y.get("chg_d_bp")
                bar.append(["אג״ח 10 שנים", f"{y['v']:.2f}%", f"{ch:+d} נ״ב" if isinstance(ch, int) else ddmm(y.get("date"))])
    fed = ((rates.get("fred") or {}).get("fedfunds_upper") or {}).get("v")
    if isinstance(fed, (int, float)):
        third = ""
        for r in old_bar or []:  # מועד ההחלטה הבאה — נשמר מהפס הקודם כל עוד לא עבר
            m = re.search(r"(\d{1,2})\.(\d{1,2})", str(r[2]) if len(r) > 2 else "") if r and r[0] == "ריבית הפד" else None
            if m and (int(m.group(2)), int(m.group(1))) >= (today.month, today.day):
                third = r[2]
        bar.append(["ריבית הפד", f"{fed - 0.25:.2f}–{fed:.2f}%", third])
    return bar


# ---------------------------------------------------------------- עובדות
def build_facts(now):
    stocks = load("data/stocks.json").get("tickers", {})
    idx = load("data/indices.json").get("items", {})
    fx = load("data/fx.json").get("items", {})
    rates = load("data/rates.json")
    research = load("data/research.json").get("tickers", {})
    hot = load("data/hotnews.json").get("days", [])
    meta = load("content/site/meta.json")
    portfolio = meta.get("portfolio") or list(stocks)

    us_open = market_open_us(now)
    F = {"today": now.strftime("%d.%m.%Y"), "weekday": DAYS[now.weekday()],
         "session": "morning" if now.hour < 15 else "closing",
         "us_market_open_now": us_open}

    F["indices"] = []
    for k, v in idx.items():
        px = v.get("px", {})
        if not px.get("last"):
            continue
        F["indices"].append({
            "id": k, "name": IDX_HE.get(k, k), "last": f2(px["last"]),
            "d1": sp(px.get("d1") or 0), "week": sp(pct(px["last"], px.get("w")) or 0),
            "ytd": sp(pct(px["last"], px.get("ytd")) or 0), "date": ddmm(v.get("date")),
        })

    F["stocks"] = []
    for t in portfolio:
        s = stocks.get(t)
        if not s or not s.get("px", {}).get("last"):
            continue
        px = s["px"]
        cur = "$"  # 000660 נאסף מ-SKHY בנאסד״ק, בדולרים
        hi = (s.get("w52") or [None, None])[1]
        r = research.get(t, {})
        tg = (r.get("targets") or {}).get("mean")
        e = r.get("earnings") or {}
        row = {
            "ticker": t, "price": f"₩{px['last']:,.0f}" if cur == "₩" else f"{f2(px['last'])}$",
            "d1": sp(px.get("d1") or 0), "week": sp(pct(px["last"], px.get("w")) or 0),
            "date": ddmm(s.get("pxDate")), "from_52w_high": sp(pct(px["last"], hi) or 0),
        }
        v = r.get("val") or {}
        if v.get("pe"):
            row["pe"] = f"{v['pe']:.1f}"
        if v.get("fpe"):
            row["forward_pe"] = f"{v['fpe']:.1f}"
        if (r.get("quant") or {}).get("grade"):
            row["quant_grade"] = r["quant"]["grade"]
        if tg:
            row["target_mean"] = f"{tg:,.0f}" if cur == "₩" else f2(tg)
            row["upside_to_target"] = sp(pct(tg, px["last"]) or 0)
        if e.get("next"):
            row["next_earnings"] = e["next"]
        if e.get("history"):
            h = e["history"][0]
            row["last_earnings"] = {"date": h[0], "eps_est": h[1], "eps_rep": h[2], "surprise_pct": h[3]}
        F["stocks"].append(row)

    def d1v(r):
        return float(r["d1"].rstrip("%"))
    srt = sorted(F["stocks"], key=d1v)
    F["top_gainers"] = [r["ticker"] for r in srt[::-1][:4]]
    F["top_losers"] = [r["ticker"] for r in srt[:4]]

    # דוחות קרובים (7 ימים) ודוחות שפורסמו לאחרונה (4 ימים)
    up, rec = [], []
    for r in F["stocks"]:
        try:
            if r.get("next_earnings"):
                d = dt.datetime.strptime(r["next_earnings"], "%d.%m.%Y").date()
                if 0 <= (d - now.date()).days <= 7:
                    up.append({"ticker": r["ticker"], "date": r["next_earnings"]})
            le = r.get("last_earnings")
            if le:
                d = dt.datetime.strptime(le["date"], "%d.%m.%Y").date()
                if 0 <= (now.date() - d).days <= 4:
                    rec.append({"ticker": r["ticker"], **le})
        except ValueError:
            pass
    F["earnings_next_7d"] = up
    F["earnings_recent"] = rec

    usd = fx.get("USDILS", {}).get("px", {})
    if usd.get("last"):
        F["usd_ils"] = {"last": f"{usd['last']:.2f}", "d1": sp(usd.get("d1") or 0)}
    # תשואת 10 שנים: סגירת השוק (יאהו) — כמו הפס העליון. העקום של האוצר/FRED מתפרסם ביום-יומיים איחור
    # (02.12.2026: "מילה על השוק" כתבה 4.93% מ-30.11, בזמן שהפס העליון הראה 5.07%)
    live10 = (rates.get("us_live") or {}).get("UST10Y") or {}
    if isinstance(live10.get("v"), (int, float)):
        F["us10y"] = {"yield": f"{live10['v']:.2f}%", "week_bp": live10.get("chg_w_bp"), "date": ddmm(live10.get("date"))}
    else:
        try:
            ten = [c for c in rates["us"]["curve"] if c["col"] == "10 Yr"][0]
            F["us10y"] = {"yield": f"{ten['y']:.2f}%", "week_bp": ten.get("w_bp"), "date": ddmm(rates["us"]["date"])}
        except Exception:
            pass

    # חדשות: היומיים האחרונים מהאתרים המותרים, ועוד חדשות לפי מניה
    news = []
    for d in hot[:2]:
        for it in d.get("items", [])[:10]:
            news.append({"date": ddmm(d.get("date")), "title": it.get("title"),
                         "title_en": it.get("title"), "source": it.get("src"), "link": it.get("link")})
    F["news"] = news
    tn = []
    cutoff = now.date() - dt.timedelta(days=2)
    for t, r in research.items():
        for n in (r.get("news") or [])[:2]:
            try:
                if dt.datetime.strptime(n[0], "%d.%m.%Y").date() >= cutoff:
                    tn.append({"ticker": t, "date": ddmm(n[0]), "title": n[2], "source": n[3]})
            except (ValueError, IndexError):
                pass
    F["ticker_news"] = tn[:30]
    al = load("data/alerts.json").get("items", [])
    F["alerts"] = [a["text"] for a in al if a.get("date", "")[:10] in (F["today"], (now - dt.timedelta(days=1)).strftime("%d.%m.%Y"))][:12]
    return F


# ---------------------------------------------------------------- מודל
PROMPT = """אתה עורך תדריך שוק יומי בעברית לאתר מחקר מניות פרטי. התאריך היום: {today} (יום {weekday}); סוג התדריך: {session_he}.
להלן חבילת העובדות (JSON). זה המקור היחיד שמותר להשתמש בו.

<facts>
{facts}
</facts>

כללים מחייבים:
1. כל מספר שאתה כותב (מחיר, אחוז, תאריך, סכום) חייב להופיע בעובדות בדיוק כפי שהוא כתוב שם. אל תעגל, אל תחשב ואל תמציא מספרים.
2. אל תוסיף עובדות, אירועים או הסברים שאינם בעובדות, גם אם אתה "יודע" אותם. אם אין מידע — אל תכתוב.
3. בכל נקודה ציין בסוגריים את המקור: לחדשות — שם האתר (שדה source); למחירים ומדדים — (נתוני שוק).
4. אם us_market_open_now הוא true — המסחר בוול סטריט עדיין פתוח: המחירים של ארה״ב הם תוך-יומיים; כתוב "במסחר" ולא "נסגר", ואל תכתוב שהשבוע הסתיים. אם הוא false — הבורסה בארה״ב סגורה עכשיו והמחירים הם של הסגירה האחרונה: אל תכתוב "במסחר", "תוך-יומי" או "המסחר נמשך". בלי המלצות קנייה/מכירה ובלי תחזיות. ניסוח עיתונאי, ענייני, בעברית תקינה. שמות חברות בעברית כשמקובל (מיקרוסופט, אנבידיה...).
5. כשכל העובדות בנקודה מאותו מקור — ציין אותו פעם אחת בסוף הנקודה. הכותרת: משפט או שניים עם המהלכים העיקריים. 4–7 נקודות: סגירה/מדדים, המניות הבולטות בתיק, דוחות (קרובים או שפורסמו) אם יש, ההתראות (שדה alerts — שדרוגים/הורדות, דיווחים ל-SEC, קניות בעלי עניין, שינויי תחזיות) אם יש, ו-2–4 נקודות חדשות מהותיות לתיק. מקור להתראות: (יאהו פייננס) או (SEC).
6. "market_note": פסקה של 2–4 משפטים — מה חשוב היום לתיק.

בקיצורים עבריים השתמש בגרשיים ״ (מנכ״ל, ארה״ב) ולא במירכאות ".
החזר JSON בלבד, בלי טקסט נוסף, במבנה:
{{"headline": "...", "points": [["כותרת נקודה", "טקסט"], ...], "market_note": "..."}}"""


class CreditExhausted(RuntimeError):
    """נגמרו הקרדיטים ב-API (400 "credit balance is too low") — אין טעם בניסיון חוזר ואין טעם להמשיך לקרוא."""


_CREDIT = {"out": False, "msg": "", "checked": False}  # דגל לכל התהליך: אחרי הכשל הראשון הקריאות הבאות נכשלות מיד


def _http(path, key, payload=None, raw=False):
    """בקשה ל-API של Anthropic (POST כשיש payload, אחרת GET). שגיאת קרדיט → CreditExhausted (גם לקריאות Batch)."""
    req = urllib.request.Request("https://api.anthropic.com" + path, data=None if payload is None else json.dumps(payload).encode(), headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            body = r.read()
            return body if raw else json.loads(body)
    except urllib.error.HTTPError as e:  # שומרים את גוף השגיאה — בלעדיו אי אפשר לדעת מה נכשל
        body = e.read().decode("utf-8", "replace")
        if e.code == 400 and api_credit.NEEDLE in body.lower():
            _CREDIT.update(out=True, msg=body[:300])
            api_credit.mark_out(body[:300])
            raise CreditExhausted(f"API 400: {body[:400]}") from None
        raise RuntimeError(f"API {e.code}: {body[:400]}") from None


def _post(payload, key):
    return _http("/v1/messages", key, payload)


# ---- מטמון פרומפטים: הוראות קבועות כבלוק פותח עם cache_control, הנתונים המשתנים אחריו. הטקסט המשורשר זהה בייט-בייט לפרומפט המקורי.
CACHE_MIN_CHARS = 200  # מתחת לזה אין טעם לסמן (ה-API ממילא מתעלם מתחת למינימום הטוקנים של המודל)
USAGE = {"calls": 0, "batch_hits": 0, "input_tokens": 0, "output_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}


def static_prefix(template):
    """החלק של תבנית .format() שלפני המשתנה הראשון (כפי שהוא יופיע בפרומפט המעוצב)."""
    i = 0
    while i < len(template):
        if template.startswith("{{", i):
            i += 2
        elif template[i] == "{":
            break
        else:
            i += 1
    return template[:i].replace("{{", "{").replace("}}", "}")


def user_content(prompt, template=None):
    """תוכן הודעת המשתמש: מחרוזת רגילה, או שני בלוקים (הקבוע עם cache_control + המשתנה) כשיש תבנית וקידומת קבועה."""
    if not template or not _cache_on():
        return prompt
    pre = static_prefix(template)
    if len(pre) < CACHE_MIN_CHARS or not prompt.startswith(pre) or len(pre) >= len(prompt):
        return prompt
    return [{"type": "text", "text": pre, "cache_control": {"type": "ephemeral"}}, {"type": "text", "text": prompt[len(pre):]}]


def _cache_on():
    try:
        import ai_schedule
        return bool(ai_schedule.config().get("prompt_cache", True))
    except Exception:  # noqa: BLE001
        return True


def _note_usage(res, batch=False):
    u = res.get("usage") or {}
    USAGE["calls"] += 1
    USAGE["batch_hits"] += 1 if batch else 0
    for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"):
        USAGE[k] += int(u.get(k) or 0)


def signed(v, d=2):
    """שינוי באחוזים כמחרוזת עם סימן מפורש — כדי שהמודל לא יטעה בכיוון."""
    return None if v is None else f"{v:+.{d}f}%"


def market_open_us(now):
    return now.weekday() < 5 and (now.hour, now.minute) >= (16, 30) and now.hour < 23


def ask(payload, key):
    """קריאה למודל בלי "חשיבה" (לא נחוצה לניסוח, ואוכלת את תקציב הפלט). אם המודל לא מקבל פרמטר — ניסיון חוזר בלעדיו."""
    import ai_batch  # רק כשנקרא: ai_batch מייבא מכאן
    if ai_batch.planning():  # שלב תכנון של Batch: רושמים את הבקשה ולא קוראים ל-API
        ai_batch.plan(payload)
        raise ai_batch.BatchPlanned("planned")
    hit = ai_batch.lookup(payload)  # תוצאה מוכנה מ-Batch של הלילה (אותו פרומפט בדיוק); הבדיקות אצל הקורא כרגיל
    if hit is not None:
        _note_usage(hit, batch=True)
        return hit
    if _CREDIT["out"]:
        raise CreditExhausted("API 400: " + _CREDIT["msg"])
    payload = dict(payload, thinking={"type": "disabled"})
    for _ in range(3):
        try:
            res = _post(payload, key)
            _note_success()
            _note_usage(res)
            return res
        except CreditExhausted:
            raise  # בלי ניסיון חוזר (לא בלי thinking ולא המתנה)
        except RuntimeError as e:
            msg = str(e)
            if "API 400" not in msg:
                raise
            dropped = [k for k in ("thinking", "temperature") if k in payload and k in msg]
            dropped = dropped or [k for k in ("thinking", "temperature") if k in payload][:1]
            if not dropped:
                raise
            for k in dropped:
                payload.pop(k)
            print(f"retry without {dropped} after: {msg[:200]}", file=sys.stderr)
    res = _post(payload, key)
    _note_success()
    _note_usage(res)
    return res


def _note_success():
    if not _CREDIT["checked"]:
        _CREDIT["checked"] = True
        api_credit.mark_ok()


def parse_json(text):
    """JSON מתוך תשובת המודל; מתקן מירכאות בקיצורים עבריים (מנכ"ל → מנכ״ל) ששוברות את הפורמט."""
    m = re.search(r"[\[{][\s\S]*[\]}]", text)
    if not m:
        raise ValueError("no JSON in model output")
    s = m.group(0)
    for cand in (s, re.sub(r'(?<=[\u0590-\u05FF])"(?=[\u0590-\u05FF])', "״", s)):
        try:
            return json.loads(cand)
        except json.JSONDecodeError:
            pass
    # 03.12.2026: המודל החזיר אובייקט בכל שורה, או JSON ואחריו הערה ("Extra data") — לוקחים את ה-JSON עצמו
    s = re.sub(r'(?<=[\u0590-\u05FF])"(?=[\u0590-\u05FF])', "״", s)
    dec, out, i = json.JSONDecoder(), [], 0
    while True:
        while i < len(s) and s[i] in " \t\r\n,":
            i += 1
        if i >= len(s) or s[i] not in "[{":
            break
        try:
            val, i = dec.raw_decode(s, i)
        except json.JSONDecodeError:
            break
        out.append(val)
    if not out:
        raise ValueError("no valid JSON in model output")
    if len(out) == 1 or not all(isinstance(v, dict) for v in out):
        return out[0]
    return out  # אובייקט בכל שורה — רשימה


def call_model(prompt, key, model, template=None):
    res = ask({"model": model, "max_tokens": 16000,
               "messages": [{"role": "user", "content": user_content(prompt, template)}]}, key)
    text = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
    return parse_json(text), res.get("usage", {})


# ---------------------------------------------------------------- בדיקה
NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def norm(n):
    n = n.replace(",", "")
    if "." in n:
        n = n.rstrip("0").rstrip(".")
    return n


def numbers_ok_set(text):
    """כל המספרים בטקסט העובדות + חלקי תאריכים + עיגולים שלהם (16.94 → 16.9, 17). מספר שלא קיים בכלל — עדיין לא עובר."""
    ok = set()
    for x in NUM.findall(text):
        n = norm(x)
        ok.add(n)
        ok.update(norm(p) for p in n.split("."))
        try:
            v = float(n)
            if "." in n:
                ok.add(norm(f"{round(v, 1)}"))
                ok.add(norm(f"{round(v)}"))
            if v >= 1000:  # 2,957,152 → 2.96 מיליון / 3 מיליון; 1,320,000,000 → 1.32 מיליארד
                for div in (1e3, 1e6, 1e9, 1e12):
                    if v >= div:
                        ok.add(norm(f"{round(v / div, 1)}")); ok.add(norm(f"{round(v / div, 2)}")); ok.add(norm(f"{round(v / div)}"))
        except ValueError:
            pass
    return ok


# תאריכים, שעות ושנים אינם "נתון" — לא נבדקים מול המקורות (02.12.2026: "ב-04.12" נקרא כמספר ופסל את הטקסט על הודו כל יום).
# תאריך = עם שנה (02.12.2026), או יום.חודש תקין אחרי מילת זמן (ב-04.12, עד 9.12, מאז 01.12). מספר אחר נבדק כרגיל.
_DATE_FULL = re.compile(r"(?<![\d.,])(?:0?[1-9]|[12]\d|3[01])[./](?:0?[1-9]|1[0-2])[./](?:19|20)?\d{2}(?![\d.,]?\d)")
_DATE_CTX = re.compile(r"(?:\b|(?<=[\s(]))(?:ב|מ|ל|עד|מאז|ביום|החל מ|נכון ל|תאריך|מיום)[-־]?\s?(?:0?[1-9]|[12]\d|3[01])[./](?:0?[1-9]|1[0-2])(?![\d.]?\d|%)")
_TIME = re.compile(r"(?<![\d.])(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)")
_YEAR = re.compile(r"(?<![\d.,])(?:19[5-9]\d|20[0-4]\d)(?![\d%]|[.,]\d)")


def strip_dates(text):
    """מוחק מהטקסט תאריכים, שעות ושנים לפני בדיקת המספרים."""
    for rx in (_DATE_FULL, _DATE_CTX, _TIME, _YEAR):
        text = rx.sub(" ", text)
    return text


SMALL_OK = {str(i) for i in range(13)} | {"500", "100", "35", "125", "50", "40", "20", "225", "2000", "30", "10"}  # מספור, שמות מדדים


def unknown_numbers(text, sources_text):
    """מספרים בטקסט שלא מופיעים במקורות (כולל עיגולים: 6.52 → 6.5, 7). תאריכים, שעות ושנים — מדולגים."""
    ok = numbers_ok_set(sources_text)
    plain, bad = strip_dates(text), []
    for m in NUM.finditer(plain):
        n = norm(m.group(0).rstrip(",."))
        money = re.match(r"\s?(%|\$|₪|₩|נ״ב|נקודות|מיליון|מיליארד|טריליון)", plain[m.end():]) or re.search(r"[$₪₩]\s?$", plain[:m.start()])
        if n in ok or (n in SMALL_OK and not money):  # מספר קטן מותר רק כספירה ("3 חברות"), לא כאחוז או סכום
            continue
        bad.append(m.group(0))
    return bad


def allowed_numbers(F):
    s = json.dumps(F, ensure_ascii=False)
    ok = numbers_ok_set(s)
    ok.update(str(i) for i in range(0, 13))  # מספור וכמויות קטנות
    ok.update({"500", "100", "35", "50", "2000", "10", "2026", "2027"})  # שמות מדדים ושנים
    return ok


UP = re.compile(r"(עלה|עלתה|עלו|זינק|זינקה|זינקו|טיפס|טיפסה|קפץ|קפצה|התחזק|התחזקה|הוסיף|הוסיפה|בעלייה)")
DOWN = re.compile(r"(ירד|ירדה|ירדו|צנח|צנחה|נפל|נפלה|איבד|איבדה|נסוג|נסוגה|נחלש|נחלשה|בירידה)")


def _change_signs(facts_json):
    """מספר → סימנים, רק לשינויים: ערכים תחת מפתחות של שינוי (change/d1/pct/week/surprise/chg) או מחרוזות עם +/− מפורש."""
    signs = {}

    def add(v, sg):
        n = norm(v)
        keys = {n}
        try:  # גם בעיגול: 16.94 → 16.9, 17
            f = float(n)
            keys |= {norm(f"{round(f, 1)}"), norm(f"{round(f)}")}
        except ValueError:
            pass
        for k in keys:
            signs.setdefault(k, set()).add(sg)

    def walk(o, key=""):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, str(k).lower())
        elif isinstance(o, list):
            for v in o:
                walk(v, key)
        elif isinstance(o, (int, float)) and not isinstance(o, bool):
            if any(w in key for w in ("change", "d1", "pct", "week", "surprise", "chg", "upside", "from_52w")) and o != 0:
                add(f"{abs(o)}", "+" if o > 0 else "-")
        elif isinstance(o, str):
            for m in re.finditer(r"([+\-−])(\d+(?:\.\d+)?)%", o):
                add(m.group(2), "-" if m.group(1) in "-−" else "+")
    try:
        walk(json.loads(facts_json))
    except Exception:  # noqa: BLE001
        for m in re.finditer(r"([+\-−])(\d+(?:\.\d+)?)%", facts_json):
            add(m.group(2), "-" if m.group(1) in "-−" else "+")
    return signs


def direction_errors(text, facts_json):
    """מספר שינוי (%) שבנתונים רק חיובי (או רק שלילי), ובטקסט ליד פועל בכיוון ההפוך — שגיאה.
    "ירד ל-3.1%" (רמה) לא נבדק; רק "ירד 0.81%" / "ירד ב-0.81%"."""
    signs = _change_signs(facts_json)
    errs = []
    for m in re.finditer(r"(\d+(?:\.\d+)?)%", text):
        sg = signs.get(norm(m.group(1)))
        if not sg or len(sg) != 1:
            continue
        ctx = text[max(0, m.start() - 22):m.start()]
        if re.search(r"(^|\s)ל-?\s*[+\-−]?$|לרמה של\s*$|עומד(ת)? על\s*$", ctx):
            continue  # רמה, לא שינוי
        up, down = UP.findall(ctx), DOWN.findall(ctx)
        if not up and not down:
            continue
        last_up = max((ctx.rfind(w) for w in up), default=-1)
        last_dn = max((ctx.rfind(w) for w in down), default=-1)
        said = "+" if last_up > last_dn else "-"
        if said not in sg:
            errs.append(f"כיוון שגוי: '{ctx.strip()[-15:]} {m.group(0)}' — בנתונים {'עלייה' if '+' in sg else 'ירידה'}")
    return errs


def validate(out, F):
    errs = []
    if not isinstance(out, dict) or not out.get("headline") or not isinstance(out.get("points"), list):
        return ["מבנה JSON שגוי"]
    pts = out["points"]
    if not 3 <= len(pts) <= 8:
        errs.append(f"מספר נקודות {len(pts)} (צריך 3–8)")
    if len(out["headline"]) > 400:
        errs.append("כותרת ארוכה מדי")
    ok = allowed_numbers(F)
    texts = [("כותרת", out["headline"]), ("מילה על השוק", out.get("market_note", ""))]
    for i, p in enumerate(pts):
        if not (isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) and x.strip() for x in p)):
            errs.append(f"נקודה {i+1} במבנה שגוי")
            continue
        texts.append((f"נקודה {i+1}", p[0] + " " + p[1]))
        if "(" not in p[1]:
            errs.append(f"נקודה {i+1} בלי מקור בסוגריים")
    for where, t in texts:
        bad = sorted({n for n in NUM.findall(t) if norm(n) not in ok})
        if bad:
            errs.append(f"{where}: מספרים שאינם בעובדות: {', '.join(bad)}")
        errs += [f"{where}: {e}" for e in direction_errors(t, json.dumps(F, ensure_ascii=False))]
        low = t.lower()
        for f in FORBIDDEN:
            if f in low:
                errs.append(f"{where}: ביטוי אסור '{f}'")
        if re.search(r"[A-Za-z]{25,}", t):
            errs.append(f"{where}: קטע ארוך באנגלית")
        if not F.get("us_market_open_now") and re.search(r"תוך[- ]יומי|המסחר נמשך|עדיין פתוח|במסחר בוול סטריט|במהלך המסחר היום", t):
            errs.append(f"{where}: מתאר מסחר פתוח בארה״ב, אבל הבורסה סגורה עכשיו — המחירים הם של הסגירה האחרונה")
    if not (60 <= len(out.get("market_note", "")) <= 1200):
        errs.append("אורך 'מילה על השוק' לא סביר")
    return errs


# ---------------------------------------------------------------- תבנית (בלי מודל)
def template(F):
    I = {i["id"]: i for i in F["indices"]}
    us = [I[k] for k in ("SPX", "COMP", "DJI", "SOX") if k in I]
    asia = [I[k] for k in ("KOSPI", "TWII", "N225", "TA35") if k in I]
    S = {r["ticker"]: r for r in F["stocks"]}
    head = f"{F['weekday']} {ddmm(F['today'])} — " + ", ".join(f"{i['name']} {i['d1']}" for i in us[:3])
    if asia:
        head += "; " + ", ".join(f"{i['name']} {i['d1']}" for i in asia[:2])
    head += "."
    pts = []
    if us:
        pts.append([f"הסגירה בארה״ב — {us[0]['date']}",
                    "; ".join(f"{i['name']} {i['last']} ({i['d1']}, בשבוע {i['week']})" for i in us) + " (נתוני שוק)."])
    if asia:
        pts.append(["אסיה וישראל", "; ".join(f"{i['name']} {i['last']} ({i['d1']}, {i['date']})" for i in asia) + " (נתוני שוק)."])
    g = [S[t] for t in F["top_gainers"]]
    l = [S[t] for t in F["top_losers"]]
    l = [r for r in l if r["d1"].startswith("-")]
    txt = "החזקות: " + ", ".join(f"{r['ticker']} {r['d1']}" for r in g)
    txt += (". החלשות: " + ", ".join(f"{r['ticker']} {r['d1']}" for r in l)) if l else ". אין מניות בירידה"
    pts.append(["הבולטות בתיק", txt + " (נתוני שוק)."])
    if F["earnings_recent"]:
        pts.append(["דוחות שפורסמו", "; ".join(
            f"{e['ticker']} ({e['date']}): רווח למניה {e['eps_rep']} מול צפי {e['eps_est']}" for e in F["earnings_recent"])
            + " (יאהו פייננס)."])
    if F["earnings_next_7d"]:
        pts.append(["דוחות בשבוע הקרוב", ", ".join(f"{e['ticker']} — {ddmm(e['date'])}" for e in F["earnings_next_7d"])
                    + " (יאהו פייננס)."])
    for n in F["news"][:3]:
        pts.append([f"חדשות — {n['source']}", f"{n['title']} ({n['source']}, {n['date']})."])
    note = (f"נכון ל-{F['today']}: " + ", ".join(f"{i['name']} {i['d1']}" for i in us[:2])
            + ". המניות הבולטות בתיק: " + ", ".join(f"{r['ticker']} {r['d1']}" for r in g[:2])
            + (("; בצד השני " + ", ".join(f"{r['ticker']} {r['d1']}" for r in l[:2])) if l else "") + ".")
    if F["earnings_next_7d"]:
        note += " השבוע מתפרסמים דוחות של " + ", ".join(e["ticker"] for e in F["earnings_next_7d"]) + "."
    return {"headline": head, "points": pts[:8], "market_note": note}


# ---------------------------------------------------------------- טבלת מחירים
def prices_table(old_rows, F):
    S = {r["ticker"]: r for r in F["stocks"]}
    rows = []
    for old in old_rows:
        t = old[0]
        r = S.get(t)
        if not r:
            rows.append(old)
            continue
        new = list(old)
        new[1] = f"{r['price']} ({r['d1']})"
        new[2] = r["date"] + (" (תעודת מניה אמריקאית)" if t in ("TSM", "000660") else "")
        new[3] = r.get("pe", "—")
        new[4] = r.get("forward_pe", "—")
        if r.get("target_mean"):
            new[5] = f"{r['target_mean']}$" + " (קונצנזוס יאהו)"
        new[6] = f"{float(r['from_52w_high'].rstrip('%')):.1f}%"
        rows.append(new)
    return rows


# ---------------------------------------------------------------- ראשי
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", type=str.lower, choices=["draft", "live"], default="draft")
    ap.add_argument("--model", default=os.environ.get("BRIEF_MODEL") or "claude-haiku-5-5")
    ap.add_argument("--fake-output", help="לבדיקה: קובץ JSON במקום קריאה למודל")
    a = ap.parse_args()

    now = dt.datetime.now(IL)
    from ai_schedule import run_allowed
    if not run_allowed("brief", now) and not a.fake_output:  # תדירות המודל (config/ai_schedule.json): בריצת ערב התדריך הקיים נשאר — בלי מודל ובלי דריסה בתבנית
        print("brief: לא ריצת מודל (ערב) — התדריך הקיים נשאר")
        return 0
    F = build_facts(now)
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    log = {"generated": now.isoformat(timespec="minutes"), "model": a.model, "attempts": []}
    out = None
    if key or a.fake_output:
        prompt = PROMPT.format(today=F["today"], weekday=F["weekday"],
                               session_he="בוקר" if F["session"] == "morning" else "סגירה",
                               facts=json.dumps(F, ensure_ascii=False, indent=0))
        for attempt in range(2):
            try:
                if a.fake_output:
                    cand, usage = json.loads(pathlib.Path(a.fake_output).read_text(encoding="utf-8")), {}
                else:
                    cand, usage = call_model(prompt, key, a.model)
                errs = validate(cand, F)
                log["attempts"].append({"errors": errs, "usage": usage})
                if not errs:
                    out = cand
                    break
                prompt += ("\n\nהטיוטה הקודמת נפסלה בבדיקה האוטומטית מהסיבות הבאות. תקן והחזר JSON מלא:\n- "
                           + "\n- ".join(errs) + "\n\nהטיוטה:\n" + json.dumps(cand, ensure_ascii=False))
            except Exception as e:  # רשת, מפתח, JSON
                log["attempts"].append({"errors": [f"{type(e).__name__}: {e}"]})
                if "API 4" in str(e):
                    break
    else:
        log["attempts"].append({"errors": ["אין ANTHROPIC_API_KEY — תבנית"]})
    log["source"] = "model" if out else "template"
    if not out:
        out = template(F)
        log["template_errors"] = validate(out, F)

    old = load("content/site/brief.json")
    brief = {"date": F["today"], "headline": out["headline"], "points": out["points"],
             "prices": prices_table(old.get("prices", []), F), "auto": log["source"]}
    I = {i["id"]: i for i in F["indices"]}
    status = " · ".join(x for x in [
        f"מדדי ארה״ב: סגירה {I['SPX']['date']}" if "SPX" in I else "",
        f"אסיה: {I['KOSPI']['date']}" if "KOSPI" in I else "",
        f"חדשות: {F['news'][0]['date']}" if F["news"] else ""] if x)
    note = f"<p><b>מילה על השוק — {F['today']}.</b> {html.escape(out['market_note'])}</p>"

    draft = {"log": log, "brief": brief, "MARKET_NOTE": note, "statusNote": status}
    (ROOT / "data/brief_draft.json").write_text(json.dumps(draft, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"source": log["source"], "attempts": log["attempts"]}, ensure_ascii=False))

    if a.mode == "live" and _CREDIT["out"]:
        print("live: נגמרו הקרדיטים — התדריך הקודם נשאר")
    elif a.mode == "live":
        (ROOT / "content/site/brief.json").write_text(json.dumps(brief, ensure_ascii=False, indent=1), encoding="utf-8")
        meta = load("content/site/meta.json")
        meta.update({"MARKET_NOTE": note, "statusNote": status, "updated": F["today"]})
        bar = status_bar((meta.get("charts") or {}).get("bar"), now.date())
        if len(bar) >= 5:
            meta.setdefault("charts", {})["bar"] = bar
        (ROOT / "content/site/meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        print("live: content/site/brief.json + meta.json עודכנו")


if __name__ == "__main__":
    sys.exit(main())
