// יוצר את site/og.png (1200×630) — תמונת השיתוף הקבועה. הרצה חד-פעמית: CHROME=<נתיב> node scripts/make_og.js
const { chromium } = require('playwright'), path = require('path');
const html = `<body style="margin:0;width:1200px;height:630px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:18px;background:linear-gradient(135deg,#101A2B,#1F2E4C);color:#F0F4FB;font-family:'IBM Plex Sans Hebrew',Arial,sans-serif;direction:rtl">
<div style="font:700 190px/1 monospace;color:#3FE0FF;letter-spacing:6px;direction:ltr">F4U</div>
<div style="font:600 54px/1.2 sans-serif">Finance for You</div>
<div style="font:500 38px/1.3 sans-serif;color:#A8B6CB">ניתוחי מניות · שווי הוגן · דירוג</div></body>`;
(async () => {
  const b = await chromium.launch(process.env.CHROME ? { executablePath: process.env.CHROME } : {});
  const p = await b.newPage({ viewport: { width: 1200, height: 630 } });
  await p.setContent(html); await p.screenshot({ path: path.join(__dirname, '../site/og.png') }); await b.close();
})();
