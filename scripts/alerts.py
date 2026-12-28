#!/usr/bin/env python3
"""התראות אוטומטיות (בלי מודל): data/alerts.json + התראה ב-GitHub (issue עם אזכור, שמגיע לאפליקציה ולמייל).

סוגים:
  move     — מניה בתיק זזה 5% ומעלה ביום
  earnings — דוח שפורסם ב-3 הימים האחרונים (רווח מול צפי)
  sec      — דיווח מהותי ל-SEC (תוצאות, שינוי הנהלה, הסכם מהותי, סייבר, אי-הסתמכות על דוחות)
  rating   — שדרוג או הורדת דירוג של בית השקעות
  insider  — קנייה של בעל עניין מעל מיליון $ ב-14 הימים האחרונים
  revision — צפי הרווח לשנה הבאה זז 5% ומעלה ב-30 יום
  superinv — משקיע-על פתח פוזיציה חדשה או יצא לגמרי ממניה בתיק (דוח 13F שהוגש ב-10 הימים האחרונים)
  cluster  — קנייה בקבוצה: 2+ מנהלים קנו מניה בתיק, או 3+ מנהלים קנו מניה ביקום (data/insider_buys.json)
  idea     — רעיון חדש בציון 70 ומעלה, או רעיון שכלל היציאה שלו הופעל (סגירה מתחת לממוצע 50)

כל התראה נשלחת פעם אחת (data/alerts_state.json שומר מפתחות שנשלחו).
בהרצה הראשונה (אין קובץ מצב) — רק נרשם מצב התחלתי, בלי שליחה.
"""
import datetime as dt
import json
import re
import os
import pathlib
import subprocess
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
IL = ZoneInfo("Asia/Jerusalem")
SEC_KEYS = ["תוצאות כספיות", "שינוי בהנהלה", "הסכם מהותי", "אירוע סייבר", "אי-הסתמכות", "השלמת רכישה", "ירידת ערך"]
MENTION = os.environ.get("ALERT_MENTION", "")  # למשל @hadare22-ui — מי מקבל את ההתראה


