#!/usr/bin/env python3
"""משקיעי-העל אוטומטית: דוחות 13F רבעוניים מ-SEC EDGAR → data/superinvestors.json.

לכל קרן ב-config/superinvestors.json: שני דוחות ה-13F-HR האחרונים, ומה השתנה במניות התיק (חדש / הגדיל / קיצץ / יצא).
אופציות (put/call) לא נספרות. הדוחות מגיעים פעם ברבעון (עד 45 יום אחרי סוף הרבעון), ולכן ריצה שלא מצאה דוח חדש
לא משנה כלום. שגיאה בקרן אחת לא עוצרת את האחרות.
"""
import datetime as dt
import json
import urllib.parse
import pathlib
import re
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import collect_research as cr  # noqa: E402  (get + SEC_UA עם המייל מ-SEC_CONTACT)

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data/superinvestors.json"
HIST = ROOT / "data/13f_hist.json"  # 24.12: מניות לכל CUSIP בכל רבעון (עד HIST_N רבעונים לכל קרן) — דוח שנשלף נשמר לעולם
EXTRA = ROOT / "data/cusip_extra.json"  # 24.12: CUSIP → סימול (OpenFIGI) לאחזקות מחוץ ליקום; None = לא נמצא (לא נבדק שוב)
HIST_N, HIST_BUDGET = 8, 120
FULL = ROOT / "data/investors.json"  # התיק המלא של כל קרן — קובץ נפרד, נטען רק בעמוד משקיעי-העל (לא באתחול האתר)


def tag(block, name):
    m = re.search(rf"<(?:\w+:)?{name}>\s*([^<]*?)\s*</(?:\w+:)?{name}>", block, re.I)
    return m.group(1) if m else ""


