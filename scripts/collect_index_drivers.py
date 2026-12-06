"""מה מזיז את המדד — לכל אחד מ-12 המדדים בעמודי #idx-: תרומת המניות הגדולות, תרומת הסקטורים ורגישות לגורמי שוק.
נכתב ל-data/index_drivers.json. משני: מדד שנכשל (או שמספר שלו לא עבר בדיקה) שומר את הערך הקודם, ונרשם ב-missing.

כל מספר מחושב ממחירי סגירה שנאספו כאן (יאהו פייננס):
- תרומה (נקודות אחוז) = משקל × תשואת המניה, באותם חלונות כמו התשואות של המדד (price_block ב-collect_data):
  יום = סגירה קודמת של המדד, שבוע = 7 ימים אחורה, חודש = 30 יום, מתחילת השנה = הסגירה האחרונה של השנה הקודמת.
  ארה״ב (SPX NDX DJI RUT SOX): 10 ההחזקות הגדולות מ-data/index_profiles.json.
  ת״א בנקים 5: חמשת הבנקים, משקל לפי שווי שוק צף (מנורמל ל-100%). ת״א ביטוח: 4 חברות הביטוח שבמעקב בלבד (partial).
  ת״א 35/125/90, נאסד״ק המורכב, VIX — בלי תרומה (אין משקלות רשמיים).
- סקטורים (SPX NDX DJI RUT): משקל הסקטור בקרן הסל × תשואת קרן הסקטור של S&P 500 (XLK, XLF...) — הערכה.
- רגישות: מתאם של שינויים יומיים ב-60 ימי המסחר המשותפים האחרונים (תאריכים משותפים בלבד) מול S&P 500,
  תשואת 10 שנים (שינוי יומי בתשואה), דולר-שקל, ברנט, ולמדדי ישראל גם ת״א 35. בטא מול S&P 500. פחות מ-40 ימים — לא נכתב.

בדיקות לפני שנשמר: משקלות 0–100, סכום מנורמל 100±0.5, |תרומה| ≤ |תשואת המניה|, מתאם בין -1 ל-1, תשואות סופיות,
תאריכים לא ישנים מ-5 ימים מתאריך המדד.

שימוש: python3 scripts/collect_index_drivers.py [--out data/index_drivers.json]
"""
import argparse
import datetime as dt
import importlib.util
import json
import math
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
PERIODS = ("d1", "w", "m", "ytd")
US_TOP = ("SPX", "NDX", "DJI", "RUT", "SOX")
US_SECT = ("SPX", "NDX", "DJI", "RUT")
KEYS = ("TA35", "TA125", "TA90", "TABANKS", "TAINS", "SPX", "NDX", "COMP", "DJI", "RUT", "SOX", "VIX")
IL_GROUPS = {"TABANKS": ("LUMI", "POLI", "DSCT", "MZTF", "FIBI"), "TAINS": ("HARL", "PHOE", "CLIS", "MGDL")}
SECTOR_ETF = {"technology": "XLK", "financial_services": "XLF", "healthcare": "XLV", "consumer_cyclical": "XLY",
              "communication_services": "XLC", "industrials": "XLI", "consumer_defensive": "XLP", "energy": "XLE",
              "utilities": "XLU", "realestate": "XLRE", "basic_materials": "XLB"}
# גורמי רגישות: (מפתח, שם, סימול, אופן השינוי היומי)
FACTORS = (("SPX", "S&P 500", "^GSPC", "pct"), ("UST10Y", "תשואת 10 שנים", "^TNX", "diff"),
           ("USDILS", "דולר-שקל", "ILS=X", "pct"), ("BRENT", "ברנט", "BZ=F", "pct"), ("TA35", "ת״א 35", "TA35.TA", "pct"))
WINDOW, MIN_N, MAX_AGE = 60, 40, 5


class DriverError(Exception):
    pass


def yahoo_sym(t):
    return str(t).strip().upper().replace(".", "-") if not str(t).upper().endswith(".TA") else str(t).upper()


def finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def close_on_or_before(rows, day):
    c = [r for r in rows if r[0] <= day]
    if not c:
        raise DriverError("אין סגירה לפני " + str(day))
    return c[-1][1]


def windows(index_rows):
    """תאריך המדד ותחילת כל חלון — כמו price_block. index_rows: [(date, close)] ממוין."""
    d = index_rows[-1][0]
    out = {"w": d - dt.timedelta(days=7), "m": d - dt.timedelta(days=30), "ytd": dt.date(d.year - 1, 12, 31)}
    if len(index_rows) >= 2:
        out["d1"] = index_rows[-2][0]
    return d, out


def period_returns(rows, d, win):
    """תשואה (%) של סדרה בכל חלון, עד הסגירה בתאריך d (או לפניו). חלון שקודם לסדרה — לא נכתב."""
    end = close_on_or_before(rows, d)
    out = {}
    for p in PERIODS:
        s = win.get(p)
        if s is None or s < rows[0][0]:
            continue
        r = (end / close_on_or_before(rows, s) - 1) * 100
        if not math.isfinite(r):
            raise DriverError("תשואה לא סופית")
        out[p] = round(r, 2)
    return out


def normalize(caps):
    """{t: שווי שוק} -> {t: משקל %} שסכומו 100."""
    caps = {t: float(v) for t, v in caps.items() if finite(v) and v > 0}
    tot = sum(caps.values())
    if not caps or tot <= 0:
        raise DriverError("אין שווי שוק")
    return {t: v / tot * 100 for t, v in caps.items()}


def contributions(members, index_ret, d, win, fetch, missing, label, share=True):
    """members: [(t, name, weight%, yahoo symbol)] -> בלוק תרומה. מניה שנכשלה או ישנה — לא נכללת ונרשמת."""
    rows_out = []
    for t, name, w, sym in members:
        try:
            rows = fetch(sym)
            last = rows[-1][0]
            if (d - last).days > MAX_AGE:
                raise DriverError(f"סגירה אחרונה {last:%d.%m.%Y} ישנה מתאריך המדד")
            r = period_returns(rows, d, win)
            if last < d:  # אין סגירה ביום המדד — אין שינוי יומי
                r.pop("d1", None)
            rows_out.append({"t": t, "name": name, "w": round(w, 2), "r": r,
                             "c": {p: round(w / 100 * v, 2) for p, v in r.items()}})
        except Exception as e:  # noqa: BLE001
            missing.append(f"{label}/{t} ({sym}): {str(e)[:100]}")
    if not rows_out:
        raise DriverError("אין אף מניה")
    blk = {"rows": rows_out, "sum": {}, "share": {}}
    for p in PERIODS:
        cs = [x["c"][p] for x in rows_out if p in x["c"]]
        if not cs:
            continue
        blk["sum"][p] = round(sum(cs), 2)
        ir = index_ret.get(p)
        # חלק מוסבר — רק כשהמדד זז (0.1% ומעלה), באותו כיוון כמו סכום התרומות ועד 100% (10 הגדולות לא יכולות להסביר יותר מהכול).
        # במדדים בתל אביב לא מוצג: מחירי המניות לא מתואמים לדיבידנד והמשקלים משוערים, כך שהסכום לא אמור להתאים למדד
        if share and finite(ir) and abs(ir) >= 0.1 and blk["sum"][p] * ir > 0 and blk["sum"][p] / ir <= 1:
            blk["share"][p] = round(blk["sum"][p] / ir * 100)
    return blk


def changes(rows, kind):
    return [(rows[i][0], (rows[i][1] / rows[i - 1][1] - 1) * 100 if kind == "pct" else rows[i][1] - rows[i - 1][1])
            for i in range(1, len(rows))]


def aligned(a, b, kind_a="pct", kind_b="pct", window=WINDOW):
    """שתי סדרות סגירה -> שינויים יומיים על התאריכים המשותפים בלבד (כל שינוי מכסה את אותו מרווח בשתיהן), window האחרונים."""
    da, db = dict(a), dict(b)
    common = sorted(set(da) & set(db))[-(window + 1):]
    xa = changes([(d, da[d]) for d in common], kind_a)
    xb = changes([(d, db[d]) for d in common], kind_b)
    return [x[1] for x in xa], [x[1] for x in xb], (common[0], common[-1]) if common else (None, None)


