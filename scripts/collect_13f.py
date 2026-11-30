#!/usr/bin/env python3
"""משקיעי-העל אוטומטית: דוחות 13F רבעוניים מ-SEC EDGAR → data/superinvestors.json.

לכל קרן ב-config/superinvestors.json: שני דוחות ה-13F-HR האחרונים, ומה השתנה במניות התיק (חדש / הגדיל / קיצץ / יצא).
אופציות (put/call) לא נספרות. הדוחות מגיעים פעם ברבעון (עד 45 יום אחרי סוף הרבעון), ולכן ריצה שלא מצאה דוח חדש
לא משנה כלום. שגיאה בקרן אחת לא עוצרת את האחרות.
"""
import datetime as dt
import json
import pathlib
import re
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import collect_research as cr  # noqa: E402  (get + SEC_UA עם המייל מ-SEC_CONTACT)

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data/superinvestors.json"


def tag(block, name):
    m = re.search(rf"<(?:\w+:)?{name}>\s*([^<]*?)\s*</(?:\w+:)?{name}>", block, re.I)
    return m.group(1) if m else ""


def parse_infotable(xml, patterns):
    """מחזיר {ticker: {shares, value}} — רק מניות רגילות (בלי put/call)."""
    out = {}
    for b in re.findall(r"<(?:\w+:)?infoTable>([\s\S]*?)</(?:\w+:)?infoTable>", xml, re.I):
        if tag(b, "putCall"):
            continue
        name = tag(b, "nameOfIssuer").upper().strip()
        for t, pat in patterns.items():
            if re.search(pat, name):
                sh = float(tag(b, "sshPrnamt") or 0)
                val = float(tag(b, "value") or 0)
                o = out.setdefault(t, {"shares": 0.0, "value": 0.0})
                o["shares"] += sh
                o["value"] += val
                break
    return out


def latest_13f(cik, n=2):
    sub = json.loads(cr.get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", cr.SEC_UA))
    r = sub.get("filings", {}).get("recent", {})
    res = []
    for i, form in enumerate(r.get("form", [])):
        if form == "13F-HR":
            res.append({"acc": r["accessionNumber"][i], "period": r["reportDate"][i], "filed": r["filingDate"][i]})
            if len(res) == n:
                break
    return sub.get("name", ""), res


def infotable_xml(cik, acc):
    base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}"
    idx = json.loads(cr.get(base + "/index.json", cr.SEC_UA))
    files = [x["name"] for x in idx.get("directory", {}).get("item", []) if x["name"].lower().endswith(".xml")]
    files = [f for f in files if "primary_doc" not in f.lower()] or files
    files.sort(key=lambda f: ("info" not in f.lower(), f))
    time.sleep(0.15)
    return cr.get(f"{base}/{files[0]}", cr.SEC_UA)


def quarter_he(period):
    y, m, _ = period.split("-")
    return f"רבעון {(int(m) - 1) // 3 + 1} {y}"


def main():
    cfg = json.loads((ROOT / "config/superinvestors.json").read_text(encoding="utf-8"))
    pats = cfg["names"]
    try:
        prev = json.loads(OUT.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        prev = {}
    prev_funds = {f["cik"]: f for f in prev.get("funds", [])}
    funds, errors = [], []
    for f in cfg["funds"]:
        cik = f["cik"]
        try:
            name, fl = latest_13f(cik)
            time.sleep(0.15)
            if f["expect"].upper() not in name.upper():
                raise ValueError(f"CIK {cik} שייך ל-'{name}', לא ל-{f['expect']}")
            if not fl:
                raise ValueError("אין דוח 13F-HR")
            old = prev_funds.get(cik)
            if old and old.get("acc") == fl[0]["acc"]:
                funds.append(old)  # אין דוח חדש — בלי בקשות נוספות
                continue
            cur = parse_infotable(infotable_xml(cik, fl[0]["acc"]), pats)
            before = parse_infotable(infotable_xml(cik, fl[1]["acc"]), pats) if len(fl) > 1 else {}
            h = {}
            for t in sorted(set(cur) | set(before)):
                s1, s0 = cur.get(t, {}).get("shares", 0), before.get(t, {}).get("shares", 0)
                if s1 and not s0:
                    st, ch = "new", None
                elif s0 and not s1:
                    st, ch = "exited", -100.0
                else:
                    ch = round((s1 / s0 - 1) * 100, 1) if s0 else None
                    st = "added" if ch and ch >= 5 else "cut" if ch and ch <= -5 else "same"
                h[t] = {"shares": int(s1), "prev_shares": int(s0), "value": round(cur.get(t, {}).get("value", 0)),
                        "change_pct": ch, "status": st}
            funds.append({"he": f["he"], "who": f.get("who", ""), "cik": cik, "acc": fl[0]["acc"],
                          "period": fl[0]["period"], "quarter": quarter_he(fl[0]["period"]), "filed": fl[0]["filed"],
                          "holdings": h})
        except Exception as e:  # noqa: BLE001
            errors.append(f"{f['he']}: {e}")
            if cik in prev_funds:
                funds.append(prev_funds[cik])
    if not funds:
        print("13F: nothing collected", errors, file=sys.stderr)
        return 0
    # קרן שהדוח האחרון שלה ישן ביותר מ-120 יום מהדוח העדכני ביותר (הפסיקה לדווח / דוח מאוחר) — לא מוצגת
    latest = max(f["period"] for f in funds)
    lim = (dt.date.fromisoformat(latest) - dt.timedelta(days=120)).isoformat()
    for f in funds:
        f["stale"] = f["period"] < lim
    by_t = {}
    for f in [f for f in funds if not f["stale"]]:
        for t, x in f["holdings"].items():
            if x["status"] != "same" or x["shares"]:
                by_t.setdefault(t, []).append({"fund": f["he"], "who": f["who"], "quarter": f["quarter"], **x})
    out = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
           "src": "SEC EDGAR — דוחות 13F-HR", "funds": funds, "by_ticker": by_t, "errors": errors}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"13F: {len(funds)} funds, {len(by_t)} tickers, errors: {errors}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
