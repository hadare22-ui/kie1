#!/usr/bin/env python3
"""ניתוח מעמיק של חדשות ארה״ב (המשתמש, 22.12): תוספת ל-10 החדשות החמות — לא מחליף אותן.

לכל ידיעה נבחרת מ-data/hotnews.json (היום ואתמול) שנוגעת לתיק ויש לה קישור ישיר, חינמי וממקור מאושר:
  1. קוראים את הכתבה עצמה (JSON-LD articleBody או פסקאות <p>); חומת תשלום / חסימה — לא עוקפים: נשארים עם כותרת ותקציר (basis=headline).
  2. מודל (Haiku, BRIEF_MODEL) כותב בעברית: מה דווח, מה עומד מאחורי זה, השפעה על כל מניה רלוונטית בתיק (כיוון, עוצמה, נימוק),
     ומשפט על התיק כולו. כל מספר חייב להופיע בכתבה או בנתוני המחירים; בלי המלצות ובלי יעדי מחיר משלנו.
  3. סיכום יומי לתיק: ההשפעה נטו לכל מניה מחושבת בקוד (סכום כיוון × עוצמה); המודל מנסח 3–5 משפטים.
כל כתבה מנותחת פעם אחת (מטמון לפי קישור) ונשמרת 10 ימים → data/news_deep.json. בלי מפתח — לא נוגעים בקובץ.
"""
import datetime as dt
import hashlib
import html
import json
import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import garble  # noqa: E402
from auto_brief import CreditExhausted, FORBIDDEN, ask, parse_json, unknown_numbers  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data/news_deep.json"
KEEP_DAYS = 10
# 23.12 (המשתמש): "שהקורא לא יצטרך ללכת ולקרוא את הכתבה בעצמו" — כל ידיעה חמה שאפשר לקרוא מנותחת במלואה (גם מאקרו), בארה״ב ובישראל
MAX_PER_RUN = 12         # כתבות חדשות לריצה (3 ריצות ביום)
MAX_PER_DAY = 30         # כתבות מנותחות ליום
MARKET = "us"
MIN_BODY = 600           # תווים — פחות מזה: הכתבה לא נקראה (כותרת ותקציר בלבד)
MAX_BODY = 12000
TZ = dt.timezone(dt.timedelta(hours=2))
ADVICE = re.compile(r"\b(?:כדאי|מומלץ|מומלצת)\s+(?:לקנות|למכור|להחזיק)|\bקנו\b|\bמכרו\b|יעד המחיר שלנו|אנו ממליצים", re.I)
META = re.compile(r"שנמסר|שסופק|נמסרו לי|שברשותי|בנתונים שבידי|אין בידי|לפי הנתונים ש|העובדות שקיבלתי|\bnull\b|\bfacts\b|הכתבה לא|אין בכתבה מידע|"
                  r"כותרת משנה|מבוסס(?:ת)? על (?:ה)?כותרת|כותרת בלבד|אין בה פירוט|אין בה מידע|לא מפורט בכתבה|המסומנ|מסומנ(?:ת|ים|ות)? כ|"
                  r"מחיר(?:ה|ו)? הסגור|נתוני המחירים|בקלט|ברשימת התיק|נתוני התיק", re.I)  # 22.12: הערות על החומר שהמודל קיבל — אסור באתר


