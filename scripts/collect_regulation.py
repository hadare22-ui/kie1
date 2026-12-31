#!/usr/bin/env python3
"""מעקב רגולציה לכל מניה ולכל שוק -> data/regulation.json (config/regulation.json קובע מקורות, נושאים ומיפוי למניות).

מקורות: Federal Register (API רשמי), פידי SEC / FTC / DOJ Antitrust / הנציבות האירופית, וחדשות מהאתרים המאושרים (config/sources.json) לישראל ולאסיה.
המיפוי למניות נעשה בקוד בלבד (סוכנות + מילות מפתח + שם החברה). המודל הקטן רק מסביר בעברית (כותרת, מה נקבע, סטטוס, מועדים, השפעה) —
ולא מוסיף מניות. כל הסבר עובר בדיקות בקוד (מספרים, תאריכים, מניות, ביטויים אסורים) ובדיקה שנייה במודל נפרד; הסבר שנפסל מוצג בכותרת האנגלית עם קישור.
בלי ANTHROPIC_API_KEY: הפריטים נכתבים כממתינים (כותרת באנגלית, מועדים מהשדות הרשמיים), יציאה 0."""
import datetime as dt
import hashlib
import html
import json
import os
import pathlib
import re
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
ROOT = HERE.parent
import collect_news as cn  # noqa: E402  gnews/parse/allowed/alias_hit/title_numbers/META_RX/portfolio_info
from auto_brief import ask, parse_json, unknown_numbers, FORBIDDEN, fix_signs_obj  # noqa: E402

XV = 5  # גרסת ההסבר — העלאה מסבירה מחדש הכול. 5: החלטות מדיניות מוניטרית ורגולציה בנקאית של הפד הן כלל-שוקיות ורלוונטיות. 4: טורי דעה מסומנים, ניסיון חוזר ל"לא בעברית", רלוונטיות אסיה/אירופה, מקורות רשמיים בישראל (רשות ניירות ערך, בנק ישראל)
STATUSES = ("הצעה", "כלל סופי", "כלל ביניים", "בתוקף", "חקירה/תביעה", "החלטה", "הודעה")
LEVELS = ("עיקרי", "משני", "כללי")


def norm_status(x):
    """31.12: סטטוס מחוץ לרשימה ("טיוטה", "הנחיה", "אכיפה"...) פסל ידיעה שלמה — ממופה לקרוב ביותר; ריק/לא מזוהה → "הודעה"."""
    x = str(x or "").strip()
    if x in STATUSES:
        return x
    for rx, st in ((r"ביניים|זמני", "כלל ביניים"), (r"סופי", "כלל סופי"), (r"הצע|טיוט|תזכיר|הערות הציבור|התייעצ|שימוע|מתוכנן|יוזמ", "הצעה"),
                   (r"חקיר|תביע|אכיפ|קנס|עיצום|כתב אישום|הליך משפטי|תובענה", "חקירה/תביעה"), (r"תוקף|נכנס|יושם|מיושם|אושר סופית", "בתוקף"),
                   (r"החלט|פסק|פסיק|אישור|אושר|דחה|נדח", "החלטה")):
        if re.search(rx, x):
            return st
    return "הודעה"
DATE_KINDS = {"comments": "הגשת הערות עד", "effective": "כניסה לתוקף", "decision": "מועד החלטה", "other": "מועד"}
FR_API = "https://www.federalregister.gov/api/v1/documents.json"
FR_FIELDS = ["title", "type", "abstract", "publication_date", "effective_on", "comments_close_on", "html_url", "agencies", "dates", "document_number"]
BATCH = 6
NOLINK = cn.NOLINK
OPINION_HE = re.compile(r"לדעת|לטענת|לשיטת|הכותב|הכותבת|כותב|כותבת|טוען|טוענת|סבור|סבורה|מעריך|מעריכה|לפי הטור|בטור")
# הערות על המקור / הסתייגויות ("המקור אינו מפרט") — אסורות בכל טקסט שעולה לאתר; בהשפעה על מניה הן מסירות את המניה
META_REG = re.compile(r"המקור|בכותרת|לפי הכותר|כותר(?:ת|ות)\b|אינו מפרט|אינה מפרטת|לא מפרט|לא מפורט|אינו מפורט|אינה מפורטת|אינו מציין|אינה מציינת|לא מציין|לא צוין|"
                      r"אינו מצוין|לא נאמר|אינו ברור|לא ברור|אין פירוט|אין בו|אין בה|לא ידוע|לא ניתן לדעת|לא נכתב|אין מידע|אינו כולל פרט", re.I)
UA = {"User-Agent": f"kie1 personal research {os.environ.get('SEC_CONTACT') or 'hadare22-ui@users.noreply.github.com'}", "Accept-Encoding": "identity"}
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def load_cfg():
    return json.loads((ROOT / "config" / "regulation.json").read_text(encoding="utf-8"))


def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read().decode("utf-8", "replace")


def iid(url):
    return hashlib.sha1(url.encode()).hexdigest()[:10]


def ntitle(t):
    return re.sub(r"[^a-z0-9֐-׿]+", " ", t.lower()).strip()


# ------------------------------------------------------------------ איסוף
def fr_url(cfg, since, agency=None, term=None, per_page=100):
    q = [("per_page", per_page), ("order", "newest"), ("conditions[publication_date][gte]", since)]
    if agency:
        q.append(("conditions[agencies][]", agency))
    if term:
        q.append(("conditions[term]", term))
    q += [("fields[]", f) for f in FR_FIELDS]
    return FR_API + "?" + urllib.parse.urlencode(q)


