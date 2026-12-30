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
import ai_budget  # noqa: E402
import garble  # noqa: E402
import market_session  # noqa: E402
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
         "us_market_open_now": us_open,
         "market_session": market_session.text_facts(now)}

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
        cur = "$"  # SKHY נסחרת בנאסד״ק, בדולרים
        hi = (s.get("w52") or [None, None])[1]
        r = research.get(t, {})
        tg = (r.get("targets") or {}).get("mean")
        e = r.get("earnings") or {}
        row = {
            "ticker": t, "price": f"₩{px['last']:,.0f}" if cur == "₩" else f"{f2(px['last'])}$",
            "d1": sp(px.get("d1") or 0), "week": sp(pct(px["last"], px.get("w")) or 0),
            "date": ddmm(s.get("pxDate")), "from_52w_high": sp(pct(px["last"], hi) or 0),
        }
        if s.get("intraday"):  # נר של יום מסחר שטרם נסגר: מחיר בזמן המסחר, לא סגירה — המחיר וכל השינויים למעלה הם של הסגירה האחרונה
            it = s["intraday"]
            row["intraday"] = {"price": f"{f2(it['p'])}$", "time": it.get("t"), "date": ddmm(it.get("d")), "note": "מחיר בזמן המסחר — אינו סגירה"}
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
4. אל תכתוב אם הבורסה סגורה או פתוחה עכשיו ("השוק סגור ליום שני", "בישראל המסחר סגור") — כתוב על המהלכים עצמם. אל תשתמש במונחים פנימיים של האתר ("התראות מערכת", "כלל היציאה"); לנקודת ההתראות קרא "אותות ועדכוני אנליסטים".
4א. אם us_market_open_now הוא true — המסחר בוול סטריט עדיין פתוח: המחירים של ארה״ב הם תוך-יומיים; כתוב "במסחר" ולא "נסגר", ואל תכתוב שהשבוע הסתיים. אם הוא false — הבורסה בארה״ב סגורה עכשיו והמחירים הם של הסגירה האחרונה: אל תכתוב "במסחר", "תוך-יומי" או "המסחר נמשך". בלי המלצות קנייה/מכירה ובלי תחזיות. ניסוח עיתונאי, ענייני, בעברית תקינה. שמות חברות בעברית כשמקובל (מיקרוסופט, אנבידיה...).
5. כשכל העובדות בנקודה מאותו מקור — ציין אותו פעם אחת בסוף הנקודה. הכותרת: משפט או שניים עם המהלכים העיקריים. 4–7 נקודות: סגירה/מדדים, המניות הבולטות בתיק, דוחות (קרובים או שפורסמו) אם יש, ההתראות (שדה alerts — שדרוגים/הורדות, דיווחים ל-SEC, קניות בעלי עניין, שינויי תחזיות) אם יש, ו-2–4 נקודות חדשות מהותיות לתיק. מקור להתראות: (יאהו פייננס) או (SEC).
6. "market_note": פסקה של 2–4 משפטים — מה חשוב היום לתיק.

