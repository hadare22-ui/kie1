#!/usr/bin/env python3
"""עדכון אוטומטי של אירועים קריטיים (המשתמש, 23.12.2026: "עדכון אוטומטי של דברים קריטים וחשובים, כמו שהיה עם איזנקוט").

רץ אחרי החדשות החמות והניתוח המלא (3 פעמים ביום, news.yml), ואחת ליום גם כשומר טריות.

1. זיהוי: ידיעה "עיקרית" מהחדשות החמות (ארה״ב וישראל) שהיא אירוע שמשנה תמונה —
   - מאקרו ישראל: ממשלה/שר אוצר/בחירות, ריבית בנק ישראל, אינפלציה, דירוג אשראי, תקציב/גירעון, מלחמה/הפסקת אש;
   - חברה (בתיק או מ-16 המניות הישראליות): דוח, חוזה/עסקה/רכישה/מיזוג, הנהלה, סכסוך עבודה, רגולציה/תביעה, הנפקה/דיבידנד;
   - תחזית של בית השקעות למדד (יעד ל-S&P 500 וכו').
2. עדכון: רק הקטעים שהאירוע משנה —
   - עמוד ישראל (content/site/ilmarket.json): הפרק הרלוונטי נכתב מחדש כמצב נוכחי — משפטים שהתיישנו מוחלפים, השאר נשמר;
   - עמוד חברה ישראלית: שורה בציר האירועים (content/il-stocks/<T>.json → tl) ופסקת "מה קרה החודש" (s_market);
   - עמוד חברה אמריקאית: שורה בציר האירועים (content/stocks/<T>.json → tl);
   - תחזיות בתי ההשקעות (content/site/outlook.json).
   המקור לכל עדכון: הכתבה המלאה (data/news_deep*.json) או ההסבר והתקצירים. כל מספר חייב להופיע במקור או בטקסט הקודם;
   משפט פגום נמחק (salvage), ואם עדיין נכשל — ניסיון אחד במודל חזק יותר. מה שלא עבר — לא נכתב, ונרשם ב-data/events.json.
3. שומר טריות (--guard): פרק בעמוד ישראל שלא עודכן מעל GUARD_DAYS — מתעדכן מהניתוחים המלאים של הימים האחרונים שנוגעים בו.

ציון הכדאיות והתרחישים — לא משתנים אוטומטית; אירוע שמצדיק בדיקה שלהם נרשם ב-review (ומופיע בבדיקת התקינות).
שימוש: python3 scripts/events.py [--guard] [--dry]
"""
import argparse
import datetime as dt
import difflib
import json
import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
TZ = dt.timezone(dt.timedelta(hours=2))
STATE = "data/events.json"
MAX_CALLS = int(os.environ.get("EVENTS_MAX_CALLS") or 8)  # קריאות מודל לריצה (תקרת עלות)
GUARD_DAYS = 10
TL_CATS = ("report", "deal", "product", "analyst", "macro", "reg", "capital", "strategy")

# ---------------------------------------------------------------- סיווג
MACRO_IL = [
    ("gov", "geo", r"ראש הממשלה|ממשלה חדשה|הושבע|קואליצי|שר האוצר|שרת האוצר|בחירות|פיזור הכנסת|prime minister|sworn in|coalition|finance minister|election"),
    ("rate", "geo", r"ריבית בנק ישראל|הוועדה המוניטרית|החלטת הריבית|הנגיד|Bank of Israel|interest rate decision|\bBoI\b"),
    ("cpi", "geo", r"מדד המחירים|אינפלציה|\bCPI\b|inflation"),
    ("rating", "debt", r"דירוג האשראי|דירוג החוב|Moody|Fitch|S&P Global Ratings|credit rating|sovereign rating"),
    ("budget", "debt", r"תקציב המדינה|תקציב 20\d\d|הגירעון|גירעון|חוק ההסדרים|state budget|deficit"),
    ("war", "geo", r"מלחמה|הפסקת אש|הפסקת האש|תקיפה באיראן|חיזבאללה|חמאס|ceasefire|\bwar\b|airstrike|Hezbollah|Hamas"),
    ("vc", "vc", r"הייטק|הון סיכון|גיוסי|אקזיט|venture capital|high-tech|funding round|\bexit\b"),
    ("tase", "tase", r"הבורסה בתל אביב|ת\"א-?35|ת״א-?35|ת\"א-?125|ת״א-?125|הנפקה ראשונית|TA-35|TA-125|Tel Aviv Stock Exchange"),
    ("bonds", "bonds", r"אג\"ח קונצרני|אג״ח קונצרני|גיוסי חוב|הסדר חוב|corporate bond"),
]
COMPANY = (r"דוח רבעוני|דוחות|תוצאות|הכנסות|רווח נקי|הנחיה|חוזה|עסקה|הסכם|רכיש|רוכשת|ימכור|תמכור|מיזוג|"
           r"מנכ\"ל|מנכ״ל|יו\"ר|יו״ר|התפטר|מינוי|סכסוך|שביתה|עיצומים|פיטורי|תביעה|קנס|חקירה|רגולט|רשות ניירות ערך|"
           r"הנפקה|דיבידנד|רכישה עצמית|בעל עניין|בעלת עניין|"
           r"earnings|results|revenue|guidance|contract|deal|agreement|acquir|merger|CEO|resign|appoint|strike|lawsuit|"
           r"probe|investigation|fine|regulator|offering|dividend|buyback|stake")
