#!/usr/bin/env python3
"""בודק טריות דטרמיניסטי: לא רק חותמת "generated" של הקובץ אלא גם תאריך הנתון של כל סדרה וערך (config/freshness.json).

סיווג כל פריט ישן:
  auto   — ריצה חוזרת של האיסוף יכולה לתקן (חותמת generated של הקובץ ישנה). self-heal מפעיל איסוף חוזר (פעם אחת, בלי לבטל ריצה רצה).
  source — האיסוף עצמו עדכני אבל המקור לא פרסם נתון חדש מעבר לשיהוי הפרסום הרגיל (הסף בטבלה כבר כולל את השיהוי הרגיל).
  manual — קובץ תוכן (content/) שדורש רענון ידני / בעזרת מודל.
רמות: crit — משפיע על מה שהגולש רואה ואי אפשר לתקן אוטומטית; low — מידע.
שימוש עצמאי: python3 scripts/freshness.py   (מדפיס את הפריטים הישנים כרגע)."""
import datetime as dt
import json
import pathlib
import re
import sys
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
IL = ZoneInfo("Asia/Jerusalem")
CFG = ROOT / "config/freshness.json"
FREQ_DEFAULT = {"D": 5, "W": 10, "M": 50, "Q": 120, "A": 500}

_DMY = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(20\d\d)(?:\s.*)?$")
_MY = re.compile(r"^(\d{1,2})\.(20\d\d)$")
_Q = re.compile(r"^רבעון (\d) (20\d\d)$")
_ISO = re.compile(r"^(20\d\d)-(\d\d)-(\d\d)")


def _month_end(y, m):
    return (dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1))


def parse_date(v):
    """תאריך מכל הפורמטים באתר; חודש/רבעון/שנה מוחזרים כסוף התקופה. None אם לא תאריך."""
    if isinstance(v, dt.datetime):
        return v.date()
    if not isinstance(v, str):
        return None
    s = v.strip()
    try:
        if (m := _DMY.match(s)):
            return dt.date(int(m[3]), int(m[2]), int(m[1]))
        if (m := _ISO.match(s)):
            if "T" in s and ("+" in s[10:] or s.endswith("Z")):
                return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(IL).date()
            return dt.date(int(m[1]), int(m[2]), int(m[3]))
        if (m := _MY.match(s)):
            return _month_end(int(m[2]), int(m[1]))
        if (m := _Q.match(s)):
            return _month_end(int(m[2]), int(m[1]) * 3)
    except ValueError:
        return None
    return None


def parse_stamp(v):
    try:
        return dt.datetime.fromisoformat(v).astimezone(IL)
    except Exception:  # noqa: BLE001
        return None


class Calendar:
    def __init__(self, cfg):
        c = cfg.get("calendar", {})
        self.hol = {k: {dt.date.fromisoformat(x) for x in v} for k, v in c.items() if isinstance(v, list)}

    def is_trading(self, d, market):
        if d.weekday() >= 5:
            return False
        return d not in self.hol.get(market, ())

    def last_before(self, today, market):
        d = today - dt.timedelta(days=1)
        while not self.is_trading(d, market):
            d -= dt.timedelta(days=1)
        return d

    def sessions_between(self, d, upto, market):
        """כמה ימי מסחר אחרי d ועד upto כולל."""
        n, x = 0, d
        while x < upto:
            x += dt.timedelta(days=1)
            if self.is_trading(x, market):
                n += 1
        return n


def _resolve(node, toks, path=()):
    """מחזיר (נתיב, ערך, הורה, מפתח) לכל התאמה; '*' עובר על מילון/רשימה, מספר = אינדקס ברשימה. מסלול חסר — מדלג."""
    if not toks:
        yield ".".join(map(str, path)), node, None, None
        return
    t, rest = toks[0], toks[1:]
    if t == "*":
        items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
        for k, v in items:
            yield from _resolve(v, rest, path + (k,))
    elif isinstance(node, dict) and t in node:
        yield from _resolve(node[t], rest, path + (t,))
    elif isinstance(node, list) and t.isdigit() and int(t) < len(node):
        yield from _resolve(node[int(t)], rest, path + (t,))


