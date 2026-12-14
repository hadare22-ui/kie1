"""היסטוריית הערכת שווי ומעקב דיוק של בתי השקעות — רק מוסיפים, לעולם לא מוחקים או דורסים מידע קיים.

  data/val_history.json   לכל מניה רשימת נקודות יומיות {d, px, fair, score, rating} (יום לפי שעון ישראל; הריצה האחרונה ביום מעדכנת רק את נקודת אותו יום).
  data/house_track.json   כל הערה של בית השקעות שנראתה אי פעם (מפתח ייחודי — בלי כפילויות), כולל מחיר ביום ההערה כשידוע.
  data/val_accuracy.json  נגזרת בלבד (מחושבת מחדש בכל ריצה): דיוק לכל בית ולמודל שלנו, רק לנקודות שחלפו 60 יום ויותר.

קובץ חסר או פגום — לא יוצרים/דורסים: השלב נכשל עם שגיאה והקובץ הישן נשאר כמות שהוא (יצירה ראשונה: val_history_backfill.py).
שימוש: python3 scripts/val_history.py"""
import datetime as dt
import json
import jsonsafe  # noqa: E402
import os
import pathlib
import re
import sys
import tempfile
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
IL = ZoneInfo("Asia/Jerusalem")
MIN_DAYS = 60       # כמה ימים חייבים לעבור מההערה/הנקודה לפני שמודדים דיוק
MIN_N = 3           # מינימום מדידות לשורה בטבלת הדיוק
COMPACT_AFTER = 400  # נקודות ישנות מזה מצטמצמות לשבועיות (לא נמחק שבוע שלם)
MODEL_NAME = "F4U"
MV = 3                # גרסת שיטת ההערכה הנוכחית; נקודות משיטה ישנה מסומנות mv=1 ואינן נכללות בגרף ובדיוק
MV_CUTOFF = "2026-12-10"  # נקודות בלי mv, בלי ציון ולפני תאריך זה — שיטה ישנה


class HistError(Exception):
    pass


# ---- קבצים ------------------------------------------------------------------------------------------------------
def load_strict(path):
    """קורא קובץ שחייב להתקיים ולהיות JSON תקין; אחרת HistError (ולא נוגעים בקובץ)."""
    p = pathlib.Path(path)
    if not p.exists():
        raise HistError("הקובץ חסר: %s" % p.name)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:
        raise HistError("הקובץ פגום, לא נכתב דבר: %s (%s)" % (p.name, e))


def load_opt(path, default=None):
    try:
        return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def atomic_write(path, obj):
    p = pathlib.Path(path)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(jsonsafe.dumps(obj, ensure_ascii=False, separators=(",", ":")))
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---- תאריכים ----------------------------------------------------------------------------------------------------
def il_day(iso):
    """חותמת ISO (UTC או עם אזור) → יום לוח שנה בישראל (YYYY-MM-DD). None אם אי אפשר לפענח."""
    try:
        t = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.astimezone(IL).date().isoformat()


def he_date(s):
    """'19.11.2026' → '2026-11-19'."""
    m = re.match(r"^\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\s*$", str(s or ""))
    if not m:
        return None
    try:
        return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
    except ValueError:
        return None


# ---- היסטוריה ---------------------------------------------------------------------------------------------------
def ok_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and x not in (float("inf"), float("-inf"))


def point_from_item(it, day, allow_list=False, mv=MV):
    """נקודה יומית מפריט הערכה. פורמט חדש: fair סקלרי. פורמט ישן: fair הוא שלושה תרחישים — לוקחים את הבסיס (האמצעי) רק כשזה ברור. אחרת None."""
    px, fair = it.get("price"), it.get("fair")
    if isinstance(fair, list):
        if not allow_list or len(fair) != 3 or not all(ok_num(v) for v in fair):
            return None
        fair = fair[1]
    if not (ok_num(px) and ok_num(fair) and px > 0 and fair > 0):
        return None
    sc = it.get("score") if isinstance(it.get("score"), dict) else {}
    return {"d": day, "px": round(float(px), 4), "fair": round(float(fair), 4),
            "score": sc.get("total") if ok_num(sc.get("total")) else None, "rating": sc.get("rating") or None, "mv": mv,
            **{k: sc[k] for k in ("value", "quality", "trend", "risk") if ok_num(sc.get(k))}}


def put_point(series, pt):
    """מוסיף נקודה: יום חדש — נוסף בסוף; אותו יום כמו האחרונה — מתעדכן (בלי למחוק ערך קיים ולהחליף ב-ריק); יום מוקדם יותר — לא נוגעים. מחזיר 'add'/'upd'/'skip'."""
    if not series or pt["d"] > series[-1]["d"]:
        series.append(pt)
        return "add"
    last = series[-1]
    if pt["d"] == last["d"]:
        for k, v in pt.items():
            if v is not None:
                last[k] = v
        return "upd"
    return "skip"


