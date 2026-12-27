"""בדיקת תחביר לכל הסקריפטים שבתוך site/index.html (node --check). שגיאת תחביר אחת משביתה את כל האתר."""
import pathlib, re, subprocess, sys, tempfile
html = (pathlib.Path(__file__).resolve().parent.parent / "site/index.html").read_text(encoding="utf-8")
blocks = [b for b in re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S) if b.strip()]  # 27.12: גם <script> עם מאפיינים (הסקריפט הראשי לא נבדק)
bad = 0
for i, b in enumerate(blocks):
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(b)
    r = subprocess.run(["node", "--check", f.name], capture_output=True, text=True)
    if r.returncode:
        bad += 1
        print(f"FAIL סקריפט {i + 1}:", r.stderr.strip()[:400])
print(f"JS SYNTAX {'FAIL ' + str(bad) if bad else 'OK'} ({len(blocks)} סקריפטים)")
sys.exit(1 if bad else 0)