בקיצורים עבריים השתמש בגרשיים ״ (מנכ״ל, ארה״ב) ולא במירכאות ".
החזר JSON בלבד, בלי טקסט נוסף, במבנה:
{{"headline": "...", "points": [["כותרת נקודה", "טקסט"], ...], "market_note": "..."}}"""


class CreditExhausted(RuntimeError):
    """נגמרו הקרדיטים ב-API (400 "credit balance is too low") — אין טעם בניסיון חוזר ואין טעם להמשיך לקרוא."""


_CREDIT = {"out": False, "msg": "", "checked": False}  # דגל לכל התהליך: אחרי הכשל הראשון הקריאות הבאות נכשלות מיד


def _post(payload, key):
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(payload).encode(), headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:  # שומרים את גוף השגיאה — בלעדיו אי אפשר לדעת מה נכשל
        body = e.read().decode("utf-8", "replace")
        if e.code == 400 and api_credit.NEEDLE in body.lower():
            _CREDIT.update(out=True, msg=body[:300])
            api_credit.mark_out(body[:300])
            raise CreditExhausted(f"API 400: {body[:400]}") from None
        raise RuntimeError(f"API {e.code}: {body[:400]}") from None


def signed(v, d=2):
    """שינוי באחוזים כמחרוזת עם סימן מפורש — כדי שהמודל לא יטעה בכיוון."""
    return None if v is None else f"{v:+.{d}f}%"


def market_open_us(now):
    return now.weekday() < 5 and (now.hour, now.minute) >= (16, 30) and now.hour < 23


def ask(payload, key):
    """קריאה למודל בלי "חשיבה" (לא נחוצה לניסוח, ואוכלת את תקציב הפלט). אם המודל לא מקבל פרמטר — ניסיון חוזר בלעדיו."""
    if _CREDIT["out"]:
        raise CreditExhausted("API 400: " + _CREDIT["msg"])
    if ai_budget.over():  # תקרה חודשית (config/ai_budget.json) — הטקסטים הקיימים נשארים
        _CREDIT.update(out=True, msg="monthly budget reached")
        raise CreditExhausted("monthly budget reached")
    payload = dict(payload, thinking={"type": "disabled"})
    for _ in range(3):
        try:
            res = _post(payload, key)
            _note_success(res, payload.get("model", ""))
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
    _note_success(res, payload.get("model", ""))
    return res


def _note_success(res=None, model=""):
    if res is not None:
        try:
            ai_budget.record(res.get("model") or model, res.get("usage") or {})
        except Exception as e:  # noqa: BLE001  מד העלות לא מפיל ריצה
            print(f"ai_budget: {e}", file=sys.stderr)
    if not _CREDIT["checked"]:
        _CREDIT["checked"] = True
        api_credit.mark_ok()


def parse_json(text):
    """JSON מתשובת המודל + מחיקת משפטים משובשים (אותיות לטיניות בתוך מילה עברית) — ראו garble.py."""
    return garble.scrub_obj(_parse_json(text), "model")


def _parse_json(text):
    """JSON מתוך תשובת המודל; מתקן מירכאות בקיצורים עבריים (מנכ"ל → מנכ״ל) ששוברות את הפורמט."""
    m = re.search(r"[\[{][\s\S]*[\]}]", text)
    if not m:
        raise ValueError("no JSON in model output")
    s = m.group(0)
    for cand in (s, re.sub(r'(?<=[\u0590-\u05FF])"(?=[\u0590-\u05FF])', "״", s)):
        try:
            return json.loads(cand, strict=False)  # 30.12: ירידת שורה בתוך מחרוזת (תו בקרה) — JSON תקין לכל דבר אחר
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


def call_model(prompt, key, model):
    res = ask({"model": model, "max_tokens": 16000,
               "messages": [{"role": "user", "content": prompt}]}, key)
    text = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
    return fix_signs_obj(parse_json(text)), res.get("usage", {})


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
    # 27.12: תקצירי יאהו/TIKR שוברים מספר עשרוני ברווח ("$63. 61 billion") — גם הגרסה המחוברת נחשבת במקור
    text = text + " " + " ".join(m.group(1) + "." + m.group(2) for m in re.finditer(r"(\d[\d,]*)\. (\d{1,3})(?=\s?(?:%|percent|billion|million|trillion|bn|m\b|b\b|,|\s))", text))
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


_MON = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_EN_DATE = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2})(?!\d)|(?<!\d)(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\b", re.I)


def source_dates(text):
    """תאריכים במקור — "Dec. 22", "22 December", "22.12.2026" — כזוגות (יום, חודש). 23.12: "Stock Market Midday, Dec. 22"
    תורגם "22.12" ונפסל כמספר שלא במקור."""
    out = set()
    for m in _EN_DATE.finditer(text or ""):
        mon, day = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        out.add((int(day), _MON[mon[:3].lower()]))
    for m in re.finditer(r"(?<![\d.])(\d{1,2})[./](\d{1,2})[./](?:19|20)?\d{2}(?!\d)", text or ""):
        out.add((int(m.group(1)), int(m.group(2))))
    return out


def _is_src_date(tok, dates):
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})", tok)
    return bool(m and (int(m.group(1)), int(m.group(2))) in dates)


SMALL_OK = {str(i) for i in range(13)} | {"500", "100", "35", "125", "50", "40", "20", "225", "2000", "30", "10"}  # מספור, שמות מדדים