def fr_item(d, market):
    url = d.get("html_url") or ""
    title = re.sub(r"\s+", " ", d.get("title") or "").strip()
    pub = d.get("publication_date") or ""
    if not (url and title and re.fullmatch(r"\d{4}-\d{2}-\d{2}", pub)):
        return None
    ag = [a.get("slug") for a in d.get("agencies") or [] if a.get("slug")]
    names = [a.get("name") for a in d.get("agencies") or [] if a.get("name")]
    abstract = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", d.get("abstract") or ""))).strip()
    dates_txt = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", d.get("dates") or ""))).strip()
    return {"market": market, "src": "Federal Register" + (" · " + names[-1] if names else ""), "agencies": ag, "kind": d.get("type") or "Notice",
            "url": url, "title": title, "text": " ".join(x for x in (title, abstract, dates_txt) if x), "pub": pub,
            "fr": {"effective": d.get("effective_on"), "comments": d.get("comments_close_on")}}


def rss_items(xml, name, agency, market, keep):
    out = []
    for it in cn.parse(xml, name):
        text = it["title"] + " " + it["desc"]
        if keep and not any(re.search(k, text, re.I) for k in keep):
            continue
        out.append({"market": market, "src": name, "agencies": [agency], "kind": "press", "url": it["link"], "title": it["title"], "text": text.strip(),
                    "pub": it["t"].date().isoformat(), "fr": {}})
    return out


# טור דעה: רק מכלי תקשורת מוכרים, ורק עם סימון מפורש בכותרת / ב-URL; תוכן שיווקי ורשימות ("5 stocks to buy") לא נכנסים כלל
OPINION_MARK = re.compile(r"^opinion\s*[|:\-–]|\bopinion\s*[|:]|breakingviews|\bcolumn\b|^(דעה|טור)\s*[:|\-–]|\(דעה\)|טור דעה", re.I)
OPINION_URL = re.compile(r"/opinions?/|/column", re.I)
OPINION_OUTLETS = re.compile(r"wsj|wall street journal|financial times|\bft\b|bloomberg|reuters|barron|globes|גלובס|calcalist|כלכליסט|themarker|the marker|דה מרקר|דה-מרקר", re.I)


def is_opinion(title, url, src):
    return bool(OPINION_OUTLETS.search(src or "")) and bool(OPINION_MARK.search(title) or OPINION_URL.search(url or ""))


ISA_SOLR = "https://app.new.isa.gov.il/public/solr/entity?"
ISA_PRESS = "63a9b01b89286"  # קטגוריית "הודעות לעיתונות" באתר החדש של רשות ניירות ערך (מזוהה מבקשת העמוד עצמו; JSON פתוח לבקשה רגילה)
BOI_PRESS = "https://www.boi.org.il/en/communication-and-publications/press-releases/"


def _strip(h):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", h or ""))).strip()


def isa_items(market, name, agency, fetch_fn, since):
    q = urllib.parse.urlencode([("fq[]", "lang_code_s:he"), ("fq[]", "cp_relatedfrom_tax_news_updates_ss:tax_news_updates-" + ISA_PRESS), ("rows", 25),
                                ("sort", "publication_date_tdt desc"), ("wt", "json"), ("fl", "title_s,publication_date_tdt,link_url_s")])
    out = []
    for d in json.loads(fetch_fn(ISA_SOLR + q))["response"]["docs"]:
        link, title, pub = d.get("link_url_s") or "", _strip(d.get("title_s")), (d.get("publication_date_tdt") or "")[:10]
        if not (link.startswith("https://www.new.isa.gov.il/") and title and pub >= since):
            continue
        desc = ""
        try:  # הפתיח של ההודעה (seo_description) — מאותו API
            uri = link.rstrip("/").rsplit("/", 1)[-1]
            dq = urllib.parse.urlencode([("fq[]", "lang_code_s:he"), ("fq[]", "uri_s:" + uri), ("rows", 1), ("wt", "json"), ("fl", "seo_description_s")])
            docs = json.loads(fetch_fn(ISA_SOLR + dq))["response"]["docs"]
            desc = _strip(docs[0].get("seo_description_s"))[:500] if docs else ""
        except Exception:  # noqa: BLE001
            pass
        out.append({"market": market, "src": name, "agencies": [agency], "kind": "press", "url": link, "title": title, "text": (title + " " + desc).strip(), "pub": pub, "fr": {}})
    return out


def boi_items(market, name, agency, fetch_fn):
    t = fetch_fn(BOI_PRESS)
    out = []
    for m in re.finditer(r'<a href="(/en/communication-and-publications/press-releases/[^"]+/)" title="([^"]*)">[\s\S]*?<div class="date">(\d\d)/(\d\d)/(\d{4})</div>', t):
        out.append({"market": market, "src": name, "agencies": [agency], "kind": "press", "url": "https://www.boi.org.il" + m.group(1), "title": _strip(m.group(2)), "text": _strip(m.group(2)),
                    "pub": f"{m.group(5)}-{m.group(4)}-{m.group(3)}", "fr": {}})
    return out


