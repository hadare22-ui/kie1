"""הצלת טקסט שנפסל (המשתמש, 22.12: "לא נשארים טקסטים שלא חודשו").

כשהמודל נכשל בבדיקה גם אחרי ניסיון חוזר:
  1. salvage — מוחקים רק את המשפטים שבהם נמצאה הטעות (מספר שאינו במקור, כיוון הפוך, סשן מסחר, עתיד על תאריך שעבר,
     טקסט משובש), והשאר מתפרסם אם הוא עדיין עובר את הבדיקה המלאה.
  2. escalate — אם גם זה לא מספיק: ניסיון אחד במודל חזק יותר (FALLBACK_MODEL, ברירת מחדל Sonnet), רק במקרה של כשל.
"""
import json
import os
import re

FALLBACK_MODEL = os.environ.get("FALLBACK_MODEL") or "claude-sonnet-5-5"
SENT = re.compile(r"(?<=[.!?])(?:</b>)?\s+(?=\S)")


def sentence_errors(s, sources_text, facts_json=None, now=None, extra=None):
    """שגיאות שמזוהות ברמת משפט בודד (לא אורך/מבנה)."""
    import auto_brief
    import garble
    plain = re.sub(r"<[^>]+>", " ", s)
    e = []
    bad = auto_brief.unknown_numbers(plain, sources_text) if sources_text is not None else []
    if bad:
        e.append(f"מספרים: {bad[:3]}")
    if facts_json:
        e += auto_brief.direction_errors(plain, facts_json)
    if now is not None:
        import market_session
        import consistency
        e += market_session.check_text(plain, now)
        d = now.date() if hasattr(now, "date") else now
        e += consistency.past_future(plain, d)
    if garble.find(plain):
        e.append("טקסט משובש")
    if extra:
        e += list(extra(plain) or [])
    return e


def _split(text):
    """משפטים, כולל התגיות שבהם (פסקאות <p> נשמרות כיחידות נפרדות)."""
    out = []
    for para in re.split(r"(</p>\s*)", text):
        if not para:
            continue
        if re.fullmatch(r"</p>\s*", para):
            if out:
                out[-1] += para
            continue
        pieces = SENT.split(para)
        out.extend(p + " " for p in pieces[:-1])
        out.append(pieces[-1])
    return out


def drop_bad_sentences(text, sources_text, facts_json=None, now=None, extra=None):
    """(טקסט אחרי מחיקה, מספר משפטים שנמחקו). פסקה שהתרוקנה נמחקת."""
    kept, dropped = [], 0
    for s in _split(str(text or "")):
        body = re.sub(r"<[^>]+>", " ", s).strip()
        if body and len(body) > 3 and sentence_errors(s, sources_text, facts_json, now, extra):
            dropped += 1
            # שומרים תגיות פתיחה/סגירה של פסקה כדי שה-HTML יישאר תקין
            tags = "".join(re.findall(r"</?p>", s))
            kept.append(tags)
            continue
        kept.append(s)
    t = "".join(kept)
    t = re.sub(r"<p>\s*</p>", "", t)
    t = re.sub(r"<b>\s*</b>", "", t)
    t = re.sub(r"[ \t]{2,}", " ", t).strip()
    return t, dropped


def salvage_obj(obj, fields, sources_text, facts_json=None, now=None, extra=None):
    """מחיקת משפטים פגומים בשדות טקסט של אובייקט (נתיבים כמו "headline", "sections[].html", "points[][1]")."""
    obj = json.loads(json.dumps(obj, ensure_ascii=False))
    total = 0

    def fix(v):
        nonlocal total
        if isinstance(v, str):
            t, n = drop_bad_sentences(v, sources_text, facts_json, now, extra)
            total += n
            return t
        return v

    for f in fields:
        if f.endswith("[].html") and isinstance(obj.get(f[:-7]), list):
            for s in obj[f[:-7]]:
                if isinstance(s, dict):
                    s["html"] = fix(s.get("html"))
        elif f.endswith("[]") and not f.endswith("][]") and isinstance(obj.get(f[:-2]), list):  # רשימת מחרוזות (פסקאות)
            obj[f[:-2]] = [fix(x) if isinstance(x, str) else x for x in obj[f[:-2]]]
        elif f.endswith("[][1]") and isinstance(obj.get(f[:-5]), list):
            for p in obj[f[:-5]]:
                if isinstance(p, list) and len(p) == 2:
                    p[1] = fix(p[1])
        elif f in obj:
            obj[f] = fix(obj[f])
    return obj, total