PARSE_V = 3  # 3: התיק המלא של כל קרן (24.12); גרסת הפרסור: דוח שנשמר בגרסה ישנה מעובד מחדש (2: תבניות ROBINHOOD MARKETS / AMAZON.COM וערכים באלפים, 17.12)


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
    # חלק מהמגישים מדווחים באלפי דולרים (Duquesne, Baupost: AMZN 772,600 מניות "בשווי" 192,493) — שווי למניה מתחת ל-1$ = אלפים
    per = sorted(o["value"] / o["shares"] for o in out.values() if o["shares"] > 0)
    if per and per[len(per) // 2] < 1.0:
        for o in out.values():
            o["value"] *= 1000
    return out


def parse_full(xml):
    """התיק המלא: {cusip: {name, shares, value}} — מניות רגילות בלבד (בלי put/call), מאוחד לפי CUSIP."""
    out = {}
    for b in re.findall(r"<(?:\w+:)?infoTable>([\s\S]*?)</(?:\w+:)?infoTable>", xml, re.I):
        if tag(b, "putCall"):
            continue
        cu = tag(b, "cusip").upper().strip()
        if not cu:
            continue
        o = out.setdefault(cu, {"name": tag(b, "nameOfIssuer").strip(), "shares": 0.0, "value": 0.0})
        o["shares"] += float(tag(b, "sshPrnamt") or 0)
        o["value"] += float(tag(b, "value") or 0)
    per = sorted(o["value"] / o["shares"] for o in out.values() if o["shares"] > 0)
    if per and per[len(per) // 2] < 1.0:  # מגיש שמדווח באלפי דולרים
        for o in out.values():
            o["value"] *= 1000
    return out


NAMES = {}


def cusip_map():
    """CUSIP (9 תווים) → סימול, ממטמון OpenFIGI של סוכן הרעיונות (data/universe.json; מפתחות ISIN או CUSIP). גם שמות החברות."""
    try:
        U = json.loads((ROOT / "data/universe.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    u = U.get("cusip", {})
    NAMES.update(U.get("names") or {})
    m = {}
    for k, t in u.items():
        if not t:
            continue
        if len(k) == 12 and k[:2].isalpha():
            m[k[2:11]] = t
        elif len(k) == 9:
            m[k] = t
    return m


def portfolio(cur, before, cmap, top=50):
    """התיק של הקרן: שווי, מספר אחזקות, 50 הגדולות (משקל, שינוי) והמהלכים של הרבעון (חדשות, יציאות, הגדלות, קיצוצים)."""
    tot = sum(o["value"] for o in cur.values()) or 1
    tot0 = sum(o["value"] for o in before.values()) or 0

    def row(cu):
        c, b = cur.get(cu, {}), before.get(cu, {})
        s1, s0 = c.get("shares", 0), b.get("shares", 0)
        if s1 and not s0:
            st, ch = ("new", None) if before else ("same", None)
        elif s0 and not s1:
            st, ch = "exited", -100.0
        else:
            ch = round((s1 / s0 - 1) * 100, 1) if s0 else None
            st = "added" if ch is not None and ch >= 5 else "cut" if ch is not None and ch <= -5 else "same"
        nm = (c or b).get("name", "")
        t = cmap.get(cu)
        return {"t": t, "name": NAMES.get(t) or (nm.title() if nm.isupper() else nm), "cusip": cu, "value": round(c.get("value", 0)),
                "w": round(c.get("value", 0) / tot * 100, 2), "shares": int(s1), "prev": int(s0), "chg": ch, "st": st,
                "pw": round(b.get("value", 0) / tot0 * 100, 2) if tot0 else None}
    rows = [row(cu) for cu in set(cur) | set(before)]
    held = sorted([r for r in rows if r["shares"]], key=lambda r: -r["value"])
    moves = {
        "new": sorted([r for r in rows if r["st"] == "new"], key=lambda r: -r["value"])[:15],
        "exited": sorted([r for r in rows if r["st"] == "exited"], key=lambda r: -(r["pw"] or 0))[:15],
        "added": sorted([r for r in rows if r["st"] == "added"], key=lambda r: -r["w"])[:15],
        "cut": sorted([r for r in rows if r["st"] == "cut"], key=lambda r: -r["w"])[:15],
    }
    return {"total": round(tot), "prev_total": round(tot0) if tot0 else None, "n": len(held), "top": held[:top], "moves": moves,
            "top10_w": round(sum(r["w"] for r in held[:10]), 1)}


def aggregate(funds):
    """על פני כל הקרנות: מה נקנה הכי הרבה ברבעון (פוזיציה חדשה או הגדלה) ומה מוחזק אצל הכי הרבה קרנות."""
    buys, holds, sells = {}, {}, {}
    for f in funds:
        P = f.get("port") or {}
        for r in P.get("top") or []:
            k = r["t"] or r["name"]
            h = holds.setdefault(k, {"t": r["t"], "name": r["name"], "funds": [], "w": 0.0})
            h["funds"].append(f["he"]); h["w"] += r["w"]
        for kind, D in (("new", buys), ("added", buys), ("exited", sells), ("cut", sells)):
            for r in (P.get("moves") or {}).get(kind, []):
                k = r["t"] or r["name"]
                x = D.setdefault(k, {"t": r["t"], "name": r["name"], "funds": []})
                x["funds"].append([f["he"], kind])
    srt = lambda D: sorted(D.values(), key=lambda x: (-len(x["funds"]), x["name"]))[:20]  # noqa: E731
    for h in holds.values():
        h["w"] = round(h["w"] / len(h["funds"]), 2)
    return {"buys": srt(buys), "sells": srt(sells), "held": srt(holds)}


def filings_13f(cik):
    sub = json.loads(cr.get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", cr.SEC_UA))
    r = sub.get("filings", {}).get("recent", {})
    res = []
    for i, form in enumerate(r.get("form", [])):
        if form == "13F-HR":
            res.append({"cik": cik, "acc": r["accessionNumber"][i], "period": r["reportDate"][i],
                        "filed": r["filingDate"][i]})
    return sub.get("name", ""), res


def discover_ciks(query, expect):
    """קרן שעברה לדווח תחת ישות חדשה (למשל Pershing Square Inc. אחרי ההנפקה) — חיפוש מלא-טקסט ב-EDGAR
    של דוחות 13F-HR מהשנה האחרונה, ולקיחת כל ה-CIK ששמם מכיל את מילת הבדיקה."""
    since = (dt.date.today() - dt.timedelta(days=400)).isoformat()
    url = ("https://efts.sec.gov/LATEST/search-index?q=" + urllib.parse.quote(f'"{query}"')
           + f"&forms=13F-HR&dateRange=custom&startdt={since}&enddt={dt.date.today().isoformat()}")
    js = json.loads(cr.get(url, cr.SEC_UA))
    found = set()
    for hit in js.get("hits", {}).get("hits", []):
        src = hit.get("_source", {})
        for c, nm in zip(src.get("ciks", []), src.get("display_names", [])):
            if expect.upper() in nm.upper():  # הסינון לפי 'exclude' נעשה אחרי קריאת השם הרשמי
                found.add(int(c))
    return found


def latest_13f(f, n=2):
    """שני הדוחות האחרונים (תקופות שונות) מכל ה-CIK של הקרן. אם הדוח האחרון ישן מ-135 יום — מחפשים ישות מדווחת חדשה."""
    ciks = [c for c in ([f.get("cik")] + f.get("ciks", [])) if c]
    names, allf = {}, []
    for c in ciks:
        nm, fl = filings_13f(c)
        names[c] = nm
        allf += fl
        time.sleep(0.15)
    fresh_lim = (dt.date.today() - dt.timedelta(days=135)).isoformat()
    if not allf or max(x["period"] for x in allf) < fresh_lim:
        try:
            for c in discover_ciks(f.get("search") or f["expect"], f["expect"]) - set(ciks):
                nm, fl = filings_13f(c)
                names[c] = nm
                allf += fl
                time.sleep(0.15)
        except Exception as e:  # noqa: BLE001
            print(f"13F discover {f['expect']}: {e}", file=sys.stderr)
    bad = [f"CIK {c} = '{nm}'" for c, nm in names.items() if f["expect"].upper() not in nm.upper()]
    excl = [e.upper() for e in f.get("exclude", [])]
    allf = [x for x in allf if f["expect"].upper() in names.get(x["cik"], "").upper()
            and not any(e in names.get(x["cik"], "").upper() for e in excl)]
    allf.sort(key=lambda x: (x["period"], x["filed"]), reverse=True)
    res, seen = [], set()
    for x in allf:
        if x["period"] in seen:
            continue
        seen.add(x["period"])
        res.append(x)
        if len(res) == n:
            break
    return bad, res


def infotable_xml(cik, acc):
    base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}"
    idx = json.loads(cr.get(base + "/index.json", cr.SEC_UA))
    files = [x["name"] for x in idx.get("directory", {}).get("item", []) if x["name"].lower().endswith(".xml")]
    files = [f for f in files if "primary_doc" not in f.lower()] or files
    files.sort(key=lambda f: ("info" not in f.lower(), f))
    time.sleep(0.15)
    return cr.get(f"{base}/{files[0]}", cr.SEC_UA)


def load_json(p, default):
    try:
        return json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def fill_history(H, cik, fl, budget, fetch=None):
    """משלים ל-H[cik] את הרבעונים החסרים מתוך fl (עד HIST_N). fetch(cik, acc) → XML. מחזיר כמה נשלפו."""
    fetch = fetch or infotable_xml
    h = H.setdefault(str(cik), {})
    n = 0
    for x in fl[:HIST_N]:
        if x["period"] in h or budget[0] <= 0:
            continue
        budget[0] -= 1
        try:
            full = parse_full(fetch(x["cik"], x["acc"]))
        except Exception as e:  # noqa: BLE001
            print(f"13F hist {cik} {x['period']}: {e}", file=sys.stderr)
            continue
        h[x["period"]] = {cu: int(o["shares"]) for cu, o in full.items() if o["shares"]}
        n += 1
    return n


def attach_history(port, h, period):
    """לכל שורה (הגדולות + המהלכים): h = [[רבעון, מניות]...] מהישן לחדש, since = הרבעון הראשון ברצף האחזקה הנוכחי,
    before = מוחזקת כבר ברבעון הישן ביותר שנבדק (כלומר עוד לפני החלון)."""
    pers = sorted(p for p in h if p <= period)[-HIST_N:]
    if len(pers) < 2:
        return
    for r in (port.get("top") or []) + [x for v in (port.get("moves") or {}).values() for x in v]:
        cu = r.get("cusip")
        seq = [[p, h[p].get(cu, 0)] for p in pers]
        r["h"] = seq
        if r.get("shares"):
            i = len(seq) - 1
            while i > 0 and seq[i - 1][1]:
                i -= 1
            r["since"] = seq[i][0]
            r["before"] = i == 0 and bool(seq[0][1])


def map_missing(funds, extra, figi=None):
    """סימול לאחזקות בלי סימול (מחוץ ליקום) דרך OpenFIGI; המטמון extra מתעדכן."""
    if figi is None:
        import ideas
        figi = ideas.figi
    miss = sorted({r["cusip"] for f in funds for r in rows_of(f.get("port")) if not r.get("t") and r.get("cusip") and r["cusip"] not in extra})
    if miss:
        try:
            figi(miss, extra)
        except Exception as e:  # noqa: BLE001
            print(f"13F figi: {e}", file=sys.stderr)
    for f in funds:
        for r in rows_of(f.get("port")):
            if not r.get("t") and extra.get(r.get("cusip")):
                r["t"] = extra[r["cusip"]]


def rows_of(port):
    port = port or {}
    return (port.get("top") or []) + [x for v in (port.get("moves") or {}).values() for x in v]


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
    try:
        prev_full = {f["cik"]: f.get("port") for f in json.loads(FULL.read_text(encoding="utf-8")).get("funds", [])}
    except Exception:  # noqa: BLE001
        prev_full = {}
    funds, errors = [], []
    cmap = cusip_map()
    H, extra, budget = load_json(HIST, {}), load_json(EXTRA, {}), [HIST_BUDGET]
    for f in cfg["funds"]:
        cik = f.get("cik") or f["expect"]
        try:
            bad, fl = latest_13f(f, n=HIST_N)
            if bad and not fl:
                raise ValueError(f"שם לא תואם ל-{f['expect']}: {'; '.join(bad)}")
            if not fl:
                raise ValueError("אין דוח 13F-HR")
            old = prev_funds.get(cik)
            if old and old.get("period") and fl[0]["period"] < old["period"]:
                # 01.01.2027: חיפוש הישות החדשה נכשל והקרן חזרה לדוח ישן (פרשינג: רבעון 3 → רבעון 1) — לא חוזרים אחורה
                raise ValueError(f"נמצא רק דוח ישן ({fl[0]['period']}) — נשאר הדוח של {old['period']}")
            fill_history(H, cik, fl, budget)
            if old and old.get("acc") == fl[0]["acc"] and old.get("pv") == PARSE_V and prev_full.get(cik):
                funds.append(dict(old, port=prev_full[cik]))  # אין דוח חדש — בלי בקשות נוספות
                continue
            x1 = infotable_xml(fl[0]["cik"], fl[0]["acc"])
            x0 = infotable_xml(fl[1]["cik"], fl[1]["acc"]) if len(fl) > 1 else ""
            cur = parse_infotable(x1, pats)
            before = parse_infotable(x0, pats) if x0 else {}
            port = portfolio(parse_full(x1), parse_full(x0) if x0 else {}, cmap)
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
            funds.append({"he": f["he"], "who": f.get("who", ""), "cik": cik, "filer_cik": fl[0]["cik"], "acc": fl[0]["acc"],
                          "period": fl[0]["period"], "quarter": quarter_he(fl[0]["period"]), "filed": fl[0]["filed"],
                          "holdings": h, "pv": PARSE_V, "port": port,
                          "prev_period": fl[1]["period"] if len(fl) > 1 else None})
        except Exception as e:  # noqa: BLE001
            errors.append(f"{f['he']}: {e}")
            if cik in prev_funds:
                funds.append(dict(prev_funds[cik], port=prev_full.get(cik)))
    if not funds:
        print("13F: nothing collected", errors, file=sys.stderr)
        return 0
    map_missing(funds, extra)
    for f in funds:
        if f.get("port"):
            attach_history(f["port"], H.get(str(f["cik"]), {}), f["period"])
    HIST.write_text(json.dumps(H, separators=(",", ":")), encoding="utf-8")
    EXTRA.write_text(json.dumps(extra, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")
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
    gen = dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes")
    full = {"generated": gen, "src": "SEC EDGAR — דוחות 13F-HR",
            "funds": [{k: f.get(k) for k in ("he", "who", "cik", "quarter", "period", "prev_period", "filed", "stale", "port")} for f in funds if f.get("port")],
            "agg": aggregate([f for f in funds if not f["stale"] and f.get("port")])}
    out = {"generated": gen, "src": "SEC EDGAR — דוחות 13F-HR", "funds": [{k: v for k, v in f.items() if k != "port"} for f in funds],
           "by_ticker": by_t, "errors": errors}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    FULL.write_text(json.dumps(full, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"13F: {len(funds)} funds, {len(by_t)} tickers, errors: {errors}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
