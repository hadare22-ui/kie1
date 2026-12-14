#!/usr/bin/env python3
"""אורז כל אוסף ב-content/ לקובץ אחד (dist/content/<אוסף>.bundle.json) — בקשה אחת במקום מאות.
נבנה בזמן הבנייה בלבד לתוך dist/; קבצי המקור לא משתנים. הדפדפן חוזר לקבצים הבודדים אם החבילה חסרה."""
import json
import sys
from pathlib import Path

COLLECTIONS = ["site", "companies", "stocks", "news", "il", "il_stocks"]


def build_bundles(content_dir, out_dir):
    content_dir, out_dir = Path(content_dir), Path(out_dir)
    man = json.loads((content_dir / "manifest.json").read_text(encoding="utf-8"))
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for c in COLLECTIONS:
        folder = c.replace("_", "-")
        bundle = {}
        for i in man.get(c, []):
            p = content_dir / folder / (i + ".json")
            bundle[i] = json.loads(p.read_text(encoding="utf-8"))
        dest = out_dir / (folder + ".bundle.json")
        dest.write_text(json.dumps(bundle, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        written.append(dest)
    return written


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    d = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "dist"
    print("חבילות:", len(build_bundles(d / "content", d / "content")))