def unknown_numbers(text, sources_text):
    """מספרים בטקסט שלא מופיעים במקורות (כולל עיגולים: 6.52 → 6.5, 7). תאריכים, שעות ושנים — מדולגים."""
    ok = numbers_ok_set(sources_text)
    plain, bad, dates = strip_dates(text), [], source_dates(sources_text)
    for m in NUM.finditer(plain):
        if _is_src_date(m.group(0).rstrip(",."), dates):
            continue  # תאריך שמופיע במקור (גם כשבמקור כתוב "Dec. 22")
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


UP = re.compile(r"(עלייה|עלה|עלתה|עלו|זינק|זינקה|זינקו|טיפס|טיפסה|קפץ|קפצה|התחזק|התחזקה|הוסיף|הוסיפה|בעלייה)")
DOWN = re.compile(r"(ירידה|ירד|ירדה|ירדו|צנח|צנחה|נפל|נפלה|איבד|איבדה|נסוג|נסוגה|נחלש|נחלשה|בירידה)")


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

# ---------------------------------------------------------------- סימן אחרי המספר (bidi)
# בעברית (RTL) המודל כותב לפעמים "1.07%-" — המסך מציג את זה כשלילי. הסימן יכול לבוא לפני או אחרי המספר.
_RTLM = "‎‏؜⁦⁧⁨⁩‪-‮"
_SGN = "+\\-−"
# סימן אחרי: מספר עם % או עשרוני, סימן צמוד (אולי סימני כיווניות), ואחריו לא ספרה/אות. "5.08% + בטא" ו-"1-2%" לא נתפסים.
_TRAIL = re.compile(r"(?<![\d.,])(\d[\d,]*(?:\.\d+)?)(%?)[" + _RTLM + r"]*([" + _SGN + r"])(?![\d\w])")
# סימן לפני: לא צמוד לאות/ספרה (כך ש"ב-1.07%" — מקף של תחילית — אינו סימן)
_LEAD = re.compile(r"(?<![\w" + _RTLM + r"])[" + _RTLM + r"]*([" + _SGN + r"])[" + _RTLM + r"]*(\d[\d,]*(?:\.\d+)?)(%?)")
_SIGN_BEFORE = re.compile(r"(?<![\w])[" + _SGN + r"][" + _RTLM + r"]*$")


def _trail_is_sign(m):
    """"20%+" / "30+" = "ומעלה", לא סימן; סימן אחרי נחשב רק ל-% או לשבר עשרוני (מינוס), ולשבר עשרוני בלבד (פלוס)."""
    pc, dec, sg = bool(m.group(2)), "." in m.group(1), m.group(3)
    return (pc or dec) if sg != "+" else dec


def signed_numbers(text):
    """[(start, end, מספר, '+'/'-', 'lead'/'trail', יש_%)] — סימן לפני או אחרי המספר."""
    out, taken = [], []
    for m in _LEAD.finditer(text):
        out.append((m.start(1), m.end(), m.group(2), "-" if m.group(1) in "-−" else "+", "lead", bool(m.group(3))))
        taken.append(m.start(2))
    for m in _TRAIL.finditer(text):
        if m.start(1) in taken or not _trail_is_sign(m):
            continue
        out.append((m.start(1), m.end(), m.group(1), "-" if m.group(3) in "-−" else "+", "trail", bool(m.group(2))))
    return sorted(out)


def trailing_sign_errors(text):
    return [f"סימן אחרי המספר: '{text[a:b]}'" for a, b, n, sg, kind, pc in signed_numbers(text) if kind == "trail"]


def fix_trailing_signs(text):
    """סימן שבא אחרי המספר עובר לפניו, בעטיפת LRM: "1.07%-" → "‎−1.07%". סימן קיים לפני המספר נשאר."""
    if not isinstance(text, str):
        return text

    def rep(m):
        if not _trail_is_sign(m) or _SIGN_BEFORE.search(text[max(0, m.start(1) - 6):m.start(1)]):
            return m.group(0)
        return f"‎{'-' if m.group(3) in '-' + chr(0x2212) else '+'}{m.group(1)}{m.group(2)}".replace("-", "−")
    return _TRAIL.sub(rep, text)