def corr(x, y):
    n = len(x)
    if n < 2:
        return None
    mx, my = sum(x) / n, sum(y) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def beta(y, x):
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    sxx = sum((a - mx) ** 2 for a in x)
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / sxx if sxx > 0 else None


def sensitivity(key, index_rows, d, fetch, missing):
    rows, bt, rng = [], None, None
    il = key in IL_GROUPS or key.startswith("TA") or key in ("TELBOND20", "ALLBOND")
    for fk, he, sym, kind in FACTORS:
        if fk == key or (fk == "TA35" and not il):
            continue
        try:
            fr = fetch(sym)
            if (d - fr[-1][0]).days > MAX_AGE:
                raise DriverError(f"סגירה אחרונה {fr[-1][0]:%d.%m.%Y} ישנה")
            x, y, span = aligned(index_rows, fr, "pct", kind)
            if len(x) < MIN_N:
                raise DriverError(f"רק {len(x)} ימים משותפים")
            r = corr(x, y)
            if r is None:
                raise DriverError("אין שונות")
            rows.append({"k": fk, "he": he, "r": round(r, 2), "n": len(x)})
            rng = span
            if fk == "SPX":
                b = beta(x, y)
                if b is not None and math.isfinite(b):
                    bt = {"v": round(b, 2), "n": len(x)}
        except Exception as e:  # noqa: BLE001
            missing.append(f"{key}/רגישות {fk}: {str(e)[:100]}")
    if not rows:
        return None
    out = {"rows": rows, "from": rng[0].strftime("%d.%m.%Y"), "to": rng[1].strftime("%d.%m.%Y")}
    if bt:
        out["beta"] = bt
    return out


def validate(item, index_date):
    errs = []
    for p, v in (item.get("ret") or {}).items():
        if not finite(v):
            errs.append(f"תשואת מדד {p}")
    c = item.get("contrib")
    if c:
        ws = [x["w"] for x in c["rows"]]
        if any(not finite(w) or not 0 <= w <= 100 for w in ws):
            errs.append("משקל מחוץ ל-0–100")
        if c.get("normalized") and abs(sum(ws) - 100) > 0.5:
            errs.append(f"סכום משקלות {sum(ws):.2f}")
        if not c.get("normalized") and sum(ws) > 100.5:
            errs.append(f"סכום משקלות {sum(ws):.2f}")
        for x in c["rows"]:
            for p, v in x["c"].items():
                r = x["r"].get(p)
                if not finite(v) or not finite(r) or abs(v) > abs(r) + 0.005:
                    errs.append(f"תרומה {x['t']} {p}")
    s = item.get("sectors")
    if s:
        for x in s["rows"]:
            if not 0 <= x["w"] <= 100 or any(not finite(v) or abs(v) > abs(x["r"].get(p, 0)) + 0.005 for p, v in x["c"].items()):
                errs.append(f"סקטור {x['k']}")
    z = item.get("sens")
    if z:
        for x in z["rows"]:
            if not finite(x["r"]) or not -1 <= x["r"] <= 1 or x["n"] < MIN_N:
                errs.append(f"מתאם {x['k']}")
        if "beta" in z and not finite(z["beta"]["v"]):
            errs.append("בטא")
        try:
            if (index_date - dt.datetime.strptime(z["to"], "%d.%m.%Y").date()).days > MAX_AGE:
                errs.append("רגישות ישנה")
        except (KeyError, ValueError):
            errs.append("תאריך רגישות")
    return errs


