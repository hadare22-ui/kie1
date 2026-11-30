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
from auto_brief import ask, parse_json, NUM, norm, FORBIDDEN  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
IL = ZoneInfo("Asia/Jerusalem")
OUT = ROOT / "data/company_weekly.json"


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
        F["price"] = {"last": px["last"], "date": s.get("pxDate"), "change_week_pct": pct(px["last"], px.get("w")),
                      "change_month_pct": pct(px["last"], px.get("m")),
                      "from_52w_high_pct": pct(px["last"], (s.get("w52") or [0, 0])[1])}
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


PROMPT = """אתה כותב סיכום שבועי קצר לחברה בעמוד מחקר מניות בעברית.
כתוב 3–5 משפטים: מה קרה השבוע לחברה ולמניה, מה החדשות המרכזיות אומרות עליה, ומה הדבר הבא שכדאי לעקוב אחריו (למשל דוח קרוב).
כללים: רק מתוך העובדות שלמטה; כל מספר חייב להופיע בעובדות כפי שהוא; בלי המלצות קנייה/מכירה ובלי תחזיות מחיר; ציין מקור בסוגריים כשמביאים ידיעה (שם האתר). בקיצורים השתמש ב-״.
החזר JSON בלבד: {{"text": "..."}}

<facts>
{facts}
</facts>"""


def write_one(t, F, key, model):
    ok = {norm(x) for x in NUM.findall(json.dumps(F, ensure_ascii=False))} | {str(i) for i in range(13)}
    for x in list(ok):
        ok.update(norm(p) for p in x.split("."))
    msgs = [{"role": "user", "content": PROMPT.format(facts=json.dumps(F, ensure_ascii=False))}]
    err = None
    for _ in range(2):  # ניסיון תיקון אחד: מספר שלא מופיע בעובדות (למשל עיגול) — המודל מקבל את הרשימה וכותב מחדש
        try:
            res = ask({"model": model, "max_tokens": 1500, "messages": msgs}, key)
            raw = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
            text = str(parse_json(raw).get("text", "")).strip()
        except Exception as e:  # noqa: BLE001
            return t, None, f"{t}: {e}"
        bad = [n for n in NUM.findall(text) if norm(n) not in ok]
        forb = [f for f in FORBIDDEN if f in text.lower()]
        if not bad and len(text) >= 60 and not forb:
            return t, text, None
        err = f"{t}: rejected {bad[:5]}"
        msgs = msgs + [{"role": "assistant", "content": raw},
                       {"role": "user", "content": "המספרים האלה לא מופיעים בעובדות כפי שהם: " + ", ".join(bad[:10])
                        + (" ; מילים אסורות: " + ", ".join(forb) if forb else "")
                        + ". כתוב מחדש — רק מספרים שמופיעים בעובדות בדיוק (בלי עיגול), 3–5 משפטים. JSON בלבד."}]
    return t, None, err


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    now = dt.datetime.now(IL)
    prev = load("data/company_weekly.json")
    if not a.force and prev.get("generated"):
        age = now - dt.datetime.fromisoformat(prev["generated"])
        if age < dt.timedelta(days=6):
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
    jobs = [(t, facts_for(t, now, stocks, research, cnews, alerts, names[t])) for t in portfolio if t in stocks]
    with ThreadPoolExecutor(4) as ex:
        results = list(ex.map(lambda j: write_one(j[0], j[1], key, model), jobs))
    texts = {t: x for t, x, _ in results if x}
    errs = [e for _, _, e in results if e]
    # חברה שנכשלה — שומרת את הסיכום הקודם רק אם הוא מהשבוע שעבר (לא יותר)
    out = {"generated": now.isoformat(timespec="minutes"), "date": now.strftime("%d.%m.%Y"), "texts": texts, "errors": errs}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"company_weekly: {len(texts)} written, {len(errs)} errors", errs[:5])
    return 0


if __name__ == "__main__":
    sys.exit(main())