def load(p, default=None):
    try:
        return json.loads((ROOT / p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {} if default is None else default


def d(s):
    return dt.datetime.strptime(s, "%d.%m.%Y").date()


ISSUES = False  # פתיחת issue (= מייל וטלפון) כבויה


def main():
    now = dt.datetime.now(IL)
    today = now.date()
    stocks = load("data/stocks.json").get("tickers", {})
    research = load("data/research.json").get("tickers", {})
    names = {}
    for t in set(stocks) | set(research):
        c = load(f"content/companies/{t}.json")
        names[t] = c.get("he") or t
    state_path = ROOT / "data/alerts_state.json"
    first = not state_path.exists()
    state = load("data/alerts_state.json", {"seen": {}})
    seen = state.setdefault("seen", {})
    found = []

    def add(key, t, kind, text, link=""):
        if key not in seen:
            found.append({"key": key, "t": t, "kind": kind, "text": text, "link": link, "date": now.strftime("%d.%m.%Y %H:%M")})

    for t, s in stocks.items():
        px = s.get("px") or {}
        if px.get("d1") is not None and abs(px["d1"]) >= 5 and s.get("pxDate"):
            add(f"move:{t}:{s['pxDate']}", t, "move",
                f"{names[t]} {'עלתה' if px['d1'] > 0 else 'ירדה'} {abs(px['d1']):.2f}% ב-{s['pxDate'][:5]} ל-{px['last']:,.{0 if px['last'] >= 10000 else 2}f}")

    for t, r in research.items():
        n = names.get(t, t)
        h = ((r.get("earnings") or {}).get("history") or [None])[0]
        if h and h[2] is not None and 0 <= (today - d(h[0])).days <= 3:
            sur = f", הפתעה של {h[3]:+.1f}%" if h[3] is not None else ""
            add(f"earn:{t}:{h[0]}", t, "earnings", f"{n} פרסמה דוח ({h[0][:5]}): רווח למניה {h[2]} מול צפי {h[1]}{sur}")
        for f in r.get("sec") or []:
            if (today - d(f[0])).days <= 5 and any(k in f[2] for k in SEC_KEYS):
                add(f"sec:{t}:{f[3]}", t, "sec", f"{n} דיווחה ל-SEC ({f[0][:5]}, {f[1]}): {f[2]}", f[3])
        for u in r.get("ud") or []:
            if u[4] in ("up", "down") and (today - d(u[0])).days <= 3:
                tg = (f", יעד {u[6]:g}$ לתעודה" if r.get("ud_src") else f", יעד {u[6]:g}") if u[6] else ""
                add(f"ud:{t}:{u[0]}:{u[1]}", t, "rating",
                    f"{u[1]} {'שדרג' if u[4] == 'up' else 'הוריד'} את {n} מ-{u[2]} ל-{u[3]}{tg} ({u[0][:5]})")
        buys = {}  # כמה קניות של אותו אדם באותו יום — התראה אחת עם הסכום
        for row in (r.get("ins") or {}).get("rows") or []:
            if row[3] == "buy" and (today - d(row[0])).days <= 14:
                b = buys.setdefault((row[0], row[1]), [row[2], 0])
                b[1] += row[5] or 0
        for (day, who), (pos, tot) in buys.items():
            if tot >= 1_000_000:
                add(f"ins:{t}:{day}:{who}", t, "insider",
                    f"{who} ({pos}) קנה מניות {n} בכ-{tot / 1e6:.1f} מיליון $ ({day[:5]})")
        e = (r.get("est") or {}).get("eps_y1") or {}
        if e.get("cur") is not None and e.get("d30") and abs(e["d30"]) >= 0.25:
            ch = (e["cur"] - e["d30"]) / abs(e["d30"]) * 100  # ערך מוחלט במכנה — נכון גם להפסד (צפי שלילי)
            if 5 <= abs(ch) <= 200 or (e["d30"] < 0) != (e["cur"] < 0):
                wk = today.isocalendar()
                if (e["d30"] < 0) != (e["cur"] < 0):  # מעבר מהפסד צפוי לרווח צפוי (או להפך) — אחוז לא משמעותי
                    txt = (f"האנליסטים צופים ל{n} רווח בשנה הבאה במקום הפסד" if e["cur"] > 0 else
                           f"האנליסטים צופים ל{n} הפסד בשנה הבאה במקום רווח")
                    txt += f" (למניה, לפני 30 יום ← היום: {e['d30']:g} ← {e['cur']:g})"
                else:
                    what = (f"צפי הרווח של {n} לשנה הבאה {'עלה' if ch > 0 else 'ירד'}" if e["d30"] > 0 else
                            f"ההפסד הצפוי של {n} בשנה הבאה {'הצטמצם' if ch > 0 else 'גדל'}")
                    txt = f"{what} {abs(ch):.1f}% ב-30 יום (למניה: {e['d30']:g} ← {e['cur']:g})"
                add(f"rev:{t}:{'u' if ch > 0 else 'd'}:{wk[0]}-{wk[1]}", t, "revision", txt)

    # 27.12: משקיעי-על, קנייה בקבוצה וסוכן הרעיונות
    si = load("data/superinvestors.json")
    filed = {f.get("he"): f.get("filed") for f in si.get("funds") or []}
    for t, rows in (si.get("by_ticker") or {}).items():
        if t not in stocks:
            continue
        for x in rows:
            fd = filed.get(x.get("fund"))
            if x.get("status") not in ("new", "exited") or not fd:
                continue
            try:
                age = (today - dt.date.fromisoformat(fd)).days
            except ValueError:
                continue
            if age <= 10:
                verb = "פתחה פוזיציה חדשה ב" if x["status"] == "new" else "מכרה את כל המניות של "
                add(f"si:{t}:{x['fund']}:{x.get('quarter')}", t, "superinv", f"{x['fund']} {verb}{names.get(t, t)} ({x.get('quarter')}, דוח 13F מ-{fd[8:10]}.{fd[5:7]})")
    ub = load("data/insider_buys.json")
    for c in ub.get("clusters") or []:
        mine = c["t"] in stocks
        if c.get("n", 0) >= (2 if mine else 3):
            nm = names.get(c["t"]) or (ub.get("names") or {}).get(c["t"], c["t"])
            add(f"cl:{c['t']}:{c.get('d2')}", c["t"], "cluster", f"קנייה בקבוצה ב{nm}{' (בתיק)' if mine else ''}: {c['n']} מנהלים ודירקטורים קנו מניות בכ-{c['v'] / 1e6:.1f} מיליון $ ({c.get('d1', '')[8:10]}.{c.get('d1', '')[5:7]}–{c.get('d2', '')[8:10]}.{c.get('d2', '')[5:7]})")
    for i in load("data/ideas.json").get("ideas") or []:
        ex = i.get("exit") or {}
        try:
            if ex.get("d") and (today - dt.date.fromisoformat(ex["d"])).days <= 3:
                add(f"ix:{i['t']}:{ex['d']}", i["t"], "idea", f"רעיון ההשקעה ב{'' if re.match(r'[֐-׿]', i.get('name') or i['t']) else '-'}{i.get('name') or i['t']} הגיע לנקודת יציאה ({ex.get('why', '')}): {ex.get('ret', 0):+.1f}% מאז הכניסה, מול {ex.get('spx_ret', 0):+.1f}% ל-S&P 500")
            if (i.get("score") or 0) >= 70 and i.get("date") and (today - dt.date.fromisoformat(str(i["date"])[:10])).days <= 2:
                add(f"in:{i['t']}:{i['date']}", i["t"], "idea", f"רעיון חדש בציון {i['score']}: {i.get('name') or i['t']} — " + "; ".join(x.get("txt", "") for x in (i.get("triggers") or [])[:2]))
        except ValueError:
            continue

    for a in found:
        seen[a["key"]] = a["date"]
    # ניקוי מפתחות ישנים (מעל 60 יום)
    cutoff = today - dt.timedelta(days=60)
    state["seen"] = {k: v for k, v in seen.items() if d(v[:10]) >= cutoff}
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=0), encoding="utf-8")

    hist = load("data/alerts.json", {"items": []}).get("items", [])
    for h in hist:  # 28.12: ניסוח ישן ופנימי ("כלל היציאה הופעל ב...") — מוחלף בניסוח לקורא
        h["text"] = re.sub(r"רעיון ההשקעה ב(?=[A-Za-z])", "רעיון ההשקעה ב-", re.sub(r"כלל היציאה הופעל ב(.+?) \(", lambda m: "רעיון ההשקעה ב" + ("" if re.match(r"[֐-׿]", m.group(1)) else "-") + m.group(1) + " הגיע לנקודת יציאה (", h.get("text", "")))
    items = (found + hist)[:40]
    (ROOT / "data/alerts.json").write_text(json.dumps(
        {"generated": now.isoformat(timespec="minutes"), "items": items}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"alerts: {len(found)} new (first run: {first})")
    for a in found:
        print(" -", a["text"])

    # בלי התראות במייל (המשתמש, 18.12): ההתראות נשמרות ב-data/alerts.json ומוצגות באתר בלבד; לא נפתח issue
    if first or not found or not os.environ.get("GH_TOKEN") or not ISSUES:
        return 0
    body = "\n".join(f"- {a['text']}" + (f" — [לדיווח]({a['link']})" if a["link"] else "") for a in found)
    body += "\n\nהאתר: https://kie1.pages.dev" + (f"\n\n{MENTION}" if MENTION else "")
    title = f"התראות תיק — {now.strftime('%d.%m %H:%M')} ({len(found)})"
    try:  # ההתראה הקודמת נסגרת — לא נערמות התראות פתוחות (16.12: #163, #183, #187, #189 פתוחות)
        r = subprocess.run(["gh", "issue", "list", "--state", "open", "--search", "התראות תיק in:title", "--json", "number", "-q", ".[].number"],
                           cwd=ROOT, capture_output=True, text=True, check=False)
        for num in r.stdout.split():
            subprocess.run(["gh", "issue", "close", num, "--comment", "הוחלפה בהתראה חדשה."], cwd=ROOT, check=False, capture_output=True)
    except Exception:  # noqa: BLE001
        pass
    try:
        subprocess.run(["gh", "issue", "create", "--title", title, "--body", body, "--label", "alert"],
                       check=True, cwd=ROOT, capture_output=True, text=True)
    except subprocess.CalledProcessError:
        subprocess.run(["gh", "issue", "create", "--title", title, "--body", body], cwd=ROOT, check=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