def build(key, sym, fetch, mcap, profiles, il_cfg, missing):
    idx_rows = fetch(sym)
    if len(idx_rows) < 2:
        raise DriverError(f"רק {len(idx_rows)} ימי מסחר")
    d, win = windows(idx_rows)
    item = {"symbol": sym, "date": d.strftime("%d.%m.%Y"), "ret": period_returns(idx_rows, d, win)}
    if key in US_TOP:
        P = profiles.get(key) or {}
        top = P.get("top") or []
        if top:
            mem = [(h["t"], h.get("name", h["t"]), float(h["w"]), yahoo_sym(h["t"])) for h in top[:10] if finite(h.get("w"))]
            item["contrib"] = contributions(mem, item["ret"], d, win, fetch, missing, key)
            item["contrib"].update({"basis": "top10", "wsrc": f"קרן הסל {P.get('etf', '')}", "wdate": P.get("date", "")})
        if key in US_SECT and P.get("sectors"):
            rows = []
            for s in P["sectors"]:
                etf = SECTOR_ETF.get(s["k"])
                if not etf or not finite(s.get("w")):
                    continue
                try:
                    er = fetch(etf)
                    if (d - er[-1][0]).days > MAX_AGE:
                        raise DriverError("סדרה ישנה")
                    r = period_returns(er, d, win)
                    if er[-1][0] < d:
                        r.pop("d1", None)
                    rows.append({"k": s["k"], "he": s.get("he", s["k"]), "etf": etf, "w": round(float(s["w"]), 1), "r": r,
                                 "c": {p: round(float(s["w"]) / 100 * v, 2) for p, v in r.items()}})
                except Exception as e:  # noqa: BLE001
                    missing.append(f"{key}/סקטור {s['k']} ({etf}): {str(e)[:100]}")
            if rows:
                item["sectors"] = {"rows": rows, "sum": {p: round(sum(x["c"][p] for x in rows if p in x["c"]), 2)
                                                         for p in PERIODS if any(p in x["c"] for x in rows)}}
    elif key in IL_GROUPS:
        stocks = (il_cfg.get("stocks") or {})
        caps, adj = {}, []
        for t in IL_GROUPS[key]:
            try:
                m = mcap(stocks[t]["symbol"])
                m, a_ = (m if isinstance(m, tuple) else (m, False))
                caps[t] = m
                adj.append(a_)
            except Exception as e:  # noqa: BLE001
                missing.append(f"{key}/{t}: שווי שוק ({str(e)[:80]})")
        if len(caps) == len(IL_GROUPS[key]):  # משקל מנורמל רק כשיש שווי לכולם — אחרת המשקלות מעוותים
            w = normalize(caps)
            mem = [(t, stocks[t].get("he", t), w[t], stocks[t]["symbol"]) for t in IL_GROUPS[key]]
            item["contrib"] = contributions(mem, item["ret"], d, win, fetch, missing, key, share=False)
            item["contrib"].update({"basis": "mcap", "normalized": True, "partial": key == "TAINS",
                                    "wsrc": "שווי שוק צף (אחזקות הציבור)" if adj and all(adj) else "שווי שוק", "wdate": d.strftime("%d.%m.%Y")})
            if len(item["contrib"]["rows"]) < len(mem):
                missing.append(f"{key}: תרומה חלקית ({len(item['contrib']['rows'])}/{len(mem)})")
    sens = sensitivity(key, idx_rows, d, fetch, missing)
    if sens:
        item["sens"] = sens
    return d, item


# ---------- יאהו ----------
_CD = None


def _cd():
    global _CD
    if _CD is None:
        spec = importlib.util.spec_from_file_location("collect_data", ROOT / "scripts" / "collect_data.py")
        _CD = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_CD)
        _CD.RETRY_WAIT = (5,)
    return _CD


_CACHE = {}


def yahoo_fetch(sym):
    """[(date, close)] יומי לשנתיים. סדרה יומית קצרה (ת״א בנקים 5, ת״א ביטוח) — משלימים מנרות שעתיים, כמו collect_data."""
    if sym in _CACHE:
        return _CACHE[sym]
    cd = _cd()
    rows = cd.with_retry(cd.history, sym, "2y")
    if len(rows) < 30:
        have = {r[0] for r in rows}
        rows = sorted(list(rows) + [r for r in cd.hourly_days(sym, "2y") if r[0] not in have])
    # מניות בתל אביב מצוטטות באגורות — כאן נדרשות רק תשואות ויחסי שווי שוק, שלא משתנים ביחידה; לא נכתב אף מחיר
    out = [(r[0], r[4]) for r in rows if math.isfinite(r[4]) and r[4] > 0]
    _CACHE[sym] = out
    return out


