#!/usr/bin/env python3
"""חדשות אוטומטיות (שלב 4): חדשות לכל חברה + חדשות שמשפיעות עליה, בעברית, ועמוד חדשות ראשי אוטומטי.

1. איסוף (בלי מודל): חדשות ישירות לכל מניה (data/research.json → news) + חדשות על חברות ונושאים
   שמשפיעים עליה (config/relations.json), רק מהאתרים ב-config/sources.json.
2. עיבוד (מודל קטן דרך ה-API): כותרת בעברית, משפט "מה זה אומר לחברה", טון (חיובי/שלילי/ניטרלי) ועוצמה 1–3.
   בדיקה בקוד: כל מספר בעברית קיים בכותרת המקורית; בלי המלצות. ידיעה שנכשלה — מוצגת באנגלית בלי פרשנות.
   מטמון (data/news_ai_cache.json) — ידיעה מעובדת פעם אחת בלבד.
3. עמוד החדשות הראשי: המודל בוחר עד 6 ידיעות מהותיות לתיק וכותב אותן במבנה של content/news.
   --news-mode draft (ברירת מחדל): רק data/news_draft.json. live: כותב content/news/a<k>.json, מוחק חדשות מעל 10 ימים
   (חוץ מדוחות), ומעדכן את content/site/newsmeta.json → updated.
פלט תמיד: data/company_news.json.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import sys
import time
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import collect_research as cr  # noqa: E402
import paywall  # noqa: E402
import garble  # noqa: E402
import linkcheck as lk  # noqa: E402
from auto_brief import ask, parse_json, NUM, norm, FORBIDDEN, unknown_numbers, fix_signs_obj  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
IL = ZoneInfo("Asia/Jerusalem")
HEB = re.compile(r"[֐-׿]")


def load(p, default=None):
    try:
        return json.loads((ROOT / p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {} if default is None else default


def hid(*parts):
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:12]


def ask_json(prompt, key, model, max_tokens=12000):
    res = ask({"model": model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}]}, key)
    text = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
    if res.get("stop_reason") == "max_tokens":
        raise ValueError("output cut at max_tokens")
    return parse_json(text), res.get("usage", {})


def nums_ok(text, allowed_text):
    """מספר שלא מופיע במקורות — פסול (כולל עיגולים: 6.52 → 6.5). תאריכים, שעות ושנים — לא נבדקים."""
    bad = unknown_numbers(text, allowed_text)
    return not bad, bad


META = re.compile(r"שנמסר|שסופק|נמסרו לי|שברשותי|שבידי|בנתונים שבידי|אין בידי|לפי הנתונים ש|לא נמצאו נתוני|לא נכלל בנתונים|"
                  r"אינו מופיע בנתונים|העובדות שקיבלתי|\bnull\b|\bfacts\b", re.I)


# 23.12: "אנתרופיק היא חברה פרטית" — כל המניות בתיק נסחרות; משפט כזה נמחק (salvage) או נכתב מחדש
PRIVATE_RX = re.compile(r"חבר(?:ה|ות) פרטי(?:ת|ות)|אינ(?:ה|ן|ו) נסחר(?:ת|ות)?|לא נסחר(?:ת|ות)? בבורסה")


def clean_bad(t):
    """ביטויים אסורים + הערות של המודל על הנתונים עצמם ('לפי הנתונים שברשותי') — אסור באתר ציבורי."""
    low = t.lower()
    return not any(f in low for f in FORBIDDEN) and not META.search(t) and not _cn().SRC_NOTE_RX.search(t) and not PRIVATE_RX.search(t)


# ---------------------------------------------------------------- 1. איסוף
# ---------------------------------------------------------------- שער קישורים (קישור ישיר וחי בלבד)
LINKCACHE = "data/linkcache.json"
LINKCACHE_MAX = 6000


def load_checker():
    return lk.Checker(dict(load(LINKCACHE).get("cache") or {}))


def save_checker(ck):
    c = dict(list(ck.cache.items())[-LINKCACHE_MAX:])
    (ROOT / LINKCACHE).write_text(json.dumps({"cache": c}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def direct_pool(items=()):
    """מאגר כתבות ישירות לאיתור קישור ישיר במקום הפניית Google News: 10 הימים של 'החדשות החמות' (ארה״ב וישראל) + ידיעות ישירות שנאספו."""
    pool = []
    for f in ("data/hotnews.json", "data/hotnews_il.json"):
        for r in load(f).get("days", []):
            pool += [{"title": i["title"], "src": i["src"], "link": i["link"], "_d": r["date"]} for i in r.get("items", []) if lk.host_ok(i.get("link"))]
    pool += [{"title": x["title"], "src": x["src"], "link": x["link"], "_d": x["date"]} for x in items if lk.host_ok(x.get("link"))]
    return pool


def _dkey(x):
    try:
        return dt.datetime.strptime(x["date"], "%d.%m.%Y").toordinal()
    except (KeyError, ValueError):
        return 0


def link_gate_items(items, pool, ck, old_links=()):
    """הפניית GN → קישור ישיר מהפידים (או הסרה). ידיעה חדשה נשארת רק אם הכתבה חיה (החדשות קודם, עד מכסת הריצה);
    ידיעה שכבר מוצגת (old_links) — נשארת אלא אם מתה."""
    out = {}
    for x in items.values():
        if lk.is_gn(x["link"]):
            l = lk.match_direct(x, pool)
            if l:
                x = dict(x, link=l); ck.stats["replaced"] += 1
        out[x["id"]] = x
    old_links = set(old_links)
    order = sorted(out.values(), key=lambda x: (x["link"] in old_links, -_dkey(x)))
    for x in order:
        if x["link"] in old_links:
            if not ck.keep_visible(x["link"]):
                ck.stats["hidden"] += 1; out.pop(x["id"])
        elif not ck.publishable(x["link"]):
            ck.stats["dropped"] += 1; out.pop(x["id"])
    return out


def review_published(ck, pool):
    """ידיעות שכבר בעמוד החדשות (content/news): מהישנה לחדשה, במסגרת המכסה. קישור מת או הפניית Google שלא נפתרה — מסומנת hide (הקובץ נשמר; המניפסט מדלג עליה)."""
    rows = []
    for p in (ROOT / "content/news").glob("*.json"):
        try:
            n = json.loads(p.read_text(encoding="utf-8"))
            rows.append((dt.datetime.strptime(n.get("d", ""), "%d.%m.%Y").toordinal(), p.name, p, n))
        except Exception:  # noqa: BLE001
            continue
    for _, _, p, n in sorted(rows, key=lambda r: r[:2]):
        if n.get("hide") or not n.get("url"):
            continue
        u, changed = n["url"], False
        if lk.is_gn(u):
            l = lk.match_direct({"title": n.get("title"), "src": n.get("src"), "_d": n.get("d")}, pool)
            if l:
                n["url"], changed = l, True; ck.stats["replaced"] += 1
        if not ck.keep_visible(n["url"]):
            n["hide"], n["hide_why"], changed = True, "dead", True
            ck.stats["hidden"] += 1
        elif not _cn().allowed(n.get("src", ""), n["url"]):
            n["hide"], n["hide_why"], changed = True, "source", True  # מקור שאינו ברשימה / חומת תשלום — הקובץ נשמר
        if changed:
            p.write_text(json.dumps(n, ensure_ascii=False, indent=1), encoding="utf-8")


def collect(now):
    rel = load("config/relations.json")
    research = load("data/research.json").get("tickers", {})
    ok = cr.allowed_fn()
    days = rel.get("days", 3)
    per_q = rel.get("per_query", 3)
    junk = re.compile(r"stock price, news, quote|quote & history|stock quote|price today", re.I)
    cutoff = now - dt.timedelta(days=days + 1)
    items = {}  # id -> item

    def add(t, kind, via, why_rel, date, title, src, link):
        i = hid(t, link)
        if i not in items:
            items[i] = {"id": i, "t": t, "kind": kind, "via": via, "rel": why_rel, "date": date,
                        "title": title, "src": src, "link": link}

    for t, r in research.items():
        for n in (r.get("news") or [])[:6]:
            try:
                d = dt.datetime.strptime(n[0] + " " + n[1], "%d.%m.%Y %H:%M").replace(tzinfo=IL)
            except (ValueError, IndexError):
                continue
            if d >= now - dt.timedelta(days=10):
                add(t, "direct", "", "", n[0], n[2], n[3], n[4])

    q_cache = {}

    def search(q):
        if q not in q_cache:
            try:
                res = cr.gnews(q, days, False)
            except Exception:  # noqa: BLE001
                res = []
            res = [x for x in res if ok(x["src"], x.get("link", "")) and not junk.search(x["title"]) and x["t"] >= cutoff]
            res.sort(key=lambda x: x["t"], reverse=True)
            picked = []
            for x in res:
                w = cr.words(x["title"])
                if any(len(w & cr.words(p["title"])) / max(1, min(len(w), len(cr.words(p["title"])))) >= 0.5 for p in picked):
                    continue
                picked.append(x)
                if len(picked) >= per_q:
                    break
            q_cache[q] = picked
        return q_cache[q]

    from concurrent.futures import ThreadPoolExecutor
    qs = sorted({r["q"] for lst in rel.get("related", {}).values() for r in lst} | {th["q"] for th in rel.get("themes", [])})
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(search, qs))
    for t, lst in rel.get("related", {}).items():
        for r in lst:
            for x in search(r["q"]):
                add(t, "related", r["q"], r["why"], x["t"].strftime("%d.%m.%Y"), x["title"], x["src"], x["link"])
    for th in rel.get("themes", []):
        for x in search(th["q"]):
            for t in th["t"]:
                add(t, "related", th["he"], f"נושא: {th['he']}", x["t"].strftime("%d.%m.%Y"), x["title"], x["src"], x["link"])
    return items


# ---------------------------------------------------------------- 1ב. מניות ישראל — ידיעות ישירות לכל חברה (קובץ נפרד)
IL_DAYS = 10
IL_PER = 6


def collect_il(now, fetch=None):
    """ידיעות ישירות למניות config/israel.json: Google News בעברית (שדה queries), 10 ימים, מקורות מאושרים בלבד,
    ורק אם אחד הכינויים מופיע (מילה שלמה) בכותרת או בתיאור. מחזיר id -> ידיעה, באותו מבנה של collect()."""
    import urllib.parse
    import collect_news as cn
    cfg = load("config/israel.json").get("stocks", {})
    if fetch is None:
        def fetch(q):
            import feedpool  # 23.12 (המשתמש): מהאתרים עצמם — Google News אוסר על תוכנות (robots.txt)
            if not feedpool.use_google():
                return feedpool.search(q, IL_DAYS, he=True)
            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}+when:{IL_DAYS}d&hl=he&gl=IL&ceid=IL:he"
            return cn.parse(cn.get(url), "")
    cutoff = now - dt.timedelta(days=IL_DAYS)
    items = {}
    from concurrent.futures import ThreadPoolExecutor

    def one(t):
        st = cfg[t]
        aliases = [st["he"]] + list(st.get("aliases", []))
        got = {}
        for q in st.get("queries") or [st["he"]]:
            try:
                res = fetch(f'"{q}"')
            except Exception:  # noqa: BLE001
                continue
            for x in res:
                if x["t"] < cutoff or not cn.allowed(x["src"], x.get("link", "")) or any(cn._sub(o, x["src"].lower()) for o in cn.OPINION_SRC):
                    continue
                txt = x["title"] + " " + x.get("desc", "")
                if not any(cn.alias_hit(txt, a) for a in aliases):
                    continue
                got.setdefault(x["link"], x)
        rows = sorted(got.values(), key=lambda x: x["t"], reverse=True)
        picked = []
        for x in rows:  # בלי כפילויות כמעט-זהות
            w = cr.words(x["title"])
            if any(len(w & cr.words(p["title"])) / max(1, min(len(w), len(cr.words(p["title"])))) >= 0.6 for p in picked):
                continue
            picked.append(x)
            if len(picked) >= IL_PER:
                break
        return t, picked
    with ThreadPoolExecutor(4) as ex:
        for t, picked in ex.map(one, list(cfg)):
            for x in picked:
                i = hid(t, x["link"])
                items[i] = {"id": i, "t": t, "kind": "direct", "via": "", "rel": "", "date": x["t"].astimezone(IL).strftime("%d.%m.%Y"),
                            "title": x["title"], "src": x["src"], "link": x["link"]}
    return items


def main_il(now, key, model, log, fetch=None, ck=None):
    """מניות ישראל → data/company_news_il.json. לא נוגע ב-content/news ובעמוד החדשות הראשי."""
    cfg = load("config/israel.json").get("stocks", {})
    names = {t: v["he"] for t, v in cfg.items()}
    items = shortlist(collect_il(now, fetch))
    if ck is not None:
        old = {r[6] for t in (load("data/company_news_il.json").get("tickers") or {}).values() for k in ("direct", "related") for r in t.get(k, [])}
        items = link_gate_items(items, direct_pool(items.values()), ck, old)
    counts = {t: sum(1 for x in items.values() if x["t"] == t) for t in cfg}
    log["il_items"] = counts
    cache = process(items, names, key, model, log) if key and items else load_cache()
    cn = company_news(items, cache, now)
    (ROOT / "data/company_news_il.json").write_text(json.dumps(
        {"generated": now.isoformat(timespec="minutes"), "tickers": cn}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return cn


# ---------------------------------------------------------------- 2. עיבוד לכל חברה
PROMPT_ITEMS = """אתה עורך חדשות פיננסיות בעברית לאתר מחקר מניות. לכל ידיעה ברשימה (JSON) כתוב:
- "he": תרגום של הכותרת לעברית תקינה, נאמן למקור. בלי להוסיף פרטים.
- "why": משפט אחד קצר — מה הידיעה אומרת לחברה שבשדה company (בהקשר של השדה relation, אם יש). בלי מספרים שאינם בכותרת, בלי המלצות, בלי תחזיות מחיר.
- "tone": "pos" אם הידיעה חיובית לחברה, "neg" אם שלילית, "neu" אם ניטרלית או לא ברורה.
- "impact": 1 (שולי), 2 (רלוונטי), 3 (מהותי לחברה).
אם הידיעה לא באמת קשורה לחברה — impact 0.
בקיצורים עבריים השתמש בגרשיים ״ (מנכ״ל, ארה״ב) ולא במירכאות ".
כל המניות בתיק נסחרות בבורסה (גם אנתרופיק) — אל תתאר אף אחת מהן כחברה פרטית.
החזר JSON בלבד: רשימה של אובייקטים {{"id": "...", "he": "...", "why": "...", "tone": "...", "impact": 0}}.

