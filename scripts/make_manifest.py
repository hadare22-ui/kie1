#!/usr/bin/env python3
"""יוצר content/manifest.json: רשימת המסמכים בכל אוסף (site, companies, stocks, news, il, il_stocks).
il / il_stocks — ניתוחי מניות ישראל (content/il, content/il-stocks); נפרדים מהתיק ולא נכנסים לרשימות שלו.
המעטפת טוענת את התוכן לפי הרשימה הזו. להרצה אחרי כל שינוי ב-content/.
שימוש: python3 scripts/make_manifest.py [תיקיית content]"""
import json
import pathlib
import sys

root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "content")
manifest = {}
for coll in ("site", "companies", "stocks", "news", "il", "il_stocks"):
    d = root / coll.replace("_", "-")
    ids = sorted(p.stem for p in d.glob("*.json")) if d.is_dir() else []
    shown = []
    for i in ids:  # כל קובץ חייב להיות JSON תקין
        doc = json.loads((d / f"{i}.json").read_text(encoding="utf-8"))
        if not (coll == "news" and isinstance(doc, dict) and doc.get("hide")):  # ידיעה שהוסתרה (קישור מת) — הקובץ נשמר, לא נטען באתר
            shown.append(i)
    ids = shown
    manifest[coll] = ids
(root / "manifest.json").write_text(
    json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8"
)
print({k: len(v) for k, v in manifest.items()})
