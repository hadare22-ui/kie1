"""תיקון טקסט מודל עם 'זבל': אותיות לטיניות קטנות צמודות לאות עברית ('בהתאmaplusך').
לא פוסלים טקסט שלם — מוחקים רק את המשפט שבו נמצא הטוקן. טקסט שהתקצר מדי נופל לבדיקות הקיימות (קצר מדי → נשאר הטקסט הקודם)."""
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
HE = "א-ת"
PREFIX = "בהוכלמש"
RUN = re.compile(r"[A-Za-z]+")
URL = re.compile(r"(?:https?://|www\.)\S+|\b[\w.-]+\.(?:com|co\.il|org|net|gov|io)\b\S*", re.I)
TAGS = re.compile(r"<[^>]+>")
REPAIRS = []  # [{"where":..., "removed":..., "token":...}] — נצבר בזיכרון; המריצים מעתיקים ללוג שלהם


def _allow():
    try:
        return {w.lower() for w in json.loads((ROOT / "config/garble.json").read_text(encoding="utf-8")).get("allow", [])}
    except Exception:  # noqa: BLE001
        return set()


def find(text):
    """רשימת טוקנים לטיניים קטנים צמודים לעברית (ללא חריגים לגיטימיים)."""
    t = URL.sub(lambda m: " " * len(m.group(0)), TAGS.sub(lambda m: " " * len(m.group(0)), text or ""))
    allow, bad = _allow(), []
    isHe = lambda c: "א" <= c <= "ת"  # noqa: E731
    for m in RUN.finditer(t):
        run = m.group(0)
        l = t[m.start() - 1] if m.start() else " "
        r = t[m.end()] if m.end() < len(t) else " "
        if not (isHe(l) or isHe(r)) or not re.search(r"[a-z]", run) or run.lower() in allow:
            continue
        # קידומת עברית של אות אחת לפני שם פרטי באנגלית ('לApple', 'בNvidia')
        if run[0].isupper() and isHe(l) and not isHe(r) and l in PREFIX and not (m.start() > 1 and isHe(t[m.start() - 2])):
            continue
        # שם מותג מותר אחרי קידומת ('לiPhone')
        if isHe(l) and not isHe(r) and l in PREFIX and run.lower() in allow:
            continue
        bad.append(run)
    return bad


def has(text):
    return bool(find(text))


_BLOCK = re.compile(r"(</p>|<br\s*/?>|\n)", re.I)
_SENT = re.compile(r"(?<=[.!?:;])\s+")


def scrub_text(text, where="", log=True):
    """מוחק משפטים עם טוקן משובש. מחזיר טקסט מתוקן ('' אם לא נשאר דבר)."""
    if not isinstance(text, str) or not has(text):
        return text
    parts = _BLOCK.split(text)
    out = []
    for i in range(0, len(parts), 2):
        blk, sep = parts[i], parts[i + 1] if i + 1 < len(parts) else ""
        m = re.match(r"\s*(?:<p[^>]*>)?\s*", blk)
        head, body = blk[:m.end()], blk[m.end():]
        keep = []
        for s in _SENT.split(body):
            toks = find(s)
            if toks:
                if log:
                    REPAIRS.append({"where": where, "token": toks[0], "removed": TAGS.sub("", s).strip()[:120]})
                    print(f"[info] garble-repair {where}: הוסר משפט עם '{toks[0]}': {REPAIRS[-1]['removed']}")
            else:
                keep.append(s)
        nb = " ".join(keep).strip()
        if not TAGS.sub("", nb).strip():
            continue  # הפסקה התרוקנה — מסירים גם את התגיות שלה
        if nb.count("<b>") != nb.count("</b>"):
            nb = re.sub(r"</?b>", "", nb)
        out.append(head + nb + sep)
    res = "".join(out).strip()
    return res if TAGS.sub("", res).strip() else ""


def scrub_obj(o, where="$"):
    """סורק רקורסיבית כל מחרוזת באובייקט JSON של המודל (במקום)."""
    if isinstance(o, str):
        return scrub_text(o, where)
    if isinstance(o, list):
        return [scrub_obj(v, f"{where}[{i}]") for i, v in enumerate(o)]
    if isinstance(o, dict):
        return {k: scrub_obj(v, f"{where}.{k}") for k, v in o.items()}
    return o


def drain():
    """מחזיר ומנקה את רשימת התיקונים (ללוג/בריאות, ברמת info)."""
    r = list(REPAIRS)
    REPAIRS.clear()
    return r
