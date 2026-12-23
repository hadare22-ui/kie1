#!/usr/bin/env python3
"""סקירת השוק הישראלי (עמוד #israel) — נכתבת במודל אך ורק מנתונים שהאתר כבר אוסף, וכל מספר בה נבדק בקוד לפני פרסום.
אותה גישה כמו scripts/auto_brief.py (ובשימוש בפונקציות העזר שלו).
  --mode draft  → data/israel_review_draft.json בלבד
  --mode live   → data/israel_review.json (נכשל בבדיקה: נשארת הסקירה הקודמת, הסיבה נרשמת ב-log)
בלי ANTHROPIC_API_KEY: יציאה תקינה, לא נכתב דבר."""
import argparse
import datetime as dt
import json
import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import auto_brief as B  # noqa: E402

ROOT = B.ROOT
IL = B.IL
SECTIONS = [("macro", "מאקרו: צמיחה, אינפלציה ותעסוקה"), ("rates", "ריביות, אג״ח ושקל"),
            ("equities", "שוק המניות והסקטורים"), ("geo", "גיאופוליטיקה, ביטחון ופוליטיקה"),
            ("trade", "סחר והשקעות"), ("watch", "מה לעקוב השבוע")]
IDS = [s[0] for s in SECTIONS]
IL_IDX = ["TA35", "TA125", "TA90", "TABANKS", "TAINS", "TATECH", "TAFIN", "TAREAL", "TADEF", "TABIO", "TACLEAN", "TACONS", "TASME", "TELBOND20", "ALLBOND"]
LEVEL_RANK = {"עיקרי": 0, "משני": 1}
FORBIDDEN = B.FORBIDDEN + ["לפי המקורות", "בהתאם לנתונים", "הנתונים מראים ש", "לא קיים מידע", "אין לי מידע", "נראה שהמקור"]
HREF_OK = re.compile(r"^#(il-[a-z0-9]+|idx-[a-z0-9]+)$")


def load(name):
    try:
        return B.load(name)
    except Exception:  # noqa: BLE001
        return {}


def r(v, d=2):
    return None if v is None else round(v, d)


def pct(a, b):
    return B.pct(a, b)


def _dkey(s):
    try:
        d, m, y = str(s).split(".")
        return (int(y), int(m), int(d))
    except Exception:  # noqa: BLE001
        return (0, 0, 0)


