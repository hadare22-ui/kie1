// הסגירה הקודמת בשכבה החיה: כשיאהו נותנת סגירה ישנה (22.12.2026: ת״א 35 מול 18.12 במקום 21.12) — השינוי מחושב מול הסגירה הנכונה שנאספה.
// בלי רשת ובלי דפדפן: מחלץ את fixPrev/fixLivePrev מ-site/index.html. שימוש: node tests/live_prev_test.js → "LIVE PREV OK" או "LIVE PREV FAIL n"
const fs = require('fs'), path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'site', 'index.html'), 'utf8');
const i = html.indexOf('  function dkey(s)'), j = html.indexOf('  window.LIVE_FIX = fixPrev;');
if (i < 0 || j < i) { console.log('LIVE PREV FAIL 1 (הפונקציות לא נמצאו)'); process.exit(1); }
const window = {};
const { fixLivePrev } = new Function('window', html.slice(i, j) + '; return { fixPrev, fixLivePrev };')(window);
let bad = 0;
const eq = (name, got, exp) => { if (got !== exp) { bad++; console.log('PROBLEM', name, 'got', got, 'expected', exp); } };
const t = Date.UTC(2026, 11, 22, 15, 20) / 1000;
const ta35 = { symbol: 'TA35.TA', date: '22.12.2026', prevDate: '21.12.2026', spark: [4100, 4221.94, 4255.37, 4259.45, 4231.96, 4209.4] };
window.IDX_DATA = { items: { TA35: ta35 } };
let d = { indices: [{ s: 'TA35.TA', last: 4200, prev: 4259.45, chg: -1.4, t }] }; fixLivePrev(d);
eq('stale prev replaced', d.indices[0].prev, 4231.96); eq('stale chg', d.indices[0].chg, -0.76);
d = { indices: [{ s: 'TA35.TA', last: 4200, prev: 4231.96, chg: -0.76, t }] }; fixLivePrev(d);
eq('correct prev kept', d.indices[0].chg, -0.76);
d = { indices: [{ s: 'TA35.TA', last: 4200, prev: 4180, chg: 0.48, t }] }; fixLivePrev(d);
eq('unknown prev kept', d.indices[0].prev, 4180);
window.IDX_DATA = { items: { TA35: { symbol: 'TA35.TA', date: '18.12.2026', prevDate: '17.12.2026', spark: [4100, 4221.94, 4255.37, 4259.45] } } };
d = { indices: [{ s: 'TA35.TA', last: 4200, prev: 4231.96, chg: -0.76, t }] }; fixLivePrev(d);
eq('old collected data changes nothing', d.indices[0].prev, 4231.96);
window.IDX_DATA = { items: {} };
window.IL_DATA = { tickers: { LUMI: { pxDate: '21.12.2026', cd: [['17.12', 0, 0, 0, 74.5, 1], ['18.12', 0, 0, 0, 72.95, 1], ['21.12', 0, 0, 0, 72.61, 1]] } } };
d = { il: { LUMI: { last: 73.8, prev: 72.95, chg: 1.17, t } } }; fixLivePrev(d);
eq('israel stock stale prev', d.il.LUMI.chg, 1.64);
d = { il: { LUMI: { last: 73.8, prev: 72.61, chg: 1.64, t } } }; fixLivePrev(d);
eq('israel stock correct prev', d.il.LUMI.prev, 72.61);
console.log(bad ? 'LIVE PREV FAIL ' + bad : 'LIVE PREV OK');
process.exit(bad ? 1 : 0);