_WD = "ראשון|שני|שלישי|רביעי|חמישי|שישי|שבת"
_WD_BEFORE = re.compile(r"((?:[בוש]|מ)?יום\s+)(" + _WD + r")(\s*[,(]?\s*(?:ה-|ב-)?)(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?(?![\d.])")
_WD_AFTER = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?(\s*\(\s*(?:יום\s+)?)(" + _WD + r")(?=\s*\))")


def _weekday_of(d, m, y, today=None):
    today = today or dt.date.today()
    try:
        if y:
            return DAYS[dt.date(int(y), int(m), int(d)).weekday()]
        # בלי שנה: השנה שבה התאריך הכי קרוב להיום (ב-1.1 התאריך 30.12 הוא של השנה הקודמת)
        cands = [dt.date(today.year + k, int(m), int(d)) for k in (-1, 0, 1)]
        return DAYS[min(cands, key=lambda x: abs((x - today).days)).weekday()]
    except ValueError:
        return None


def fix_weekdays(text, today=None):
    """יום בשבוע שלא מתאים לתאריך שלידו מתוקן לפי התאריך (התאריך בא מהעובדות, היום בשבוע — מהמודל).
    22.12.2026: התדריך כתב "ביום שישי (21.12)" ו"ביום שני (22.12)" — 21.12 הוא יום שני ו-22.12 יום שלישי."""
    def before(m):
        wd = _weekday_of(m.group(4), m.group(5), m.group(6), today)
        return m.group(0) if not wd or wd == m.group(2) else m.group(1) + wd + m.group(0)[len(m.group(1)) + len(m.group(2)):]

    def after(m):
        wd = _weekday_of(m.group(1), m.group(2), m.group(3), today)
        return m.group(0) if not wd or wd == m.group(5) else m.group(0)[:m.start(5) - m.start(0)] + wd

    return _WD_AFTER.sub(after, _WD_BEFORE.sub(before, text))


def fix_signs_obj(o):
    """מנרמל רקורסיבית כל מחרוזת באובייקט JSON לפני פרסום (סימני שינוי, ויום בשבוע שלא מתאים לתאריך שלידו)."""
    if isinstance(o, str):
        return fix_weekdays(fix_trailing_signs(o))
    if isinstance(o, list):
        return [fix_signs_obj(x) for x in o]
    if isinstance(o, dict):
        return {k: fix_signs_obj(v) for k, v in o.items()}
    return o


EN_UP = re.compile(r"\b(rose|rises|rising|up|gain(?:s|ed)?|jump(?:s|ed)?|climb(?:s|ed)?|surge(?:s|d)?|soar(?:s|ed)?|rall(?:y|ied)|higher|increase[sd]?|grew|grow(?:s|th)?)\b", re.I)
EN_DOWN = re.compile(r"\b(fell|falls?|falling|down|drop(?:s|ped)?|declin(?:e|es|ed)|slid(?:es)?|slump(?:s|ed)?|plunge[sd]?|tumble[sd]?|sank|sinks?|lower|decrease[sd]?|cut)\b", re.I)


def _text_dirs(facts_json, num):
    """כיוונים שבהם המספר מופיע בטקסט חופשי של המקורות (כותרות/התראות: "Micron fell 6.0%", "ירדה 6.0%").
    22.12.2026: "ירד 6.0%" שצוטט מכותרת נפסל כי מניה אחרת עלתה 6.0% באותו יום."""
    out = set()
    for m in re.finditer(r"(?<![\d.])" + re.escape(num) + r"\s?%", facts_json):
        ctx = facts_json[max(0, m.start() - 40):m.start()]
        ctx = re.split(r'[".\]\[{}]', ctx)[-1]  # רק בתוך אותה מחרוזת/משפט
        hu = [ctx.rfind(w) for w in UP.findall(ctx)] + [x.start() for x in EN_UP.finditer(ctx)]
        hd = [ctx.rfind(w) for w in DOWN.findall(ctx)] + [x.start() for x in EN_DOWN.finditer(ctx)]
        if hu or hd:
            out.add("+" if max(hu, default=-1) > max(hd, default=-1) else "-")
    return out