<items>
{items}
</items>"""


def load_cache():
    """המטמון נטען עם ניקוי משפטים משובשים (אות לטינית בתוך מילה עברית): כותרת שהתרוקנה → הידיעה נחשבת 'לא טובה' (כמו הסבר שנפסל) ולא מוצגת."""
    c = load("data/news_ai_cache.json", {})
    for v in c.values():
        if isinstance(v, dict) and (garble.has(v.get("he", "")) or garble.has(v.get("why", ""))):
            v["he"] = garble.scrub_text(v.get("he", ""), "news.cache.he")
            v["why"] = garble.scrub_text(v.get("why", ""), "news.cache.why")
            if not v["he"] or not v["why"]:
                v["he"] = v["why"] = ""
    for k in list(c):  # 21.12.2026: הערות על המקור ("אך הכותרת אינה מציינת...") — מוסרות; הסבר שכולו הערה — מוסבר מחדש
        v = c[k]
        if isinstance(v, dict) and v.get("why"):
            w = _cn().strip_source_notes(v["why"])
            if w:
                v["why"] = w
            else:
                c.pop(k)
    return c


def process(items, names, key, model, log):
    cache = load_cache()
    todo = [x for x in items.values() if x["id"] not in cache]
    batches = [todo[i:i + 25] for i in range(0, len(todo), 25)]

    def run(batch):
        payload = [{"id": x["id"], "company": names.get(x["t"], x["t"]), "relation": x["rel"], "title": x["title"], "source": x["src"]}
                   for x in batch]
        try:
            return batch, ask_json(PROMPT_ITEMS.format(items=json.dumps(payload, ensure_ascii=False)), key, model), None
        except Exception as e:  # noqa: BLE001
            return batch, (None, None), e
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(4) as ex:
        results = list(ex.map(run, batches))
    for bi, (batch, (out, usage), err) in enumerate(results):
        if err:
            log["errors"].append(f"items batch {bi}: {err}")
            continue
        log["usage"].append(usage)
        by = {x["id"]: x for x in batch}
        for o in out if isinstance(out, list) else []:
            x = by.get(str(o.get("id")))
            if not x:
                continue
            he, why = str(o.get("he", "")).strip(), _cn().strip_source_notes(o.get("why", ""))
            good = bool(HEB.search(he)) and nums_ok(he + " " + why, x["title"])[0] and clean_bad(he + why)
            if not good and HEB.search(he) and nums_ok(he, x["title"])[0] and clean_bad(he):  # 22.12: רק ההסבר פגום — מוחקים את המשפט הפגום
                import salvage
                why2, _ = salvage.drop_bad_sentences(why, x["title"], None, None, lambda t: [] if clean_bad(t) else ["אסור"])
                if why2 and nums_ok(why2, x["title"])[0] and clean_bad(why2):
                    why, good = why2, True
            cache[x["id"]] = {"he": he if good else "", "why": why if good else "",
                              "tone": o.get("tone") if o.get("tone") in ("pos", "neg", "neu") else "neu",
                              "impact": int(o.get("impact") or 0) if str(o.get("impact", "0")).isdigit() else 1,
                              "ts": dt.date.today().isoformat()}
            if not good:
                log["rejected"] += 1
    # מטמון: 14 יום
    lim = (dt.date.today() - dt.timedelta(days=14)).isoformat()
    cache = {k: v for k, v in cache.items() if v.get("ts", "") >= lim}
    (ROOT / "data/news_ai_cache.json").write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return cache


SHORTLIST = 8  # לכל (מניה, סוג): הידיעות החדשות ביותר שנשלחות למודל. באתר מוצגות עד 6; שתיים נוספות מכסות ידיעה שהמודל פוסל כלא קשורה


def shortlist(items, per=SHORTLIST):
    """מוסברות (ומוצגות) רק ידיעות שיכולות להופיע באתר: הכי חדשות לכל (מניה, סוג) — לא כל מה שנאסף, וכך אין עלות מודל על ידיעה שלא תוצג."""
    def key(x):
        try:
            return dt.datetime.strptime(x["date"], "%d.%m.%Y").toordinal()
        except (KeyError, ValueError):
            return 0
    out, n = {}, {}
    for x in sorted(items.values(), key=key, reverse=True):
        g = (x["t"], x["kind"])
        if n.get(g, 0) < per:
            n[g] = n.get(g, 0) + 1
            out[x["id"]] = x
    return out


def company_news(items, cache, now):
    out = {}
    for x in sorted(items.values(), key=lambda x: dt.datetime.strptime(x["date"], "%d.%m.%Y"), reverse=True):
        c = cache.get(x["id"], {})
        if c and c.get("impact", 1) == 0:
            continue  # המודל קבע שלא קשור
        row = [x["date"], c.get("he") or x["title"], c.get("why", ""), c.get("tone", ""), c.get("impact", 0),
               x["src"], x["link"], x["via"], x["title"], x["rel"]]
        o = out.setdefault(x["t"], {"direct": [], "related": []})
        lst = o[x["kind"]]
        if len(lst) < 6:
            lst.append(row)
    for o in out.values():  # הקשורות: קודם המהותיות
        o["related"].sort(key=lambda r: (-(r[4] or 0), -dt.datetime.strptime(r[0], "%d.%m.%Y").toordinal()))
    return out


# ---------------------------------------------------------------- 3. עמוד החדשות הראשי
PROMPT_MAIN = """אתה עורך ראשי של עמוד החדשות באתר מחקר מניות בעברית. התאריך: {today}.
התיק: {portfolio} (כל המניות בתיק נסחרות בבורסה, גם אנתרופיק — אף אחת מהן אינה חברה פרטית)
מועמדות (JSON) — ידיעות מהיומיים האחרונים, עם עיבוד ראשוני. ידיעות שכבר פורסמו באתר (אל תחזור עליהן): {existing}

