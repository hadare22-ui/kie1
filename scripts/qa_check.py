#!/usr/bin/env python3
"""דוח תקינות לאתר (בלי מודל): data/health.json.
בודק טריות של קבצי data/, מניות חסרות, שגיאות איסוף, כמות חדשות, ותאריכים ישנים ב-content/site/.
Claude קורא את הדוח בסקירה השבועית; כאן רק אוספים. לא נכשל אף פעם (exit 0)."""
import datetime as dt
import json
import pathlib
import re
import sys
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
IL = ZoneInfo("Asia/Jerusalem")
now = dt.datetime.now(IL)
DATE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(20\d\d)\b")
# שתי רמות (02.12.2026, לבקשת המשתמש): "חשוב" — משפיע על מה שהגולש רואה (מחיר ישן, נתון חסר, חדשות בלי הסבר, תדריך מתבנית);
# "משני" — המערכת כבר טיפלה (מקור גיבוי, טקסט שנפסל ונשאר הקודם, עמוד שבועי). issues = שתיהן, עם תווית, לתאימות לאחור.
critical, minor, info = [], [], {}
issues = minor  # load() רושם קובץ שלא נקרא — מטופל למטה כחשוב


def crit(msg):
    critical.append(msg)


def low(msg):
    minor.append(msg)


def load(p):
    try:
        return json.loads((ROOT / p).read_text(encoding="utf-8"))
    except Exception as e:
        critical.append(f"{p}: לא נקרא ({e})")
        return {}


def age_h(iso):
    try:
        return round((now - dt.datetime.fromisoformat(iso).astimezone(IL)).total_seconds() / 3600, 1)
    except Exception:
        return None


# טריות data/ (בסופ"ש אין איסוף ערב, לכן סף 40 שעות; חדשות כל שעה)
for f, lim in [("stocks", 40), ("indices", 40), ("fx", 40), ("rates", 40), ("research", 40), ("company_news", 40), ("hotnews", 14)]:  # 22.12: חדשות 3 פעמים ביום (9,16,21) — הפער הארוך 20:20→08:20
    d = load(f"data/{f}.json")
    a = age_h(d.get("generated", ""))
    info[f"age_h_{f}"] = a
    if a is None or a > lim:
        crit(f"נתונים ישנים: data/{f}.json ({a} שעות, סף {lim})")

st = load("data/status.json")
kept = [m for m in st.get("missing", []) if "נשאר הערך" in str(m)]
other = [m for m in st.get("missing", []) if m not in kept]
if kept:
    crit("מניות שלא נאספו — מוצג הערך התקין הקודם: " + ", ".join(map(str, kept)))
curve_src = (load("data/rates.json").get("us") or {}).get("src", "")
for m in other:
    m = str(m)
    if m.startswith("treasury") and "FRED" in curve_src:
        low("אתר משרד האוצר האמריקאי לא זמין — עקום האג״ח נלקח מהגיבוי (FRED)")
    elif m.startswith(("indices", "fx", "rates", "treasury", "BOI", "FRED")) or ":" in m:
        low("מקור משני לא זמין (מוצג הערך הקודם): " + m)
    else:
        crit("חסר באיסוף: " + m)
rs = load("data/research.json")
if rs.get("errors"):
    crit("שגיאות מחקר: " + "; ".join(map(str, rs["errors"]))[:400])
stocks = load("data/stocks.json").get("tickers", {})
stale = [t for t, v in stocks.items() if v.get("pxDate") and
         (now.date() - dt.datetime.strptime(v["pxDate"], "%d.%m.%Y").date()).days > 5]
if stale:
    crit("מחיר ישן (מעל 5 ימים): " + ", ".join(stale))