def tag_mv(hist):
    """סימון חד-פעמי במקום: נקודה בלי mv מקבלת 1 (בלי ציון ולפני MV_CUTOFF) או MV. הערכים לא משתנים. מחזיר כמה סומנו."""
    n = 0
    for ser in hist.get("tickers", {}).values():
        for p in ser:
            if "mv" not in p:
                p["mv"] = 1 if p.get("score") is None and p["d"] < MV_CUTOFF else MV
                n += 1
    return n


def apply_day(hist, items, day):
    """hist = {'version':1,'tickers':{T:[points]}} — מעדכן במקום. מחזיר ספירה."""
    tk = hist.setdefault("tickers", {})
    n = {"add": 0, "upd": 0, "skip": 0}
    for t, it in (items or {}).items():
        pt = point_from_item(it, day)
        if pt:
            n[put_point(tk.setdefault(t, []), pt)] += 1
    return n


def compact(hist, today, after=COMPACT_AFTER):
    """נקודות ישנות מ-after ימים → נקודה אחת לשבוע (האחרונה בשבוע). לא נוגע בשום דבר צעיר יותר. מחזיר כמה נקודות אוחדו."""
    cut = (today - dt.timedelta(days=after)).isoformat()
    merged = 0
    for t, ser in hist.get("tickers", {}).items():
        old = [p for p in ser if p["d"] < cut]
        if len(old) < 2:
            continue
        keep, seen = [], {}
        for p in old:
            y, w, _ = dt.date.fromisoformat(p["d"]).isocalendar()
            seen[(y, w)] = p
        keep = sorted(seen.values(), key=lambda p: p["d"])
        merged += len(old) - len(keep)
        ser[:] = keep + [p for p in ser if p["d"] >= cut]
    return merged


def update_history(path, valuation, now=None):
    """נקודת היום (ישראל) מכל פריט ב-valuation. הקובץ חייב להתקיים ותקין; אחרת HistError ושום דבר לא נכתב."""
    hist = load_strict(path)
    if not isinstance(hist, dict) or not isinstance(hist.get("tickers"), dict):
        raise HistError("מבנה לא צפוי ב-val_history.json, לא נכתב דבר")
    n_tag = tag_mv(hist)
    day = il_day((valuation or {}).get("generated")) or il_day((now or dt.datetime.now(dt.timezone.utc)).isoformat())
    n = apply_day(hist, (valuation or {}).get("items"), day)
    n["tagged"] = n_tag
    n["compacted"] = compact(hist, dt.date.fromisoformat(day))
    atomic_write(path, hist)
    return hist, n


# ---- מעקב בתי השקעות --------------------------------------------------------------------------------------------
def house_base(h):
    """'RBC Capital (Rishi Jaluria)' → 'RBC Capital'."""
    return re.sub(r"\s*\(.*?\)\s*", " ", str(h or "")).strip()


def note_key(t, n):
    return "|".join([t, str(n.get("house") or "").strip().lower(), he_date(n.get("date")) or str(n.get("date") or ""), str(n.get("target"))])


def candle_closes(raw_tickers, ref_year_date):
    """{T: [(YYYY-MM-DD, close)]} מנרות 'dd.mm' (השנה נגזרת: התאריך האחרון ≤ היום המקורב)."""
    out = {}
    for t, v in (raw_tickers or {}).items():
        res = []
        for c in (v or {}).get("cd") or []:
            m = re.match(r"^(\d{1,2})\.(\d{1,2})$", str(c[0]))
            if not m or len(c) < 5 or not ok_num(c[4]):
                continue
            d, mo = int(m.group(1)), int(m.group(2))
            for y in (ref_year_date.year, ref_year_date.year - 1):
                try:
                    dd = dt.date(y, mo, d)
                except ValueError:
                    continue
                if dd <= ref_year_date:
                    res.append((dd.isoformat(), float(c[4])))
                    break
        out[t] = sorted(res)
    return out


def px_on(t, day, closes, hist):
    """מחיר סגירה ביום (או הקרוב לפניו עד 5 ימים) — מנרות, ואם אין, מהיסטוריית הנקודות. None אם לא ידוע."""
    lo = (dt.date.fromisoformat(day) - dt.timedelta(days=5)).isoformat()
    best = None
    for d, c in closes.get(t, []):
        if lo <= d <= day:
            best = c
    if best is not None:
        return best
    for p in (hist or {}).get("tickers", {}).get(t, []):
        if lo <= p["d"] <= day:
            best = p["px"]
    return best


