#!/usr/bin/env python3
"""מחירים דינמיים בטקסט חברה: ממיר אזכור "מחיר נוכחי + סגירת DD.MM" לטוקנים שהאתר מחשב בזמן הצגה.
טוקנים: {{p:T}} מחיר הסגירה | {{d:T}} תאריך הסגירה | {{ab:T:L}} פער מוחלט (%) מרמה L |
{{up:T:L}} אפסייד מסומן עד יעד L | {{upa:T:L}} אפסייד מוחלט | {{pe:T}} מכפיל על רווח צפוי.
אזכור היסטורי (אירוע בתאריך, שינוי יומי, שפל/שיא, השוואה "מסגירת DD.MM") נשאר כמות שהוא."""
import re

NUM = r"\d[\d,]*(?:\.\d+)?"
CUR = r"(?:\$|₩|₪)"
DT = r"\d{1,2}\.\d{1,2}(?:\.20\d\d)?"
SENT_END = re.compile(r"\.(?=\s|<|$)")
# עוגנים של "מחיר נוכחי"
A_ANCH = re.compile(rf"\((?:כ-)?{NUM}\s?{CUR},?\s*סגירת\s+{DT}\)")
C_ANCH = re.compile(rf"במחיר\s+{NUM}\s?{CUR}\s*\(סגירת\s+{DT}\)")
B1_ANCH = re.compile(rf"בסגירת\s+{DT}\s+עמדה\s+על\s+{NUM}\s?{CUR}")
B2_ANCH = re.compile(rf"{NUM}\s?{CUR}\s+בסגירת\s+{DT}(?=,\s*כ-\d)")
ANCHORS = [A_ANCH, C_ANCH, B1_ANCH, B2_ANCH]
ANY_CLOSE = re.compile(rf"סגירת\s+{DT}")
PCT = re.compile(r"כ-(\d+(?:\.\d+)?)%")
PE_PH = re.compile(r"במכפיל של כ-(\d+(?:\.\d+)?)(?= על הרווח הצפוי)")
LVL = re.compile(rf"(?:\(|של\s)(?:כ-)?({NUM})\s?{CUR}")


def _n(s):
    return float(s.replace(",", ""))


def _fmt(x):
    s = f"{x:.4f}".rstrip("0").rstrip(".")
    return s


def classify(text):
    """[(kind, match_text)] — current / historical לכל "סגירת DD.MM" בטקסט."""
    cur = [m.span() for rx in ANCHORS for m in rx.finditer(text)]
    out = []
    for m in ANY_CLOSE.finditer(text):
        k = "current" if any(a <= m.start() and m.end() <= b for a, b in cur) else "historical"
        out.append((k, m.group(0)))
    return out


def has_current(text):
    return any(k == "current" for k, _ in classify(text))


def _sent_end(text, pos):
    m = SENT_END.search(text, pos)
    return m.start() if m else len(text)


def _anchor_price(span_text):
    m = re.search(NUM, span_text.replace("כ-", ""))
    return _n(m.group(0)) if m else None