# נתוני חוב ישנים (מעל 18 חודשים) — מסמנים; האיסוף כבר לא מציג אותם, אבל אם נכנסו — זה באג
try:
    _dbt = json.loads((ROOT / "data/debt.json").read_text(encoding="utf-8")).get("tickers", {})
    _old = [t for t, v in _dbt.items() if v.get("cov") != "none" and v.get("asof") and
            (now.date() - dt.date.fromisoformat(v["asof"])).days > 548]
    info["debt_asof_old"] = _old
    if _old:
        crit("נתוני חוב ישנים (מעל 18 חודשים): " + ", ".join(_old))
except FileNotFoundError:
    pass
except Exception as _e:
    low(f"data/debt.json: לא נקרא ({_e})")

hot = load("data/hotnews.json").get("days", [])
info["news_days"] = len(hot)
for d in hot[:3]:
    if len(d.get("items", [])) < 10:
        low(f"חדשות {d.get('date')}: רק {len(d.get('items', []))} מתוך 10")
xl = load("data/hotnews.json").get("log") or {}
for _f, _k in (("data/hotnews.json", "links_hot"), ("data/hotnews_il.json", "links_hot_il"), ("data/hotnews_vc.json", "links_hot_vc"), ("data/news_draft.json", "links_news")):
    _l = (load(_f).get("log") or {}).get("links")  # בדיקת קישורי חדשות: נבדקו/מתים/הוחלפו/הוסרו
    if _l:
        info[_k] = {k: v for k, v in _l.items() if k != "blocked"}
        if _l.get("blocked"):
            low("בדיקת קישורים — אתרים שחוסמים בדיקה אוטומטית (403/429) — הקישורים נשארים ללא אימות: " + ", ".join(_l["blocked"][:12]))


def unexplained(days, min_age_h):
    """ידיעות בלי הסבר (ולא כאלה שוויתרנו עליהן אחרי 3 ניסיונות) שפורסמו לפני יותר מ-min_age_h שעות. ידיעה חדשה יותר ממתינה לתור הבא של המודל ואינה תקלה."""
    n = 0
    for d in days:
        for i in d.get("items", []):
            if i.get("level") or i.get("xt", 0) >= 3:
                continue
            try:
                t = dt.datetime.strptime(f"{d['date']} {i.get('time') or '00:00'}", "%d.%m.%Y %H:%M").replace(tzinfo=IL)
            except (KeyError, ValueError):
                n += 1; continue
            if (now - t).total_seconds() / 3600 > min_age_h:
                n += 1
    return n


sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from ai_schedule import news_every_h  # noqa: E402
NEWS_GRACE_H = news_every_h() + 1  # המודל קורא פעם ב-news_every_h שעות (+שעה לעיכוב ריצה): ידיעה צעירה מזה עדיין לא "בלי הסבר"
if xl.get("pending"):
    old_pending = unexplained(hot, NEWS_GRACE_H)
    info["news_pending"], info["news_pending_old"] = xl["pending"], old_pending
    if xl.get("errors"):
        if old_pending:
            crit(f"10 החדשות החמות: {old_pending} ידיעות בלי הסבר בעברית" + " — " + "; ".join(xl.get("errors", []))[:200])
        else:
            low(f"10 החדשות החמות: {xl['pending']} ידיעות ממתינות להסבר" + " — " + "; ".join(xl.get("errors", []))[:200])
    elif old_pending:
        low(f"10 החדשות החמות: {old_pending} ידיעות בלי הסבר בעברית")
if xl.get("rejected"):
    low(f"10 החדשות החמות: {len(xl['rejected'])} הסברים נפסלו בבדיקה (מוצגת הכותרת בלבד)")

# עדכון אוטומטי של אירועים קריטיים (data/events.json, scripts/events.py, 23.12): שגיאה או אירוע שמצדיק בדיקת ציון — משני
if (ROOT / "data/events.json").exists():
    _ev = (load("data/events.json").get("log") or [{}])[0]
    for _e in (_ev.get("errors") or [])[:3]:
        low(f"עדכון אירועים: {_e}")
    for _r in (_ev.get("review") or [])[:5]:
        low(f"אירוע שמצדיק בדיקה של ציון הכדאיות: {_r}")

