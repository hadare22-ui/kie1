#!/usr/bin/env python3
"""עמודי הרקע — אוטומטית (שלב 5).

בקוד, בלי מודל (כל ריצה):
  site/events   — אירועים שעברו יורדים; מועדי דוחות של חברות התיק (21 יום קדימה) והחלטות ריבית נוספים.
  site/reports  — דוחות של חברות התיק מ-14 הימים האחרונים (רווח מול צפי) והקרובים; שורות מעל 14 יום יורדות.
  site/bonds    — מרווחי האשראי (FRED מ-data/rates.json).
במודל הקטן, עם בדיקת מספרים וכיוון (כל ריצה):
  site/regions  — "מצב השוק" לכל מדינה והתמונה האזורית.
  site/sectors  — פסקת "השקלול כעת" בכל סקטור.
  site/bonds    — takeaways.
במודל, פעם בשבוע (data/pages_state.json):
  site/regions  — macro ו-geo לכל מדינה; site/macro — macro ו-geo לכל אזור (עם נתוני מאקרו של ארה״ב מ-FRED).
בעדכון שבועי המודל מקבל את הטקסט הקיים ומעדכן אותו: משאיר ניתוח שעדיין נכון, מחליף עובדות ישנות.

--mode draft (ברירת מחדל): רק data/pages_draft.json. live: כותב ל-content/site.
"""
import argparse
import datetime as dt
import html as H
import json
import os
import pathlib
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import market_session
import salvage  # noqa: E402
from auto_brief import ask, NUM, norm, FORBIDDEN, direction_errors, numbers_ok_set, unknown_numbers, signed, market_open_us, fix_signs_obj  # noqa: E402
import garble  # noqa: E402
import collect_research as cr  # noqa: E402
import fred  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
IL = ZoneInfo("Asia/Jerusalem")
NOW = (market_session.now_utc().astimezone(IL) if os.environ.get("MARKET_SESSION_NOW") else dt.datetime.now(IL))
TODAY = NOW.date()
LOG = {"generated": NOW.isoformat(timespec="minutes"), "written": [], "rejected": [], "errors": []}