def build_facts(now=None):
    """JSON קומפקטי. שמות מפתח של שינוי נגמרים ב-_pct כדי שבדיקת הכיוון תזהה אותם."""
    F = {}
    mac = (load("data/israel_macro.json") or {}).get("items") or {}
    F["macro"] = {k: {x: o[x] for x in ("he", "v", "unit", "date", "prev", "chg", "changed") if o.get(x) is not None}
                  for k, o in mac.items() if isinstance(o, dict) and o.get("v") is not None}
    br = F["macro"].get("boi_rate")
    if br:  # 04.12.2026: המודל קרא את תאריך האיסוף כתאריך ההחלטה ("הוריד את הריבית ב-03.12") — רק תאריך השינוי האחרון
        br.pop("date", None)
        if br.get("changed"):
            br["in_effect_since"] = br.pop("changed")
            br["note"] = "שיעור הריבית בתוקף מאז in_effect_since; prev ו-chg הם השינוי האחרון באותו מועד"
    ix = (load("data/indices.json") or {}).get("items") or {}
    drv = (load("data/index_drivers.json") or {}).get("items") or {}
    idx = {}
    for k in IL_IDX + ["SPX"]:
        o = ix.get(k)
        if not o or not o.get("px"):
            continue
        p, d = o["px"], drv.get(k) or {}
        ret = d.get("ret") or {}
        e = {"he": B.IDX_HE.get(k, k), "date": o.get("date"), "last": r(p.get("last")), "d1_pct": r(ret.get("d1", p.get("d1"))),
             "week_pct": r(ret.get("w")), "month_pct": r(ret.get("m")), "ytd_pct": r(ret.get("ytd"))}
        rows = (d.get("contrib") or {}).get("rows") or []
        if k in ("TABANKS", "TAINS", "TA35") and rows:
            e["contributors"] = [{"t": x.get("t"), "name": x.get("name"), "weight_pct": r(x.get("w"), 1), "d1_pct": r((x.get("r") or {}).get("d1")),
                                  "contrib_d1_pct": r((x.get("c") or {}).get("d1"))} for x in rows[:6]]
        sens = ((d.get("sens") or {}).get("rows")) or []
        if sens and k == "TA35":
            e["correlation"] = {x.get("he"): x.get("r") for x in sens}
        idx[k] = {a: b for a, b in e.items() if b is not None}
    F["indices"] = idx
    fx = (load("data/fx.json") or {}).get("items") or {}
    F["fx"] = {k: {"date": o.get("date"), "last": r(o["px"].get("last")), "d1_pct": r(o["px"].get("d1")),
                   "week_pct": r(pct(o["px"].get("last"), o["px"].get("w"))), "month_pct": r(pct(o["px"].get("last"), o["px"].get("m"))), "w52": o.get("w52")}
               for k, o in fx.items() if k in ("USDILS", "EURUSD") and o.get("px")}
    official_fx(F)
    il = (load("data/israel.json") or {}).get("tickers") or {}
    stocks = []
    for t, o in il.items():
        px = o.get("px") or {}
        if px.get("last") is None:
            continue
        c = load(f"content/il/{t}.json")
        v = c.get("verdict") or {}
        stocks.append({"t": t, "name": o.get("he") or c.get("he") or t, "sector": o.get("sector") or c.get("sector"), "last": r(px.get("last")),
                       "d1_pct": r(px.get("d1")), "week_pct": r(pct(px.get("last"), px.get("w"))), "month_pct": r(pct(px.get("last"), px.get("m"))),
                       "ytd_pct": r(pct(px.get("last"), px.get("ytd"))),
                       "verdict_score": v.get("score"), "verdict_label": v.get("label"), "oneLiner": (c.get("oneLiner") or "")[:150]})
    F["stocks"] = stocks
    days = sorted((load("data/hotnews_il.json") or {}).get("days") or [], key=lambda d: _dkey(d.get("date")), reverse=True)[:3]
    news = []
    for d in days:
        for it in d.get("items") or []:
            if it.get("title_he") and it.get("what") and it.get("why"):
                news.append({"date": d.get("date"), "level": it.get("level") or "כללי", "title": it["title_he"][:160],
                             "what": it["what"][:220], "why": it["why"][:220], "tickers": it.get("tickers") or []})
    news.sort(key=lambda n: (LEVEL_RANK.get(n["level"], 2), tuple(-x for x in _dkey(n["date"]))))
    F["news"] = news[:14]
    now = now or dt.datetime.now(IL)
    F["today"] = now.strftime("%d.%m.%Y")
    F["weekday"] = B.DAYS[now.weekday()]
    return F