def news_items(q, market, he, fetch_fn):
    import feedpool  # 23.12 (המשתמש): מהאתרים עצמם — Google News אוסר על תוכנות (robots.txt)
    if feedpool.use_google() or fetch_fn is not fetch:  # בדיקות מעבירות fetch_fn מדומה — נשאר המסלול הקיים
        loc = "hl=he&gl=IL&ceid=IL:he" if he else "hl=en-US&gl=US&ceid=US:en"
        url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(q + " when:14d") + "&" + loc
        got = cn.parse(fetch_fn(url), "")
    else:
        got = feedpool.search(q, 14, he=he)
    out = []
    for it in got:
        if not cn.allowed(it["src"], it.get("link", "")):
            continue
        op = is_opinion(it["title"], it["link"], it["src"])
        if (op and cn.OPINION.search(it["title"])) or (not op and not cn.relevant(it["title"])):
            continue  # שיווק ורשימות — לעולם לא; טור דעה מסומן ממקור מוכר — כן (בדרגה שנייה); דעה לא מסומנת — לא
        out.append({"market": market, "src": it["src"], "agencies": ["news"], "kind": "opinion" if op else "news", "url": it["link"], "title": it["title"],
                    "text": (it["title"] + " " + it["desc"]).strip(), "pub": it["t"].date().isoformat(), "fr": {}})
    return out


def collect(cfg, today, fetch_fn=fetch):
    """כל הפריטים הגולמיים (לפני סינון); fetch_fn מוזרק בבדיקות. מחזיר (items, errors)."""
    lb = cfg["lookback_days"]
    since_o = (today - dt.timedelta(days=lb["official"])).isoformat()
    since_n = today - dt.timedelta(days=lb["news"])
    jobs = []
    us = cfg["markets"]["us"]
    for a in us.get("fr_agencies", []):
        jobs.append(("fr", "us", a, lambda u=fr_url(cfg, since_o, agency=a): fetch_fn(u)))
    for t in us.get("fr_terms", []):
        jobs.append(("fr", "us", "term:" + t, lambda u=fr_url(cfg, since_o, term=t): fetch_fn(u)))
    for m, mc in cfg["markets"].items():
        for r in mc.get("rss", []):
            for pg in range(r.get("pages", 1)):  # פיד עם עמודים (הנציבות: 100 פריטים בעמוד ≈ 3 ימים)
                u = r["url"] + (f"&pagenumber={pg}" if r.get("pages") else "")
                jobs.append(("rss", m, r["name"], lambda u=u: fetch_fn(u)))
        for o in mc.get("official", []):
            jobs.append((o["type"], m, o["name"], None))
        for q in mc.get("queries", []):
            jobs.append(("news", m, q, None))
    items, errors = [], []

    def run(job):
        kind, m, name, fn = job
        try:
            if kind == "news":
                return job, news_items(name, m, m == "il", fetch_fn), None
            if kind in ("isa", "boi"):
                o = next(o for o in cfg["markets"][m]["official"] if o["name"] == name)
                got = isa_items(m, name, o["agency"], fetch_fn, since_o) if kind == "isa" else boi_items(m, name, o["agency"], fetch_fn)
                return job, got, None
            raw = fn()
            if kind == "fr":
                return job, [x for x in (fr_item(d, m) for d in json.loads(raw).get("results", [])) if x], None
            r = next(r for r in cfg["markets"][m]["rss"] if r["name"] == name)
            return job, rss_items(raw, name, r["agency"], m, r.get("keep")), None
        except Exception as e:  # noqa: BLE001
            return job, [], f"{name}: {str(e)[:120]}"

    with ThreadPoolExecutor(6) as ex:
        for job, got, err in ex.map(run, jobs):
            if err:
                errors.append(f"{job[0]} {err}")
            for it in got:
                # רשמי: חלון 45 יום (נקבע בשאילתה / בפידים — מסננים כאן שוב); חדשות: 14 יום
                try:
                    d = dt.date.fromisoformat(it["pub"])
                except ValueError:
                    continue
                if it["kind"] in ("news", "opinion") and d < since_n:
                    continue
                if it["kind"] not in ("news", "opinion") and d < dt.date.fromisoformat(since_o):
                    continue
                items.append(it)
    return items, errors


# ------------------------------------------------------------------ מיפוי למניות (קוד דטרמיניסטי)
def _hit(rx, text):
    try:
        return re.search(rx, text, re.I | re.S) is not None
    except re.error:
        return False


def topic_hit(top, it):
    """הנושא חל על הפריט: שוק מתאים; נושא עם סוכנויות — רק מסמך רשמי מהסוכנות (חדשות לא); ואז מילת מפתח (או agency_only)."""
    if top.get("markets") and it["market"] not in top["markets"]:
        return False
    ag = top.get("agencies") or []
    if ag:
        if it["kind"] in ("news", "opinion") or not set(ag) & set(it["agencies"]):
            return False
        if top.get("types") and it["kind"] not in top["types"]:
            return False
        if top.get("agency_only"):
            return True
    return any(_hit(k, it["text"]) for k in top.get("keywords", []))


def excluded(it, cfg):
    """מסמכי שגרה (טפסי איסוף מידע, ישיבות, ועדות) — לא רגולציה; חריג: ביטוי חזק ב-unless."""
    for e in cfg.get("exclude", []):
        if _hit(e["title"], it["title"]) and not (e.get("unless") and _hit(e["unless"], it["text"])):
            return True
    return False


_IL_ALIASES = None


def il_aliases():
    """כינויי מניות ישראל מ-config/israel.json (בלי השם הקצר החד-הברתי שעלול להיות מילה רגילה: "הראל", "טבע")."""
    global _IL_ALIASES
    if _IL_ALIASES is None:
        st = json.loads((ROOT / "config" / "israel.json").read_text(encoding="utf-8"))["stocks"]
        _IL_ALIASES = {t: [a for a in v.get("aliases", []) if a != v.get("he")] for t, v in st.items()}
    return _IL_ALIASES