def load(p, d=None):
    try:
        return json.loads((ROOT / p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {} if d is None else d


MW = load("data/macro_world.json")  # scripts/collect_macro.py


def dmy(s):
    try:
        return dt.datetime.strptime(s[:10], "%d.%m.%Y").date()
    except (ValueError, TypeError):
        return None


def pct(a, b):
    return round((a / b - 1) * 100, 2) if a and b else None


# ---------------------------------------------------------------- חלק א: בקוד
def update_events(ev, research, names, cfg, bonds):
    lst = ev.get("list", [])

    def end_date(e):
        d = dmy(e.get("d", ""))
        m = re.search(r"[–-]\s*(\d{1,2})\.(\d{1,2})", e.get("h", "") or "")
        if d and m:
            try:
                e2 = dt.date(d.year + (1 if int(m.group(2)) < d.month else 0), int(m.group(2)), int(m.group(1)))
                return max(d, e2)
            except ValueError:
                pass
        return d
    kept = [e for e in lst if (end_date(e) or TODAY) >= TODAY]
    have = {(e.get("d"), tuple(sorted(e.get("t", [])))) for e in kept}
    have_titles = " ".join(e.get("title", "") for e in kept)
    added = 0
    for t, r in research.items():
        nx = (r.get("earnings") or {}).get("next")
        d = dmy(nx or "")
        if not d or not (TODAY <= d <= TODAY + dt.timedelta(days=21)):
            continue
        if (nx, (t,)) in have or (names.get(t, t) in have_titles and nx in json.dumps(kept, ensure_ascii=False)):
            continue
        kept.append({"d": nx, "h": "מועד משוער", "k": "דוח", "note": "דוח רבעוני (מועד לפי יאהו פייננס).",
                     "t": [t], "title": f"{names.get(t, t)} — דוח רבעוני", "auto": True})
        added += 1
    fixed = list(cfg.get("calendar", [])) + list(MW.get("calendar", []))
    boi = (bonds.get("il") or {}).get("boi") or {}
    if dmy(boi.get("next", "")):
        fixed.append({"d": boi["next"], "title": "החלטת הריבית של בנק ישראל", "k": "מאקרו", "t": ["ONDS"]})
    for f in fixed:
        d = dmy(f["d"])
        key = next((k for k in ("בנק ישראל", "הפד", "האירופי", "BEA") if k in f["title"]), f["title"])
        dup = any(e.get("d") == f["d"] and key in e.get("title", "") for e in kept)
        if d and TODAY <= d <= TODAY + dt.timedelta(days=45) and not dup:
            kept.append({"d": f["d"], "h": "", "k": f.get("k", "מאקרו"), "note": "", "t": f.get("t", []), "title": f["title"], "auto": True})
            added += 1
    kept.sort(key=lambda e: (dmy(e.get("d", "")) or TODAY))
    LOG["written"].append(f"events: {len(lst)}→{len(kept)} (+{added} אוטומטי)")
    ev["list"] = kept
    return ev


def update_reports(rp, research, names, stocks):
    rows = rp.get("rows", [])

    def first_date(s):
        m = re.match(r"(\d{1,2})(?:[–-]\d{1,2})?\.(\d{1,2})\.(\d{4})", s)
        try:
            return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else None
        except ValueError:
            return None
    lim = TODAY - dt.timedelta(days=14)
    kept = [r for r in rows if (first_date(r[0]) or TODAY) >= lim]
    text = json.dumps(kept, ensure_ascii=False)
    for t, r in research.items():
        e = r.get("earnings") or {}
        h = (e.get("history") or [None])[0]
        n = names.get(t, t)
        if h and h[2] is not None and (dmy(h[0]) or dt.date(2000, 1, 1)) >= lim and n not in text:
            sur = f" (הפתעה של {h[3]:+.1f}%)" if h[3] is not None else ""
            kept.append([h[0], "done", f"{n} · דוח רבעוני", f"רווח למניה {h[2]} מול צפי של {h[1]}{sur} (יאהו פייננס)"])
        nx = dmy(e.get("next") or "")
        if nx and TODAY <= nx <= TODAY + dt.timedelta(days=21) and n not in text:
            kept.append([e["next"], "next", f"{n} · דוח רבעוני", "מועד משוער (יאהו פייננס)"])
    kept.sort(key=lambda r: first_date(r[0]) or dt.date.max)  # "אמצע ינו׳" וכדומה — בסוף
    LOG["written"].append(f"reports: {len(rows)}→{len(kept)}")
    rp["rows"] = kept
    return rp


def update_credit(bonds, rates):
    F = rates.get("fred") or {}
    ig, hy = F.get("ig_oas"), F.get("hy_oas")
    if not (ig and hy):
        return bonds
    c = bonds.setdefault("credit", {})
    c.update({"ig_oas_bp": round(ig["v"] * 100), "hy_oas_bp": round(hy["v"] * 100),
              "ig_chg1m": round((ig.get("chg1m") or 0) * 100), "hy_chg1m": round((hy.get("chg1m") or 0) * 100),
              "asof": hy.get("date", "")})
    LOG["written"].append("bonds.credit")
    return bonds


def bp_txt(x):
    return f"{'+' if x > 0 else ''}{x} נ״ב" if x else "ללא שינוי"


def asof_dates(text):
    """תאריכים מתוך תווית "נכון ל-": DD.MM, DD.MM.YYYY, וחודש MM.YYYY (סוף החודש). מספר שאינו תאריך — מדולג.
    02.12.2026: "ממוצע 11.2026" נקרא כיום 11 בחודש 20, והפיל את עדכון עמוד האג״ח בכל ריצה."""
    out = []
    for m2, y2 in re.findall(r"(?<![\d.])(\d{1,2})\.(\d{4})(?![\d.])", text):
        if 1 <= int(m2) <= 12:
            out.append(dt.date(int(y2) + int(m2) // 12, int(m2) % 12 + 1, 1) - dt.timedelta(days=1))
    for d2, m2, y2 in re.findall(r"(?<![\d.])(\d{1,2})\.(\d{1,2})(?:\.(\d{2}|\d{4}))?(?![\d.])", text):
        d2, m2 = int(d2), int(m2)
        if not (1 <= m2 <= 12 and 1 <= d2 <= 31):
            continue
        y = (2000 + int(y2) if len(y2) == 2 else int(y2)) if y2 else TODAY.year - (1 if m2 > TODAY.month else 0)
        try:
            out.append(dt.date(y, m2, d2))
        except ValueError:
            continue
    return out


def update_yields(bonds, rates):
    """טבלת 'אג״ח ממשלתיות בעולם' ועקום ישראל — בקוד, ממקורות רשמיים (data/macro_world.json + אוצר ארה״ב/יאהו)."""
    C = MW.get("countries", {})
    rows = []
    live = (rates.get("us_live") or {}).get("UST10Y") or {}
    us_curve = {c.get("col"): c for c in (rates.get("us") or {}).get("curve", [])}
    if live.get("v") is not None:
        rows.append(["ארה״ב", live["v"], None, f"{live.get('date', '')} (יאהו פייננס, בזמן אמת)"
                     + (f": {bp_txt(live['chg_w_bp'])} בשבוע" if live.get("chg_w_bp") is not None else "")])
    elif us_curve.get("10 Yr"):
        u = us_curve["10 Yr"]
        rows.append(["ארה״ב", u["y"], None, f"{(rates.get('us') or {}).get('date', '')} (משרד האוצר האמריקאי)"
                     + (f": {bp_txt(u['w_bp'])} בשבוע" if u.get("w_bp") is not None else "")])
    old = {r[0]: r for r in bonds.get("global", [])}

    def row_date(r):
        """תאריך הנתון בשורה קיימת: 'dd.mm' / 'dd.mm.yyyy' או 'ממוצע mm.yyyy' (סוף החודש)."""
        note = str(r[3] if len(r) > 3 else "")
        m = re.search(r"ממוצע (\d{1,2})\.(\d{4})", note)
        if m:
            mm, yy = int(m.group(1)), int(m.group(2))
            return dt.date(yy + mm // 12, mm % 12 + 1, 1) - dt.timedelta(days=1)
        m = re.search(r"(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?", note)
        if m:
            yy = int(m.group(3)) if m.group(3) else TODAY.year - (1 if int(m.group(2)) > TODAY.month else 0)
            try:
                return dt.date(yy, int(m.group(2)), int(m.group(1)))
            except ValueError:
                return None
        return None

    for k, he in (("uk", "בריטניה"), ("france", "צרפת"), ("italy", "איטליה"), ("il", "ישראל"), ("eu", "גרמניה"),
                  ("japan", "יפן"), ("south-korea", "דרום קוריאה"), ("india", "הודו"), ("poland", "פולין"), ("china", "סין")):
        y = (C.get(k) or {}).get("y10")
        if not y or y.get("v") is None:
            continue
        when = y.get("date") or f"ממוצע {y.get('period', '')}"
        ch = y.get("chg_m_bp")
        new = [he, round(y["v"], 2), None, f"{when} ({y.get('src', '')})" + (f": {bp_txt(ch)} בחודש" if ch is not None else "")]
        o = old.get(he)
        # שורה קיימת עם נתון עדכני יותר (למשל סגירה יומית) נשארת עד שהמקור הרשמי מתעדכן
        if o and row_date(o) and row_date(new) and row_date(o) > row_date(new):
            rows.append(o)
        else:
            rows.append(new)
    if len(rows) >= 4:
        rows.sort(key=lambda r: -r[1])
        bonds["global"] = rows
        LOG["written"].append(f"bonds.global ({len(rows)})")
    # ישראל: עקום בנק ישראל (חודשי) — רק אם הוא חדש מהנתונים שכבר בעמוד
    ilc = MW.get("il_curve") or {}
    I = bonds.get("il") or {}
    if ilc.get("nominal") and ilc.get("period"):
        mm, yy = ilc["period"].split(".")
        per_end = (dt.date(int(yy) + int(mm) // 12, int(mm) % 12 + 1, 1) - dt.timedelta(days=1))
        cur = asof_dates(I.get("asof", ""))
        if not cur or per_end >= max(cur):
            I["curve"] = [[r[0], r[1], r[2]] for r in ilc["nominal"]]
            I["cpi"] = [[f"צמוד {r[0]} (אפס-קופון)", r[1]] for r in ilc.get("real", [])]
            I["asof"] = f"ממוצע {ilc['period']} ({ilc.get('src', 'בנק ישראל')})"
            bonds["il"] = I
            LOG["written"].append("bonds.il.curve (בנק ישראל)")
    return bonds


# ---------------------------------------------------------------- חלק ב: מודל
KEY = os.environ.get("ANTHROPIC_API_KEY", "").strip()
MODEL = os.environ.get("BRIEF_MODEL") or "claude-haiku-5-5"
TAGS = re.compile(r"</?(p|b|br)\s*/?>", re.I)


def news(qs, days=4, n=6):
    ok = cr.allowed_fn()
    out = []
    for q in qs:
        try:
            for x in cr.gnews(q, days, bool(re.search(r"[֐-׿]", q))):
                if ok(x["src"], x.get("link", "")):
                    out.append({"date": x["t"].strftime("%d.%m"), "title": x["title"], "source": x["src"]})
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.2)
    seen, res = set(), []
    for x in sorted(out, key=lambda x: x["date"], reverse=True):
        k = x["title"][:60]
        if k not in seen:
            seen.add(k)
            res.append(x)
    return res[:n]


def clean(o):
    """בלי שדות ריקים: מה שלא נשלח למודל — הוא לא יסביר למה הוא חסר."""
    if isinstance(o, dict):
        o = {k: clean(v) for k, v in o.items()}
        return {k: v for k, v in o.items() if v not in (None, "", [], {})}
    if isinstance(o, list):
        return [x for x in (clean(v) for v in o) if x not in (None, "", [], {})]
    return o


META = re.compile(r"שנמסר|שסופק|נמסרו לי|שברשותי|לפי הנתונים ש|בנתונים שבידי|אין בידי|אין בידנו|לא נמצאו נתוני|לא נכלל בנתונים|אינו מופיע בנתונים|null|\bindex\b|facts|העובדות שקיבלתי|"
                  # 28.12: סירוב של המודל פורסם כפסקה ("כתיבת פסקה כזו ... הייתה דורשת להמציא אותם. לכן אני מחזיר ללא תוכן")
                  r"אתר ההתראות|התראות מערכת|כלל היציאה|להמציא|ללא תוכן|אני מחזיר|איני יכול|אינני יכול|לא אוכל לכתוב|יש צורך בעובדות|נדרשות עובדות", re.I)


def clean_html(text):
    """22.12.2026: פסקה שכולה כותרת ("<p><b>התמונה האזורית.</b></p>") כפלה את כותרת הסעיף באתר; "ווול סטריט" — אות משולשת."""
    text = re.sub(r"^\s*<p>\s*<b>[^<]{2,40}</b>\s*</p>\s*", "", text)
    text = re.sub(r"^(\s*<p>)\s*<b>(?!השקלול כעת)[^<]{2,40}[.:]</b>\s*", r"\1", text)  # תווית בפתיחה ("התמונה האזורית.") — כבר כותרת הסעיף
    text = re.sub(r"([\u05d0-\u05ea])\1{2,}", r"\1\1", text)
    return text


# 23.12: עובדות מצב המסחר מההנחיה דלפו לטקסט ("השוק בטייוואן סגור כעת, ובוול סטריט המסחר במצב של סגירה...") ונשארו באתר שבוע
SESSION_NARR = re.compile(r"(?:פתוח|פתוחה|סגור|סגורה)\s+כעת|במצב של סגירה|היום האחרון שנסגר|לא דווחו תנועות|אין כאן תנועה|שיש לציין")


def sentence_extra(plain):
    """בדיקות שחלות על כל משפט בנפרד (משמשות גם להצלת טקסט שנפסל)."""
    errs = []
    if SESSION_NARR.search(plain):
        errs.append("תיאור של מצב המסחר עצמו (פתוח/סגור כעת) — לא שייך לטקסט; כתוב על השוק")
    if any(f in plain.lower() for f in FORBIDDEN):
        errs.append("ביטוי אסור")
    meta = META.search(plain)
    if meta:
        errs.append(f"הערה על הנתונים עצמם ('{meta.group(0)}') — אסור באתר; כתוב רק על השוק")
    return errs


def check(text, facts, old="", now=None, session=True):
    fj = json.dumps(facts, ensure_ascii=False) + " " + old
    plain = TAGS.sub(" ", text)
    errs = [f"מספר שאינו במקורות: {n}" for n in unknown_numbers(plain, fj)]
    errs += direction_errors(plain, json.dumps(facts, ensure_ascii=False))
    errs += sentence_extra(plain)
    if re.search(r"<(?!/?(p|b|br)\b)[a-z]", text, re.I):
        errs.append("תגית HTML אסורה")
    if len(plain.strip()) < 80:
        errs.append("קצר מדי")
    if now and session:
        errs += market_session.check_text(plain, now)
    if now:
        import consistency
        errs += [f"לשון עתיד על תאריך שכבר עבר: {x}" for x in consistency.past_future(plain, now.date() if hasattr(now, "date") else now)]
    return errs


def write(name, instructions, facts, old="", maxlen=1400):
    """מחזיר טקסט HTML מאומת, או None (והעמוד נשאר עם הטקסט הקודם)."""
    if not KEY:
        return None
    facts = clean(dict(facts, us_market_open_now=market_open_us(NOW), market_session=market_session.text_facts(NOW)))
    prompt = (f"אתה כותב בעמוד מחקר שוק בעברית, באתר שמוצג לציבור. {instructions}\n"
              "כללים: רק מתוך העובדות (ומהטקסט הקיים, אם ניתן). כל מספר חייב להופיע במקורות כפי שהוא, ובכיוון הנכון (חיובי = עלייה). "
              "ציין מקור בסוגריים לכל עובדה מהחדשות (שם האתר) ו-(יאהו פייננס) למחירים. בלי המלצות ובלי תחזיות מחיר. "
              "האתר מוצג לציבור: אסור להזכיר את 'הנתונים', 'העובדות', מה חסר או מה לא נמסר — אם אין נתון, פשוט אל תכתוב עליו. "
              "בלי כותרת או תווית בפתיחה (כמו 'מצב השוק:'). שמות מדדים ומדינות בלי ה' הידיעה ('טאייקס', 'סין' — לא 'הטאיוואן', 'הסין'). מצב נוכחי — לא יומן. כתוב תאריכים בפורמט DD.MM. בקיצורים עבריים — ״. "
              "כשכמה עובדות באותה פסקה מאותו מקור — ציין אותו פעם אחת בסוף המשפט האחרון שלהן, לא אחרי כל משפט. "
              "שינויים מופיעים עם סימן מפורש (+ עלייה, − ירידה) — שמור על הכיוון. אם us_market_open_now הוא true, המסחר בוול סטריט עדיין פתוח — כתוב 'במסחר', לא 'נסגר'. "
              f"מותר רק <p> ו-<b>. אורך: עד {maxlen} תווים.\n" + market_session.SESSION_PROMPT +
              "החזר רק את הטקסט עצמו (HTML), בלי שום דבר לפניו או אחריו.\n\n"
              f"<facts>\n{json.dumps(facts, ensure_ascii=False)}\n</facts>\n" + (f"<existing>\n{old}\n</existing>\n" if old else ""))
    errs = []
    for _ in range(2):
        try:
            res = ask({"model": MODEL, "max_tokens": 3000, "messages": [{"role": "user", "content": prompt}]}, KEY)
            text = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text").strip()
            text = re.sub(r"^```(?:html)?\s*|\s*```$", "", text).strip()
        except Exception as e:  # noqa: BLE001
            LOG["errors"].append(f"{name}: {e}")
            return None
        text = garble.scrub_text(text, f"pages.{name}")
        text = fix_signs_obj(text)
        text = re.sub(r"^(<p>)?\s*(<b>)?\s*מצב השוק\s*[:.]\s*(</b>)?\s*", r"\1", text)
        text = clean_html(text)
        if text and not text.startswith("<p>"):
            text = "<p>" + text + "</p>"
        # פסקאות על שווקים באסיה ובאירופה אינן על המסחר בארה״ב — בודק הסשן האמריקאי לא חל עליהן
        errs = check(text, facts, old, NOW, session=not re.match(r"regions\.(asia|europe)\.", name))
        if not errs:
            LOG["written"].append(name)
            return text
        prompt += "\n\nהטקסט הקודם נפסל: " + "; ".join(errs[:6]) + ". כתוב מחדש."
    # לא נשארים טקסטים שלא חודשו (המשתמש, 22.12): 1) מוחקים רק את המשפטים הפגומים; 2) ניסיון אחד במודל חזק יותר
    session = not re.match(r"regions\.(asia|europe)\.", name)
    src = json.dumps(facts, ensure_ascii=False) + " " + old
    for attempt in ("salvage", "escalate"):
        if attempt == "escalate":
            try:
                res = ask({"model": salvage.FALLBACK_MODEL, "max_tokens": 3000, "messages": [{"role": "user", "content": prompt}]}, KEY)
                text = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text").strip()
                text = re.sub(r"^```(?:html)?\s*|\s*```$", "", text).strip()
                text = clean_html(fix_signs_obj(garble.scrub_text(text, f"pages.{name}")))
                if text and not text.startswith("<p>"):
                    text = "<p>" + text + "</p>"
            except Exception as e:  # noqa: BLE001
                LOG["errors"].append(f"{name}: escalate {e}")
                break
            errs = check(text, facts, old, NOW, session=session)
            if not errs:
                LOG["written"].append(f"{name} (מודל חזק)")
                return text
        fixed, n = salvage.drop_bad_sentences(text, src, json.dumps(facts, ensure_ascii=False), NOW if session else None, sentence_extra)
        if n and not check(fixed, facts, old, NOW, session=session):
            LOG["written"].append(f"{name} (נמחקו {n} משפטים)")
            return fixed
    LOG["rejected"].append(f"{name}: {errs[:3]}")
    return None


def idx_facts(I, k):
    v = I.get(k)
    if not v:
        return None
    px = v["px"]
    return {"name": k, "last": px["last"], "change_day": signed(px.get("d1")), "change_week": signed(pct(px["last"], px.get("w"))),
            "change_month": signed(pct(px["last"], px.get("m"))), "change_ytd": signed(pct(px["last"], px.get("ytd"))), "date": v.get("date")}


def mw_country(cid):
    """ריבית, אינפלציה ותשואת 10 שנים רשמיות של מדינה — כעובדות למודל (בלי שדות ריקים).
    שמות המפתחות בלי 'pct'/'chg' בכוונה: אלה רמות, לא שינויים — בדיקת הכיוון לא חלה עליהן."""
    c = (MW.get("countries") or {}).get(cid) or {}
    o = {}
    if c.get("policy"):
        o["policy_rate_percent"] = c["policy"]["v"]
        o["policy_rate_source"] = c["policy"].get("src")
    if c.get("cpi"):
        o["inflation_yoy_percent"] = c["cpi"]["v"]
        o["inflation_month"] = c["cpi"].get("period")
        o["inflation_source"] = c["cpi"].get("src")
    if c.get("y10"):
        o["gov_bond_10y_percent"] = c["y10"]["v"]
        o["gov_bond_10y_asof"] = c["y10"].get("date") or c["y10"].get("period")
    return o


def fred_macro(cfg):
    out = {}
    for k, sid in cfg.get("fred_macro", {}).items():
        try:
            # 460 יום: שנתי (YoY) צריך 13 נקודות חודשיות, והנתון האחרון מתפרסם בפיגור של חודש
            since = (dt.date.today() - dt.timedelta(days=460)).isoformat()
            pts = []
            for d0, v0 in fred.rows(sid, since, timeout=45, get=lambda u, t: cr.get(u, cr.WEB_UA, timeout=t)):
                try:
                    pts.append((d0, float(v0)))
                except ValueError:
                    continue  # ערך חסר ('.' או ריק)
            d, v = pts[-1]
            if k.endswith("_yoy") and len(pts) > 12:
                out[k] = {"yoy_percent": round((v / pts[-13][1] - 1) * 100, 1), "month": d[:7]}
            elif k == "payrolls" and len(pts) > 1:
                out[k] = {"change_thousands": round(v - pts[-2][1]), "month": d[:7]}
            else:
                out[k] = {"value": v, "period": d[:7]}
        except Exception as e:  # noqa: BLE001
            LOG["errors"].append(f"FRED {sid}: {e}")
    return out


def tidy_fin(text):
    """ניקוי קוסמטי לפסקת 'חברות מובילות': בלי '+' אחרי ב־/ב-, עד ספרה אחת אחרי הנקודה, ומקף בין קידומת עברית לשם לועזי (וSBI → ו-SBI)."""
    text = re.sub(r"([בלמכ][\-־]?)[\u200e\u200f]*\+(\d)", r"\1\2", text)
    # "ירד ב-−11%" — סימן כפול אחרי מילת ירידה
    text = re.sub(r"((?:ירד\w*|ירידה|נמוכ\w*|נמוך|צנח\w*|איבד\w*)\s+(?:של\s+)?ב?[\-־]?)[\u200e\u200f]*[\-−](\d)", r"\1\2", text)
    text = re.sub(r"(\d+)\.(\d)\d+%", r"\1.\2%", text)
    text = re.sub(r"(\d+)\.0%", r"\1%", text)
    return re.sub(r"(?<![\u05d0-\u05ea])([ובלמכשה])(?=[A-Z])", r"\1-", text)


def fin_facts(R):
    """עובדות לפסקת 'חברות מובילות' של מדינה, מ-data/regional.json (collect_regional.py). אין נתונים — None (ללא קריאת מודל)."""
    rows = []
    for x in (R or []):
        if x.get("kind") not in ("bank", "insurer") or x.get("pb") is None:
            continue
        rows.append({"name": x["he"], "kind": "בנק" if x["kind"] == "bank" else "ביטוח", "pb": x["pb"],
                     **({"roe_pct": round(x["roe"] * 100, 1)} if x.get("roe") is not None else {}),
                     **({"div_yield_pct": round(x["dy"] * 100, 1)} if x.get("dy") is not None else {}),
                     # ערכים עם סימן (חיובי = השווי ההוגן מעל המחיר / עלייה), ועוד משפט מוכן — ערך מוחלט עם מילת כיוון נפרדת
                     # גרם למודל להפוך את הכיוון ולבודק הכיוון לפסול ירידות אמיתיות (16.12)
                     **({"upside_to_fair_value_pct": round(x["upside"] * 100),
                         "fair_value_vs_price": (f"השווי ההוגן גבוה ב-{abs(round(x['upside'] * 100))}% מהמחיר" if x["upside"] >= 0
                                                 else f"השווי ההוגן נמוך ב-{abs(round(x['upside'] * 100))}% מהמחיר")} if x.get("upside") is not None else {}),
                     **({"change_1y_pct": round(x["y1"] * 100)} if x.get("y1") is not None else {})})
    return rows if len(rows) >= 2 else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", type=str.lower, choices=["draft", "live"], default="draft")
    ap.add_argument("--weekly", action="store_true", help="לכפות את העדכון השבועי")
    a = ap.parse_args()
    cfg = load("config/pages.json")
    stocks = load("data/stocks.json").get("tickers", {})
    I = load("data/indices.json").get("items", {})
    research = load("data/research.json").get("tickers", {})
    rates = load("data/rates.json")
    cnews = load("data/company_news.json").get("tickers", {})
    RF = load("data/regional.json")
    alerts = load("data/alerts.json").get("items", [])
    portfolio = load("content/site/meta.json").get("portfolio", [])
    names = {t: load(f"content/companies/{t}.json").get("he", t) for t in portfolio}
    S = {k: load(f"content/site/{k}.json") for k in ("events", "reports", "bonds", "regions", "sectors", "macro")}
    state = load("data/pages_state.json")
    last_weekly = dt.datetime.fromisoformat(state["weekly"]) if state.get("weekly") else None
    weekly = a.weekly or not last_weekly or NOW - last_weekly >= dt.timedelta(days=6)

    # א. בקוד
    S["events"] = update_events(S["events"], research, names, cfg, S["bonds"])
    S["reports"] = update_reports(S["reports"], research, names, stocks)
    S["bonds"] = update_credit(S["bonds"], rates)
    S["bonds"] = update_yields(S["bonds"], rates)

    # ב. מודל — משימות במקביל
    jobs = []
    for reg in ("asia", "europe"):
        R = S["regions"].get(reg) or {}
        rc = cfg["regions"][reg]
        jobs.append((f"regions.{reg}.summary", ("regions", reg, "summary"),
                     "כתוב את 'התמונה האזורית': 2–3 פסקאות קצרות — מה קורה בשווקים באזור ולמה, ומה זה אומר לתיק מניות טכנולוגיה ובינה מלאכותית. פתח ב-<p><b>התמונה האזורית.</b>",
                     lambda rc=rc: {"indices": [x for x in (idx_facts(I, k) for k in rc["indices"]) if x], "news": news(rc["q"])},
                     R.get("summary", "") if weekly else "", 1600))
        for c in R.get("countries", []):
            cc = cfg["countries"].get(c["id"])
            if not cc:
                continue
            if cc.get("index"):  # 28.12: מדינה בלי בורסה (קוריאה הצפונית) — אין "מצב השוק" לכתוב; הטקסט הקבוע נשאר
                jobs.append((f"regions.{reg}.{c['id']}.market", ("country", reg, c["id"], "market"),
                             f"כתוב את פסקת 'מצב השוק' של {c['name']}: מה עשה שוק המניות לאחרונה ולמה, לפי המדד והחדשות. פסקה אחת או שתיים.",
                             lambda cc=cc: {"index": idx_facts(I, cc["index"]), "news": news(cc["q"])},
                             "", 900))
            fin = fin_facts(RF.get("countries", {}).get(c["id"]))
            if fin:
                jobs.append((f"regions.{reg}.{c['id']}.fin", ("country", reg, c["id"], "fin"),
                             f"כתוב פסקה קצרה (עד 4 משפטים) בנושא 'חברות מובילות: בנקים וביטוח' של {c['name']}: איך נסחרים הבנקים וחברות הביטוח המובילות לפי מכפיל ההון, ה-ROE, תשואת הדיבידנד והשווי ההוגן, ואיך זה משתווה בין החברות. מקור: (יאהו פייננס). כתוב אחוזים בלי סימן פלוס או מינוס ובלי ספרות אחרי הנקודה מעבר לאחת (למשל 'ב-51%'); ערך שלילי ב-change_1y_pct הוא ירידה — כתוב 'ירדה ב-12%'. את היחס לשווי ההוגן כתוב רק כפי שמופיע ב-fair_value_vs_price (ערך שלילי ב-upside_to_fair_value_pct = המחיר מעל השווי ההוגן); לפני שם לועזי השתמש במקף (למשל 'ו-SBI').",
                             lambda fin=fin: {"companies": fin}, c.get("fin", ""), 900))
            if weekly:
                for fld, what in (("macro", "המאקרו (צמיחה, אינפלציה, ריבית, מטבע)"), ("geo", "הגיאופוליטיקה")):
                    jobs.append((f"regions.{reg}.{c['id']}.{fld}", ("country", reg, c["id"], fld),
                                 f"עדכן את פסקת {what} של {c['name']}: השאר ניתוח שעדיין נכון, הסר או החלף עובדות ותאריכים שהתיישנו, והוסף את מה שחדש בחדשות.",
                                 lambda cc=cc, cid=c["id"], fld=fld: {"news": news(cc["q"], days=8, n=8),
                                                                      **({"official_data": mw_country(cid)} if fld == "macro" and mw_country(cid) else {})},
                                 c.get(fld, ""), 1200))
    for sec in S["sectors"].get("list", []):
        ov = sec.get("overview", "")
        if "השקלול כעת" not in ov:
            continue
        mem = sec.get("members", [])

        def sf(mem=mem):
            rows = []
            for t in mem:
                s = stocks.get(t, {}).get("px", {})
                if s.get("last"):
                    rows.append({"ticker": t, "name": names.get(t, t), "price": s["last"], "change_day": signed(s.get("d1")),
                                 "change_week": signed(pct(s["last"], s.get("w"))), "change_month": signed(pct(s["last"], s.get("m"))),
                                 "from_52w_high": signed(pct(s["last"], (stocks[t].get("w52") or [0, 0])[1]))})
            hd = [{"ticker": t, "title": x[1], "source": x[5], "date": x[0]} for t in mem for x in (cnews.get(t, {}).get("direct") or [])[:2]]
            al = [x["text"] for x in alerts if x.get("t") in mem][:6]
            return {"members": rows, "alerts": al, "headlines": hd[:12], "date": TODAY.strftime("%d.%m.%Y")}
        jobs.append((f"sectors.{sec['id']}.now", ("sector", sec["id"]),
                     f"כתוב את פסקת 'השקלול כעת' של סקטור {sec.get('short') or sec['name']}: איך נסחרו החברות בסקטור בשבוע ובחודש האחרונים, מה הזיז אותן, ומה העמדה כעת. פתח ב-<p><b>השקלול כעת.</b> ושמור על פסקה אחת.",
                     sf, "", 1300))
    jobs.append(("bonds.credit.note", ("credit_note",),
                 "כתוב 2–3 משפטים על מרווחי האשראי בארה״ב: היכן הם עומדים בדירוג השקעה ובתשואה גבוהה, איך השתנו בחודש, ומה זה אומר לחברות ממונפות כמו הניאו-קלאוד. נ״ב = נקודות בסיס. מקור: (פרד).",
                 lambda: {"credit": {k: S["bonds"]["credit"].get(k) for k in ("ig_oas_bp", "hy_oas_bp", "ig_chg1m", "hy_chg1m", "asof")}}, "", 600))
    jobs.append(("bonds.takeaways", ("takeaways",),
                 "כתוב 3 נקודות קצרות (כל אחת בפסקה <p> נפרדת) — מה אומר שוק האג״ח והאשראי לתיק מניות צמיחה: עקום התשואות האמריקאי, התשואה הריאלית והאינפלציה הגלומה, מרווחי האשראי. מקור: (משרד האוצר האמריקאי) לעקום, (פרד) לשאר.",
                 lambda: {"us_curve": rates.get("us"), "fred": rates.get("fred"),
                          "credit_bp": {k: S["bonds"]["credit"].get(k) for k in ("ig_oas_bp", "hy_oas_bp", "ig_chg1m", "hy_chg1m", "asof")}}, "", 1500))
    if weekly:
        fm = fred_macro(cfg)
        for k, mc in cfg.get("macro", {}).items():
            M = S["macro"].get(k) or {}
            for fld in ("macro", "geo"):
                if fld in M:
                    jobs.append((f"macro.{k}.{fld}", ("macro", k, fld),
                                 "עדכן את הפסקה הקיימת: השאר ניתוח שעדיין נכון, הסר או החלף עובדות ותאריכים שהתיישנו, והוסף נתונים וחדשות עדכניים.",
                                 lambda mc=mc, k=k: {"news": news(mc["q"], days=8, n=8), **({"us_macro_fred": fm} if k == "us" else {}),
                                                     **({"official_data": mw_country(mc.get("mw", k))} if mw_country(mc.get("mw", k)) else {})},
                                 M.get(fld, ""), 2200))

    # תדירות המודל (config/ai_schedule.json): בריצת ערב אין קריאות מודל והטקסטים הקיימים נשארים; העדכונים בקוד (אירועים, דוחות, אג״ח) ממשיכים
    from ai_schedule import run_allowed
    ai_ok = run_allowed("pages", NOW)
    if not ai_ok:
        jobs = []

    def run(j):
        name, target, instr, factsf, old, mx = j
        try:
            facts = factsf()
        except Exception as e:  # noqa: BLE001
            LOG["errors"].append(f"{name}: facts {e}")
            return j, None
        return j, write(name, instr, facts, old, mx)
    with ThreadPoolExecutor(4) as ex:
        results = list(ex.map(run, jobs))

    changed = {"events", "reports", "bonds"}
    for (name, target, *_), text in results:
        if not text:
            continue
        kind = target[0]
        if kind == "regions":
            S["regions"][target[1]]["summary"] = text
            changed.add("regions")
        elif kind == "country":
            for c in S["regions"][target[1]]["countries"]:
                if c["id"] == target[2]:
                    c[target[3]] = tidy_fin(text) if target[3] == "fin" else text
            changed.add("regions")
        elif kind == "sector":
            for sec in S["sectors"]["list"]:
                if sec["id"] == target[1]:
                    stamp = re.sub(r"\s*<span class=\"note\">\(עודכן [^)]*\)</span>", "", text).strip()
                    stamp = re.sub(r"\s*</p>\s*$", "", stamp) + f' <span class="note">(עודכן {TODAY.strftime("%d.%m.%Y")})</span></p>'  # תאריך עדכון — גם לבודק העדכניות
                    sec["overview"] = re.sub(r"<p><b>השקלול כעת\.?</b>[\s\S]*?(?:</p>|$)", stamp.replace("\\", "\\\\"), sec["overview"], count=1)
            changed.add("sectors")
        elif kind == "credit_note":
            S["bonds"]["credit"]["note"] = H.unescape(re.sub(r"</?p>", "", text)).strip()
        elif kind == "takeaways":
            S["bonds"]["takeaways"] = [H.unescape(re.sub(r"</?p>", "", p)).strip() for p in re.findall(r"<p>[\s\S]*?</p>", text)] or S["bonds"]["takeaways"]
        elif kind == "macro":
            S["macro"][target[1]][target[2]] = text
            changed.add("macro")

    (ROOT / "data/pages_draft.json").write_text(json.dumps({"log": LOG, "weekly": weekly, **{k: S[k] for k in changed}},
                                                           ensure_ascii=False, indent=1), encoding="utf-8")
    if a.mode == "live":
        for k in changed:
            (ROOT / f"content/site/{k}.json").write_text(json.dumps(fix_signs_obj(S[k]), ensure_ascii=False, indent=1), encoding="utf-8")
        if weekly and KEY and ai_ok:
            (ROOT / "data/pages_state.json").write_text(json.dumps({"weekly": NOW.isoformat(timespec="minutes")}), encoding="utf-8")
    print(json.dumps({"weekly": weekly, "written": len(LOG["written"]), "rejected": LOG["rejected"][:6], "garble_repairs": garble.drain(), "errors": LOG["errors"][:6]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