PROMPT = """אתה כותב "סקירת השוק הישראלי" לאתר מחקר מניות בעברית. היום {weekday} {today}.
כתוב רק על סמך העובדות שלהלן — אין להוסיף מספרים, אירועים, שמות או הסברים שאינם בהן. כל מספר בטקסט חייב להופיע בעובדות (אפשר לעגל).
כללים:
- החזר JSON בלבד: {{"headline": "משפט אחד המסכם את התמונה", "sections": [{{"id": "...", "title": "...", "html": "<p>...</p>"}}]}}
- בדיוק 6 פרקים, לפי הסדר, עם המזהים והכותרות: {secs}
- כל פרק: פסקאות קצרות, כל אחת בתג <p>. מותרים רק <p>, ו-<a href="#il-lumi"> (מניה: ה-ticker באותיות קטנות) או <a href="#idx-ta35"> (מדד: ta35, ta125, ta90, tabanks, tains, spx).
- מאקרו: צמיחה, אינפלציה, אבטלה. ריביות: ריבית בנק ישראל, תשואות אג״ח, דולר-שקל. מניות: המדדים, תרומת הבנקים והביטוח, מובילות ומפגרות מבין המניות (עם הציון והתווית של הניתוח כשרלוונטי). גיאופוליטיקה: רק מעובדות הידיעות, ניסוח ענייני ומאופק, בלי עמדות פוליטיות ובלי ספקולציה. סחר והשקעות: מאזן סחר, יצוא/יבוא וידיעות רלוונטיות. מה לעקוב: רק מה שמתועד בעובדות (תאריכים, אירועים, ידיעות); אם אין — משפט קצר שאין אירוע מתוארך בולט.
- כיוון: "עלה" רק לשינוי חיובי ו"ירד" רק לשלילי, לפי הסימן בעובדות. תאריכים בפורמט dd.mm.
- ריבית בנק ישראל: ציין רק שהיא עומדת על הרמה ובתוקף מאז in_effect_since (dd.mm). אל תתאר הורדה/העלאה כאילו קרתה עכשיו.
- דולר-שקל: עלייה בשער (d1_pct חיובי) = השקל נחלש; ירידה בשער = השקל התחזק. week_pct = שינוי ב-7 הימים האחרונים ("בשבוע האחרון"), לא "מתחילת השבוע".
- אסור: המלצות קנייה/מכירה/תחזיות ודאיות, דיבור על המקורות או הנתונים ("לפי הנתונים שקיבלתי"), הערות פנימיות.
- אם נתון חסר — דלג עליו בלי להזכיר שחסר.

עובדות:
{facts}
"""


def official_fx(F, tol=0.5):
    """שינוי יומי של הדולר-שקל מיאהו מול השער היציג של בנק ישראל.
    18.12.2026: יאהו נתנה שער סגירה קודם של 3.39 (השער היציג של 17.12 היה 3.363), והסקירה כתבה "הדולר ירד ב-2.03%"
    כשהירידה מול השער היציג הייתה כ-1.3%. כשהשער הקודם של יאהו רחוק מהשער היציג האחרון ביותר מ-tol אחוזים,
    השינוי היומי מחושב מול השער היציג, עם תאריכו, ושינוי יאהו לא נמסר למודל."""
    u = (F.get("fx") or {}).get("USDILS")
    b = ((F.get("macro") or {}).get("usdils_boi")) or {}
    last, d1, bv = (u or {}).get("last"), (u or {}).get("d1_pct"), b.get("v")
    if not all(isinstance(x, (int, float)) for x in (last, d1, bv)) or not bv or d1 <= -100:
        return
    if _dkey(b.get("date")) >= _dkey(u.get("date")):  # השער היציג של אותו יום — הבסיס הוא השער היציג הקודם
        bv, bd = b.get("prev"), b.get("prev_date")
        if not isinstance(bv, (int, float)) or not bv:
            return
    else:
        bd = b.get("date")
    prev = last / (1 + d1 / 100)
    if abs(prev / bv - 1) * 100 <= tol:
        return
    u["d1_pct"] = r(pct(last, bv))
    u["d1_basis"] = f"מול השער היציג של בנק ישראל מ-{bd} ({bv}); שער הסגירה הקודם של יאהו ({r(prev, 3)}) לא תאם אותו"


def plain(html):
    return re.sub(r"<[^>]+>", " ", html)


HE_MONTHS = ["ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני", "יולי", "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר"]


def garble_errors(t, facts_json):
    """שלוש נקודות (טקסט קטוע) או 'חודש שנה' שלא מופיע בעובדות (04.12.2026: 'שיעור האבטלה ביוני 2026...' כשהנתון מ-10.2026)."""
    errs = []
    if "..." in t or "…" in t:
        errs.append("טקסט קטוע ('...')")
    for m in re.finditer(r"ב?(" + "|".join(HE_MONTHS) + r")\s+(20\d\d)", t):
        mm = f"{HE_MONTHS.index(m.group(1)) + 1:02d}.{m.group(2)}"
        if mm not in facts_json and f"{m.group(1)} {m.group(2)}" not in facts_json:
            errs.append(f"חודש שאינו בעובדות: {m.group(0)}")
    return errs