def map_tickers(it, cfg):
    """{טיקר: [נושאים]} לפי כללי ה-config בלבד. אזכור שם חברה לבדו מספיק רק אם בפריט גם סימן רגולטורי (reg_signal)."""
    found = {}
    sig = _hit(cfg.get("reg_signal", "."), it["text"])
    for t, tc in cfg["tickers"].items():
        why = [tid for tid in tc.get("topics", []) if tid in cfg["topics"] and topic_hit(cfg["topics"][tid], it)]
        if sig and any(cn.alias_hit(it["text"], n) for n in tc.get("names", []) + il_aliases().get(t, [])):
            why.append("name")
        if why:
            found[t] = why
    return found


def is_esg(it, cfg):
    """פריט ESG: ביטוי מ-cfg["esg"] (אנגלית / עברית) בכותרת או בטקסט; לא תלוי בשוק."""
    e = cfg.get("esg") or {}
    return any(_hit(k, it["text"]) for k in e.get("terms", [])) or (it["market"] == "il" and any(_hit(k, it["text"]) for k in e.get("terms_he", [])))


def is_wide(it, cfg):
    """פריט כלל-שוקי בלי מניה: ביטוי מ-wide; מסמך רשמי (Federal Register) — רק מסוכנויות שפעולתן שוקית (wide_agencies)."""
    mc = cfg["markets"][it["market"]]
    if is_esg(it, cfg):  # רגולציית ESG רלוונטית לשוק גם בלי מניה מסוימת
        return True
    if it["kind"] in ("Rule", "Proposed Rule", "Notice", "Presidential Document") and mc.get("wide_agencies") \
            and not set(mc["wide_agencies"]) & set(it["agencies"]) and it["kind"] != "Presidential Document":
        return False
    return any(_hit(w, it["text"]) for w in mc.get("wide", []))


INTERIM = re.compile(r"interim final rule|interim rule", re.I)


def default_status(it, today):
    if it["kind"] == "Proposed Rule":
        return "הצעה"
    if it["kind"] == "Rule":
        if INTERIM.search(it["text"]):
            return "כלל ביניים"
        e = it["fr"].get("effective")
        return "בתוקף" if e and e <= today.isoformat() else "כלל סופי"
    return "הודעה"


def field_dates(it):
    """מועדים משדות רשמיים (קוד, לא מודל)."""
    out = []
    if it["fr"].get("comments"):
        out.append({"k": "comments", "d": it["fr"]["comments"]})
    if it["fr"].get("effective"):
        out.append({"k": "effective", "d": it["fr"]["effective"]})
    return out


def build(items, cfg, today):
    """סינון, מיפוי, כפילויות, חיתוך לפי שוק. פריט בלי מניה נשאר רק אם הוא כלל-שוקי."""
    seen_u, seen_t, out = set(), set(), []
    for it in sorted(items, key=lambda i: i["pub"], reverse=True):
        if not it.get("url") or not it.get("pub") or it["url"] in seen_u or ntitle(it["title"]) in seen_t:
            continue
        if excluded(it, cfg):
            continue
        mp = map_tickers(it, cfg)
        if not mp and not is_wide(it, cfg):
            continue
        seen_u.add(it["url"]); seen_t.add(ntitle(it["title"]))
        topics = []
        for why in mp.values():
            for w in why:
                if w in cfg["topics"] and cfg["topics"][w]["he"] not in topics:
                    topics.append(cfg["topics"][w]["he"])
        it = dict(it, id=iid(it["url"]), map=mp, topic=topics[0] if topics else "", status=default_status(it, today), dates=field_dates(it))
        if is_esg(it, cfg):
            it["cat"] = "esg"
        out.append(it)
    res = {}
    for m in cfg["markets"]:
        lst = [i for i in out if i["market"] == m]
        lst = sorted(lst, key=lambda i: (i["kind"] != "opinion", bool(i["map"]), i["pub"]), reverse=True)[: cfg.get("max_per_market", 40)]
        res[m] = lst
    return res


# ------------------------------------------------------------------ בדיקות על ההסבר
def date_in_text(iso, text):
    """התאריך מופיע במקור במפורש (אחת הצורות הנפוצות)."""
    try:
        d = dt.date.fromisoformat(iso)
    except (ValueError, TypeError):
        return False
    mn = MONTHS[d.month - 1]
    forms = [iso, f"{mn} {d.day}, {d.year}", f"{mn} {d.day} {d.year}", f"{d.day} {mn} {d.year}", f"{d.month}/{d.day}/{d.year}",
             f"{d.day:02d}.{d.month:02d}.{d.year}", f"{d.day}.{d.month}.{d.year}", f"{d.day}/{d.month}/{d.year}", f"{d.day:02d}/{d.month:02d}/{d.year}"]
    low = text.lower()
    return any(f.lower() in low for f in forms)


def src_blob(it):
    return it["text"] + " " + " ".join(str(v) for v in it["fr"].values() if v)


