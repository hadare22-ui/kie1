#!/usr/bin/env python3
"""סיכום הדוח האחרון ("סיכום הדוח"): data/earnings_summaries.json.

ביום שחברת תיק (SEC, config/tickers.json) מפרסמת תוצאות רבעוניות: 8-K עם סעיף 2.02 ← נספח 99.1 (ההודעה לעיתונות) ←
המודל הקטן כותב 4–6 נקודות בעברית ← הקוד בודק שכל מספר מופיע בהודעה או בנתונים ושאין סתירת כיוון. נכשל → אין סיכום (ונרשם ביומן).
כל 8-K מטופל פעם אחת לעולם (מפתח: מספר הגשה; רק מוסיפים, לא מוחקים). רק הגשות מ-3 הימים האחרונים; עד 5 לריצה.
--dry או בלי ANTHROPIC_API_KEY: רק זיהוי ושליפה (בלי מודל), לא נכתב דבר."""
import argparse
import datetime as dt
import html as htmllib
import json
import os
import pathlib
import re
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import collect_research as cr  # noqa: E402
import garble  # noqa: E402
from auto_brief import ask, FORBIDDEN, direction_errors, unknown_numbers, signed, fix_signs_obj  # noqa: E402

ROOT = cr.ROOT
DAYS = 3
MAX_PER_RUN = 5
MAX_TRIES = 3
TEXT_CHARS = 12000
SLEEP = 0.15
OUT = "data/earnings_summaries.json"

PROMPT = """אתה כותב סיכום קצר של דוח רבעוני לחברה, בעברית, לעמוד מחקר מניות.
כתוב 4–6 נקודות קצרות, כל נקודה בשורה נפרדת שמתחילה ב-"- ": מה היה חזק בדוח, מה היה חלש, מה ההנהלה צופה (תחזית/גיידנס, כפי שנאמרה בהודעה), ובנקודה האחרונה משפט אחד על הקשר להערכת השווי שלנו (שווי הוגן ופוטנציאל מהעובדות).
כללים: רק מתוך ההודעה והעובדות; כל מספר חייב להופיע בהן כפי שהוא; שינויים עם סימן מפורש בעובדות (+ עלייה, − ירידה) — שמור על הכיוון; בלי המלצות קנייה/מכירה ובלי תחזיות מחיר; בלי הערות על המקור או על מה שחסר; בקיצורים השתמש ב-״.
החזר רק את הנקודות.

<facts>
{facts}
</facts>
<release>
{release}
</release>"""