# חדשות בורסת תל אביב (data/hotnews_il.json) — אותן אזהרות, כולן משניות; קובץ חסר = עדיין לא נאסף
if (ROOT / "data/hotnews_il.json").exists():
    il = load("data/hotnews_il.json")
    for d in il.get("days", [])[:3]:
        if len(d.get("items", [])) < 10:
            low(f"חדשות ישראל {d.get('date')}: רק {len(d.get('items', []))} מתוך 10")
    xi = il.get("log") or {}
    if xi.get("pending"):
        low(f"חדשות ישראל: {xi['pending']} ידיעות בלי הסבר בעברית" + (" — " + "; ".join(xi.get("errors", []))[:200] if xi.get("errors") else ""))
    if xi.get("rejected"):
        low(f"חדשות ישראל: {len(xi['rejected'])} הסברים נפסלו בבדיקה (מוצגת הכותרת בלבד)")

# חדשות הון סיכון (data/hotnews_vc.json) — אזהרות משניות; קובץ חסר = עדיין לא נאסף
if (ROOT / "data/hotnews_vc.json").exists():
    xv = load("data/hotnews_vc.json").get("log") or {}
    if xv.get("pending"):
        low(f"חדשות הון סיכון: {xv['pending']} ידיעות בלי הסבר בעברית" + (" — " + "; ".join(xv.get("errors", []))[:200] if xv.get("errors") else ""))
    if xv.get("rejected"):
        low(f"חדשות הון סיכון: {len(xv['rejected'])} הסברים נפסלו בבדיקה (מוצגת הכותרת בלבד)")