def direction_errors(text, facts_json):
    """מספר שינוי (%) שבנתונים רק חיובי (או רק שלילי), ובטקסט ליד פועל בכיוון ההפוך — שגיאה.
    "ירד ל-3.1%" (רמה) לא נבדק; רק "ירד 0.81%" / "ירד ב-0.81%"."""
    signs = _change_signs(facts_json)
    text = fix_trailing_signs(text)  # סימן אחרי המספר מתוקן, לא נפסל; נפסלת רק סתירה לנתונים או למילת הכיוון
    errs = []
    for a, b, n, sg, kind, pc in signed_numbers(text):
        if not pc:
            continue
        ds = signs.get(norm(n))
        if ds and len(ds) == 1 and sg not in ds:
            errs.append(f"סימן שגוי: '{text[a:b]}' — בנתונים {'חיובי' if '+' in ds else 'שלילי'}")
        ctx = text[max(0, a - 22):a]
        up, down = UP.findall(ctx), DOWN.findall(ctx)
        if (up and not down and sg == "-") or (down and not up and sg == "+"):
            errs.append(f"סתירה בין הפועל לסימן: '{(ctx + text[a:b]).strip()[-22:]}'")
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
        if said not in sg and said not in _text_dirs(facts_json, m.group(1)):
            errs.append(f"כיוון שגוי: '{ctx.strip()[-15:]} {m.group(0)}' — בנתונים {'עלייה' if '+' in sg else 'ירידה'}")
    return errs


# 28.12 (המשתמש, צילום מסך): "השוק האמריקאי סגור ליום שני" נכתב בבוקר ונשאר מוצג גם כשהמסחר נפתח; "התראות מערכת"/"כלל היציאה" — שפה פנימית
SESSION_STATE = re.compile(r"(?:השוק|הבורסה|המסחר|וול[ -]סטריט)[^.;,]{0,25}(?:סגור|סגורה|פתוח|פתוחה)(?![\u0590-\u05FF])|סגור(?:ה)? ליום")
INTERNAL = re.compile(r"התראות מערכת|כלל היציאה|אות היציאה הופעל")
HOLIDAY = re.compile(r"חג|לרגל|בשל ה|קריסמס|כריסמס|ראש השנה|יום כיפור|פסח|סוכות|Thanksgiving|חג ההודיה")


def session_state(t):
    """תיאור מצב המסחר עכשיו — חוץ מסגירה בגלל חג (מידע אמיתי שלא מתיישן באותו יום)."""
    return any(not HOLIDAY.search(t[m.start():m.end() + 40]) for m in SESSION_STATE.finditer(t))


SRC_TAG = re.compile(r"\s*\((?:נתוני שוק)\)")


def public_text(t):
    """בלי תגית המקור "(נתוני שוק)" — הערה פנימית; מקורות חדשות (שם האתר) נשארים."""
    t = re.sub(r"\((?:נתוני שוק)[;,]\s*", "(", t or "")
    t = re.sub(r"[;,]\s*נתוני שוק\)", ")", t)
    return SRC_TAG.sub("", t).replace(" .", ".").strip()


def validate(out, F, now=None):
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
        errs += [f"{where}: {e}" for e in market_session.check_text(t, now)] if now else []
        if not F.get("us_market_open_now") and re.search(r"תוך[- ]יומי|המסחר נמשך|עדיין פתוח|במסחר בוול סטריט|במהלך המסחר היום", t):
            errs.append(f"{where}: מתאר מסחר פתוח בארה״ב, אבל הבורסה סגורה עכשיו — המחירים הם של הסגירה האחרונה")
        if session_state(t):
            errs.append(f"{where}: תיאור של מצב המסחר עכשיו (פתוח/סגור) — מתיישן תוך שעות; כתוב על המהלכים")
        if INTERNAL.search(t):
            errs.append(f"{where}: מונח פנימי של האתר ('{INTERNAL.search(t).group(0)}')")
    if not (60 <= len(out.get("market_note", "")) <= 1200):
        errs.append("אורך 'מילה על השוק' לא סביר")
    return errs