def update_track(track, analysts, items, closes, hist, first_seen):
    """מוסיף הערות חדשות; הערה קיימת לא משתנה (רק px ריק יכול להתמלא). מחזיר (חדשות, מולאו)."""
    notes = track.setdefault("notes", {})
    new = filled = 0
    for t, blk in (analysts or {}).items():
        if not isinstance(blk, dict):
            continue
        it = (items or {}).get(t) or {}
        cons = it.get("cons") or {}
        for n in blk.get("notes") or []:
            day = he_date(n.get("date"))
            if not day or not ok_num(n.get("target")) or not n.get("house"):
                continue
            usd = bool(cons.get("usd") or n.get("usd"))
            tgt = n["target"] * (it.get("fxr") or 1) if usd else n["target"]
            k = note_key(t, n)
            px = px_on(t, day, closes, hist)
            cur = notes.get(k)
            if cur is None:
                notes[k] = {"t": t, "house": n["house"], "target": round(float(tgt), 4), "date": day, "url": n.get("url"),
                            "px": round(px, 4) if px else None, "seen": first_seen}
                new += 1
            elif cur.get("px") is None and px:
                cur["px"] = round(px, 4)
                filled += 1
    return new, filled


# ---- דיוק -------------------------------------------------------------------------------------------------------
def _eval(px0, target, px_now):
    implied = target / px0 - 1
    real = px_now / px0 - 1
    return {"hit": (implied > 0) == (real > 0) and implied != 0 and real != 0, "err": abs(real - implied) * 100}


def _agg(rows):
    n = len(rows)
    return {"n": n, "hit": round(100 * sum(1 for r in rows if r["hit"]) / n), "mae": round(sum(r["err"] for r in rows) / n, 1)}


def accuracy(track, hist, items, today, min_days=MIN_DAYS, min_n=MIN_N):
    """{houses:[{house,n,hit,mae}], model:{n,hit,mae}|None}. מודדים רק גיל ≥ min_days; שורה רק עם ≥ min_n מדידות."""
    cut = (today - dt.timedelta(days=min_days)).isoformat()
    now_px = {t: it.get("price") for t, it in (items or {}).items() if ok_num((it or {}).get("price"))}
    by = {}
    for nt in ((track or {}).get("notes") or {}).values():
        if nt["date"] <= cut and ok_num(nt.get("px")) and nt["px"] > 0 and nt["t"] in now_px:
            by.setdefault(house_base(nt["house"]), []).append(_eval(nt["px"], nt["target"], now_px[nt["t"]]))
    houses = [dict(house=h, **_agg(r)) for h, r in by.items() if len(r) >= min_n]
    houses.sort(key=lambda r: (-r["n"], r["house"]))
    mrows = []
    for t, ser in ((hist or {}).get("tickers") or {}).items():
        last = None
        for p in ser:  # דגימה: לפחות 7 ימים בין נקודות, כדי שלא יספרו את אותה תחזית כמה פעמים
            if p["d"] > cut or p.get("mv") != MV or t not in now_px or not ok_num(p.get("fair")):
                continue
            if last and (dt.date.fromisoformat(p["d"]) - dt.date.fromisoformat(last)).days < 7:
                continue
            last = p["d"]
            mrows.append(_eval(p["px"], p["fair"], now_px[t]))
    model = _agg(mrows) if len(mrows) >= min_n else None
    return {"houses": houses, "model": model}


# ---- הרצה -------------------------------------------------------------------------------------------------------
def main():
    data = ROOT / "data"
    val = load_opt(data / "valuation.json")
    if not val:
        print("אין valuation.json — אין מה להוסיף", file=sys.stderr)
        return 1
    err = 0
    hist = track = None
    try:
        hist, n = update_history(data / "val_history.json", val)
        print("היסטוריה:", n)
    except HistError as e:
        print("שגיאת היסטוריה:", e, file=sys.stderr)
        hist = load_opt(data / "val_history.json")
        err = 1
    try:
        track = load_strict(data / "house_track.json")
        now = dt.datetime.now(IL)
        closes = candle_closes((load_opt(data / "stocks.json", {}) or {}).get("tickers"), now.date())
        closes.update(candle_closes((load_opt(data / "israel.json", {}) or {}).get("tickers"), now.date()))
        an = load_opt(ROOT / "content" / "val" / "analysts.json", {}) or {}
        new, filled = update_track(track, an, val.get("items"), closes, hist, now.date().isoformat())
        atomic_write(data / "house_track.json", track)
        print("מעקב בתים: חדשות %d, px מולא %d, סה\"כ %d" % (new, filled, len(track["notes"])))
    except HistError as e:
        print("שגיאת מעקב בתים:", e, file=sys.stderr)
        track = load_opt(data / "house_track.json")
        err = 1
    if track or hist:
        acc = accuracy(track, hist, val.get("items"), dt.datetime.now(IL).date())
        acc.update({"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "min_days": MIN_DAYS})
        atomic_write(data / "val_accuracy.json", acc)
    return err


if __name__ == "__main__":
    sys.exit(main())