def yahoo_mcap(sym):
    return _cd().with_retry(_mcap, sym)


def _mcap(sym):
    """(שווי שוק, האם מתואם לאחזקות הציבור). מדדי תל אביב משוקללים לפי שווי צף — כשיאהו מחזירה floatShares,
    השווי מוכפל בשיעור הצף (מזרחי והבינלאומי: כ-50%-60% בלבד בידי הציבור). אחרת — שווי שוק מלא."""
    import yfinance as yf
    tk = yf.Ticker(sym)
    fi = tk.fast_info
    v = None
    try:
        v = float(fi["marketCap"])
    except Exception:  # noqa: BLE001
        pass
    if not v or not math.isfinite(v) or v <= 0:
        v = float(fi["shares"]) * float(fi["lastPrice"])
    if not math.isfinite(v) or v <= 0:
        raise DriverError("אין שווי שוק")
    try:
        info = tk.info
        fl, so = float(info.get("floatShares")), float(info.get("sharesOutstanding"))
        if math.isfinite(fl) and math.isfinite(so) and 0 < fl <= so * 1.02:
            return v * min(fl / so, 1.0), True
    except Exception:  # noqa: BLE001
        pass
    return v, False


def load(p):
    try:
        return json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def main(argv=None, fetch=yahoo_fetch, mcap=yahoo_mcap):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/index_drivers.json")
    ap.add_argument("--profiles", default="data/index_profiles.json")
    ap.add_argument("--tickers", default="config/tickers.json")
    ap.add_argument("--israel", default="config/israel.json")
    a = ap.parse_args(argv)
    tick = load(a.tickers) or {}
    il_cfg = load(a.israel) or {}
    profiles = (load(a.profiles) or {}).get("items", {})
    syms = dict(tick.get("indices") or {})
    syms.update({k: v["symbol"] for k, v in (il_cfg.get("indices") or {}).items()})
    out_p = pathlib.Path(a.out)
    prev = (load(out_p) or {}).get("items", {}) if out_p.exists() else {}
    items, missing = {}, []
    keys = list(KEYS) + [k for k in (il_cfg.get("indices") or {}) if k not in KEYS]  # מדדי ענף ואג״ח מ-config/israel.json
    for k in keys:
        sym = syms.get(k)
        try:
            if not sym:
                raise DriverError("אין סימול")
            notes = []
            d, item = build(k, sym, fetch, mcap, profiles, il_cfg, notes)
            missing.extend(notes)
            errs = validate(item, d)
            if errs:
                raise DriverError("בדיקה נכשלה: " + ", ".join(errs[:5]))
            items[k] = item
        except Exception as e:  # noqa: BLE001
            if prev.get(k):
                items[k] = prev[k]
                missing.append(f"{k}: נשאר הערך מ-{prev[k].get('date', '?')} ({str(e)[:120]})")
            else:
                missing.append(f"{k}: {str(e)[:120]}")
    if not items:
        print("FAIL: אין אף מדד", missing, file=sys.stderr)
        return 1
    res = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "src": "יאהו פייננס",
           "items": items, "missing": missing}
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(res, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    for k, v in items.items():
        c, s, z = v.get("contrib"), v.get("sectors"), v.get("sens")
        print(f"{k:8} {v.get('date')} ret.d1={v.get('ret', {}).get('d1')}"
              + (f" contrib={len(c['rows'])} sum.m={c['sum'].get('m')} share.m={c['share'].get('m')}" if c else "")
              + (f" sectors={len(s['rows'])}" if s else "")
              + (" sens=" + ",".join(f"{x['k']}:{x['r']}" for x in z["rows"]) + (f" beta={z['beta']['v']}" if z.get("beta") else "") if z else ""))
    if missing:
        print("missing:", *missing, sep="\n  ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