def check_explained(o, it, roles):
    """(שגיאות, תוצאה). o = תשובת המודל לפריט. כל שגיאה פוסלת את הפריט."""
    errs, src = [], src_blob(it)
    title_he, what = str(o.get("title_he", "")).strip(), str(o.get("what", "")).strip()
    if not re.search(r"[֐-׿]", title_he) or not re.search(r"[֐-׿]", what):  # 04.12.2026: כותרות נשארו באנגלית
        errs.append("לא בעברית")
    if not (6 <= len(title_he) <= 240) or not (10 <= len(what) <= 600):
        errs.append("אורך לא תקין")
    imp_in = o.get("impact") if isinstance(o.get("impact"), dict) else {}
    dropped_t = {str(x).upper() for x in (o.get("drop") or []) if isinstance(x, str)}
    impact = {}
    for t, v in imp_in.items():
        t = str(t).upper()
        v = str(v or "").strip()
        if t not in it["map"]:  # המודל לא מוסיף מניות — מניה מחוץ למיפוי הקוד נזרקת
            continue
        if t in dropped_t or NOLINK.search(v) or META_REG.search(v) or cn.META_RX.search(v) or any(f in v.lower() for f in FORBIDDEN):
            impact.pop(t, None); dropped_t.add(t)
            continue  # "אין קשר" / הסתייגות על המקור — המניה מוסרת, לא מנוסחת בעקיפין
        impact[t] = v[:400]
    for t in it["map"]:  # מניה שהמודל לא הזכיר ולא הוריד — נשארת בלי משפט השפעה (מיפוי הקוד סקטוריאלי); רק "drop" מפורש מסיר
        if t not in dropped_t and t not in impact:
            impact[t] = ""
    alltext = " ".join([title_he, what] + list(impact.values()))
    bad = unknown_numbers(alltext, src)
    if bad:
        errs.append(f"מספרים שלא במקור: {bad[:4]}")
    if any(f in alltext.lower() for f in FORBIDDEN):
        errs.append("ביטוי אסור")
    m = META_REG.search(title_he + " " + what) or cn.META_RX.search(what + " " + " ".join(impact.values()))
    if m:
        errs.append(f"הערה על המקורות או ניחוש ('{m.group(0)}')")
    if it["kind"] == "opinion" and not OPINION_HE.search(what):
        errs.append("טור דעה שלא מוצג כדעת הכותב")
    status = norm_status(o.get("status"))
    if status not in STATUSES:
        errs.append(f"סטטוס לא תקין ({str(o.get('status'))[:30]})")
    if it["kind"] in ("Proposed Rule", "Rule") or (it["status"] == "כלל ביניים"):
        status = it["status"]  # סוג המסמך הרשמי קובע
    level = o.get("level")
    if level not in LEVELS:
        errs.append("רמה לא תקינה")
    dates = list(it["dates"])
    have = {d["d"] for d in dates}
    for d in o.get("dates") or []:
        k, v = str((d or {}).get("k", "other")), str((d or {}).get("d", ""))
        if k not in DATE_KINDS:
            k = "other"
        if v in have:
            continue
        if not date_in_text(v, src):
            continue  # תאריך שלא במקור — לא מוצג (המודל לא ניחש בהצלחה); הפריט עצמו לא נפסל
        have.add(v); dates.append({"k": k, "d": v})
    if level == "עיקרי" and not impact and not it.get("map"):  # בלי מניה ברשימה — רקע כללי, לא "עיקרי"
        level = "כללי"
    return errs, {"title_he": title_he, "what": what, "status": status, "dates": dates, "impact": impact, "level": level}


