#!/usr/bin/env python3
"""קניות מנהלים בשוק הפתוח בכל היקום (S&P 500 + נאסד״ק 100) — טופס 4 ב-SEC, מהאינדקס היומי של EDGAR (24.12.2026). בלי מודל.

איך: לכל יום עסקים ב-DAYS הימים האחרונים — קובץ אחד: edgar/daily-index/<שנה>/QTR<n>/form.<yyyymmdd>.idx.
מתוכו רק טפסי 4 שהמנפיק שלהם במניות היקום; כל טופס נשלף פעם אחת לעולם (מספר ההגשה נשמר).
נשמרות רק קניות (קוד P) שאינן תוכנית מניות לעובדים; סימון 10b5-1 נשמר. קנייה שנשמרה לא נמחקת.
קנייה בקבוצה: 2+ אנשים שונים (לא בעלי 10%) קנו את אותה מניה תוך CLUSTER_DAYS ימים.
גבולות: ≤10 בקשות לשנייה (השהיה SLEEP), עד MAX_TOTAL טפסים לריצה; יום שלא הושלם ממשיך בריצה הבאה.
"""
import datetime as dt
import json
import pathlib
import re
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import collect_insiders as ci  # noqa: E402
import collect_research as cr  # noqa: E402

ROOT = cr.ROOT
OUT = ROOT / "data/insider_buys.json"
DAYS, CLUSTER_DAYS = 400, 30  # 27.12: שנה ויותר אחורה (נאסף בהדרגה, MAX_TOTAL לריצה) — לבדיקה לאחור של אות קניית המנהלים
MAX_TOTAL, SLEEP = 450, 0.12
ROW = re.compile(r"^(\S+)\s+(.+?)\s+(\d{3,10})\s+(\d{8}|\d{4}-\d{2}-\d{2})\s+(edgar/\S+)\s*$")


def parse_index(text):
    """form.idx → [(form, cik, filed_iso, path)] רק לטפסי 4."""
    out = []
    for ln in text.splitlines():
        if not ln.startswith("4 "):
            continue
        m = ROW.match(ln)
        if not m:
            continue
        f = m.group(4).replace("-", "")
        out.append(("4", int(m.group(3)), f"{f[:4]}-{f[4:6]}-{f[6:]}", m.group(5)))
    return out


def ownership_xml(txt):
    """ההגשה המלאה (.txt) → ה-XML של ownershipDocument."""
    m = re.search(r"<ownershipDocument>.*?</ownershipDocument>", txt, re.S)
    if not m:
        raise ValueError("no ownershipDocument")
    return '<?xml version="1.0"?>' + m.group(0)


def biz_days(today, n):
    d, out = today, []
    while len(out) < n:
        d -= dt.timedelta(days=1)
        if d.weekday() < 5:
            out.append(d)
    return out


def clusters(buys, today, days=CLUSTER_DAYS):
    """מניות ש-2+ אנשים שונים (בלי בעלי 10% ובלי 10b5-1) קנו בהן ב-days הימים האחרונים."""
    since = (today - dt.timedelta(days=days)).isoformat()
    g = {}
    for b in buys:
        if b["d"] < since or b["d"] > today.isoformat() or b.get("plan") or "10%" in b.get("role", ""):
            continue
        a = g.setdefault(b["t"], {"t": b["t"], "who": {}, "v": 0, "d1": b["d"], "d2": b["d"]})
        a["who"].setdefault(b["who"], b.get("role", ""))
        a["v"] += b["v"]
        a["d1"], a["d2"] = min(a["d1"], b["d"]), max(a["d2"], b["d"])
    out = [{**a, "n": len(a["who"]), "who": [{"who": w, "role": r} for w, r in a["who"].items()], "v": round(a["v"])} for a in g.values() if len(a["who"]) >= 2]
    return sorted(out, key=lambda c: (-c["n"], -c["v"]))


