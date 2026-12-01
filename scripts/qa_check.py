#!/usr/bin/env python3
"""דוח תקינות לאתר (בלי מודל): data/health.json.
בודק טריות של קבצי data/, מניות חסרות, שגיאות איסוף, כמות חדשות, ותאריכים ישנים ב-content/site/.
Claude קורא את הדוח בסקירה השבועית; כאן רק אוספים. לא נכשל אף פעם (exit 0)."""
import datetime as dt
import json
import pathlib
import re
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
IL = ZoneInfo("Asia/Jerusalem")
now = dt.datetime.now(IL)
DATE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(20\d\d)\b")
issues, info = [], {}


def load(p):
    try:
        return json.loads((ROOT / p).read_text(encoding="utf-8"))
    except Exception as e:
        issues.append(f"{p}: לא נקרא ({e})")
        return {}


def age_h(iso):
    try:
        return round((now - dt.datetime.fromisoformat(iso).astimezone(IL)).total_seconds() / 3600, 1)
    except Exception:
        return None


# טריות data/ (בסופ"ש אין איסוף ערב, לכן סף 40 שעות; חדשות כל שעה)
for f, lim in [("stocks", 40), ("indices", 40), ("fx", 40), ("rates", 40), ("research", 40), ("company_news", 40), ("hotnews", 3)]:
    d = load(f"data/{f}.json")
    a = age_h(d.get("generated", ""))
    info[f"age_h_{f}"] = a
    if a is None or a > lim:
        issues.append(f"data/{f}.json ישן ({a} שעות, סף {lim})")

st = load("data/status.json")
if st.get("missing"):
    issues.append("מניות חסרות באיסוף: " + ", ".join(map(str, st["missing"])))
rs = load("data/research.json")
if rs.get("errors"):
    issues.append("שגיאות מחקר: " + "; ".join(map(str, rs["errors"]))[:400])
stocks = load("data/stocks.json").get("tickers", {})
stale = [t for t, v in stocks.items() if v.get("pxDate") and
         (now.date() - dt.datetime.strptime(v["pxDate"], "%d.%m.%Y").date()).days > 5]
if stale:
    issues.append("מחיר ישן (מעל 5 ימים): " + ", ".join(stale))

hot = load("data/hotnews.json").get("days", [])
info["news_days"] = len(hot)
for d in hot[:3]:
    if len(d.get("items", [])) < 10:
        issues.append(f"חדשות {d.get('date')}: רק {len(d.get('items', []))} מתוך 10")

nd = load("data/news_draft.json")
if nd:
    lg = nd.get("log", {})
    info["news_items"], info["news_main"], info["news_rejected"] = lg.get("items"), lg.get("main_items"), lg.get("rejected")
    if lg.get("errors"):
        issues.append("חדשות אוטומטיות: " + "; ".join(lg["errors"])[:300])
# עקביות מחירים: השינוי היומי מול שני הנרות האחרונים, וחורים בסדרה (כך נתפס הפיצול של SNDK)
st = load("data/stocks.json").get("tickers", {})
for t, x in st.items():
    cd, px = x.get("cd") or [], x.get("px") or {}
    if len(cd) >= 2 and px.get("d1") is not None and cd[-2][4]:
        calc = (cd[-1][4] / cd[-2][4] - 1) * 100
        if abs(calc - px["d1"]) > 0.3:
            issues.append(f"מחירים: {t} — שינוי יומי {px['d1']:+.2f}% אבל לפי הנרות {calc:+.2f}% ({cd[-2][0]}→{cd[-1][0]})")
    try:
        ds = [dt.datetime.strptime(c[0] + "." + x["pxDate"][-4:], "%d.%m.%Y") for c in cd[-22:]]
        gaps = [f"{a:%d.%m}→{b:%d.%m}" for a, b in zip(ds, ds[1:]) if 4 < (b - a).days < 300]
        if gaps:
            issues.append(f"מחירים: {t} — חסרים ימי מסחר ({', '.join(gaps)})")
    except Exception:  # noqa: BLE001
        pass
mw = load("data/macro_world.json")
if mw.get("errors"):
    issues.append("מאקרו עולמי: " + "; ".join(mw["errors"])[:300])
if mw.get("generated") and (age_h(mw["generated"]) or 0) > 30:
    issues.append(f"מאקרו עולמי לא התעדכן {age_h(mw['generated']):.0f} שעות")
si = load("data/superinvestors.json")
for f in si.get("funds", []):
    if f.get("stale"):
        issues.append(f"משקיעי-על: הדוח האחרון של {f.get('he')} ישן ({f.get('quarter')}) — לבדוק אם הקרן עברה לדווח תחת ישות אחרת")
if si.get("errors"):
    issues.append("משקיעי-על (13F): " + "; ".join(si["errors"])[:300])
cw = load("data/company_weekly.json")
if cw.get("errors"):
    issues.append("סיכומים שבועיים: " + "; ".join(cw["errors"])[:300])
pd_ = load("data/pages_draft.json")
if pd_.get("log", {}).get("rejected"):
    issues.append("עמודי רקע — נפסלו: " + "; ".join(pd_["log"]["rejected"])[:300])
bd = load("data/brief_draft.json")
if bd:
    info["brief_source"] = bd.get("log", {}).get("source")
    if info["brief_source"] != "model":
        issues.append("התדריך האחרון נוצר מתבנית: " + json.dumps(bd.get("log", {}).get("attempts", []), ensure_ascii=False)[:300])

# תאריכים ב-content/site: התאריך החדש ביותר בכל קובץ
old = {}
for p in sorted((ROOT / "content/site").glob("*.json")):
    if p.stem in ("home", "meta", "newsmeta"):
        continue  # נבנים מנתונים חיים — תאריכים בטקסט לא מעידים על עדכניות
    ds = []
    for d, m, y in DATE.findall(p.read_text(encoding="utf-8")):
        try:
            x = dt.date(int(y), int(m), int(d))
            if x <= now.date():
                ds.append(x)
        except ValueError:
            pass
    if ds:
        days = (now.date() - max(ds)).days
        info[f"content_{p.stem}_days"] = days
        if days > 8:
            old[p.stem] = days
if old:
    issues.append("עמודים שלא עודכנו מעל 8 ימים: " + ", ".join(f"{k} ({v})" for k, v in old.items()))

rep = {"generated": now.isoformat(timespec="minutes"), "ok": not issues, "issues": issues, "info": info}
(ROOT / "data/health.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(rep, ensure_ascii=False, indent=1))
for i in issues:
    print(f"::warning::{i}")