def load(p, d=None):
    try:
        return json.loads((ROOT / p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {} if d is None else d


# ---------- זיהוי 8-K עם תוצאות ----------

def find_results_8k(sub, days, today=None):
    """8-K עם סעיף 2.02 שהוגשו ב-`days` הימים האחרונים. sub = JSON של data.sec.gov/submissions. חדשים קודם."""
    today = today or dt.date.today()
    since = (today - dt.timedelta(days=days)).isoformat()
    r = (sub.get("filings") or {}).get("recent") or {}
    out = []
    for i, form in enumerate(r.get("form", [])):
        fd = r["filingDate"][i]
        if fd < since:
            continue
        items = [x.strip() for x in ((r.get("items") or [""] * (i + 1))[i] or "").split(",")]
        if form == "8-K" and "2.02" in items:
            out.append({"acc": r["accessionNumber"][i], "date": fd, "doc": r["primaryDocument"][i]})
    return sorted(out, key=lambda x: x["date"], reverse=True)


# ---------- נספח 99.1 ----------

_EX = re.compile(r"(?i)ex(?:hibit)?[-_ ]?99[-_.]?0*1|ex[-_]?99")


def pick_exhibit(names, primary=""):
    """שם קובץ ה-HTML של נספח 99.1 מתוך רשימת הקבצים בהגשה (לא המסמך הראשי)."""
    htm = [n for n in names if n.lower().endswith((".htm", ".html")) and n != primary]
    for rx in (re.compile(r"(?i)99[-_.]?0*1"), _EX):
        for n in htm:
            if rx.search(n):
                return n
    return None


def html_to_text(raw, limit=TEXT_CHARS):
    s = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", raw)
    s = re.sub(r"(?i)</(p|div|tr|li|h\d|table)>|<br\s*/?>", "\n", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = htmllib.unescape(s).replace("\xa0", " ")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\s*\n\s*", "\n", s).strip()
    return s[:limit]


def fetch_release(cik, acc, primary, getter=cr.get):
    base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}"
    idx = json.loads(getter(base + "/index.json", cr.SEC_UA))
    names = [x.get("name", "") for x in (idx.get("directory") or {}).get("item", [])]
    ex = pick_exhibit(names, primary)
    if not ex:
        return None, None
    time.sleep(SLEEP)
    return html_to_text(getter(f"{base}/{ex}", cr.SEC_UA)), f"{base}/{ex}"


# ---------- עובדות ובדיקה ----------

def _dmy(iso):
    y, m, d = iso.split("-")
    return f"{d}.{m}.{y}"


def match_quarter(rows, filed_iso):
    """שורת הדוח ב-data/earnings.json שמועד הפרסום שלה קרוב (±2 ימים) למועד ההגשה."""
    f = dt.date.fromisoformat(filed_iso)
    for r in rows or []:
        try:
            if abs((dt.date.fromisoformat(r.get("rep_date", "")) - f).days) <= 2:
                return r
        except ValueError:
            continue
    return None


def build_facts(t, he, filed_iso, earn_rows, research, val):
    F = {"company": he, "ticker": t, "report_date": _dmy(filed_iso)}
    q = match_quarter(earn_rows, filed_iso)
    if q:
        F["quarter_data"] = {
            "quarter_end": q.get("q"), "revenue": q.get("rev"), "revenue_yoy_change": signed(q.get("rev_yoy")),
            "eps": q.get("eps"), "eps_yoy_change": signed(q.get("eps_yoy")), "eps_estimate": q.get("eps_est"),
            "eps_adjusted": q.get("eps_adj"), "eps_surprise_pct": signed(q.get("eps_surprise"))}
    for h in ((research or {}).get("earnings") or {}).get("history") or []:
        if h[0] == F["report_date"]:
            F["consensus"] = {"eps_estimate": h[1], "eps_actual": h[2], "eps_surprise_pct": signed(h[3])}
            break
    if val and val.get("fair") and val.get("price"):
        F["valuation"] = {"price": val["price"], "fair_value": val["fair"],
                          "upside_pct": signed(round((val["fair"] / val["price"] - 1) * 100, 1))}
    return F


def check(bullets, F, release):
    text = "\n".join(bullets)
    fj = json.dumps(F, ensure_ascii=False)
    errs = [f"מספר שאינו במקורות: {n}" for n in unknown_numbers(text, fj + "\n" + release)]
    errs += direction_errors(text, fj)
    if not 4 <= len(bullets) <= 6:
        errs.append(f"מספר נקודות {len(bullets)}")
    if any(len(b) < 15 for b in bullets):
        errs.append("נקודה קצרה מדי")
    if any(f in text.lower() for f in FORBIDDEN):
        errs.append("ביטוי אסור")
    return errs


def parse_bullets(text):
    return [re.sub(r"^[-•*]\s*", "", ln).strip() for ln in text.splitlines() if re.match(r"^\s*[-•*]\s*\S", ln)]


def summarize(t, F, release, key, model, log, asker=ask):
    """עד שני ניסיונות; מחזיר רשימת נקודות או None (ונרשם ביומן)."""
    prompt = PROMPT.format(facts=json.dumps(F, ensure_ascii=False), release=release)
    errs = []
    for _ in range(2):
        try:
            res = asker({"model": model, "max_tokens": 1200, "messages": [{"role": "user", "content": prompt}]}, key)
            text = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
        except Exception as e:  # noqa: BLE001
            log.append(f"{t}: {e}")
            return None
        bullets = fix_signs_obj([garble.scrub_text(b, f"earnings_summary.{t}") for b in parse_bullets(text)])
        errs = check(bullets, F, release)
        if not errs:
            return bullets
        prompt += "\n\nהסיכום הקודם נפסל: " + "; ".join(errs) + ". כתוב מחדש — רק מספרים שמופיעים בהודעה או בעובדות כפי שהם, ובכיוון הנכון."
    # לא נשארים טקסטים שלא חודשו (המשתמש, 22.12): נקודות פגומות יורדות (אם נשארות לפחות 4), אחרת ניסיון אחד במודל חזק יותר
    import salvage
    for m2 in (None, salvage.FALLBACK_MODEL):
        if m2:
            try:
                res = asker({"model": m2, "max_tokens": 1200, "messages": [{"role": "user", "content": prompt}]}, key)
                bullets = fix_signs_obj([garble.scrub_text(b, f"earnings_summary.{t}") for b in parse_bullets(
                    "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"))])
                errs = check(bullets, F, release)
                if not errs:
                    return bullets
            except Exception as e:  # noqa: BLE001
                errs = list(errs) + [f"escalate: {e}"]
                break
        good = [b for b in bullets if not [e for e in check([b], F, release) if not e.startswith("מספר נקודות")]][:6]
        if 4 <= len(good) and not check(good, F, release):
            return good
    log.append(f"{t}: rejected {errs[:3]}")
    return None


# ---------- ריצה ----------

def run(cfg, ciks, out_path, key, model, dry=False, today=None, getter=cr.get, asker=ask):
    doc = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}
    items, failed = doc.get("items", {}), doc.get("failed", {})
    log = []
    earn = load("data/earnings.json").get("tickers", {})
    research = load("data/research.json").get("tickers", {})
    vals = load("data/valuation.json").get("items", {})
    done = pending = 0
    for t, s in cfg.items():
        if done >= MAX_PER_RUN:
            break
        cik = ciks.get((s.get("symbol") or t).upper()) or ciks.get(t.upper())
        if not cik:
            continue
        try:
            sub = json.loads(getter(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", cr.SEC_UA))
            time.sleep(SLEEP)
            for f in find_results_8k(sub, DAYS, today):
                if f["acc"] in items or failed.get(f["acc"], {}).get("n", 0) >= MAX_TRIES:
                    continue
                pending += 1
                if dry or not key:
                    continue
                if done >= MAX_PER_RUN:
                    break
                text, url = fetch_release(cik, f["acc"], f["doc"], getter)
                if not text:
                    log.append(f"{t}: no exhibit {f['acc']}")
                    continue
                he = load(f"content/companies/{t}.json").get("he", t)
                F = build_facts(t, he, f["date"], earn.get(t), research.get(t), vals.get(t))
                done += 1
                bullets = summarize(t, F, text, key, model, log, asker)
                if bullets:
                    q = F.get("quarter_data") or {}
                    items[f["acc"]] = {"t": t, "date": _dmy(f["date"]), "filed": f["date"], "quarter": q.get("quarter_end"),
                                       "bullets": bullets, "url": url}
                else:
                    failed[f["acc"]] = {"t": t, "n": failed.get(f["acc"], {}).get("n", 0) + 1}
        except Exception as e:  # noqa: BLE001 — מניה אחת לא מפילה את השאר
            log.append(f"{t}: {e}")
    if dry or not key:
        return {"pending": pending, "log": log}
    errs = (doc.get("errors") or [])[-20:] + log
    doc = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"), "items": items, "failed": failed, "errors": errs[-30:]}
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"pending": pending, "written": done, "log": log}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--dry", action="store_true", help="זיהוי בלבד, בלי מודל ובלי כתיבה")
    a = ap.parse_args()
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    model = os.environ.get("BRIEF_MODEL") or "claude-haiku-5-5"
    cfg = json.loads((ROOT / "config/tickers.json").read_text(encoding="utf-8"))["portfolio"]
    res = run(cfg, cr.sec_cik_map(), ROOT / a.out, key, model, dry=a.dry)
    print(f"earnings_summary: {res}" + ("" if key and not a.dry else " (no model — nothing written)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
