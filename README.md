# kie1
Hadar's online financial platform

## מבנה (תוכנית: claude/plan-external-site.md בפרויקט "תיק מניות 1")
- `content/` — הטקסטים והניתוח (נכתבים ע"י Claude). אותו מבנה כמו מאגר הנתונים של האתר הנוכחי: `site/`, `companies/`, `stocks/`, `news/`, מסמך JSON לכל id, ו-`manifest.json` שנוצר ע"י `scripts/make_manifest.py`.
- `data/` — מספרים שנאספים אוטומטית בקוד, בלי טוקנים (מחירים, נרות, מדדים, תשואות, מט"ח). שלב 2.
- `site/index.html` — המעטפת (גרסה 41 של האתר הנוכחי), מותאמת לטעון את `content/` מקבצים כשאין `window.claude`.
- `scripts/` — `make_manifest.py` (רשימת מסמכים), `verify.js` (בדיקת רינדור של כל העמודים, רוחב 1300 ו-390; חייב לצאת `VERIFY OK`).

## מצב
האתר הנוכחי (ארטיפקט) והמשימות המתוזמנות ממשיכים לרוץ כרגיל. המאגר הזה נבנה במקביל, ויוחלף רק אחרי שבוע השוואה.