OUTLOOK = r"(?:price target|year-end target|target for|יעד).{0,40}(?:S&P 500|STOXX|Nikkei|Nifty|KOSPI|Hang Seng|TAIEX|ת\"א|ת״א)|(?:S&P 500|STOXX|Nikkei|Nifty|KOSPI|Hang Seng).{0,40}(?:target|יעד)"
REVIEW = r"דוח רבעוני|תוצאות|הנחיה|guidance|results|earnings|מיזוג|רכישה|acquir|merger|מנכ\"ל|מנכ״ל|CEO|הורדת דירוג|downgrade"


def load(p, default=None):
    try:
        return json.loads((ROOT / p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def save(p, obj, like=None):
    """שומר באותו סגנון של הקובץ הקיים (הזחה/דחוס), כדי שההבדל בגיט יהיה רק התוכן."""
    path = ROOT / p
    raw = like if like is not None else (path.read_text(encoding="utf-8") if path.exists() else "")
    if raw.startswith("{\n  "):
        s = json.dumps(obj, ensure_ascii=False, indent=2)
    elif raw.startswith("{\n"):
        s = json.dumps(obj, ensure_ascii=False, indent=1)
    elif raw.startswith('{"') and '": ' not in raw[:80]:
        s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    else:
        s = json.dumps(obj, ensure_ascii=False)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(s + ("\n" if raw.endswith("\n") else ""), encoding="utf-8")
    tmp.replace(path)


def item_text(it):
    return " ".join(str(it.get(k) or "") for k in ("title", "title_he", "what"))


def classify(it, market, il_list, us_list):
    """רשימת (סוג, יעד) לידיעה. רק ידיעות "עיקרי"; בישראל גם "משני" עם מניה מהרשימה."""
    lvl = it.get("level")
    if lvl not in ("עיקרי", "משני"):
        return []
    txt = item_text(it)
    out = []
    tks = [x.get("t") for x in it.get("tickers") or [] if isinstance(x, dict)]
    if market == "il":
        if lvl == "עיקרי":
            for kind, ch, rx in MACRO_IL:
                if re.search(rx, txt, re.I):
                    out.append((kind, "il:" + ch))
        if re.search(COMPANY, txt, re.I):
            for t in tks:
                if t in il_list and (lvl == "עיקרי" or len(tks) <= 2):
                    out.append(("company", "ilco:" + t))
    else:
        if lvl == "עיקרי" and re.search(COMPANY, txt, re.I):
            for t in tks[:2]:
                if t in us_list:
                    out.append(("company", "usco:" + t))
        if re.search(OUTLOOK, txt, re.I):
            out.append(("outlook", "outlook"))
    return out


def deep_for(link, deep):
    for x in deep.values():
        if link in (x.get("link"), x.get("for")):
            return x
    return None


def source_text(it, dp):
    """הטקסט שממנו מותר לכתוב: הכתבה המלאה (אם נקראה) + ההסבר והתקצירים."""
    parts = [it.get("title", ""), it.get("title_he", ""), it.get("what", ""), it.get("why", "")]
    parts += (it.get("ctx") or {}).get("alts", []) + (it.get("ctx") or {}).get("descs", [])
    if dp:
        parts += [dp.get("summary", "")] + list(dp.get("report") or []) + [f"{a}: {b}" for a, b in dp.get("facts") or []]
        parts += [dp.get("behind", "")]
    return "\n".join(str(p) for p in parts if p)


def src_label(it):
    return str(it.get("src") or "").replace("Globes English", "גלובס")


# ---------------------------------------------------------------- מודל
class Budget:
    def __init__(self, n):
        self.left = n


def call(prompt, model, budget, log, max_tokens=3000):
    if budget.left <= 0:
        log.setdefault("skipped_budget", 0)
        log["skipped_budget"] += 1
        return None
    budget.left -= 1
    from auto_brief import ask, parse_json
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        log.setdefault("errors", []).append("אין ANTHROPIC_API_KEY")
        return None
    # 28.12: "no JSON in model output" שלוש פעמים ברצף (תשובה שנקטעה או פרוזה) — ניסיון חוזר אחד עם יותר מקום והוראת JSON מפורשת
    for attempt in (0, 1):
        try:
            p = prompt if not attempt else prompt + "\n\nהחזר אובייקט JSON תקין בלבד, בלי שום טקסט לפניו או אחריו."
            res = ask({"model": model, "max_tokens": max_tokens * (1 + attempt), "messages": [{"role": "user", "content": p}]}, key)
            txt = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
            return parse_json(txt)
        except ValueError as e:
            if attempt or "JSON" not in str(e):
                # 30.12: אבחון — סיבת העצירה וסוף התשובה (נקטעה? טקסט אחרי ה-JSON?)
                tail = (" · " + str(res.get("stop_reason", "")) + " · …" + txt[-80:].replace("\n", " ")) if "txt" in locals() else ""
                log.setdefault("errors", []).append(f"מודל: {str(e)[:120]}{tail}")
                return None
        except Exception as e:  # noqa: BLE001
            log.setdefault("errors", []).append(f"מודל: {str(e)[:160]}")
            return None
    return None


def html_errors(new, old, sources, now, min_ratio=0.6):
    """בדיקות לטקסט שנכתב: עברית, מספרים מהמקור או מהטקסט הקודם, בלי ביטויים אסורים/הערות/מצב מסחר, אורך סביר, תגיות מותרות."""
    from auto_brief import unknown_numbers, FORBIDDEN
    from auto_pages import sentence_extra
    import garble
    errs = []
    plain = re.sub(r"<[^>]+>", " ", new or "")
    if not re.search(r"[\u0590-\u05FF]", plain):
        errs.append("לא בעברית")
    bad = unknown_numbers(plain, (old or "") + "\n" + sources)
    if bad:
        errs.append(f"מספרים שלא במקור: {bad[:4]}")
    if any(f in plain.lower() for f in FORBIDDEN):
        errs.append("ביטוי אסור")
    errs += sentence_extra(plain)
    if garble.find(plain):
        errs.append("טקסט משובש")
    if re.search(r"<(?!/?(p|b|br)\b)[a-z]", new or "", re.I):
        errs.append("תגית HTML אסורה")
    if old and len(plain) < min_ratio * len(re.sub(r"<[^>]+>", " ", old)):
        errs.append("הטקסט התקצר מדי — נמחקו עובדות קיימות")
    return errs


def write_checked(prompt, field, old, sources, now, budget, log, min_ratio=0.6, optional=False):
    """מודל → בדיקה → תיקון אחד → מחיקת משפטים פגומים → מודל חזק. מחזיר (אובייקט, טקסט) או (None, None)."""
    import salvage
    from auto_pages import sentence_extra
    model = os.environ.get("BRIEF_MODEL") or "claude-haiku-5-5"
    fb = ""
    for attempt in range(3):
        m = model if attempt < 2 else salvage.FALLBACK_MODEL
        o = call(prompt + fb, m, budget, log)
        if not isinstance(o, dict):
            continue
        if o.get("changed") is False:
            return o, None
        new = str(o.get(field) or "").strip()
        if optional and not new:
            return o, None
        errs = html_errors(new, old, sources, now, min_ratio)
        if not errs:
            return o, new
        t2, n = salvage.drop_bad_sentences(new, (old or "") + "\n" + sources, None, None, sentence_extra)
        if n and not html_errors(t2, old, sources, now, min_ratio):
            log.setdefault("salvaged", []).append(f"{field}: נמחקו {n} משפטים")
            return o, t2
        fb = "\n\nהניסיון הקודם נפסל: " + "; ".join(errs[:4]) + ". תקן וכתוב מחדש."
    return None, None


# ---------------------------------------------------------------- עדכונים
CH_DESC = {"geo": "גיאופוליטיקה, פוליטיקה, ריבית, אינפלציה ושקל", "debt": "חוב ציבורי, גירעון, תקציב ודירוג אשראי",
           "vc": "הייטק והון סיכון", "inst": "משקיעים מוסדיים", "bonds": "אג\"ח קונצרני", "tase": "הבורסה בתל אביב"}


def update_il_chapter(ch, events, now, budget, log, dry):
    d = load("content/site/ilmarket.json")
    raw = (ROOT / "content/site/ilmarket.json").read_text(encoding="utf-8")
    c = next((x for x in d.get("chapters", []) if x.get("id") == ch), None)
    if not c:
        return False
    html = c["html"]
    m = re.search(r"<div class=\"tbl-wrap\">.*$", html, re.S)  # טבלה (דירוגים) — לא נשלחת למודל ונשמרת כמו שהיא
    tail = m.group(0) if m else ""
    body = html[:m.start()] if m else html
    sources = "\n\n".join(f"[{src_label(it)}, {it['_day']}]\n{source_text(it, dp)}" for it, dp in events)
    prompt = (
        f"אתה עורך את הפרק \"{c.get('title')}\" ({CH_DESC.get(ch, '')}) בעמוד שוק ההון בישראל באתר מחקר בעברית. התאריך היום: {now:%d.%m.%Y}.\n"
        "קיבלת את הפרק הנוכחי (HTML של פסקאות <p>) ואת הידיעות החדשות. עדכן את הפרק כך שיתאר את המצב הנוכחי:\n"
        "- משפט שהידיעות החדשות הופכות ללא נכון או מיושן — החלף אותו בעובדה החדשה (למשל ממשלה שהתחלפה, ריבית שהשתנתה, נתון חדש של אותו מדד).\n"
        "- הוסף את העובדות החדשות החשובות, בסגנון הקיים: עובדה, מספר, ובסוגריים המקור והתאריך (למשל: (גלובס, 21.12.2026)).\n"
        "- את כל שאר המשפטים והמספרים השאר כמו שהם. אל תמחק עובדות שעדיין נכונות.\n"
        "- כל מספר חייב להופיע בפרק הקיים או בידיעות. בלי ניחושים, בלי המלצות, בלי הערות על המקורות או על העבודה.\n"
        "- אל תכתוב על מצב המסחר עצמו (פתוח/סגור כעת). בלי \"עדכון:\" ובלי שכבות תאריכים — טקסט אחד שוטף.\n"
        "- אם הידיעות לא משנות שום דבר בפרק הזה — החזר {\"changed\": false}.\n"
        "החזר JSON בלבד: {\"changed\": true, \"html\": \"...\", \"kpis\": [[\"שם\", \"ערך\", \"מקור ותאריך\"], ...] (רק אם שורה בטבלת המדדים השתנתה; אחרת השמט), \"why\": \"משפט קצר: מה השתנה\"}.\n\n"
        f"שורות המדדים הקיימות: {json.dumps(c.get('kpis') or [], ensure_ascii=False)}\n\nהפרק הנוכחי:\n{body}\n\nהידיעות החדשות:\n{sources}")
    o, new = write_checked(prompt, "html", body, sources, now, budget, log)
    if not o or new is None:
        return False
    c["html"] = new + tail
    k2 = o.get("kpis")
    if isinstance(k2, list) and k2 and all(isinstance(r, list) and len(r) == 3 for r in k2):
        old_names = {r[0] for r in c.get("kpis") or []}
        if not html_errors("<p>" + " ".join(" ".join(map(str, r)) for r in k2) + "</p>", json.dumps(c.get("kpis"), ensure_ascii=False) + body, sources, now, 0):
            new_rows = {r[0]: r for r in k2}
            c["kpis"] = [new_rows.get(r[0], r) for r in c.get("kpis") or []] + [r for r in k2 if r[0] not in old_names]
    srcs = [[f"{src_label(it)}: {it.get('title_he') or it['title']} ({it['_day']})", it["link"]] for it, _ in events if str(it.get("link", "")).startswith("http") and "news.google." not in it["link"]]
    have = {s[1] for s in d.get("sources", [])}
    d["sources"] = [s for s in srcs if s[1] not in have] + d.get("sources", [])
    d["updated"] = f"{now:%d.%m.%Y}"
    log.setdefault("updated", []).append(f"ישראל/{ch}: {str(o.get('why') or '')[:120]}")
    if not dry:
        save("content/site/ilmarket.json", d, raw)
    return True


def day_move(t, day, market):
    """תנועת המניה ביום המסחר של האירוע (או ביום שאחריו, כשהאירוע ביום בלי מסחר)."""
    D = (load("data/israel.json", {}) if market == "il" else load("data/stocks.json", {})).get("tickers", {})
    cd = (D.get(t) or {}).get("cd") or []
    ds = [r[0] for r in cd]
    d0 = dt.datetime.strptime(day, "%d.%m.%Y").date()
    for k in range(0, 4):
        x = (d0 + dt.timedelta(days=k)).strftime("%d.%m")
        if x in ds:
            i = ds.index(x)
            if i > 0 and cd[i - 1][4]:
                return round((cd[i][4] / cd[i - 1][4] - 1) * 100, 2)
            return None
    return None


def update_company(t, market, events, now, budget, log, dry):
    cpath = f"content/il/{t}.json" if market == "il" else f"content/companies/{t}.json"
    spath = f"content/il-stocks/{t}.json" if market == "il" else f"content/stocks/{t}.json"
    c, s = load(cpath), load(spath)
    if c is None or s is None:
        return False
    craw, sraw = (ROOT / cpath).read_text(encoding="utf-8"), (ROOT / spath).read_text(encoding="utf-8")
    he = c.get("he") or t
    tl = s.get("tl") or []
    sources = "\n\n".join(f"[{src_label(it)}, {it['_day']}]\n{source_text(it, dp)}" for it, dp in events)
    auto_old = ""
    mm = re.match(r"\s*(<p data-auto=\"events\">.*?</p>)", c.get("s_market") or "", re.S)
    if mm:
        auto_old = mm.group(1)
    recent = [r[1] for r in tl[:6]]
    prompt = (
        f"אתה עורך את עמוד החברה {he} ({t}) באתר מחקר מניות בעברית. התאריך היום: {now:%d.%m.%Y}.\n"
        "קיבלת ידיעות חדשות על החברה. לכל אירוע מהותי (דוח, חוזה/עסקה/רכישה, הנהלה, סכסוך, רגולציה, הנפקה/דיבידנד) כתוב שורה לציר האירועים:\n"
        "- tl: רשימה של {\"date\": \"dd.mm.yyyy\" (יום האירוע), \"text\": משפט עובדתי אחד עד 300 תווים עם המספרים מהמקור, \"cat\": אחד מ-" + "/".join(TL_CATS) + "}.\n"
        "  רק אירוע שאינו כבר בציר (השורות האחרונות בציר מופיעות למטה). ידיעה שאינה אירוע מהותי בחברה — אל תכלול.\n"
        + ("- para: פסקה אחת (<p>...</p>) של 2–4 משפטים: מה קרה לאחרונה בחברה — האירועים החדשים, ואם קיבלת פסקה קודמת, שלב בה את מה שעדיין רלוונטי. "
           "כל עובדה עם המקור והתאריך בסוגריים.\n" if market == "il" else "")
        + "כל מספר חייב להופיע במקורות. בלי ניחושים, בלי המלצות, בלי הערות על המקורות.\n"
        "- review: true אם האירוע עשוי לשנות את הערכת הכדאיות של החברה (דוח עם הפתעה גדולה, עסקה גדולה ביחס לחברה, החלפת מנכ\"ל, משבר).\n"
        "החזר JSON בלבד: {\"tl\": [...], " + ("\"para\": \"<p>...</p>\", " if market == "il" else "") + "\"review\": false}. אם אין אירוע מהותי: {\"tl\": []}.\n\n"
        f"שורות אחרונות בציר: {json.dumps(recent, ensure_ascii=False)}\n" + (f"הפסקה הקודמת: {auto_old}\n" if auto_old else "") + f"\nהידיעות:\n{sources}")
    o, para = write_checked(prompt, "para", auto_old, sources, now, budget, log, 0, optional=True) if market == "il" else (None, None)
    if market != "il":
        o = None
        fb = ""
        for _ in range(2):
            o = call(prompt + fb, os.environ.get("BRIEF_MODEL") or "claude-haiku-5-5", budget, log)
            if isinstance(o, dict):
                break
    if not isinstance(o, dict):
        return False
    added = []
    for r in o.get("tl") or []:
        if not isinstance(r, dict):
            continue
        txt, cat, day = str(r.get("text") or "").strip()[:320], r.get("cat"), str(r.get("date") or "")
        if not re.fullmatch(r"\d\d\.\d\d\.\d{4}", day) or cat not in TL_CATS or not txt:
            continue
        if html_errors("<p>" + txt + "</p>", "", sources, now, 0):
            continue
        short = day[:6] + day[8:]
        if any(x[0] == short and difflib.SequenceMatcher(None, x[1], txt).ratio() > 0.5 for x in tl):
            continue
        added.append([short, txt, day_move(t, day, market), cat])
    if not added and not para:
        return False
    if added:
        def key(r):
            m = re.fullmatch(r"(\d\d?)\.(\d\d?)\.(\d\d(?:\d\d)?)", str(r[0]).strip())  # שורה ידנית כמו "אחרי 30.12" — בסוף, בלי קריסה (AZRG, 24.12)
            if not m:
                return (0, 0, 0)
            yy = int(m.group(3))
            return (yy + 2000 if yy < 100 else yy, int(m.group(2)), int(m.group(1)))
        s["tl"] = sorted(added + tl, key=key, reverse=True)
    if para and market == "il":
        para = re.sub(r"^<p>", "<p data-auto=\"events\">", para.strip())
        rest = (c.get("s_market") or "")[len(mm.group(0)):] if mm else (c.get("s_market") or "")
        c["s_market"] = para + rest
        srcs = [[f"{src_label(it)} — {it.get('title_he') or it['title']} ({it['_day']})", it["link"]] for it, _ in events if str(it.get("link", "")).startswith("http") and "news.google." not in it["link"]]
        have = {x[1] for x in c.get("sources") or []}
        c["sources"] = [x for x in srcs if x[1] not in have] + (c.get("sources") or [])
    if o.get("review"):
        log.setdefault("review", []).append(f"{t}: {added[0][1][:120] if added else 'אירוע מהותי'}")
    log.setdefault("updated", []).append(f"{t}: {len(added)} שורות בציר" + (" + פסקה" if para else ""))
    if not dry:
        save(spath, s, sraw)
        if para:
            save(cpath, c, craw)
    return True


def update_outlook(events, now, budget, log, dry):
    d = load("content/site/outlook.json")
    raw = (ROOT / "content/site/outlook.json").read_text(encoding="utf-8")
    sources = "\n\n".join(f"[{src_label(it)}, {it['_day']}, {it['link']}]\n{source_text(it, dp)}" for it, dp in events)
    have = [[x["house"], x.get("index"), x.get("target"), x.get("date")] for k in ("us", "eu", "asia", "il") for x in d.get(k, [])]
    prompt = (
        f"התאריך היום: {now:%d.%m.%Y}. מהידיעות למטה, חלץ תחזיות של בתי השקעות למדדי מניות (יעד מספרי למדד לסוף 2027 או ל-12 חודשים).\n"
        "רק יעד שמופיע במפורש בידיעה. לכל יעד: {\"region\": us/eu/asia/il, \"house\", \"index\", \"market\" (לאסיה: שם המדינה בעברית), \"target\" (מספר), "
        "\"why\": 1–2 משפטים בעברית — הנימוק והסיכון כפי שבידיעה, \"date\": dd.mm.yyyy, \"url\"}.\n"
        "תחזית שכבר קיימת ברשימה עם אותו יעד — אל תכלול. החזר JSON בלבד: {\"items\": [...]} (ריק אם אין).\n\n"
        f"קיימות: {json.dumps(have, ensure_ascii=False)}\n\nהידיעות:\n{sources}")
    o = call(prompt, os.environ.get("BRIEF_MODEL") or "claude-haiku-5-5", budget, log, 1500)
    n = 0
    for x in (o or {}).get("items") or [] if isinstance(o, dict) else []:
        try:
            reg, tg = x["region"], float(x["target"])
        except (KeyError, TypeError, ValueError):
            continue
        if reg not in ("us", "eu", "asia", "il") or not re.fullmatch(r"\d\d\.\d\d\.\d{4}", str(x.get("date") or "")):
            continue
        num = f"{tg:,.0f}" if tg >= 1000 else f"{tg:g}"
        if not re.search(re.escape(num) + r"|" + re.escape(f"{tg:g}"), sources):
            continue  # היעד חייב להופיע בידיעה
        if html_errors("<p>" + str(x.get("why") or "") + "</p>", "", sources, now, 0):
            continue
        row = {"house": str(x.get("house") or "")[:60], "index": str(x.get("index") or "")[:40], "target": tg if tg != int(tg) else int(tg),
               "eps": None, "pe": None, "why": str(x.get("why") or "")[:400], "date": x["date"], "url": str(x.get("url") or ""), "via": "press"}
        if reg == "asia":
            row["market"] = str(x.get("market") or "")[:20]
        if not row["house"] or "news.google." in row["url"] or row["url"] not in {it.get("link") for it, _ in events}:
            continue  # 27.12: הקישור חייב להיות אחת הידיעות (ממקור מאושר) — לא כתובת שהמודל המציא או מאתר אחר
        d[reg] = [r for r in d.get(reg, []) if not (r["house"] == row["house"] and r.get("index") == row["index"])]
        d[reg].insert(0, row)
        n += 1
    if n:
        d["updated"] = f"{now:%d.%m.%Y}"
        log.setdefault("updated", []).append(f"תחזיות: {n}")
        if not dry:
            save("content/site/outlook.json", d, raw)
    return bool(n)


# ---------------------------------------------------------------- ריצה
def collect(state, now, days=2):
    il_list = set((load("config/israel.json", {}) or {}).get("stocks", {}))
    us_list = set((load("content/site/meta.json", {}) or {}).get("portfolio", []))
    want = {(now.date() - dt.timedelta(days=k)).strftime("%d.%m.%Y") for k in range(days)}
    groups = {}
    for market, hp, dp in (("us", "data/hotnews.json", "data/news_deep.json"), ("il", "data/hotnews_il.json", "data/news_deep_il.json")):
        H, deep = load(hp, {}) or {}, (load(dp, {}) or {}).get("items", {})
        for day in H.get("days", []):
            if day.get("date") not in want:
                continue
            for it in day.get("items", []):
                if it.get("link") in state["done"]:
                    continue
                kinds = classify(it, market, il_list, us_list)
                if not kinds:
                    continue
                it = dict(it, _day=day["date"])
                dp_ = deep_for(it["link"], deep)
                for kind, target in kinds:
                    if all(x[0]["link"] != it["link"] for x in groups.get(target, [])):
                        groups.setdefault(target, []).append((it, dp_, kind))
    return groups


def run(now, dry=False, guard=False):
    state = load(STATE, {}) or {}
    state.setdefault("done", {})
    state.setdefault("sections", {})
    state.setdefault("log", [])
    log = {"at": now.isoformat(timespec="minutes")}
    budget = Budget(MAX_CALLS)
    groups = collect(state, now)
    # קודם מאקרו ישראל, אחר כך חברות ישראליות, אמריקאיות ותחזיות
    order = sorted(groups, key=lambda g: (0 if g.startswith("il:") else 1 if g.startswith("ilco:") else 2 if g.startswith("usco:") else 3, g))
    done_now = {}
    for g in order:
        evs = groups[g][:4]
        pairs = [(it, dp) for it, dp, _ in evs]
        ok = False
        n_err = len(log.get("errors", []))
        try:
            if g.startswith("il:"):
                ok = update_il_chapter(g[3:], pairs, now, budget, log, dry)
            elif g.startswith("ilco:"):
                ok = update_company(g[5:], "il", pairs, now, budget, log, dry)
            elif g.startswith("usco:"):
                ok = update_company(g[5:], "us", pairs, now, budget, log, dry)
            elif g == "outlook":
                ok = update_outlook(pairs, now, budget, log, dry)
        except Exception as e:  # noqa: BLE001
            log.setdefault("errors", []).append(f"{g}: {str(e)[:160]}")
            continue
        if not ok and (len(log.get("errors", [])) > n_err or log.get("skipped_budget")):
            continue  # שגיאת מודל או תקרת קריאות — הידיעות לא מסומנות כטופלו, וינוסו בריצה הבאה
        if ok:
            state["sections"][g] = now.isoformat(timespec="minutes")
        for it, _, kind in evs:
            done_now.setdefault(it["link"], {"day": it["_day"], "title": (it.get("title_he") or it["title"])[:100], "targets": []})
            done_now[it["link"]]["targets"].append(f"{g}{'' if ok else ' (ללא שינוי)'}")
    if guard:
        guard_il(state, now, budget, log, dry)
    state["done"].update(done_now)
    # 21 יום אחורה מספיקים כדי לא לטפל שוב באותה ידיעה
    cut = now.date() - dt.timedelta(days=21)
    state["done"] = {k: v for k, v in state["done"].items() if dt.datetime.strptime(v["day"], "%d.%m.%Y").date() >= cut}
    log["events"] = len(done_now)
    log["calls_left"] = budget.left
    state["log"] = ([log] + state["log"])[:300]
    if not dry:
        save(STATE, state, "{\n ")
    print(json.dumps(log, ensure_ascii=False)[:1500])
    return log


GUARD_RX = {"geo": MACRO_IL[0][2] + "|" + MACRO_IL[1][2] + "|" + MACRO_IL[2][2] + "|" + MACRO_IL[5][2] + "|שקל|דולר",
            "debt": MACRO_IL[3][2] + "|" + MACRO_IL[4][2], "vc": MACRO_IL[6][2], "tase": MACRO_IL[7][2], "bonds": MACRO_IL[8][2],
            "inst": r"מוסדיים|קרנות הנאמנות|קרנות נאמנות|קופות הגמל|פנסיה|משקיעים זרים|institutional"}


def guard_il(state, now, budget, log, dry):
    """שומר טריות: פרק בעמוד ישראל שלא עודכן מעל GUARD_DAYS — מתעדכן מהניתוחים המלאים של 10 הימים האחרונים שנוגעים בו."""
    d = load("content/site/ilmarket.json", {}) or {}
    try:
        base = dt.datetime.strptime(d.get("updated", ""), "%d.%m.%Y").replace(tzinfo=TZ)
    except ValueError:
        base = now - dt.timedelta(days=99)
    deep = (load("data/news_deep_il.json", {}) or {}).get("items", {})
    H = load("data/hotnews_il.json", {}) or {}
    since = now.date() - dt.timedelta(days=GUARD_DAYS)
    for c in d.get("chapters", []):
        ch = c.get("id")
        last = state["sections"].get("il:" + ch)
        last = dt.datetime.fromisoformat(last) if last else base
        if (now - last).days < GUARD_DAYS:
            continue
        evs = []
        for day in H.get("days", []):
            try:
                dd = dt.datetime.strptime(day["date"], "%d.%m.%Y").date()
            except ValueError:
                continue
            if dd < since:
                continue
            for it in day.get("items", []):
                if it.get("level") in ("עיקרי", "משני") and re.search(GUARD_RX.get(ch, "$^"), item_text(it), re.I):
                    evs.append((dict(it, _day=day["date"]), deep_for(it["link"], deep)))
        evs = sorted(evs, key=lambda e: (e[1] is None, e[0].get("level") != "עיקרי"))[:5]
        if not evs:
            log.setdefault("guard", []).append(f"{ch}: ישן, אין ידיעות חדשות שנוגעות בו")
            continue
        if update_il_chapter(ch, evs, now, budget, log, dry):
            state["sections"]["il:" + ch] = now.isoformat(timespec="minutes")
            log.setdefault("guard", []).append(f"{ch}: עודכן מ-{len(evs)} ידיעות")
        if budget.left <= 0:
            break


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--guard", action="store_true")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    now = dt.datetime.fromisoformat(os.environ["EVENTS_NOW"]) if os.environ.get("EVENTS_NOW") else dt.datetime.now(TZ)
    try:
        run(now, a.dry, a.guard or now.hour == 8)
    except Exception as e:  # noqa: BLE001
        from auto_brief import CreditExhausted
        if isinstance(e, CreditExhausted):
            print("תקרת העלות החודשית — העדכונים ממתינים", file=sys.stderr)
            return 0
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