def rate_errors(t, F):
    """תיאור של הורדה/העלאה עכשווית של הריבית כשהשינוי האחרון היה לפני יותר מ-14 יום — שגוי."""
    br = (F.get("macro") or {}).get("boi_rate") or {}
    since = br.get("in_effect_since")
    if not since:
        return []
    try:
        age = (dt.datetime.strptime(F["today"], "%d.%m.%Y") - dt.datetime.strptime(since, "%d.%m.%Y")).days
    except Exception:  # noqa: BLE001
        return []
    if age > 14 and re.search(r"(?<![א-ת])(הוריד|העלה)\s+(את\s+)?הריבית|הריבית\s+(ירדה|עלתה)", t) and since[:5] not in t:
        return [f"הריבית לא שונתה לאחרונה — בתוקף מאז {since}"]
    return []


def shekel_errors(t, F):
    """'השקל מתחזק' כשהדולר-שקל עלה (או 'נחלש' כשירד) — סתירה. 03.12.2026: הכותרת אמרה 'השקל מתחזק' כשהשער עלה מ-3.258 ל-3.27."""
    fx = (F.get("fx") or {}).get("USDILS") or {}
    ch = [v for v in (fx.get("d1_pct"), fx.get("week_pct"), fx.get("month_pct")) if isinstance(v, (int, float))]
    # סתירה רק כשכל הטווחים (יום, שבוע, חודש) באותו כיוון — "השקל מתחזק" כמגמה נכון גם ביום של עלייה קטנה בשער
    if not ch or not (all(v > 0 for v in ch) or all(v < 0 for v in ch)):
        return []
    d = ch[0]
    strong = re.search(r"השקל\s+(מתחזק|התחזק|מתחזקת|בהתחזקות)|התחזקות\s+(של\s+)?השקל", t)
    weak = re.search(r"השקל\s+(נחלש|נחלשת|נחלשה|נחלשים)|היחלשות\s+(של\s+)?השקל", t)
    if d > 0 and strong:
        return ["השקל לא התחזק — שער הדולר-שקל עלה"]
    if d < 0 and weak:
        return ["השקל לא נחלש — שער הדולר-שקל ירד"]
    return []


def validate(out, F, facts_json=None, min_secs=None):
    facts_json = facts_json or json.dumps(F, ensure_ascii=False)
    if not isinstance(out, dict) or not isinstance(out.get("headline"), str) or not isinstance(out.get("sections"), list):
        return ["מבנה JSON שגוי"]
    errs = []
    if not 20 <= len(out["headline"]) <= 300:
        errs.append("אורך כותרת לא סביר")
    secs = {s.get("id"): s for s in out["sections"] if isinstance(s, dict)}
    for i in IDS:
        if i not in secs and len(secs) < (min_secs or len(IDS)):
            errs.append(f"חסר פרק {i}")
    ids = [s.get("id") for s in out["sections"] if isinstance(s, dict)]
    if ids != [i for i in IDS if i in ids] or len(ids) != len(set(ids)) or set(ids) - set(IDS):
        errs.append("סדר או מזהי פרקים שגויים")
    texts = [("כותרת", out["headline"])]
    for i in IDS:
        s = secs.get(i)
        if not s:
            continue
        h = s.get("html")
        if not isinstance(h, str) or not h.strip():
            errs.append(f"{i}: אין תוכן")
            continue
        if not 60 <= len(plain(h)) <= 2500:
            errs.append(f"{i}: אורך {len(plain(h))} לא סביר")
        if any(t.lower() not in ("p", "a") for t in re.findall(r"</?([a-zA-Z0-9]+)", h)):
            errs.append(f"{i}: תג HTML אסור")
        if not re.search(r"<p>", h):
            errs.append(f"{i}: חסרה פסקה")
        for href in re.findall(r'href="([^"]*)"', h):
            if not HREF_OK.match(href):
                errs.append(f"{i}: קישור לא תקין {href}")
        if re.sub(r"<p>.*?</p>", "", h, flags=re.S).strip():
            errs.append(f"{i}: טקסט מחוץ לפסקה")
        texts.append((i, plain(h)))
    for where, t in texts:
        bad = sorted(set(B.unknown_numbers(t, facts_json)))
        if bad:
            errs.append(f"{where}: מספרים שאינם בעובדות: {', '.join(bad)}")
        errs += [f"{where}: {e}" for e in B.direction_errors(t, facts_json)]
        errs += [f"{where}: {e}" for e in shekel_errors(t, F) + rate_errors(t, F) + garble_errors(t, facts_json)]
        if "מתחילת השבוע" in t:
            errs.append(f"{where}: 'מתחילת השבוע' — השינוי השבועי הוא 7 ימים אחרונים")
        low = t.lower()
        errs += [f"{where}: ביטוי אסור '{f}'" for f in FORBIDDEN if f in low]
        he, la = len(re.findall(r"[֐-׿]", t)), len(re.findall(r"[A-Za-z]", t))
        if he < 3 * la or he < 20:
            errs.append(f"{where}: הטקסט אינו בעברית")
    return errs