# רגולציה (data/regulation.json) — אזהרות משניות בלבד; קובץ חסר = עדיין לא נאסף
if (ROOT / "data/regulation.json").exists():
    rg = load("data/regulation.json")
    for m, lst in (rg.get("markets") or {}).items():
        if not lst:
            low(f"רגולציה: אין פריטים בשוק {m}")
    rl = rg.get("log") or {}
    n_all = sum(len(v) for v in (rg.get("markets") or {}).values())
    if rl.get("pending"):
        low(f"רגולציה: {rl['pending']} פריטים בלי הסבר בעברית" + (" — " + "; ".join(rl.get("errors", []))[:200] if rl.get("errors") else ""))
    if n_all and len(rl.get("rejected", [])) > max(5, n_all // 4):
        low(f"רגולציה: {len(rl['rejected'])} הסברים נפסלו מתוך {n_all} (מוצג המקור באנגלית)")
    srcerr = [e for e in rl.get("errors", []) if "ANTHROPIC_API_KEY" not in e]
    if srcerr:
        low("רגולציה — מקורות שנכשלו: " + "; ".join(srcerr)[:250])

nd = load("data/news_draft.json")
if nd:
    lg = nd.get("log", {})
    info["news_items"], info["news_main"], info["news_rejected"] = lg.get("items"), lg.get("main_items"), lg.get("rejected")
    if lg.get("errors"):
        low("חדשות אוטומטיות — ידיעות שנפסלו ולא פורסמו: " + "; ".join(lg["errors"])[:300])
mw = load("data/macro_world.json")
if mw.get("errors"):
    low("מאקרו עולמי: " + "; ".join(mw["errors"])[:300])
if mw.get("generated") and (age_h(mw["generated"]) or 0) > 30:
    low(f"מאקרו עולמי לא התעדכן {age_h(mw['generated']):.0f} שעות")
im = load("data/israel_macro.json") if (ROOT / "data/israel_macro.json").exists() else {"missing": ["הקובץ חסר"]}
if im.get("missing"):
    low("מאקרו ישראל: " + "; ".join(im["missing"])[:300])
if im.get("generated") and (age_h(im["generated"]) or 0) > 30:
    low(f"מאקרו ישראל לא התעדכן {age_h(im['generated']):.0f} שעות")
ir = load("data/israel_review.json") if (ROOT / "data/israel_review.json").exists() else {}
if ir:
    if (ir.get("log") or {}).get("rejected"):
        low("סקירת ישראל — נפסלה, נשארה הקודמת: " + str(ir["log"]["rejected"])[:300])
    if ir.get("generated") and (age_h(ir["generated"]) or 0) > 30:
        low(f"סקירת ישראל לא התעדכנה {age_h(ir['generated']):.0f} שעות")
si = load("data/superinvestors.json")
for f in si.get("funds", []):
    if f.get("stale"):
        low(f"משקיעי-על: הדוח האחרון של {f.get('he')} ישן ({f.get('quarter')}) — לבדוק אם הקרן עברה לדווח תחת ישות אחרת")
if si.get("errors"):
    low("משקיעי-על (13F): " + "; ".join(si["errors"])[:300])
cw = load("data/company_weekly.json")
if cw.get("errors"):
    low("סיכומים שבועיים — נפסלו, נשאר הסיכום הקודם: " + "; ".join(cw["errors"])[:300])
pd_ = load("data/pages_draft.json")
if pd_.get("log", {}).get("rejected"):
    low("עמודי רקע — טקסט שנפסל, נשאר הקודם: " + "; ".join(pd_["log"]["rejected"])[:300])
bd = load("data/brief_draft.json")
if bd:
    info["brief_source"] = bd.get("log", {}).get("source")
    if info["brief_source"] != "model":
        crit("התדריך האחרון נוצר מתבנית: " + json.dumps(bd.get("log", {}).get("attempts", []), ensure_ascii=False)[:300])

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
    low("עמודים שלא עודכנו מעל 8 ימים: " + ", ".join(f"{k} ({v})" for k, v in old.items()))

# טריות לפי תאריך הנתון של כל סדרה (config/freshness.json, scripts/freshness.py): auto = איסוף חוזר יתקן, source = המקור לא פרסם, manual = תוכן
fr = {}
try:
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import freshness
    fr = freshness.evaluate(now=now, root=ROOT)
    # חותמות generated של שבעת הקבצים שנבדקו למעלה כבר דווחו שם
    fc, fl = freshness.summarize(fr, skip_generated={f"data/{x}.json" for x in ("stocks", "indices", "fx", "rates", "research", "company_news", "hotnews")})
    critical.extend(fc)
    minor.extend(fl)
except Exception as e:  # noqa: BLE001 — בדיקת טריות לא מפילה את הדוח
    low(f"בדיקת טריות נכשלה: {e}")

# נגמרו הקרדיטים ב-API (data/api_credit.json, נכתב ע"י ask ב-auto_brief; מתנקה בקריאה מוצלחת)
try:
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import api_credit
    if api_credit.is_out():
        crit(api_credit.MSG_CRIT)
        info["api_credit"] = api_credit.read()
except Exception as e:  # noqa: BLE001
    low(f"בדיקת קרדיטים נכשלה: {e}")

# בדיקות עקביות (scripts/consistency.py): מחיר, חוב, אזורי, שווי, היגיינת טקסט, JSON תקין
try:
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import consistency
    _c, _l = consistency.run(ROOT, now)
    for x in _c:
        crit(x)
    for x in _l:
        low(x)
except Exception as e:  # noqa: BLE001
    low(f"בדיקות עקביות נכשלו: {e}")

issues = [f"חשוב: {x}" for x in critical] + [f"משני: {x}" for x in minor]
rep = {"generated": now.isoformat(timespec="minutes"), "ok": not critical, "critical": critical, "minor": minor, "issues": issues, "info": info, "freshness": fr}
(ROOT / "data/health.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(rep, ensure_ascii=False, indent=1))
for i in issues:
    print(f"::warning::{i}")