def matches(doc, path):
    toks = path.split(".")
    out = []
    for p, v, _, _ in _resolve(doc, toks):
        # הורה: מחשבים מחדש לפי הנתיב (עבור freq מאחי השדה)
        parent = doc
        keys = p.split(".")
        for k in keys[:-1]:
            parent = parent[int(k)] if isinstance(parent, list) else parent[k]
        out.append((p, v, parent, keys[-1]))
    return out


def evaluate(now=None, root=None, cfg=None):
    root = pathlib.Path(root or ROOT)
    cfg = cfg if cfg is not None else json.loads((root / "config/freshness.json").read_text(encoding="utf-8"))
    now = now or dt.datetime.now(IL)
    today = now.date()
    cal = Calendar(cfg)
    stale, checked, unparsed = [], 0, []
    freq_days = {**FREQ_DEFAULT, **cfg.get("freq_days", {})}
    docs = {}
    files = {}
    for pat, spec in cfg.get("files", {}).items():  # שם קובץ עם * מורחב (למשל content/val/*.json); analysts.json מטופל בנפרד
        if "*" in pat:
            for p in sorted(root.glob(pat)):
                rel = p.relative_to(root).as_posix()
                if rel not in cfg["files"]:
                    files[rel] = spec
        else:
            files[pat] = spec

    def load(f):
        if f not in docs:
            try:
                docs[f] = json.loads((root / f).read_text(encoding="utf-8"))
            except FileNotFoundError:
                docs[f] = None
            except Exception as e:  # noqa: BLE001
                docs[f] = None
                unparsed.append(f"{f}: {e}")
        return docs[f]

    def add(rule, f, path, d, **kw):
        cls = rule.get("cls") or ("manual" if f.startswith("content/") else "source")
        level = rule.get("level") or ("crit" if cls == "source" else "low")
        stale.append({"file": f, "path": path, "date": d.isoformat() if d else None, "cls": cls, "level": level,
                      "label": rule.get("label", ""), **kw})

    # 1) חותמות generated קודם — קובץ שלא נאסף מסווג auto, ופריטיו לא נספרים בנפרד (ריצה חוזרת תבדוק אותם)
    gen_stale = set()
    for f, spec in files.items():
        doc = load(f)
        if doc is None or "generated" not in spec:
            continue
        checked += 1
        st = parse_stamp(doc.get("generated", "")) if isinstance(doc, dict) else None
        lim = spec["generated"]
        age = round((now - st).total_seconds() / 3600, 1) if st else None
        if age is None or age > lim:
            gen_stale.add(f)
            stale.append({"file": f, "path": "generated", "date": st.isoformat(timespec="minutes") if st else None, "cls": "auto",
                          "level": "crit" if (age is None or age > 2 * lim) else "low", "age_h": age, "max_h": lim,
                          "label": spec.get("label", "")})

    # 2) תאריכי הנתונים עצמם
    for f, spec in files.items():
        doc = load(f)
        if doc is None:
            continue
        for rule in spec.get("rules", []):
            kind = rule["kind"]
            if kind in ("newest", "horizon"):
                for p, cont, _, _ in matches(doc, rule["path"]):
                    if rule.get("collect"):  # כמה שדות/רשימות באותו פריט — התאריך החדש ביותר מכולם
                        vals = [v for sub in rule["collect"] for _, v, _, _ in matches(cont, sub)] if isinstance(cont, dict) else []
                    elif not isinstance(cont, list):
                        continue
                    else:
                        fld = rule.get("field")
                        vals = [x.get(fld) for x in cont if isinstance(x, dict)] if fld else list(cont)
                    ds = [d for d in map(parse_date, vals) if d]
                    checked += 1
                    if not ds:
                        continue
                    nd = max(ds)
                    if kind == "newest" and (today - nd).days > rule["max_days"]:
                        add(rule, f, p, nd, age_days=(today - nd).days, max_days=rule["max_days"])
                    if kind == "horizon" and (nd - today).days < rule.get("min_ahead", 0):
                        add(rule, f, p, nd, age_days=(today - nd).days, min_ahead=rule.get("min_ahead", 0))
                continue
            for p, v, parent, key in matches(doc, rule["path"]):
                pk = p.split(".")
                r = {**rule, **(rule.get("overrides", {}).get(pk[rule.get("key_index", 1)] if len(pk) > rule.get("key_index", 1) else "", {}))}
                if r.get("skip"):
                    continue
                d = parse_date(v)
                if d is None:
                    if v not in (None, "") and len(unparsed) < 20:
                        unparsed.append(f"{f}:{p}={str(v)[:30]}")
                    continue
                checked += 1
                kind = r["kind"]
                if f in gen_stale and f.startswith("data/"):
                    continue
                if kind == "trading":
                    mk = r.get("market", "weekday")
                    exp = cal.last_before(today, mk)
                    lag = cal.sessions_between(d, exp, mk)
                    if lag > r.get("tol", 0):
                        add(r, f, p, d, lag_sessions=lag, tol=r.get("tol", 0), market=mk)
                elif kind == "age":
                    mx = r.get("max_days")
                    if r.get("freq_key"):
                        fq = parent.get(r["freq_key"]) if isinstance(parent, dict) else None
                        mx = r.get("force_max") or freq_days.get(fq, mx)
                    if mx is not None and (today - d).days > mx:
                        add(r, f, p, d, age_days=(today - d).days, max_days=mx)
                elif kind == "future":
                    if (today - d).days > r.get("grace", 0):
                        add(r, f, p, d, age_days=(today - d).days, grace=r.get("grace", 0))
    counts = {c: sum(1 for s in stale if s["cls"] == c) for c in ("auto", "source", "manual")}
    return {"checked": checked, "counts": counts, "stale": stale, "unparsed": unparsed[:20]}