def write(path, obj):
    p = ROOT / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(B.fix_signs_obj(obj), ensure_ascii=False, indent=1), encoding="utf-8")


VERIFY_PROMPT = """אתה עורך בודק באתר מחקר. לפניך עובדות (JSON) וסקירה שנכתבה מהן.
מצא רק טענות בסקירה שהעובדות לא תומכות בהן: מספר, תאריך או חודש שגוי; כיוון הפוך (עלה/ירד, השקל התחזק/נחלש); ייחוס שגוי (מי עשה מה, איזו מניה); אירוע שלא מופיע בעובדות; זמן שגוי (משהו ישן שמוצג כעכשווי). ניסוח חופשי ועיגול — תקינים.
החזר JSON בלבד: רשימה של {{"section": "<id או headline>", "verdict": "שגוי", "problem": "<מה שגוי ומה נכון לפי העובדות>"}} — רק טענות שגויות. טענה שבדקת ונמצאה תקינה — אל תכלול בכלל. רשימה ריקה אם הכול נתמך.

עובדות:
{facts}

סקירה:
{review}
"""


def verify_review(cand, facts_json, key, model, fake_verify=None):
    """עורך שני: טענות שהעובדות לא תומכות בהן. מחזיר רשימת שגיאות; None = הבדיקה לא הושלמה (לא מפרסמים)."""
    review = json.dumps({"headline": cand.get("headline"), "sections": [{"id": s.get("id"), "text": plain(s.get("html", ""))} for s in cand.get("sections", [])]},
                        ensure_ascii=False)
    try:
        if fake_verify:
            out = fake_verify()
        else:
            out, _ = B.call_model(VERIFY_PROMPT.format(facts=facts_json, review=review), key, model)
        if isinstance(out, dict):
            out = next((v for v in out.values() if isinstance(v, list)), [])
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(out, list):
        return None
    return [f"{(o or {}).get('section', '?')}: בדיקה שנייה — {str((o or {}).get('problem', ''))[:160]}" for o in out
            if isinstance(o, dict) and str(o.get("problem") or "").strip()
            and ("שגוי" in str(o.get("verdict") or "") if o.get("verdict") else not only_ok(str(o.get("problem"))))]


OK_RX = re.compile(r"תואם|תקין|אין סתירה|לא נמצאה סתירה|עקבי|נתמך")
BAD_RX = re.compile(r"לא תואם|אינו תואם|שגוי|סותר|סתירה בין|הבעיה|אך |אולם|אבל|במקום|הפוך|לא מופיע|אינו מופיע|לא נתמך|מוצג כעכשווי")