def verify_reg(pairs, model, key, log):
    """בדיקה שנייה (קריאה נפרדת): התאמה עובדתית בלבד. מחזיר {i: סיבה} רק כש-error=true, או None אם הבדיקה נכשלה."""
    if not pairs:
        return {}
    prompt = ("אתה בודק עובדות. לכל פריט: source (המקור באנגלית) והסבר בעברית: title_he, what, status, dates, impact.\n"
              "החזר לכל פריט {\"i\", \"error\": true|false, \"problem\": \"...\"}. error=true רק אם יש אי-התאמה עובדתית ברורה למקור: "
              "מספר, תאריך, סטטוס, גוף או חברה שגויים או הפוכים, או טענה שהמקור סותר. אם הכול נכון — error=false (problem ריק). "
              "אל תסמן ניסוח, סגנון, תרגום חופשי, פרט שחסר, או דבר שנכון. אל תכתוב 'נכון אבל'. סטטוס ותאריכים שמוצגים כאן נקבעו מהשדות הרשמיים — הם נכונים. "
              "פריט עם kind=opinion הוא טור דעה: error=true אם ה-what מציג את דעת הכותב כעובדה ולא כדעה שלו.\n"
              "החזר JSON בלבד: רשימה של אובייקטים, אחד לכל פריט.\n\n"
              + json.dumps([{"i": k, "source": it["text"][:900], "kind": it["kind"], "official_dates": it["dates"], "title_he": ex["title_he"], "what": ex["what"],
                             "status": ex["status"], "dates": ex["dates"], "impact": {t: v for t, v in ex["impact"].items() if v}} for k, it, ex in pairs], ensure_ascii=False))
    try:
        res = ask({"model": MODEL(), "max_tokens": 2500, "messages": [{"role": "user", "content": prompt}]}, key)
        out = parse_json("".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"))
        if isinstance(out, dict):
            out = next((v for v in out.values() if isinstance(v, list)), [out])
    except Exception as e:  # noqa: BLE001
        log["errors"].append(f"בדיקה שנייה: {str(e)[:200]}")
        return None
    ids = {k for k, _, _ in pairs}
    bad = {}
    for o in out if isinstance(out, list) else []:
        try:
            k = int((o or {}).get("i"))
        except (TypeError, ValueError):
            continue
        err = (o or {}).get("error")
        prob = str((o or {}).get("problem") or "").strip()
        if k in ids and (err is True or str(err).lower() == "true") and prob and not omission_only(prob):
            bad[k] = prob[:160]
    return bad


OMIT_RX = re.compile(r"משמיט|השמיט|לא מציין|אינו מציין|אינה מציינת|לא מזכיר|אינו מזכיר|אינה מזכירה|חסר(?:ה|ים|ות)? |לא כולל|אינו כולל|\bomit|\bmissing\b|does not mention")
WRONG_RX = re.compile(r"שגוי|הפוך|הפוכה|סותר|סותרת|לא נכון|לא נכונה|מטעה|מוטעה|בטעות|במקום|\bwrong\b|incorrect|contradict|mislead")


def omission_only(problem):
    """25.12: הבודק השני פסל על "התקציר משמיט את..." למרות שההנחיה אוסרת — פרט שחסר אינו טעות עובדתית. נפסל רק אם נטען גם שמשהו שגוי."""
    return bool(OMIT_RX.search(problem)) and not WRONG_RX.search(problem)


def MODEL():
    return os.environ.get("BRIEF_MODEL", "").strip() or "claude-haiku-5-5"


def roles_map():
    cn.MARKET = "us"
    r = dict(cn.portfolio_info())
    r.update(cn.il_info())
    return r


PROMPT = """אתה עורך באתר מחקר מניות פרטי בעברית, מדור רגולציה. לכל פריט להלן (מקור רשמי או כתבה): הסבר מה הרגולציה/ההחלטה, רק ממה שכתוב בו.
חוקים: בלי ניחושים, בלי עצות קנייה/מכירה. לעולם אל תזכיר את המקור, הכותרת או מה שהם לא אומרים ("המקור לא מפרט", "לפי הכותרת", "לא ברור" וכד'); כתוב רק מה שנאמר. אם הקשר לחברה לא ברור מהטקסט — אל תנסח השפעה עם הסתייגות, אלא הכנס את הטיקר ל-drop (או השמט משפט השפעה). מספרים — רק אם הם במקור. תאריך — רק אם הוא במקור במפורש (ISO, YYYY-MM-DD).
לכל פריט החזר אובייקט:
  i — המספר שקיבלת;
  relevant — false אם זה רעש (אכיפה נגד אדם פרטי, הליך שגרתי, לא נוגע לשוק או לחברות ברשימה);
  title_he — כותרת בעברית (נאמנה לכותרת המקור, שמות כפי שהם);
  what — משפט-שניים: מה נקבע / מה הוצע / מה נחקר;
  status — אחד מ: הצעה, כלל סופי, כלל ביניים, בתוקף, חקירה/תביעה, החלטה, הודעה;
  dates — רשימה של {{"k": comments|effective|decision|other, "d": "YYYY-MM-DD"}} רק למועדים שמופיעים במקור (אפשר ריקה);
  impact — אובייקט {{טיקר: משפט אחד זהיר על ההשפעה על אותה חברה}} רק לטיקרים שבשדה "tickers" ורק כשהקשר ברור ממה שכתוב;
  drop — רשימת טיקרים מתוך "tickers" שברור שאין להם קשר לפריט (אחרת הם נשארים; בפריט סקטוריאלי, כמו פיקוח על הבנקים, כל חברות הסקטור נשארות);
  level — עיקרי (משנה לעסק של חברה מהרשימה), משני, או כללי (רקע לשוק).
title_he ו-what חייבים להיות בעברית, גם כשהמקור באנגלית.
רלוונטיות (relevant=false כשלא מתקיים): שוק asia — רק שבבים, בקרות יצוא, אדמות נדירות, רגולציה בסין/טאיוואן/קוריאה/יפן על חברות הטכנולוגיה והשבבים ברשימה, או הגבלים עסקיים נגד חברות טכנולוגיה אמריקאיות; שוק eu — רק DMA/DSA/חוק הבינה המלאכותית/הגבלים עסקיים נגד חברות הטכנולוגיה ברשימה, חוק השבבים, חשמל/גרעין/מרכזי נתונים, כללי בנקים וביטוח (ECB/EIOPA), סנקציות וכללי יצוא. תיק הגבלים עסקיים, מיזוג או סיוע ממשלתי בחברה אחרת שאינה ברשימה ואינה בתחום — relevant=false.
חריג (כל השווקים): החלטות מדיניות מוניטרית ורגולציה בנקאית רשמיות של הבנק המרכזי (הודעות FOMC, תחזיות ופרוטוקולים, ריבית, כללי הון/יציבות ובנקאות) משפיעות על כל השוק גם בלי חברה ספציפית — relevant=true, level=כללי, ובלי impact (tickers ריק).
פריט עם kind=opinion הוא טור דעה: הצג אותו כדעת הכותב/ת בלבד ("לדעת הכותב/ת ...", "הכותב/ת טוען/ת ...") ולעולם לא כעובדה; status=הודעה.
החזר רשימת JSON בלבד.

החברות (טיקר: תפקיד):
{roles}

הפריטים:
{items}"""


ESG_PROMPT = """
הוראה נוספת לפריטים עם esg=true בלבד: זו רגולציית ESG (סביבה, חברה, ממשל — גילוי ודיווח קיימות, אקלים, בדיקת נאותות, CBAM). היא רלוונטית לשוק גם בלי חברה ספציפית ובכל שוק (כולל asia ו-il): relevant=true כשהפריט עוסק בכלל, בהצעה, בהחלטה או בהנחיה בנושא; level=כללי אלא אם נוגע ישירות לחברה; מועדי הגשת הערות וכניסה לתוקף — רק אם מופיעים במקור."""


def explain(markets, prev, today, log, key):
    """מסביר פריטים חדשים (פעם אחת לכל URL+גרסה). prev = {id: פריט מהקובץ הקודם}. משנה את הפריטים במקום."""
    todo = []
    for lst in markets.values():
        for it in lst:
            p = prev.get(it["id"])
            redo = p and p.get("state") == "rejected" and ((str(p.get("reason") or "").startswith("בדיקה שנייה: ") and (omission_only(p["reason"]) or not p.get("fx")))
                                                            or str(p.get("reason") or "") == "סטטוס לא תקין")  # 31.12: נפסל רק על הסטטוס — מוסבר מחדש
            if p and p.get("xv") == XV and p.get("state") in ("ok", "rejected", "dropped") and not redo:
                it["state"], it["xv"] = p["state"], XV
                for f in ("title_he", "what", "status", "dates", "level", "reason", "fx"):
                    if p.get(f) is not None:
                        it[f] = p[f]
                if p["state"] == "ok":
                    it["impact"] = {t["t"]: t.get("impact", "") for t in p.get("tickers", [])}
                log["cached"] += 1
            else:
                it["state"] = "pending"
                todo.append(it)
    if not todo:
        return
    from ai_schedule import run_allowed
    if not run_allowed("regulation"):  # תדירות המודל: פריטים חדשים בערב מוסברים בבוקר
        log["pending"] = len(todo)
        return
    if not key:
        log["errors"].append("אין ANTHROPIC_API_KEY — הפריטים לא הוסברו")
        log["pending"] = len(todo)
        return
    roles = roles_map()
    retry = []

    def run_batch(batch, second):
        used = {t for it in batch for t in it["map"]}
        prompt = PROMPT.format(roles="\n".join(f"{t}: {roles.get(t, t)}" for t in sorted(used)) or "—",
                               items=json.dumps([{"i": n, "source": it["src"], "kind": it["kind"], "market": it["market"], "title": it["title"], "text": it["text"][:900],
                                                  "published": it["pub"], "official_dates": it["dates"], "tickers": sorted(it["map"]), **({"esg": True} if it.get("cat") == "esg" else {})} for n, it in enumerate(batch)], ensure_ascii=False))
        if any(it.get("cat") == "esg" for it in batch):
            prompt += ESG_PROMPT
        if second:
            prompt += "\n\nתשובה קודמת נפסלה: title_he ו-what חייבים להיות בעברית בלבד (גם כשהמקור באנגלית), באורך המותר."
            fx = [(n, it["_fix"]) for n, it in enumerate(batch) if it.get("_fix")]
            if fx:  # 25.12: טעות עובדתית שהבודק השני מצא — ניסיון תיקון אחד במקום פסילה
                prompt += "\nבדיקת העובדות מצאה טעויות בתשובה הקודמת — תקן אותן בדיוק לפי המקור:\n" + "\n".join(f"פריט {n}: {pr}" for n, pr in fx)
        try:
            res = ask({"model": MODEL(), "max_tokens": 4500, "messages": [{"role": "user", "content": prompt}]}, key)
            out = parse_json("".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"))
            if isinstance(out, dict):
                out = next((v for v in out.values() if isinstance(v, list)), [out])
        except Exception as e:  # noqa: BLE001
            log["errors"].append(f"הסבר: {str(e)[:200]}")
            return
        got = {}
        for o in out if isinstance(out, list) else []:
            try:
                got[int((o or {}).get("i"))] = o
            except (TypeError, ValueError):
                pass
        cand = []
        for n, it in enumerate(batch):
            o = got.get(n)
            if o is None:
                continue  # נשאר ממתין לריצה הבאה
            if o.get("relevant") is False and not (it["kind"] == "press" and not it["map"] and "federal-reserve-system" in it["agencies"]):  # הפד: מדיניות מוניטרית כלל-שוקית — לא נזרקת כרעש
                it["state"], it["xv"] = "dropped", XV
                log["dropped"] += 1
                continue
            errs, ex = check_explained(o, it, roles)
            if errs and not any(e in ("לא בעברית", "אורך לא תקין") for e in errs):  # 22.12: מוחקים רק את המשפטים הפגומים ובודקים שוב
                import salvage
                src = src_blob(it)
                extra = lambda t: ["אסור"] if any(f in t.lower() for f in FORBIDDEN) or META_REG.search(t) or cn.META_RX.search(t) else []  # noqa: E731
                o2, n = salvage.salvage_obj(o, ["what"], src, None, None, extra)
                if isinstance(o2.get("impact"), dict):
                    for k, v in list(o2["impact"].items()):
                        v2, n2 = salvage.drop_bad_sentences(str(v or ""), src, None, None, extra)
                        o2["impact"][k], n = v2, n + n2
                if n:
                    e2, ex2 = check_explained(o2, it, roles)
                    if not e2:
                        errs, ex = e2, ex2
                        log.setdefault("salvaged", []).append(it["url"])
            if errs and not second and all(e in ("לא בעברית", "אורך לא תקין") for e in errs):
                retry.append(it)  # טעות צורה (לא עברית / אורך) — ניסיון נוסף אחד
            elif errs:
                it["state"], it["xv"], it["reason"] = "rejected", XV, "; ".join(errs)[:200]
                log["rejected"].append({"url": it["url"], "why": it["reason"]})
            else:
                cand.append((n, it, ex))
        bad = verify_reg(cand, MODEL(), key, log)
        if bad is None:
            return  # הבדיקה השנייה לא הושלמה — נשארים ממתינים, לא עולים
        for n, it, ex in cand:
            it["xv"] = XV
            if n in bad and not second:
                it["_fix"] = bad[n]  # נשאר ממתין; מוסבר שוב עם הבעיה
                retry.append(it)
            elif n in bad:
                it["state"], it["reason"], it["fx"] = "rejected", "בדיקה שנייה: " + bad[n], 1
                log["rejected"].append({"url": it["url"], "why": it["reason"]})
            else:
                it.update(ex)
                it["state"] = "ok"
                it["impact"] = ex["impact"]
                log["explained"] += 1

    for b in range(0, len(todo), BATCH):
        run_batch(todo[b:b + BATCH], False)
    for b in range(0, len(retry), BATCH):
        run_batch(retry[b:b + BATCH], True)
    for it in retry:  # נכשל גם בניסיון השני
        fix = it.pop("_fix", None)
        if it["state"] == "pending" and fix:
            continue  # התיקון לא הושלם (תקלה בקריאה) — נשאר ממתין לריצה הבאה
        if it["state"] == "pending":
            it["state"], it["xv"], it["reason"] = "rejected", XV, "לא בעברית / אורך לא תקין (גם בניסיון חוזר)"
            log["rejected"].append({"url": it["url"], "why": it["reason"]})


# ------------------------------------------------------------------ פלט
LV = {"עיקרי": 0, "משני": 1, "כללי": 2}


def render(markets, cfg, today, log, errors):
    out_m, by_t, upcoming = {}, {}, []
    for m, lst in markets.items():
        rows = []
        for it in lst:
            if it.get("state") == "dropped":
                continue
            ok = it.get("state") == "ok"
            tick = [{"t": t, "impact": (it.get("impact") or {}).get(t, "")} for t in sorted(it["map"]) if not ok or t in (it.get("impact") or {})]
            row = {"id": it["id"], "market": m, "src": it["src"], "url": it["url"], "title": it["title"], "pub": it["pub"], "kind": it["kind"],
                   "status": it["status"], "dates": it["dates"], "tickers": tick, "topic": it["topic"], "state": it["state"]}
            if ok:
                row.update({"title_he": it["title_he"], "what": it["what"], "level": it["level"]})
            if it.get("state") == "rejected":
                row["reason"] = it.get("reason", "")
            if it.get("cat"):
                row["cat"] = it["cat"]
            if it.get("xv"):
                row["xv"] = it["xv"]
            rows.append(row)
        rows.sort(key=lambda r: r["pub"], reverse=True)
        rows.sort(key=lambda r: LV.get(r.get("level"), 3))  # יציב: עיקרי קודם, ובכל רמה החדש קודם
        rows.sort(key=lambda r: r["kind"] == "opinion")  # טורי דעה תמיד אחרי הידיעות והמסמכים הרשמיים
        out_m[m] = rows
        for r in rows:
            for t in r["tickers"]:
                by_t.setdefault(t["t"], []).append(r["id"])
            for d in r["dates"]:
                if d["d"] >= today.isoformat():
                    upcoming.append({"date": d["d"], "k": d["k"], "id": r["id"], "market": m, "what": r.get("title_he") or r["title"]})
    upcoming.sort(key=lambda u: u["date"])
    return {"generated": dt.datetime.now(dt.timezone(dt.timedelta(hours=2))).isoformat(timespec="minutes"), "xv": XV, "markets": out_m,
            "by_ticker": by_t, "upcoming": upcoming[:40], "log": log}


def main(out="data/regulation.json", fetch_fn=fetch, today=None, key=None):
    cfg = load_cfg()
    today = today or dt.datetime.now(dt.timezone(dt.timedelta(hours=2))).date()
    outp = pathlib.Path(out)
    prev, old = {}, None
    try:
        old = json.loads(outp.read_text(encoding="utf-8"))
        prev = {r["id"]: r for lst in old.get("markets", {}).values() for r in lst}
        for u in old.get("irrelevant", []):
            prev[u["id"]] = {"state": "dropped", "xv": u.get("xv")}
    except Exception:  # noqa: BLE001
        pass
    items, errors = collect(cfg, today, fetch_fn)
    markets = build(items, cfg, today)
    log = {"collected": len(items), "explained": 0, "cached": 0, "dropped": 0, "rejected": [], "errors": errors, "pending": 0}
    if not items and old:  # כל המקורות נכשלו — לא דורסים את הקובץ הקודם
        print("no items collected; keeping previous file", errors[:3], file=sys.stderr)
        return 0
    explain(markets, prev, today, log, os.environ.get("ANTHROPIC_API_KEY", "").strip() if key is None else key)
    dropped = [{"id": it["id"], "xv": XV} for lst in markets.values() for it in lst if it.get("state") == "dropped"]
    result = render(markets, cfg, today, log, errors)
    result["irrelevant"] = dropped
    outp.parent.mkdir(parents=True, exist_ok=True)
    outp.write_text(json.dumps(fix_signs_obj(result), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print({m: len(v) for m, v in result["markets"].items()}, "pending", log["pending"], "errors", len(errors))
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:2]))
