# אחסון פרטי — Cloudflare Pages + Cloudflare Access (שלב 3)

הקוד מוכן: כל ריצה של `collect-data` וכל שינוי ב-`site/` או `content/` בונים את `dist/` ומעלים אותו ל-Cloudflare Pages.
כל עוד הסודות שלמטה לא הוגדרו, הפרסום מדלג (אזהרה בלבד) והאיסוף ממשיך לעבוד.

## מה צריך לעשות פעם אחת (בחשבון שלך, כ-10 דקות)

1. **חשבון Cloudflare** (חינם): https://dash.cloudflare.com/sign-up
2. **פרויקט Pages:** לא צריך ליצור ידנית — הפרסום הראשון יוצר פרויקט בשם `kie1` (כתובת: `https://kie1.pages.dev`).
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

## תזמון מדויק של איסוף הנתונים (cron/)
ריצות מתוזמנות של GitHub מתעכבות בשעות, ולכן Cloudflare Worker בשם `kie1-cron` מפעיל את `collect-data` בדיוק ב-23:05 (ב׳–ו׳) וב-08:35 (א׳–ו׳) שעון ישראל, כולל מעבר אוטומטי בין שעון חורף לקיץ. התזמון ב-collect-data.yml נשאר כגיבוי.

הגדרה חד-פעמית:
1. טוקן GitHub מסוג fine-grained: https://github.com/settings/personal-access-tokens/new — Repository access: Only select repositories → `hadare22-ui/kie1`; Permissions → Repository → **Actions: Read and write** (שום הרשאה אחרת). תוקף: עד שנה.
2. לשמור אותו כסוד במאגר בשם `GH_DISPATCH_TOKEN`: https://github.com/hadare22-ui/kie1/settings/secrets/actions/new
3. הטוקן הקיים של Cloudflare צריך גם הרשאת **Workers Scripts: Edit** (https://dash.cloudflare.com/profile/api-tokens → Edit על הטוקן).
4. מיזוג השינוי ל-main מפעיל את `deploy-cron`, שמפרסם את ה-Worker ושומר בו את הטוקן. בדיקה: Actions → deploy-cron ירוק, ובדשבורד Cloudflare → Workers → kie1-cron → Triggers מופיעים שני מועדים.