def only_ok(problem):
    """06.12.2026: העורך השני החזיר גם פריטים שבדק ומצא תקינים ("– תואם") — הם נפסלו כאילו היו טעויות. פריט עם אישור בלבד, בלי סימן לטעות, אינו בעיה."""
    if NOERR_RX.search(problem):  # העורך עצמו כתב שאין כאן שגיאה
        return True
    return bool(OK_RX.search(problem)) and not BAD_RX.search(problem)


NOERR_RX = re.compile(r"ללא שגיאה|לא לכלול|אין כאן שגיאה|אין שגיאה|לא נמצאה שגיאה")


UNK = re.compile(r"^(\w+): מספרים שאינם בעובדות: (.+)$")


def scrub_unknown(cand, errs):
    """ניסיון אחרון: כשהפסילה היא רק על מספרים שאינם בעובדות — מוחקים את המשפטים שמכילים אותם (לא מתקנים מספר).
    מחזיר טיוטה חדשה או None (שגיאה מסוג אחר, הכותרת, או פרק שהתרוקן)."""
    bad, quotes = {}, {}
    for e in errs:
        m = UNK.match(e)
        if m and m.group(1) in IDS:
            bad.setdefault(m.group(1), set()).update(x.strip() for x in m.group(2).split(","))
            continue
        # 07.12.2026: גם שגיאת כיוון או של העורך השני — אם היא מצטטת את המשפט השגוי, מוחקים את המשפט
        sec = e.split(":", 1)[0].strip()
        q = [x.strip() for x in re.findall(r"['‘’׳]([^'‘’׳]{8,})['‘’׳]", e)]
        if sec not in IDS or not q:
            return None
        quotes.setdefault(sec, []).extend(re.sub(r"\s+", "", re.sub(r"^\S{1,2}\s", "", x))[:20] for x in q)  # בלי רווחים ובלי שארית מילה בתחילת הציטוט
    if not quotes and not bad:
        return None
    if not isinstance(cand, dict):
        return None
    out = json.loads(json.dumps(cand, ensure_ascii=False))
    for sec in out.get("sections") or []:
        nums, qs = bad.get(sec.get("id")) or set(), quotes.get(sec.get("id")) or []
        if not nums and not qs:
            continue
        paras = []
        for para in re.findall(r"<p>(.*?)</p>", sec.get("html", ""), flags=re.S):
            sents = re.split(r"(?<=[.!?])\s+", para.strip())
            keep = [x for x in sents if not any(re.search(r"(?<![\d.])" + re.escape(n) + r"(?![\d])", x) for n in nums)
                    and not any(qq in re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", x)) for qq in qs)]
            if keep:
                paras.append("<p>" + " ".join(keep) + "</p>")
        if not paras:
            return None
        sec["html"] = "".join(paras)
    return out


def run(model, key, F, now, fake=None, fake_verify=None):
    """מחזיר (תוצאה לכתיבה | None, log). בלי מפתח ובלי fake: None — לא נכתב דבר."""
    log = {"generated": now.isoformat(timespec="minutes"), "model": model, "attempts": []}
    if not key and not fake:
        log["attempts"].append({"errors": ["אין מפתח"]})
        return None, log
    facts_json = json.dumps(F, ensure_ascii=False)
    prompt = PROMPT.format(today=F["today"], weekday=F["weekday"], facts=json.dumps(F, ensure_ascii=False, indent=0),
                           secs="; ".join(f"{i} — {t}" for i, t in SECTIONS))
    out = cand = None
    for _ in range(2):
        try:
            cand, usage = fake() if fake else B.call_model(prompt, key, model)
            errs = validate(cand, F, facts_json)
            if not errs and (fake_verify or (key and not fake)):  # עורך שני — רק לטיוטה שעברה את הבדיקות בקוד
                v = verify_review(cand, facts_json, key, model, fake_verify)
                errs = ["בדיקה שנייה לא הושלמה"] if v is None else v
            log["attempts"].append({"errors": errs, "usage": usage})
            if not errs:
                out = cand
                break
            prompt += ("\n\nהטיוטה הקודמת נפסלה בבדיקה האוטומטית מהסיבות הבאות. תקן והחזר JSON מלא:\n- " + "\n- ".join(errs)
                       + "\n\nהטיוטה:\n" + json.dumps(cand, ensure_ascii=False))
        except Exception as e:  # noqa: BLE001
            log["attempts"].append({"errors": [f"{type(e).__name__}: {e}"]})
            if "API 4" in str(e):
                break
    last = log["attempts"][-1]["errors"] if log["attempts"] else []
    if not out and last and cand is not None:  # 06.12.2026: אותו מספר שגוי חזר בשני הניסיונות — מוחקים את המשפט במקום לזרוק את כל הסקירה
        sc = scrub_unknown(cand, last)
        if sc is not None:
            errs = validate(sc, F, facts_json)
            if not errs and (fake_verify or (key and not fake)):
                v = verify_review(sc, facts_json, key, model, fake_verify)
                errs = ["בדיקה שנייה לא הושלמה"] if v is None else v
            log["attempts"].append({"errors": errs, "scrubbed": True})
            if not errs:
                out = sc
    dr0, flagged = (sc if 'sc' in locals() and sc is not None else cand), set()
    for _r in range(3):  # 10.12.2026: פרק שנמצאה בו טעות — הפרק יורד, השאר מתפרסם (לפחות 4 מ-6), עד 3 סבבים
        if out or not last or cand is None:
            break
        flagged |= {e.split(":", 1)[0].strip() for e in (log["attempts"][-1]["errors"] or [])}
        if flagged and flagged <= set(IDS) and len(IDS) - len(flagged) >= 4:
            dr = dict(dr0, sections=[x for x in dr0.get("sections") or [] if x.get("id") not in flagged])
            errs = validate(dr, F, facts_json, min_secs=4)
            if not errs and (fake_verify or (key and not fake)):
                v = verify_review(dr, facts_json, key, model, fake_verify)
                errs = ["בדיקה שנייה לא הושלמה"] if v is None else v
            log["attempts"].append({"errors": errs, "dropped": sorted(flagged)})
            if not errs:
                out = dr
        else:
            break
    # לא נשארים טקסטים שלא חודשו (המשתמש, 22.12): מחיקת משפטים פגומים בכל הפרקים, ואז ניסיון אחד במודל חזק יותר
    if not out and cand is not None and key and not fake:
        import salvage
        tries = [("salvage", None)] + [("escalate", salvage.FALLBACK_MODEL)] * (model != salvage.FALLBACK_MODEL)
        for kind, m2 in tries:
            try:
                if kind == "salvage":
                    c2, n = salvage.salvage_obj(dr0 if isinstance(dr0, dict) else cand, ["headline", "sections[].html"], facts_json, facts_json, None)
                    if not n:
                        continue
                    usage = {}
                else:
                    c2, usage = B.call_model(prompt, key, m2)
                    if validate(c2, F, facts_json):
                        c2, _ = salvage.salvage_obj(c2, ["headline", "sections[].html"], facts_json, facts_json, None)
                c2 = dict(c2, sections=[x for x in c2.get("sections") or [] if re.sub(r"<[^>]+>", "", x.get("html") or "").strip()])
                errs = validate(c2, F, facts_json, min_secs=4)
                if not errs:
                    v = verify_review(c2, facts_json, key, m2 or model, None)
                    errs = ["בדיקה שנייה לא הושלמה"] if v is None else v
                log["attempts"].append({"errors": errs, "usage": usage, "salvage": kind, "model": m2 or model})
                if not errs:
                    out = c2
                    break
            except Exception as e:  # noqa: BLE001
                log["attempts"].append({"errors": [f"{type(e).__name__}: {e}"], "salvage": kind})
    if out:
        titles = dict(SECTIONS)
        dates = [v.get("date") for v in F["indices"].values() if v.get("date")]
        log["source"] = "model"
        return {"generated": now.isoformat(timespec="minutes"), "asof": max(dates, key=_dkey) if dates else F["today"],
                "headline": out["headline"].strip(),
                "sections": [{"id": s["id"], "title": titles[s["id"]], "html": s["html"].strip()} for s in out["sections"]],
                "src": "נכתב אוטומטית מנתוני האתר; כל המספרים נבדקו מול הנתונים", "log": log}, log
    log["source"] = "kept-previous"
    log["rejected"] = "; ".join(e for a in log["attempts"] for e in a["errors"])[:600]
    old = load("data/israel_review.json") or {}
    # הסקירה הקודמת נשארת רק אם היא עדיין עוברת את כל הבדיקות (כללים חדשים חלים גם עליה); אחרת — בלי סקירה
    # חריג (10.12): סקירה שנכתבה במודל ועברה את הבדיקות בשעת כתיבתה, לפני פחות מ-36 שעות, נשארת גם אם הנתונים זזו מאז —
    # התאריך שלה מוצג באתר. בלי זה כל כשל זמני (קרדיט שנגמר) מחק את הסקירה התקינה של אותו יום.
    keep = old.get("sections") and (not validate({"headline": old.get("headline", ""), "sections": old.get("sections")}, F)
                                    or recent_model(old, now))
    res = dict(old) if keep else {"generated": None, "asof": None, "headline": "", "sections": [], "src": ""}
    if keep:
        ol = old.get("log") or {}
        log["kept_from"] = ol.get("kept_from") or ol.get("source")
    res["log"] = log
    return res, log


def recent_model(old, now, hours=36):
    """True אם הסקירה נכתבה במודל (גם אם כבר נשמרה כ"קודמת") לפני פחות מ-36 שעות."""
    try:
        ol = old.get("log") or {}
        if "model" not in (ol.get("source"), ol.get("kept_from")):
            return False
        g = dt.datetime.fromisoformat(old.get("generated") or "")
        g = g.replace(tzinfo=IL) if g.tzinfo is None else g
        return dt.timedelta(0) <= now - g <= dt.timedelta(hours=hours)
    except (TypeError, ValueError):
        return False


def generated_today(rel, now):
    """True אם הקובץ מכיל סקירה שנוצרה במודל (log.source == "model") בתאריך היום (Asia/Jerusalem) — אין סיבה לקרוא למודל שוב."""
    try:
        old = json.loads((ROOT / rel).read_text(encoding="utf-8"))
        if (old.get("log") or {}).get("source") != "model" or not old.get("sections"):
            return False
        g = dt.datetime.fromisoformat(old["generated"])
        g = g.replace(tzinfo=IL) if g.tzinfo is None else g.astimezone(IL)
        return g.date() == now.astimezone(IL).date()
    except Exception:  # noqa: BLE001
        return False


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="יצירה במודל גם אם כבר נוצרה סקירה היום")
    ap.add_argument("--mode", type=str.lower, choices=["draft", "live"], default="draft")
    ap.add_argument("--model", default=os.environ.get("ISRAEL_MODEL") or os.environ.get("BRIEF_MODEL") or "claude-haiku-5-5")  # 22.12.2026 (המשתמש): מודל זול. טקסט שנפסל — נשארת הסקירה הקודמת (עד 36 שעות)
    a = ap.parse_args(argv)
    now = dt.datetime.now(IL)
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    target = "data/israel_review.json" if a.mode == "live" else "data/israel_review_draft.json"
    if key and not a.force and generated_today(target, now):  # פעם אחת ביום (שעון ישראל): הסקירה של היום נשארת, בלי קריאה ל-API
        print("סקירת ישראל: כבר נוצרה היום במודל — לא נקרא ה-API (--force לעקיפה)")
        return 0
    res, log = run(a.model, key, build_facts(now), now)
    if res is None:
        print("סקירת ישראל: אין מפתח — לא נכתב דבר")
        return 0
    write("data/israel_review.json" if a.mode == "live" else "data/israel_review_draft.json", res)
    print(json.dumps({"source": log["source"], "attempts": [x["errors"] for x in log["attempts"]], "garble_repairs": B.garble.drain()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