<candidates>
{cands}
</candidates>

<prices>
{prices}
</prices>

בחר עד {n} ידיעות — המהותיות ביותר לתיק (אירועים, לא ניתוחי דעה), בלי כפילויות (אותו סיפור ממקורות שונים = ידיעה אחת).
לכל ידיעה כתוב:
- "id": מזהה המועמדת העיקרית.
- "title": כותרת בעברית, עניינית.
- "sum": 1–2 משפטים — מה קרה, רק לפי הכותרות של המועמדות. מותר לציין תנועת מניה מ-prices.
- "impact": משפט אחד — אילו מניות בתיק מושפעות ולמה (שמות בעברית).
- "macro": משפט אחד — ההקשר הרחב. בלי מספרים חדשים.
- "t": רשימת טיקרים מהתיק שמושפעים (רק מהרשימה).
- "eff": לכל טיקר ב-t — "+" חיובי, "-" שלילי, "±" לא ברור.
- "tone": "pos" / "neg" / "warn" (סיכון) / "acc" (ניטרלי).
- "cat": קטגוריה קצרה (שבבים, ענן, אנרגיה, מאקרו, פינטק, ביטחון, זיכרון, תוכנה...).
כללים: כל מספר חייב להופיע בכותרות המועמדות או ב-prices. בלי המלצות קנייה/מכירה ובלי תחזיות מחיר.
בקיצורים עבריים השתמש בגרשיים ״ ולא במירכאות ".
החזר JSON בלבד: רשימה של אובייקטים."""


def main_news(items, cache, names, now, key, model, mode, log):
    portfolio = load("content/site/meta.json").get("portfolio", [])
    stocks = load("data/stocks.json").get("tickers", {})
    hot = load("data/hotnews.json").get("days", [])
    recent = {now.strftime("%d.%m.%Y"), (now - dt.timedelta(days=1)).strftime("%d.%m.%Y")}
    cands = {}
    for x in items.values():
        c = cache.get(x["id"], {})
        if x["date"] in recent and c.get("impact", 0) >= 2:
            if paywall.host_pay(x["link"]) or not _cn().allowed(x["src"], x["link"]):
                continue  # 16.12: כרטיסים מ-Seeking Alpha / TradingView / Bloomberg עקפו את רשימת המקורות
            k = hid(x["link"])
            cands.setdefault(k, {"id": k, "title": x["title"], "he": c.get("he", ""), "source": x["src"], "link": x["link"], "date": x["date"], "tickers": []})
            cands[k]["tickers"].append(x["t"])
    for d in hot[:2]:
        for it in d.get("items", [])[:10]:
            if paywall.host_pay(it.get("link")) or it.get("pay") or not _cn().allowed(it.get("src", ""), it.get("link", "")):
                continue  # חומת תשלום / מקור שלא ברשימה — לא מפרסמים כידיעה
            k = hid(it.get("link", ""))
            cands.setdefault(k, {"id": k, "title": it.get("title"), "he": "", "source": it.get("src"), "link": it.get("link"),
                                 "date": d.get("date"), "tickers": []})
    if not cands:
        log["main"] = "no candidates"
        return []
    news_dir = ROOT / "content/news"
    existing, existing_urls, week_titles = [], set(), []
    for p in news_dir.glob("*.json"):
        try:
            n = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        existing_urls.add(n.get("url", ""))
        if n.get("d") in recent or n.get("d") == (now - dt.timedelta(days=2)).strftime("%d.%m.%Y"):
            existing.append(n.get("title", ""))
        try:
            if (now.date() - dt.datetime.strptime(n.get("d", ""), "%d.%m.%Y").date()).days <= 7 and not n.get("hide"):
                week_titles.append(n.get("title", ""))
        except ValueError:
            pass
    cands = {k: v for k, v in cands.items() if v["link"] not in existing_urls}
    # ריצה כל שעה: בלי מועמדים חדשים מאז הריצה הקודמת (מצב live) — אין קריאה למודל (עלות)
    sig = hashlib.sha1(("|".join(sorted(cands)) + "|" + mode).encode()).hexdigest()
    sig_p = ROOT / "data/news_main_sig.json"
    if mode == "live" and load("data/news_main_sig.json").get("sig") == sig:
        log["main"] = "unchanged candidates — skipped model call"
        return []
    prices = {t: {"price": s["px"]["last"], "d1": f"{s['px'].get('d1', 0):+.2f}%", "date": s.get("pxDate", "")[:5]}
              for t, s in stocks.items() if t in portfolio and s.get("px", {}).get("last")}
    prompt = PROMPT_MAIN.format(today=now.strftime("%d.%m.%Y"),
                                portfolio=", ".join(f"{t} ({names.get(t, t)})" for t in portfolio),
                                existing=json.dumps(existing, ensure_ascii=False),
                                cands=json.dumps(list(cands.values())[:45], ensure_ascii=False),
                                prices=json.dumps(prices, ensure_ascii=False), n=6)
    try:
        out, usage = ask_json(prompt, key, model)
        log["usage"].append(usage)
    except Exception as e:  # noqa: BLE001
        log["errors"].append(f"main: {e}")
        return []
    sig_p.write_text(json.dumps({"sig": sig}), encoding="utf-8")
    allowed_base = json.dumps(prices)
    res = []
    for i, o in enumerate(out if isinstance(out, list) else []):
        c = cands.get(str(o.get("id")))
        if not c:
            continue
        for f in ("sum", "impact", "macro"):  # בלי הערות על המקור ("הכותרת אינה מפרטת...")
            if o.get(f):
                o[f] = _cn().strip_source_notes(o[f])
        txt = " ".join(str(o.get(k, "")) for k in ("title", "sum", "impact", "macro"))
        # 28.12: מספר מהתקציר העברי של המועמד ("he") נפסל כ"לא במקור" (ברקליס: 14%) — גם התקציר הוא מקור
        allowed = allowed_base + " " + " ".join(x["title"] + " " + (x.get("he") or "") for x in cands.values()) + " " + now.strftime("%d.%m.%Y")
        good, bad = nums_ok(txt, allowed)
        ts = [t for t in (o.get("t") or []) if t in portfolio]
        if not ts:  # ידיעה בלי מניה מהתיק — דילוג, לא פסילה (28.12: נרשמה כ"נפסלה" עם רשימת שגיאות ריקה)
            log.setdefault("skipped", []).append(f"main item not portfolio: {o.get('title', '')[:60]}")
            continue
        why = (["מספרים: " + ", ".join(bad[:5])] if not good else []) + (["ביטוי אסור/הערה"] if not clean_bad(txt) else []) + \
              (["כותרת לא בעברית"] if not HEB.search(str(o.get("title", ""))) else []) + (["בלי תקציר"] if not str(o.get("sum", "")).strip() else [])
        if why:
            log["errors"].append(f"main item rejected: {o.get('title', '')[:60]} {why}")
            continue
        if any(same_story(o["title"], w) for w in week_titles + [r["title"] for r in res]):
            log["errors"].append(f"main item duplicate: {o.get('title', '')[:60]}")  # 16.12: אותו סיפור 4 ימים ברצף
            continue
        k = int(now.strftime("%Y%m%d")) * 100 + 50 + i
        res.append({"cat": str(o.get("cat", ""))[:20], "d": now.strftime("%d.%m.%Y"),
                    "eff": {t: (o.get("eff") or {}).get(t, "±") for t in ts},
                    "impact": str(o.get("impact", "")), "k": k, "macro": str(o.get("macro", "")),
                    "src": c["source"], "sum": str(o.get("sum", "")), "t": ts, "title": str(o["title"]),
                    "tone": o.get("tone") if o.get("tone") in ("pos", "neg", "warn", "acc") else "acc",
                    "url": c["link"], "auto": True})
    if mode == "live" and res:
        # מספור ייחודי מול קבצים קיימים מאותו יום
        taken = {p.stem for p in news_dir.glob("*.json")}
        for n in res:
            while f"a{n['k']}" in taken:
                n["k"] += 1
            taken.add(f"a{n['k']}")
            (news_dir / f"a{n['k']}.json").write_text(json.dumps(fix_signs_obj(n), ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def _cn():
    import collect_news as cn
    return cn


def _words(t):
    return {w for w in re.sub(r"[^\u0590-\u05ffA-Za-z0-9 ]", " ", str(t or "")).lower().split() if len(w) > 2}


def same_story(a, b, thr=0.6):
    """שתי כותרות עבריות על אותו סיפור: חפיפת מילים ≥ thr מהכותרת הקצרה."""
    wa, wb = _words(a), _words(b)
    return bool(wa and wb) and len(wa & wb) / min(len(wa), len(wb)) >= thr


def prune_old(now):
    """חדשות מעל 10 ימים — נמחקות (חוץ מדוחות). המשתמש, 30.11."""
    lim = now.date() - dt.timedelta(days=10)
    gone = []
    for p in (ROOT / "content/news").glob("*.json"):
        try:
            n = json.loads(p.read_text(encoding="utf-8"))
            d = dt.datetime.strptime(n.get("d", ""), "%d.%m.%Y").date()
        except Exception:  # noqa: BLE001
            continue
        if d < lim and "דוח" not in n.get("cat", ""):
            p.unlink()
            gone.append(p.name)
    return gone


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--news-mode", type=str.lower, choices=["draft", "live"], default="draft")
    ap.add_argument("--model", default=os.environ.get("BRIEF_MODEL") or "claude-haiku-5-5")
    ap.add_argument("--no-fetch", action="store_true", help="לבדיקה: בלי חיפוש חדשות קשורות")
    a = ap.parse_args()
    now = dt.datetime.now(IL)
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from ai_schedule import news_model_allowed
    turn = news_model_allowed()  # לא תור של המודל: האיסוף והכותרות ממשיכים, ההסברים (cache) והעמוד הראשי ממתינים לריצה הבאה
    names = {p.stem: (load(f"content/companies/{p.stem}.json").get("he") or p.stem) for p in (ROOT / "content/companies").glob("*.json")}
    log = {"generated": now.isoformat(timespec="minutes"), "model": a.model, "usage": [], "errors": [], "rejected": 0}

    if a.no_fetch:
        rel = load("config/relations.json")
        rel["related"], rel["themes"] = {}, []
    items = collect(now) if not a.no_fetch else {}
    if a.no_fetch:
        research = load("data/research.json").get("tickers", {})
        for t, r in research.items():
            for n in (r.get("news") or [])[:6]:
                i = hid(t, n[4])
                items[i] = {"id": i, "t": t, "kind": "direct", "via": "", "rel": "", "date": n[0], "title": n[2], "src": n[3], "link": n[4]}
    log["items_collected"] = len(items)
    items = shortlist(items)
    ck = load_checker()
    old = {r[6] for t in (load("data/company_news.json").get("tickers") or {}).values() for k in ("direct", "related") for r in t.get(k, [])}
    items = link_gate_items(items, direct_pool(items.values()), ck, old)
    log["items"] = len(items)
    cache = process(items, names, key, a.model, log) if key and turn else load_cache()
    log["model_turn"] = bool(turn)
    if not key:
        log["errors"].append("אין ANTHROPIC_API_KEY — חדשות בלי תרגום ובלי עיבוד")
    cn = company_news(items, cache, now)
    (ROOT / "data/company_news.json").write_text(json.dumps(
        {"generated": now.isoformat(timespec="minutes"), "tickers": cn}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    try:  # מניות ישראל: כישלון לא מפיל את הצעד
        if not a.no_fetch:
            main_il(now, key if turn else "", a.model, log, ck=ck)
    except Exception as e:  # noqa: BLE001
        log["errors"].append(f"il: {e}")
    review_published(ck, direct_pool(items.values()))
    log["links"] = ck.summary()
    save_checker(ck)
    if key and not turn:  # עמוד החדשות הראשי והטיוטה נשארים כפי שהיו; ריצה זו רק רעננה את הכותרות
        print(json.dumps({"model_turn": False, "items": log.get("items")}, ensure_ascii=False))
        return 0
    main_items = main_news(items, cache, names, now, key, a.model, a.news_mode, log) if key else []
    log["main_items"] = len(main_items)
    if a.news_mode == "live":
        log["pruned"] = prune_old(now)
        nm = load("content/site/newsmeta.json")
        if nm and main_items:
            nm["updated"] = now.strftime("%d.%m.%Y")
            (ROOT / "content/site/newsmeta.json").write_text(json.dumps(fix_signs_obj(nm), ensure_ascii=False, indent=1), encoding="utf-8")
    (ROOT / "data/news_draft.json").write_text(json.dumps({"log": log, "main": main_items}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in log.items() if k != "usage"}, ensure_ascii=False)[:1500])
    return 0


if __name__ == "__main__":
    sys.exit(main())
