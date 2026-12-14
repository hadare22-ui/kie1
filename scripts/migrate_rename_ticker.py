#!/usr/bin/env python3
"""מיגרציה חד-פעמית: שינוי מפתח מניה בתיק (ברירת מחדל 000660 → SKHY) בכל config/content/data.
שימוש: python3 scripts/migrate_rename_ticker.py [old new]. אידמפוטנטי; שומר על כל הנקודות ההיסטוריות (שינוי מפתחות וטקסט בלבד, בלי למחוק/לצמצם)."""
import json, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIRS = ("config", "content", "data")


def rules(old, new):
    o = re.escape(old)
    low = new.lower()
    return [
        (re.compile(r"המניה הקוריאנית " + o), "המניה הנסחרת בקוריאה"),
        (re.compile(r'"' + o + r'\.KS"'), '"%s"' % new),
        (re.compile(r'"' + o + r'"'), '"%s"' % new),            # מפתחות, ערכים מדויקים ואיברי רשימה
        (re.compile(r'"' + o + r"\|"), '"%s|' % new),           # מפתחות house_track
        (re.compile(r"#co-" + o), "#co-" + low),
        (re.compile(r"(?<=:)" + o + r"(?=:)"), new),            # מפתחות התראות move:XXX:date
        (re.compile(r"\{\{([pd]):" + o + r"\}\}"), r"{{\1:%s}}" % new),
        (re.compile(r"(?:(?<![\w/.:\-])|(?<=[\u05d0-\u05ea]-))" + o + r"(?![\w/.\-])"), new),  # טקסט חופשי; לא נוגע בכתובות מקור/סימולי בורסה זרים
    ]


def no_dupes(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError("duplicate key " + k)
        d[k] = v
    return d


def leaves(o):
    if isinstance(o, dict):
        return sum(leaves(v) for v in o.values())
    if isinstance(o, list):
        return sum(leaves(v) for v in o)
    return 1


def run(old, new, root=ROOT):
    rs, changed, renamed = rules(old, new), [], []
    for d in DIRS:
        for dp, _, fs in os.walk(os.path.join(root, d)):
            for fn in sorted(fs):
                p = os.path.join(dp, fn)
                if fn == old + ".json":  # קובצי תוכן לפי מניה
                    q = os.path.join(dp, new + ".json")
                    if not os.path.exists(q):
                        os.rename(p, q); renamed.append(q); p = q
                if not fn.endswith(".json") and not p.endswith(".json"):
                    continue
                s = open(p, encoding="utf-8").read()
                if old not in s:
                    continue
                t = s
                for rx, rep in rs:
                    t = rx.sub(rep, t)
                if t != s:
                    a = json.loads(s)
                    b = json.loads(t, object_pairs_hook=no_dupes)  # מוודא JSON תקין וללא התנגשות מפתחות
                    if leaves(a) != leaves(b):
                        raise ValueError("leaf count changed: " + p)
                    open(p, "w", encoding="utf-8").write(t)
                    changed.append(p)
    return changed, renamed


if __name__ == "__main__":
    old, new = (sys.argv[1], sys.argv[2]) if len(sys.argv) > 2 else ("000660", "SKHY")
    c, r = run(old, new)
    print("renamed files:", len(r), "| changed files:", len(c))