def load(p, default=None):
    try:
        return json.loads((ROOT / p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {} if default is None else default


def hid(link):
    return hashlib.sha1(link.encode()).hexdigest()[:12]


# ---------------------------------------------------------------- קריאת הכתבה
JSONLD = re.compile(r'<script[^>]+application/ld\+json[^>]*>([\s\S]*?)</script>', re.I)
PARA = re.compile(r"<p[^>]*>([\s\S]*?)</p>", re.I)
TAG = re.compile(r"<[^>]+>")
NOISE = re.compile(r"subscribe|sign up|newsletter|cookie|all rights reserved|advertisement|click here|follow us|read more|related:|©", re.I)


def _clean(s):
    return re.sub(r"\s+", " ", html.unescape(TAG.sub(" ", s or ""))).strip()


def article_text(page):
    """גוף הכתבה: articleBody מ-JSON-LD אם יש, אחרת פסקאות <p> באורך סביר (בלי שורות ניווט/פרסום)."""
    for m in JSONLD.finditer(page or ""):
        try:
            d = json.loads(m.group(1).strip())
        except Exception:  # noqa: BLE001
            continue
        for o in (d if isinstance(d, list) else d.get("@graph", [d]) if isinstance(d, dict) else []):
            if isinstance(o, dict) and isinstance(o.get("articleBody"), str) and len(o["articleBody"]) >= MIN_BODY:
                return _clean(o["articleBody"])[:MAX_BODY]
    paras = [_clean(p) for p in PARA.findall(page or "")]
    paras = [p for p in paras if len(p) >= 60 and not NOISE.search(p)]
    return " ".join(paras)[:MAX_BODY]


_ROBOTS = {}
ROBOT_UA = "kie1-research-bot"


def robots_ok(link, get=None):
    """robots.txt של האתר מתיר לקרוא את הכתבה (23.12: מכבדים את מה שהאתר מתיר; לא עוקפים). robots לא קיים (404) — מותר;
    401/403 על robots — אסור (כמו במוסכמה); כשל רשת — מותר (הקריאה עצמה תיכשל אם האתר חוסם)."""
    import urllib.parse
    import urllib.robotparser
    import urllib.request
    import urllib.error
    u = urllib.parse.urlparse(link)
    base = f"{u.scheme}://{u.netloc}"
    rp = _ROBOTS.get(base)
    if rp is None:
        rp = urllib.robotparser.RobotFileParser()
        try:
            txt = get(base + "/robots.txt") if get else urllib.request.urlopen(
                urllib.request.Request(base + "/robots.txt", headers={"User-Agent": ROBOT_UA}), timeout=10).read().decode("utf-8", "replace")
            rp.parse(txt.splitlines())
        except urllib.error.HTTPError as e:
            rp.disallow_all = e.code in (401, 403)
            rp.allow_all = not rp.disallow_all
        except Exception:  # noqa: BLE001
            rp.allow_all = True
        _ROBOTS[base] = rp
    return rp.can_fetch(ROBOT_UA, link)


def fetch_body(link, fetch=None):
    """(טקסט, basis). חומת תשלום/חסימה/דף ריק — ("", "headline"); robots.txt שאוסר — ("", "robots"); לא עוקפים."""
    import collect_news as cn
    if fetch is None and not robots_ok(link):
        return "", "robots"
    fetch = fetch or cn.fetch_page
    try:
        page = fetch(link)
    except Exception:  # noqa: BLE001
        return "", "headline"
    if cn.detect_paywall(page, link):
        return "", "paywall"
    t = article_text(page)
    return (t, "article") if len(t) >= MIN_BODY else ("", "headline")


# ---------------------------------------------------------------- בחירת ידיעות
def portfolio():
    if MARKET == "il":  # 16 מניות עמוד ישראל
        cfg = load("config/israel.json")
        il = load("data/israel.json").get("tickers", {})
        return {t: {"he": (il.get(t) or {}).get("he") or v.get("he") or t, "name": v.get("name") or v.get("en") or t}
                for t, v in (cfg.get("stocks") or {}).items()} if isinstance(cfg.get("stocks"), dict) else \
               {t: {"he": (il.get(t) or {}).get("he") or t, "name": t} for t in (cfg.get("stocks") or [])}
    meta = load("content/site/meta.json")
    out = {}
    for t in meta.get("portfolio", []):
        c = load(f"content/companies/{t}.json")
        out[t] = {"he": c.get("he") or t, "name": c.get("name") or t}
    return out


def mentions(item, port):
    """מניות מהתיק שמוזכרות בידיעה (טיקרים מההסבר הקיים + שם בכותרת/בתקציר)."""
    found = {x.get("t") for x in (item.get("tickers") or []) if isinstance(x, dict) and x.get("t") in port}
    text = " ".join([item.get("title", ""), item.get("title_he", ""), " ".join((item.get("ctx") or {}).get("descs", []))]).lower()
    for t, v in port.items():
        names = {v["he"], v["name"].split(" ")[0], t}
        if any(n and len(n) > 2 and re.search(r"(?<![\w\u0590-\u05ff])" + re.escape(n.lower()) + r"(?![\w\u0590-\u05ff])", text) for n in names):
            found.add(t)
    return sorted(found)


def candidates(hot, port, done, today):
    """ידיעות מהיום ומאתמול: קישור ישיר, בלי חומת תשלום, נוגעות לתיק; לפי סדר הדירוג הקיים."""
    import collect_news as cn
    out = []
    import linkcheck as lk
    pool = [dict(p, _d=p.get("date")) for p in (hot.get("direct_pool") or [])]
    for day in (hot.get("days") or [])[:2]:
        for i, it in enumerate(day.get("items", [])):
            link = it.get("link", "")
            if not link or it.get("pay"):
                continue
            src_link = link
            if not cn.is_direct(link):
                # 23.12: הפניית Google News — אותה כתבה בקישור ישיר מהפידים הפתוחים של האתר עצמו (כותרת כמעט זהה, אותו מקור)
                src_link = lk.match_direct({"title": it.get("title", ""), "src": it.get("src", ""), "_d": day["date"]}, pool) or ""
                if not src_link:
                    continue
            if hid(src_link) in done or hid(link) in done or not cn.allowed(it.get("src", ""), src_link):
                continue
            m = mentions(it, port)  # ידיעה בלי מניה מוזכרת (מאקרו, ריבית, תעשייה) — נכנסת אחרי אלה שמזכירות מניה מהתיק
            out.append({"day": day["date"], "rank": i, "item": dict(it, link=src_link), "hot_link": link, "tickers": m})
    out.sort(key=lambda c: (c["day"] != today, not c["tickers"], c["rank"]))
    # אחרי החמות: כתבות ישירות מהפידים (יאהו לכל מניות התיק, CNBC, אינווסטינג) שמזכירות מניה מהתיק — מהיום ומאתמול
    days = [d.get("date") for d in (hot.get("days") or [])[:2]]
    seen = {c["item"]["link"] for c in out} | {c.get("hot_link") for c in out}
    extra = []
    for i, it in enumerate(hot.get("direct_pool") or []):
        link = it.get("link", "")
        if it.get("date") not in days or link in seen or hid(link) in done or not cn.allowed(it.get("src", ""), link):
            continue
        m = mentions(it, port)
        if m:
            extra.append({"day": it["date"], "rank": 100 + i, "item": it, "tickers": m})
    extra.sort(key=lambda c: (c["day"] != today, c["rank"]))
    return out + extra


# ---------------------------------------------------------------- מודל
PROMPT = """אתה אנליסט מניות שכותב בעברית לאתר מחקר ציבורי. לפניך כתבה אחת ונתוני התיק.
המטרה: שהקורא יבין את הכתבה במלואה בלי לקרוא אותה בעצמו — כל העובדות, המספרים והטענות, ומה הם אומרים לתיק.
כתוב במילים שלך (לא תרגום של הכתבה משפט אחר משפט; ציטוט ישיר — קצר בלבד, עד 15 מילים, עם שם הדובר), בגוף שלישי,
בלי המלצות קנייה/מכירה ובלי יעדי מחיר משלך.

כללים:
- רק עובדות מהכתבה (או מנתוני המחירים שבקלט). כל מספר שאתה כותב חייב להופיע בכתבה או בנתונים.
- אם זו כתבת דעה/ניתוח — הצג את הטענות כדעת הכותב ("לדעת הכותב...").
- "report": 3–5 פסקאות מלאות וטכניות — מה בדיוק דווח: מי, מה, מתי, איך; הפרטים הטכניים (סעיפי חוק, מוצרים, סכומים, מועדים),
  מי אמר מה, ומה הנתונים המרכזיים. כל פסקה 3–5 משפטים. בלי להשמיט פרט חשוב מהכתבה.
- "facts": עד 8 זוגות [תווית, ערך] — המספרים והעובדות החשובים, כפי שהם בכתבה.
- "behind": 2–4 משפטים — מה עומד מאחורי הידיעה: הסיבות, ההקשר בתעשייה והמנגנון שדרכו זה משפיע; אל תמציא אירועים שלא בכתבה.
- "impacts": מניות מרשימת התיק שהידיעה באמת נוגעת בהן (ישירות, או כספקית/לקוחה/מתחרה); ידיעת מאקרו בלי מניה ספציפית — רשימה ריקה.
  לכל אחת: dir: "+" חיובי, "-" שלילי, "±" לא ברור; str: 1 שולי, 2 בינוני, 3 מהותי; why: משפט אחד שמסביר את המנגנון.
- "portfolio": משפט או שניים — מה הידיעה אומרת לתיק כולו (ריכוזיות, חשיפה משותפת, ריבית/מאקרו).
- "watch": עד 4 דברים לעקוב אחריהם שמוזכרים בכתבה (מועד, הצבעה, דוח, החלטה) — משפט קצר כל אחד; אם אין — רשימה ריקה.
- "open": משפט או שניים — מה עוד לא ידוע או שנוי במחלוקת לפי הכתבה; אם אין — ריק.
- בקיצורים עבריים השתמש בגרשיים ״ (מנכ״ל, ארה״ב).
- האתר ציבורי: אל תכתוב על החומר שקיבלת — לא "הכתבה מבוססת על כותרת", לא מה חסר בה, לא "מסומנת", לא "נתוני המחירים" או "מחירה הסגור". כתוב רק על העניין עצמו.
החזר JSON בלבד: {{"title_he": "...", "report": ["פסקה", "..."], "facts": [["תווית", "ערך"]], "behind": "...", "impacts": [{{"t": "NVDA", "dir": "+", "str": 2, "why": "..."}}], "portfolio": "...", "watch": ["..."], "open": "..."}}

<portfolio>
{portfolio}
</portfolio>
<prices>
{prices}
</prices>
<article source="{src}" date="{date}" basis="{basis}">
כותרת: {title}
{body}
</article>"""

DAY_PROMPT = """אתה אנליסט שכותב בעברית לאתר מחקר ציבורי. לפניך ניתוחי חדשות של יום אחד וההשפעה נטו שחושבה לכל מניה בתיק
(סכום כיוון × עוצמה על פני הידיעות; חיובי = חדשות טובות למניה). כתוב 3–5 משפטים: מה היו הנושאים המרכזיים של היום,
אילו מניות בתיק הושפעו הכי הרבה ולאיזה כיוון, ומה המשותף להן. בלי המלצות, בלי מספרים שאינם בקלט.
החזר JSON בלבד: {{"summary": "..."}}

<analyses>
{analyses}
</analyses>
<net>
{net}
</net>"""


TEXT_FIELDS = ("title_he", "summary", "behind", "portfolio", "open")


def normalize(o):
    """report (רשימת פסקאות) → גם summary (הפסקה הראשונה) לתאימות עם התצוגה הקיימת."""
    if not isinstance(o, dict):
        return o
    rep = [str(x).strip() for x in (o.get("report") or []) if str(x).strip()] if isinstance(o.get("report"), list) else []
    if rep:
        o["report"] = rep
        o["summary"] = rep[0]
    o["facts"] = [[str(a), str(b)] for a, b in (x for x in (o.get("facts") or []) if isinstance(x, list) and len(x) == 2)][:8]
    o["watch"] = [str(x) for x in (o.get("watch") or []) if str(x).strip()][:4]
    return o


def _alltext(o):
    return " ".join(str(o.get(k, "")) for k in TEXT_FIELDS) + " " + " ".join(o.get("report") or []) + " " + \
        " ".join(" ".join(x) for x in (o.get("facts") or [])) + " " + " ".join(o.get("watch") or []) + " " + \
        " ".join(str(x.get("why", "")) for x in (o.get("impacts") or []) if isinstance(x, dict))


def check(o, port, sources_text):
    errs = []
    o = normalize(o)
    txt = _alltext(o)
    body = " ".join(o.get("report") or []) or str(o.get("summary", ""))
    if not re.search(r"[\u0590-\u05FF]", txt) or len(body) < 300:
        errs.append("ניתוח חסר או קצר מדי")
    bad = unknown_numbers(txt, sources_text)
    if bad:
        errs.append(f"מספרים שאינם בכתבה: {bad[:5]}")
    if ADVICE.search(txt):
        errs.append("המלצה/יעד מחיר — אסור")
    if META.search(txt) or any(f in txt.lower() for f in FORBIDDEN):
        errs.append("הערה על הנתונים עצמם או ביטוי אסור")
    imp = [x for x in (o.get("impacts") or []) if isinstance(x, dict)]
    if not imp and not str(o.get("portfolio", "")).strip():
        errs.append("אין השפעה על אף מניה")
    for x in imp:
        if x.get("t") not in port:
            errs.append(f"טיקר שאינו בתיק: {x.get('t')}")
        if x.get("dir") not in ("+", "-", "±") or x.get("str") not in (1, 2, 3) or not str(x.get("why", "")).strip():
            errs.append(f"השפעה לא תקינה: {x}")
    return errs


def _extra(t):
    return (["המלצה"] if ADVICE.search(t) else []) + (["הערה/ביטוי אסור"] if META.search(t) or any(f in t.lower() for f in FORBIDDEN) else [])


def repair(o, port, sources_text):
    """ניתוח שנפסל: השפעות לא תקינות יורדות, משפטים פגומים נמחקים — והשאר נבדק מחדש."""
    import salvage
    if not isinstance(o, dict):
        return None
    o = normalize(o)
    o, _ = salvage.salvage_obj(o, ["title_he", "behind", "portfolio", "open", "report[]", "watch[]", "facts[][1]"] + ([] if o.get("report") else ["summary"]),
                               sources_text, None, None, _extra)
    o["report"] = [x for x in o.get("report") or [] if x.strip()]
    o["watch"] = [x for x in o.get("watch") or [] if x.strip()]
    o["facts"] = [f for f in o.get("facts") or [] if f[1].strip()]
    if o["report"]:
        o.pop("summary", None)
    o = normalize(o)
    imp = []
    for x in o.get("impacts") or []:
        if not isinstance(x, dict) or x.get("t") not in port or x.get("dir") not in ("+", "-", "±") or x.get("str") not in (1, 2, 3):
            continue
        why, _ = salvage.drop_bad_sentences(str(x.get("why", "")), sources_text, None, None, _extra)
        if why.strip():
            imp.append(dict(x, why=why))
    o["impacts"] = imp
    if not imp and not str(o.get("portfolio", "")).strip():
        o["portfolio"] = ""
    return o if not check(o, port, sources_text) else None


NOT_PORT_OK = {"אין השפעה על אף מניה", "ניתוח חסר או קצר מדי"}


def not_portfolio(errs):
    """הבעיה היחידה היא שהידיעה לא משפיעה על מניה בתיק (וממילא הניתוח קצר) — זו לא פסילה אלא ידיעה שלא שייכת לניתוח."""
    return "אין השפעה על אף מניה" in errs and set(errs) <= NOT_PORT_OK


def analyze(c, body, basis, port, prices, key, model, log):
    it = c["item"]
    pf = {t: {"he": v["he"], **({"mentioned": True} if t in c["tickers"] else {})} for t, v in port.items()}
    pr = {t: prices[t] for t in (c["tickers"] or list(port)) if t in prices}
    src_body = body or (it.get("title", "") + "\n" + "\n".join((it.get("ctx") or {}).get("descs", [])) + "\n" +
                        "\n".join(x for x in (it.get("what"), it.get("why")) if x))
    prompt = PROMPT.format(portfolio=json.dumps(pf, ensure_ascii=False), prices=json.dumps(pr, ensure_ascii=False),
                           src=it.get("src", ""), date=c["day"], basis=basis, title=it.get("title", ""), body=src_body)
    sources_text = it.get("title", "") + " " + src_body + " " + json.dumps(pr) + " " + c["day"]
    for attempt in range(2):
        res = ask({"model": model, "max_tokens": 4000, "messages": [{"role": "user", "content": prompt}]}, key)
        log["usage"].append(res.get("usage", {}))
        text = "".join(x.get("text", "") for x in res.get("content", []) if x.get("type") == "text")
        try:
            o = parse_json(text)
        except Exception as e:  # noqa: BLE001
            errs = [f"JSON: {e}"]
            o = {}
        else:
            o = normalize(o if isinstance(o, dict) else {})
            errs = check(o, port, sources_text)
        if not errs:
            return o
        if attempt and not_portfolio(errs):  # 22.12: ידיעה שלא נוגעת לתיק (Askul היפנית) — מדלגים, לא פסילה; 25.12: גם כשהניתוח קצר בגלל זה (נאדלה על סייבר)
            log["skipped"].append(f"not portfolio: {it.get('title', '')[:70]}")
            return None
        prompt += "\n\nהניתוח הקודם נפסל: " + "; ".join(errs[:5]) + ". כתוב מחדש לפי הכללים."
    # לא נשארים טקסטים שלא חודשו (המשתמש, 22.12): תיקון הטיוטה האחרונה, ואז ניסיון אחד במודל חזק יותר
    fixed = repair(o, port, sources_text)
    if fixed:
        log.setdefault("salvaged", []).append(it.get("title", "")[:70])
        return fixed
    import salvage
    try:
        o = None
        for k in range(2):  # 25.12: המודל החזק החזיר טקסט בלי JSON — ניסיון נוסף אחד עם דרישה מפורשת
            p2 = prompt if not k else prompt + "\n\nהחזר אובייקט JSON אחד בלבד, בלי שום טקסט לפניו או אחריו."
            res = ask({"model": salvage.FALLBACK_MODEL, "max_tokens": 4000, "messages": [{"role": "user", "content": p2}]}, key)
            log["usage"].append(dict(res.get("usage", {}), model=salvage.FALLBACK_MODEL))
            try:
                o = normalize(parse_json("".join(x.get("text", "") for x in res.get("content", []) if x.get("type") == "text")))
                break
            except Exception:  # noqa: BLE001
                if k:
                    raise
        errs = check(o, port, sources_text) if isinstance(o, dict) else ["JSON"]
        if errs:
            o = repair(o, port, sources_text)
        if o:
            log.setdefault("salvaged", []).append(f"{it.get('title', '')[:70]} (מודל חזק)")
            return o
    except Exception as e:  # noqa: BLE001
        errs = errs + [f"escalate: {e}"]
    log["rejected"].append(f"{it.get('title', '')[:70]}: {errs[:3]}")
    return None


def net_by_ticker(items):
    net = {}
    for x in items:
        for i in x.get("impacts", []):
            s = {"+": 1, "-": -1}.get(i["dir"], 0) * i["str"]
            net.setdefault(i["t"], {"net": 0, "n": 0})
            net[i["t"]]["net"] += s
            net[i["t"]]["n"] += 1
    return dict(sorted(net.items(), key=lambda kv: -abs(kv[1]["net"])))


def day_summary(day_items, key, model, log):
    net = net_by_ticker(day_items)
    an = [{"title": x["title_he"], "summary": x["summary"], "impacts": x["impacts"]} for x in day_items]
    prompt = DAY_PROMPT.format(analyses=json.dumps(an, ensure_ascii=False), net=json.dumps(net, ensure_ascii=False))
    src = json.dumps(an, ensure_ascii=False) + json.dumps(net)
    res = ask({"model": model, "max_tokens": 800, "messages": [{"role": "user", "content": prompt}]}, key)
    log["usage"].append(res.get("usage", {}))
    try:
        s = str(parse_json("".join(x.get("text", "") for x in res.get("content", []) if x.get("type") == "text")).get("summary", ""))
    except Exception:  # noqa: BLE001
        return None, net
    if len(s) < 60 or unknown_numbers(s, src) or ADVICE.search(s) or META.search(s):
        import salvage
        s2, _ = salvage.drop_bad_sentences(s, src, None, None, _extra)
        if len(s2) >= 60 and not unknown_numbers(s2, src) and not _extra(s2):
            log.setdefault("salvaged", []).append("day summary")
            return s2, net
        log["rejected"].append("day summary")
        return None, net
    return s, net


def scrub_meta(v):
    """מחיקת משפטים שמעירים על החומר שהמודל קיבל (22.12) בניתוח שמור."""
    import salvage
    v = dict(v)
    for f in ("summary", "behind", "portfolio", "open"):
        if v.get(f):
            v[f] = salvage.drop_bad_sentences(v[f], None, None, None, _extra)[0]
    if v.get("report"):
        v["report"] = [x for x in (salvage.drop_bad_sentences(r, None, None, None, _extra)[0] for r in v["report"]) if x.strip()]
    v["impacts"] = [dict(x, why=salvage.drop_bad_sentences(x.get("why", ""), None, None, None, _extra)[0] or x.get("why", ""))
                    for x in v.get("impacts", [])]
    return v


def main(fetch=None, market=None):
    global MARKET, OUT
    MARKET = market or ("il" if "--market" in sys.argv and sys.argv[sys.argv.index("--market") + 1:][:1] == ["il"] else "us")
    if MARKET == "il":
        OUT = ROOT / "data/news_deep_il.json"
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    model = os.environ.get("BRIEF_MODEL") or "claude-haiku-5-5"
    if not key:
        print("news_deep: no API key — skipped")
        return 0
    now = dt.datetime.now(TZ)
    today = now.strftime("%d.%m.%Y")
    old = load(OUT.relative_to(ROOT).as_posix(), {"items": {}, "days": {}})
    items, days = dict(old.get("items") or {}), dict(old.get("days") or {})
    lim = (now - dt.timedelta(days=KEEP_DAYS)).date()
    keep_day = lambda d: dt.datetime.strptime(d, "%d.%m.%Y").date() >= lim  # noqa: E731
    items = {k: v for k, v in items.items() if keep_day(v.get("day", today)) and v.get("basis", "article") == "article"}
    items = {k: scrub_meta(v) for k, v in items.items()}  # כללים חדשים חלים גם על ניתוחים שכבר פורסמו
    days = {d: v for d, v in days.items() if keep_day(d)}
    port = portfolio()
    stocks = load("data/israel.json" if MARKET == "il" else "data/stocks.json").get("tickers", {})
    prices = {t: {"close": s["px"]["last"], "day_change_pct": s["px"].get("d1"), "date": str(s.get("pxDate", ""))[:10]}
              for t, s in stocks.items() if t in port and (s.get("px") or {}).get("last") is not None}
    log = {"usage": [], "rejected": [], "analyzed": [], "skipped": []}
    per_day = {}
    for v in items.values():
        per_day[v["day"]] = per_day.get(v["day"], 0) + 1
    new_days = set()
    try:
        hot_doc = load("data/hotnews_il.json" if MARKET == "il" else "data/hotnews.json")
        done = set(items) | {v.get("for") and hid(v["for"]) for v in items.values()}
        for c in candidates(hot_doc, port, done, today):
            if len(log["analyzed"]) >= MAX_PER_RUN:
                break
            if per_day.get(c["day"], 0) >= MAX_PER_DAY:
                continue
            body, basis = fetch_body(c["item"]["link"], fetch)
            if basis == "paywall":
                log["skipped"].append(f"paywall: {c['item']['link']}")
                continue
            if basis != "article":  # 22.12: בלי גוף הכתבה הניתוח היה ניחוש על כותרת — לא מנתחים (ולא נחשב כפסילה)
                log["skipped"].append(f"{'robots' if basis == 'robots' else 'no body'}: {c['item']['link']}")
                continue
            o = analyze(c, body, basis, port, prices, key, model, log)
            if not o:
                continue
            it = c["item"]
            items[hid(it["link"])] = {
                "day": c["day"], "time": it.get("time", ""), "title": it.get("title", ""),
                "title_he": garble.scrub_text(str(o.get("title_he") or it.get("title_he") or it.get("title", "")), "deep.title"),
                "summary": garble.scrub_text(str(o["summary"]), "deep.summary"),
                "report": [garble.scrub_text(str(x), "deep.report") for x in o.get("report") or []],
                "facts": [[garble.scrub_text(a, "deep.fact"), garble.scrub_text(b, "deep.fact")] for a, b in o.get("facts") or []],
                "watch": [garble.scrub_text(str(x), "deep.watch") for x in o.get("watch") or []],
                "open": garble.scrub_text(str(o.get("open", "")), "deep.open"),
                **({"for": c["hot_link"]} if c.get("hot_link") and c["hot_link"] != it["link"] else {}),
                "behind": garble.scrub_text(str(o.get("behind", "")), "deep.behind"),
                "portfolio": garble.scrub_text(str(o.get("portfolio", "")), "deep.portfolio"),
                "impacts": [{"t": x["t"], "dir": x["dir"], "str": x["str"], "why": garble.scrub_text(str(x["why"]), "deep.why")}
                            for x in o["impacts"] if x.get("t") in port],
                "src": it.get("src", ""), "dom": it.get("dom", ""), "link": it["link"], "basis": basis,
                **({"kind": "opinion"} if it.get("kind") == "opinion" else {})}
            per_day[c["day"]] = per_day.get(c["day"], 0) + 1
            new_days.add(c["day"])
            log["analyzed"].append(it.get("title", "")[:70])
        for d in new_days:
            di = [v for v in items.values() if v["day"] == d]
            s, net = day_summary(di, key, model, log)
            days[d] = {"net": net, **({"summary": s} if s else ({"summary": days[d]["summary"]} if days.get(d, {}).get("summary") else {}))}
    except CreditExhausted as e:
        log["rejected"].append(f"credit: {e}")
    doc = {"generated": now.isoformat(timespec="minutes"), "model": model, "items": items, "days": days, "log": log}
    OUT.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"news_deep: +{len(log['analyzed'])} rejected {len(log['rejected'])} skipped {len(log['skipped'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
