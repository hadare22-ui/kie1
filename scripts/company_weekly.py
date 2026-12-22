#!/usr/bin/env python3
"""סיכום שבועי אוטומטי לכל חברה ("השבוע ב-X"): data/company_weekly.json.

רץ בתוך collect-data, אבל בפועל כותב פעם בשבוע (אם הקובץ ישן מ-6 ימים, או עם --force).
מקורות: רק data/ — מחיר ושינויים, יעדים והמלצות, ציון כמותי, דוחות, התראות, חדשות החברה (מתורגמות), שינויי דירוג.
המודל הקטן כותב 3–5 משפטים בעברית; הקוד בודק שכל מספר קיים בעובדות ושאין המלצות. נכשל → החברה בלי סיכום השבוע.
"""
import argparse
import datetime as dt
import json
import os
import pathlib
import sys
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import garble  # noqa: E402
import pxtokens  # noqa: E402
from auto_brief import ask, NUM, norm, FORBIDDEN, direction_errors, numbers_ok_set, unknown_numbers, signed, fix_signs_obj  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
IL = ZoneInfo("Asia/Jerusalem")
OUT = ROOT / "data/company_weekly.json"
OUT_IL = ROOT / "data/company_weekly_il.json"  # מניות ישראל — קובץ נפרד, כדי שהתיק לא יושפע