def run(today, uni_cik, getter=cr.get, sleep=SLEEP, path=OUT, names=None):
    """uni_cik: {cik: ticker}. מעדכן את הקובץ ומחזיר אותו."""
    try:
        old = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        old = {}
    buys = list(old.get("buys") or [])
    acc_done = dict(old.get("acc") or {})
    days_done = set(old.get("days_done") or [])
    have = {(b["acc"], b["i"]) for b in buys}
    errors, budget, fetched = [], MAX_TOTAL, 0
    for d in biz_days(today, DAYS):
        ds = d.isoformat()
        if ds in days_done or budget <= 0:
            continue
        url = f"https://www.sec.gov/Archives/edgar/daily-index/{d.year}/QTR{(d.month - 1) // 3 + 1}/form.{d:%Y%m%d}.idx"
        try:
            rows = parse_index(getter(url, cr.SEC_UA))
        except Exception as e:  # noqa: BLE001
            if "404" in str(e) and (today - d).days > 4:
                days_done.add(ds)  # חג — אין אינדקס
            elif "404" not in str(e):
                errors.append(f"{ds}: {e}")
            time.sleep(sleep)
            continue
        time.sleep(sleep)
        todo, seen = [], set()
        for _, cik, filed, p in rows:
            acc = p.rsplit("/", 1)[-1].removesuffix(".txt")
            if cik in uni_cik and acc not in acc_done and acc not in seen:
                seen.add(acc)
                todo.append((cik, filed, p, acc))
        complete = True
        for cik, filed, p, acc in todo:
            if budget <= 0:
                complete = False
                break
            budget -= 1
            fetched += 1
            try:
                f = ci.parse_form4(ownership_xml(getter(f"https://www.sec.gov/Archives/{p}", cr.SEC_UA)))
            except Exception as e:  # noqa: BLE001
                errors.append(f"{acc}: {e}")
                time.sleep(sleep)
                continue  # לא מסומן — ננסה שוב בריצה הבאה
            time.sleep(sleep)
            acc_done[acc] = filed
            t = uni_cik.get(f.get("icik") or cik)
            if not t:
                continue  # טופס על מנפיק מחוץ ליקום (החברה מגישה כבעלת עניין)
            for i, tx in enumerate(f["tx"]):
                dd, code, sh, px, after, plan, espp = (list(tx) + [None] * 7)[:7]
                if code != "P" or espp or (acc, i) in have:
                    continue
                have.add((acc, i))
                buys.append({"t": t, "d": dd, "who": f["owner"], "role": f["role"], "sh": round(sh), "px": round(px, 2), "v": round(sh * px),
                             "plan": bool(plan), "acc": acc, "i": i, "filed": filed})
        if complete:
            days_done.add(ds)
    keep = (today - dt.timedelta(days=DAYS + 10)).isoformat()
    days_done = {x for x in days_done if x >= keep}
    acc_done = {a: f for a, f in acc_done.items() if f >= keep and f not in days_done}  # מטמון "כבר נבדק" רק לימים שלא הושלמו; הקניות עצמן נשמרות
    buys.sort(key=lambda b: (b["d"], b["v"]), reverse=True)
    doc = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"), "by": "scripts/collect_insider_buys.py",
           "src": "SEC EDGAR — טופס 4", "universe": len(uni_cik), "buys": buys, "clusters": clusters(buys, today),
           "names": {t: (names or {}).get(t) or (old.get("names") or {}).get(t) or t for t in sorted({b["t"] for b in buys})},
           "fetched": fetched, "days_done": sorted(days_done), "acc": acc_done, "errors": errors[:10]}
    pathlib.Path(path).write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return doc


def main():
    U = json.loads((ROOT / "data/universe.json").read_text(encoding="utf-8"))
    uni = U.get("tickers") or []
    ciks = cr.sec_cik_map()
    uni_cik = {}
    for t in uni:
        c = ciks.get(t.upper()) or ciks.get(t.upper().replace(".", "-")) or ciks.get(t.upper().replace("-", "."))
        if c:
            uni_cik.setdefault(c, t)
    doc = run(dt.date.today(), uni_cik, names=U.get("names") or {})
    print(f"insider buys: {len(doc['buys'])} buys, {len(doc['clusters'])} clusters, {doc['fetched']} forms fetched, "
          f"{len(doc['days_done'])} days done, {len(doc['errors'])} errors")
    if doc["errors"] and not doc["fetched"]:
        print("FAIL: insider buys — " + "; ".join(doc["errors"][:3]), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