def convert(text, t):
    """ממיר אזכורי מחיר נוכחי לטוקנים (idempotent: טקסט בלי עוגנים לא משתנה)."""
    if not isinstance(text, str) or "סגירת" not in text or not t:
        return text
    anchors = sorted(((m.start(), m.end(), i) for i, rx in enumerate(ANCHORS) for m in rx.finditer(text)))
    if not anchors:
        return text
    edits = []  # (start, end, replacement)
    covered = []
    for s, e, i in anchors:
        if any(a <= s < b for a, b in covered):
            continue
        covered.append((s, e))
        raw = text[s:e]
        P = _anchor_price(raw.split("עמדה על")[1] if i == 2 else raw)
        if i == 0:
            rep = f"({{{{p:{t}}}}}, סגירת {{{{d:{t}}}}})"
        elif i == 1:
            rep = f"במחיר {{{{p:{t}}}}} (סגירת {{{{d:{t}}}}})"
        elif i == 2:
            rep = f"בסגירת {{{{d:{t}}}}} עמדה על {{{{p:{t}}}}}"
        else:
            rep = f"{{{{p:{t}}}}} בסגירת {{{{d:{t}}}}}"
        edits.append((s, e, rep))
        if not P:
            continue
        # אחוזים נגזרים אחרי העוגן (פער מרמה) — עד סוף המשפט
        end = _sent_end(text, e)
        tail = text[e:end]
        for m in PCT.finditer(tail):
            N = float(m.group(1))
            ctx = tail[m.end():m.end() + 14]
            if not re.match(r"\s*(?:מעל|מתחת)", ctx):
                continue
            above = ctx.lstrip().startswith("מעל")
            mm = LVL.search(re.split(r",|\sוכ-", tail[m.end():m.end() + 70])[0])
            L = _n(mm.group(1)) if mm else (P / (1 + N / 100) if above else P / (1 - N / 100))
            a, b = e + m.start(), e + m.end()
            dm = re.match(r"\s*(?:מעל|מתחת)\s+ל?", tail[m.end():])
            if dm:
                b += dm.end()
                edits.append((a, b, f"כ-{{{{ab:{t}:{_fmt(L)}}}}} {{{{dir:{t}:{_fmt(L)}}}}} ל"))
            else:
                edits.append((a, b, f"כ-{{{{ab:{t}:{_fmt(L)}}}}}"))
        for m in PE_PH.finditer(tail):
            edits.append((e + m.start(), e + m.end(), f"במכפיל של כ-{{{{pe:{t}}}}}"))
        # אחוז לפני העוגן ("גבוה בכ-N% מהמחיר (P$, סגירת D)")
        pre_start = max(text.rfind(".", 0, s) + 1, s - 160)
        pre = text[pre_start:s]
        for m in PCT.finditer(pre):
            if not re.match(r"\s*(?:מ|מעל\s+)?(?:ה)?מחיר\s*$", pre[m.end():]):
                continue
            N = float(m.group(1))
            before = pre[max(0, m.start() - 25):m.start()]
            up = not re.search(r"נמוך|מתחת", before)
            cands = [x for x in LVL.finditer(pre[:m.start()])] + [x for x in re.finditer(rf"({NUM})\s?{CUR}", pre[:m.start()])]
            L = None
            for x in reversed(cands):
                v = _n(x.group(1))
                if abs((v / P - 1) * 100 * (1 if up else -1) - N) <= 2.5:
                    L = v
                    break
            if L is None:
                L = P * (1 + N / 100) if up else P * (1 - N / 100)
            a, b = pre_start + m.start(), pre_start + m.end()
            hm = re.search(r"(?:גבוה|נמוך) ב$", text[max(0, a - 8):a + 1] if False else text[max(0, a - 9):a])
            if hm:
                a -= len(hm.group(0))
                edits.append((a, b, f"{{{{hi:{t}:{_fmt(L)}}}}} בכ-{{{{upa:{t}:{_fmt(L)}}}}}"))
            else:
                edits.append((a, b, f"כ-{{{{upa:{t}:{_fmt(L)}}}}}"))
            um = re.match(r"\s+(?:מעל|מתחת)\s+(ה?מחיר)", text[b:])
            if um:
                edits[-1] = (a, b + um.end(), edits[-1][2] + f" {{{{ud:{t}:{_fmt(L)}}}}} ל{um.group(1).lstrip('ה')}")
    for s, e, rep in sorted(edits, reverse=True):
        text = text[:s] + rep + text[e:]
    return text


_TK = re.compile(r"^[A-Z0-9]{1,6}(?:\.[A-Z]{1,2})?$")


def convert_obj(o, t=None):
    """רקורסיבי; הטיקר נלקח ממפתח טיקר או משדה 't' של האובייקט."""
    if isinstance(o, str):
        return convert(o, t) if t else o
    if isinstance(o, list):
        return [convert_obj(x, t) for x in o]
    if isinstance(o, dict):
        tt = o.get("t") if isinstance(o.get("t"), str) and _TK.match(o["t"]) else t
        return {k: convert_obj(v, k if _TK.match(str(k)) and not t else tt) for k, v in o.items()}
    return o