def load(p, d=None):
    try:
        return json.loads((ROOT / p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {} if d is None else d


def pct(a, b):
    return round((a / b - 1) * 100, 1) if a and b else None


def facts_for(t, now, stocks, research, cnews, alerts, name):
    s, r = stocks.get(t, {}), research.get(t, {})
    px = s.get("px", {})
    F = {"company": name, "ticker": t, "date": now.strftime("%d.%m.%Y")}
    if px.get("last"):
        F["price"] = {"last": px["last"], "date": s.get("pxDate"), "change_week": signed(pct(px["last"], px.get("w"))),
                      "change_month": signed(pct(px["last"], px.get("m"))),
                      "from_52w_high": signed(pct(px["last"], (s.get("w52") or [0, 0])[1]))}
    if r.get("targets"):
        F["analyst_target_mean"] = r["targets"].get("mean")
    if r.get("ratings"):
        F["ratings"] = r["ratings"]
    if r.get("quant"):
        F["quant_grade"] = r["quant"]["grade"]
    e = r.get("earnings") or {}
    if e.get("history"):
        h = e["history"][0]
        F["last_earnings"] = {"date": h[0], "eps_est": h[1], "eps_actual": h[2], "surprise_pct": h[3]}
    if e.get("next"):
        F["next_earnings"] = e["next"]
    wk = now.date() - dt.timedelta(days=8)

    def recent(d):
        try:
            return dt.datetime.strptime(d[:10], "%d.%m.%Y").date() >= wk
        except ValueError:
            return False
    F["rating_changes"] = [{"date": u[0], "firm": u[1], "from": u[2], "to": u[3], "action": u[4], "target": u[6]}
                           for u in (r.get("ud") or []) if recent(u[0])][:6]
    F["alerts"] = [a["text"] for a in alerts if a.get("t") == t and recent(a.get("date", ""))][:6]
    cn = cnews.get(t, {})
    F["news"] = [{"date": x[0], "title": x[1], "why": x[2], "tone": x[3], "source": x[5]}
                 for x in (cn.get("direct") or []) + (cn.get("related") or []) if recent(x[0])][:10]
    return F


IL_FRESH = dt.timedelta(hours=7)  # סיכום ישראל יומי: ריצות 08:35 ו-23:30 (הפרש ~9 שעות) — שתיהן כותבות
IL_DAYS = 2


def il_facts_for(t, now, il_row, content, hot_days, cnews_il=None):
    """עובדות למניה ישראלית: שם, מחיר בשקלים ושינויים (יום/שבוע), ציון הניתוח וידיעות מהיומיים האחרונים
    (מוסברות מ-hotnews_il + חדשות החברה מ-company_news_il). בלי רשת."""
    px = il_row.get("px", {})
    v = content.get("verdict") or {}
    F = {"company": content.get("he") or il_row.get("he") or t, "ticker": t, "date": now.strftime("%d.%m.%Y"), "currency": "שקלים"}
    if px.get("last"):
        F["price"] = {"last": px["last"], "date": il_row.get("pxDate"), "change_day": signed(px.get("d1")),
                      "change_week": signed(pct(px["last"], px.get("w"))), "change_month": signed(pct(px["last"], px.get("m"))),
                      "change_ytd": signed(pct(px["last"], px.get("ytd")))}
    if v.get("score") is not None:
        F["analysis_verdict"] = {"score": v.get("score"), "label": v.get("label")}
    wk = now.date() - dt.timedelta(days=IL_DAYS)
    news = []
    for d in hot_days:
        try:
            day = dt.datetime.strptime((d.get("date") or "")[:10], "%d.%m.%Y").date()
        except ValueError:
            continue
        if day < wk:
            continue
        for it in d.get("items") or []:
            if t in (it.get("tickers") or []) and it.get("title_he") and it.get("what"):
                news.append({"date": d["date"], "title": it["title_he"][:160], "what": it["what"][:220]})
    for x in ((cnews_il or {}).get(t, {}).get("direct") or []):
        try:
            day = dt.datetime.strptime(x[0][:10], "%d.%m.%Y").date()
        except ValueError:
            continue
        if day >= wk and x[1]:
            news.append({"date": x[0], "title": x[1][:160], "what": (x[2] or "")[:220], "source": x[5]})
    seen, uniq = set(), []
    for n in news:
        if n["title"] not in seen:
            seen.add(n["title"])
            uniq.append(n)
    F["news"] = uniq[:8]
    return F


PROMPT = """אתה כותב סיכום שבועי קצר לחברה בעמוד מחקר מניות בעברית.
כתוב 3–5 משפטים: מה קרה השבוע לחברה ולמניה, מה החדשות המרכזיות אומרות עליה, ומה הדבר הבא שכדאי לעקוב אחריו (למשל דוח קרוב).
כללים: רק מתוך העובדות שלמטה; כל מספר חייב להופיע בעובדות כפי שהוא; בלי המלצות קנייה/מכירה ובלי תחזיות מחיר; ציין מקור בסוגריים כשמביאים ידיעה (שם האתר). בקיצורים השתמש ב-״.
שינויים מופיעים עם סימן מפורש (+ עלייה, − ירידה) — שמור על הכיוון. אל תזכיר את "העובדות" או מה חסר בהן.
החזר רק את הטקסט עצמו, בלי שום דבר לפניו או אחריו.

<facts>
{facts}
</facts>"""


PROMPT_IL = PROMPT.replace("סיכום שבועי קצר", "סיכום יומי קצר").replace("מה קרה השבוע לחברה", "מה קרה היום ובימים האחרונים לחברה")


def check(text, F):
    fj = json.dumps(F, ensure_ascii=False)
    errs = [f"מספר שאינו בעובדות: {n}" for n in unknown_numbers(text, fj)]
    errs += direction_errors(text, fj)
    if len(text) < 60:
        errs.append("קצר מדי")
    if any(f in text.lower() for f in FORBIDDEN):
        errs.append("ביטוי אסור")
    return errs


def write_one(t, F, key, model, tmpl=None):
    prompt = (tmpl or PROMPT).format(facts=json.dumps(F, ensure_ascii=False))
    errs = []
    for _ in range(2):  # ניסיון תיקון אחד עם סיבות הפסילה
        try:
            res = ask({"model": model, "max_tokens": 1500, "messages": [{"role": "user", "content": prompt}]}, key)
            text = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text").strip()
        except Exception as e:  # noqa: BLE001
            return t, None, f"{t}: {e}"
        text = garble.scrub_text(text, f"company_weekly.{t}")
        errs = check(text, F)
        if not errs:
            return t, text, None
        prompt += "\n\nהטקסט הקודם נפסל: " + "; ".join(errs) + ". כתוב מחדש — רק מספרים שמופיעים בעובדות כפי שהם, ובכיוון הנכון (חיובי = עלה, שלילי = ירד)."
    # לא נשארים טקסטים שלא חודשו (המשתמש, 22.12): מחיקת המשפטים הפגומים, ואז ניסיון אחד במודל חזק יותר
    import salvage
    fj = json.dumps(F, ensure_ascii=False)
    extra = lambda s: ["ביטוי אסור"] if any(f in s.lower() for f in FORBIDDEN) else []  # noqa: E731
    fixed, n = salvage.drop_bad_sentences(text, fj, fj, None, extra)
    if n and not check(fixed, F):
        return t, fixed, None
    try:
        res = ask({"model": salvage.FALLBACK_MODEL, "max_tokens": 1500, "messages": [{"role": "user", "content": prompt}]}, key)
        text = garble.scrub_text("".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text").strip(), f"company_weekly.{t}")
        errs = check(text, F)
        if errs:
            fixed, n = salvage.drop_bad_sentences(text, fj, fj, None, extra)
            if n and not check(fixed, F):
                text, errs = fixed, []
        if not errs:
            return t, text, None
    except Exception as e:  # noqa: BLE001
        errs = list(errs) + [f"escalate: {e}"]
    return t, None, f"{t}: rejected {errs[:3]}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    now = dt.datetime.now(IL)
    rc = main_portfolio(a, now)
    try:
        main_il(a, now)
    except Exception as e:  # noqa: BLE001 — מניות ישראל לא מפילות את שאר הצנרת
        print(f"company_weekly_il: {e}")
    return rc


def main_il(a, now):
    """סיכום יומי למניות config/israel.json → data/company_weekly_il.json: נכתב מחדש בכל ריצה אם הקובץ ישן מ-7 שעות
    (08:35 ו-23:30); אם טרי — ניסיון חוזר רק לחברות שנפסלו."""
    prev = load("data/company_weekly_il.json")
    only = None
    if not a.force and prev.get("generated"):
        age = now - dt.datetime.fromisoformat(prev["generated"])
        if age < IL_FRESH:
            only = {e.split(":")[0] for e in prev.get("errors", [])}
            if not only:
                print(f"company_weekly_il: fresh ({int(age.total_seconds() // 3600)}h) — skip")
                return 0
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        print("company_weekly_il: no API key — skip")
        return 0
    model = os.environ.get("BRIEF_MODEL") or "claude-haiku-5-5"
    rows = load("data/israel.json").get("tickers", {})
    hot_days = load("data/hotnews_il.json").get("days", [])
    cfg = (load("config/israel.json").get("stocks") or {}).keys()
    cnews_il = load("data/company_news_il.json").get("tickers", {})
    jobs = [(t, il_facts_for(t, now, rows[t], load(f"content/il/{t}.json"), hot_days, cnews_il)) for t in cfg
            if (rows.get(t) or {}).get("px", {}).get("last") and (only is None or t in only)]
    with ThreadPoolExecutor(4) as ex:
        results = list(ex.map(lambda j: write_one(j[0], j[1], key, model, PROMPT_IL), jobs))
    texts = {t: x for t, x, _ in results if x}
    errs = [e for _, _, e in results if e]
    if only is not None:
        out = {**prev, "texts": {**prev.get("texts", {}), **texts}, "errors": errs, "retried": now.isoformat(timespec="minutes")}
    else:
        for t, x in prev.get("texts", {}).items():
            if t not in texts and any(e.startswith(f"{t}:") for e in errs):
                texts[t] = x
        out = {"generated": now.isoformat(timespec="minutes"), "date": now.strftime("%d.%m.%Y"), "texts": texts, "errors": errs}
    OUT_IL.write_text(json.dumps(pxtokens.convert_obj(fix_signs_obj(out)), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"company_weekly_il: {len(texts)} written, {len(errs)} errors", errs[:5])
    return 0


def main_portfolio(a, now):
    prev = load("data/company_weekly.json")
    only = None  # השבוע כבר נכתב — מנסים שוב רק חברות שנפסלו (בלי זה הן נשארות בלי סיכום שבוע שלם)
    if not a.force and prev.get("generated"):
        age = now - dt.datetime.fromisoformat(prev["generated"])
        if age < dt.timedelta(days=6):
            only = {e.split(":")[0] for e in prev.get("errors", [])}
            if not only:
                print(f"company_weekly: fresh ({age.days}d) — skip")
                return 0
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        print("company_weekly: no API key — skip")
        return 0
    model = os.environ.get("BRIEF_MODEL") or "claude-haiku-5-5"
    stocks = load("data/stocks.json").get("tickers", {})
    research = load("data/research.json").get("tickers", {})
    cnews = load("data/company_news.json").get("tickers", {})
    alerts = load("data/alerts.json").get("items", [])
    portfolio = load("content/site/meta.json").get("portfolio", list(stocks))
    names = {t: load(f"content/companies/{t}.json").get("he", t) for t in portfolio}
    jobs = [(t, facts_for(t, now, stocks, research, cnews, alerts, names[t])) for t in portfolio
            if t in stocks and (only is None or t in only)]
    with ThreadPoolExecutor(4) as ex:
        results = list(ex.map(lambda j: write_one(j[0], j[1], key, model), jobs))
    texts = {t: x for t, x, _ in results if x}
    errs = [e for _, _, e in results if e]
    if only is not None:  # ניסיון חוזר: מצרפים לסיכומים הקיימים, התאריך נשאר של הכתיבה השבועית
        texts = {**prev.get("texts", {}), **texts}
        out = {**prev, "texts": texts, "errors": errs, "retried": now.isoformat(timespec="minutes")}
    else:
        # חברה שנכשלה — נשאר הסיכום הקודם שלה (מהשבוע שעבר), עד הניסיון החוזר בהרצה הבאה
        for t, x in prev.get("texts", {}).items():
            if t not in texts and any(e.startswith(f"{t}:") for e in errs):
                texts[t] = x
        out = {"generated": now.isoformat(timespec="minutes"), "date": now.strftime("%d.%m.%Y"), "texts": texts, "errors": errs}
    OUT.write_text(json.dumps(pxtokens.convert_obj(fix_signs_obj(out)), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"company_weekly: {len(texts)} written, {len(errs)} errors", errs[:5])
    return 0


if __name__ == "__main__":
    sys.exit(main())