def summarize(res, skip_generated=()):
    """רשימות הודעות (חשוב / משני) מקובצות לפי קובץ+סיווג — לשילוב ב-qa_check."""
    names = {"auto": "איסוף חוזר יתקן", "source": "המקור לא פרסם", "manual": "דורש רענון תוכן"}
    groups = {}
    for s in res["stale"]:
        if s["path"] == "generated" and s["file"] in skip_generated:
            continue
        groups.setdefault((s["file"], s["cls"], s["level"]), []).append(s)
    crit, low = [], []
    for (f, cls, lvl), items in groups.items():
        def one(s):
            if s["path"] == "generated":
                return f"generated {s['age_h']}h>{s['max_h']}h"
            if "lag_sessions" in s:
                return f"{s['path']} {s['date']} (פיגור {s['lag_sessions']} ימי מסחר)"
            if "min_ahead" in s:
                return f"{s['path']} אחרון {s['date']} (חסרים אירועים עתידיים)"
            return f"{s['path']} {s['date']} ({s['age_days']} ימים>{s.get('max_days', s.get('grace'))})"
        msg = f"טריות {f} [{names[cls]}]: " + "; ".join(map(one, items[:6])) + (f" ועוד {len(items) - 6}" if len(items) > 6 else "")
        (crit if lvl == "crit" else low).append(msg)
    return crit, low


if __name__ == "__main__":
    res = evaluate()
    print(f"נבדקו {res['checked']} ערכים — ישנים: {res['counts']}")
    for s in res["stale"]:
        print(json.dumps(s, ensure_ascii=False))
    for u in res["unparsed"]:
        print("לא נקרא:", u, file=sys.stderr)
