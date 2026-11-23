# אחסון פרטי — Cloudflare Pages + Cloudflare Access (שלב 3)

הקוד מוכן: כל ריצה של `collect-data` וכל שינוי ב-`site/` או `content/` בונים את `dist/` ומעלים אותו ל-Cloudflare Pages.
כל עוד הסודות שלמטה לא הוגדרו, הפרסום מדלג (אזהרה בלבד) והאיסוף ממשיך לעבוד.

## מה צריך לעשות פעם אחת (בחשבון שלך, כ-10 דקות)

1. **חשבון Cloudflare** (חינם): https://dash.cloudflare.com/sign-up
2. **פרויקט Pages:** Workers & Pages → Create → Pages → *Upload assets* (Direct Upload). שם הפרויקט: `kie1`.
   מעלים פעם אחת תיקייה כלשהי (גם קובץ index.html ריק). מכאן והלאה GitHub Actions מעלה לבד.
   הכתובת תהיה `https://kie1.pages.dev`.
3. **מפתח API:** My Profile → API Tokens → Create Token → *Custom token* → הרשאה אחת:
   `Account` · `Cloudflare Pages` · `Edit`. מעתיקים את המפתח.
4. **Account ID:** מופיע בצד ימין בדף הבית של החשבון (Workers & Pages → Account details).
5. **סודות במאגר:** GitHub → hadare22-ui/kie1 → Settings → Secrets and variables → Actions → New repository secret:
   - `CLOUDFLARE_API_TOKEN` — המפתח מסעיף 3
   - `CLOUDFLARE_ACCOUNT_ID` — מסעיף 4
   - (רשות) ב-Variables: `CF_PAGES_PROJECT` אם בחרת שם אחר מ-`kie1`.
6. **הגבלת צופים (Cloudflare Access):** Zero Trust → Access → Applications → Add → *Self-hosted*:
   - Domain: `kie1.pages.dev` (וגם `*.kie1.pages.dev` לתצוגות מקדימות)
   - Policy: Allow → Include → *Emails* → כתובות המייל של מי שמורשה לצפות.
   - שיטת כניסה: קוד חד-פעמי למייל (ברירת מחדל, חינם עד 50 משתמשים).
7. **בדיקה:** GitHub → Actions → `deploy` → *Run workflow*. אחרי שזה ירוק — לפתוח את `https://kie1.pages.dev`
   (אמור לבקש קוד במייל) ולוודא שהאתר נטען.

## אלטרנטיבה
GitHub Pages: חינם רק למאגר ציבורי (במאגר פרטי דורש תוכנית בתשלום), ואין בו הגבלת צופים. לא מומלץ לאתר הזה.