def salvage_brief(cand, F, now=None):
    """תדריך שנפסל: מוחקים רק את המשפטים/הנקודות הפגומים (לא נופלים לתבנית בגלל משפט אחד)."""
    import salvage
    if not isinstance(cand, dict) or not cand.get("headline") or not isinstance(cand.get("points"), list):
        return None
    ok = allowed_numbers(F)
    fj = json.dumps(F, ensure_ascii=False)

    def extra(t):
        e = [f"מספר {n}" for n in NUM.findall(t) if norm(n) not in ok]
        e += ["ביטוי אסור" for f in FORBIDDEN if f in t.lower()]
        if re.search(r"[A-Za-z]{25,}", t):
            e.append("אנגלית")
        if not F.get("us_market_open_now") and re.search(r"תוך[- ]יומי|המסחר נמשך|עדיין פתוח|במסחר בוול סטריט|במהלך המסחר היום", t):
            e.append("מסחר פתוח")
        if session_state(t) or INTERNAL.search(t):
            e.append("מצב מסחר / מונח פנימי")
        return e

    def fix(t):
        return salvage.drop_bad_sentences(t, None, fj, now, extra)[0]

    out = dict(cand)
    out["headline"] = fix(cand["headline"])
    out["market_note"] = fix(cand.get("market_note", ""))
    pts = []
    for p in cand["points"]:
        if not (isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) and x.strip() for x in p)):
            continue
        if salvage.sentence_errors(p[0], None, fj, now, extra):
            continue
        body = fix(p[1])
        if body and "(" in body:
            pts.append([p[0], body])
    out["points"] = pts[:8]
    return out if out["headline"] else None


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
        new[2] = r["date"] + (" (תעודת מניה אמריקאית)" if t in ("TSM", "SKHY") else "")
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

    now = market_session.now_utc().astimezone(IL) if os.environ.get("MARKET_SESSION_NOW") else dt.datetime.now(IL)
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
                               facts=json.dumps(F, ensure_ascii=False, indent=0)) + market_session.SESSION_PROMPT
        for attempt in range(2):
            try:
                if a.fake_output:
                    cand, usage = json.loads(pathlib.Path(a.fake_output).read_text(encoding="utf-8")), {}
                else:
                    cand, usage = call_model(prompt, key, a.model)
                errs = validate(cand, F, now)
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
    # לא נשארים טקסטים שלא חודשו (המשתמש, 22.12): מחיקת המשפטים הפגומים, ואז ניסיון אחד במודל חזק יותר — לפני תבנית
    if not out and key and not a.fake_output and not _CREDIT["out"] and log["attempts"]:
        import salvage
        last = locals().get("cand")
        fixed = salvage_brief(last, F, now) if last else None
        if fixed and not validate(fixed, F, now):
            out, log["salvaged"] = fixed, "נמחקו משפטים פגומים"
        else:
            try:
                cand2, usage = call_model(prompt, key, salvage.FALLBACK_MODEL)
                errs = validate(cand2, F, now)
                if errs:
                    fixed = salvage_brief(cand2, F, now)
                    if fixed and not validate(fixed, F, now):
                        cand2, errs = fixed, []
                log["attempts"].append({"model": salvage.FALLBACK_MODEL, "errors": errs, "usage": usage})
                if not errs:
                    out, log["salvaged"] = cand2, f"מודל חזק ({salvage.FALLBACK_MODEL})"
            except Exception as e:  # noqa: BLE001
                log["attempts"].append({"model": salvage.FALLBACK_MODEL, "errors": [f"{type(e).__name__}: {e}"]})
    log["source"] = "model" if out else "template"
    if not out:
        out = template(F)
        log["template_errors"] = validate(out, F)

    old = load("content/site/brief.json")
    brief = {"date": F["today"], "headline": public_text(out["headline"]), "points": [[p[0], public_text(p[1])] for p in out["points"]],
             "prices": prices_table(old.get("prices", []), F), "auto": log["source"]}
    I = {i["id"]: i for i in F["indices"]}
    status = " · ".join(x for x in [
        f"מדדי ארה״ב: סגירה {I['SPX']['date']}" if "SPX" in I else "",
        f"אסיה: {I['KOSPI']['date']}" if "KOSPI" in I else "",
        f"חדשות: {F['news'][0]['date']}" if F["news"] else ""] if x)
    note = f"<p><b>מילה על השוק — {F['today']}.</b> {html.escape(public_text(out['market_note']))}</p>"

    draft = {"log": log, "brief": brief, "MARKET_NOTE": note, "statusNote": status}
    (ROOT / "data/brief_draft.json").write_text(json.dumps(draft, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"source": log["source"], "attempts": log["attempts"], "garble_repairs": garble.drain()}, ensure_ascii=False))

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
