// kie1-cron — מפעיל את איסוף הנתונים (collect-data) בשעה מדויקת לפי שעון ישראל, ואת איסוף החדשות (news) 4 פעמים ביום (NEWS_HOURS).
// הסיבה: ריצות מתוזמנות של GitHub מתעכבות בשעות (נמדד 24–26.11.2026). ל-Cloudflare יש תזמון מדויק.
// ה-cron של Cloudflare הוא ב-UTC, לכן כל מועד מתוזמן פעמיים (שעון חורף וקיץ) והקוד בודק את השעה בישראל.

const SLOTS = [
  { hhmm: '23:30', days: [1, 2, 3, 4, 5], why: 'חצי שעה אחרי סגירת וול סטריט (הסגירה הסופית מתייצבת)' }, // ב'–ו' (שני–שישי לפי UTC של יום המסחר)
  { hhmm: '08:35', days: [0, 1, 2, 3, 4, 5], why: 'אחרי סגירת סיאול וטייפה' }, // א'–ו'
];

function israelNow(date) {
  const f = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Jerusalem', hour: '2-digit', minute: '2-digit', weekday: 'short', hour12: false,
  });
  const p = Object.fromEntries(f.formatToParts(date).map((x) => [x.type, x.value]));
  const wd = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].indexOf(p.weekday);
  return { hhmm: `${p.hour}:${p.minute}`, wd };
}

async function dispatch(env, reason, wf = 'collect-data.yml') {
  const r = await fetch(`https://api.github.com/repos/${env.REPO}/actions/workflows/${wf}/dispatches`, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${env.GH_TOKEN}`,
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28',
      'User-Agent': 'kie1-cron',
    },
    body: JSON.stringify({ ref: 'main' }),
  });
  const body = await r.text();
  LAST = { at: new Date().toISOString(), wf, reason, status: r.status, ok: r.ok, body: body.slice(0, 300) };
  if (!r.ok) throw new Error(`GitHub dispatch ${r.status}: ${body}`);
  console.log(wf, 'dispatched:', reason);
  return LAST;
}
const NEWS_HOURS = [10, 14, 18, 22]; // שעון ישראל
let LAST = null; // תוצאת ההפעלה האחרונה (בזיכרון של המופע; לאבחון בלבד)

export default {
  async scheduled(event, env) {
    // כל שעה (דקה 23): 10 החדשות החמות
    if (event.cron === '23 * * * *') {
      // 14.12.2026: כל 4 שעות — 10:23, 14:23, 18:23, 22:23 שעון ישראל (חיסכון בדקות GitHub Actions). איסוף הבוקר והערב מעדכנים גם את חדשות החברות.
      const h = Number(israelNow(new Date(event.scheduledTime)).hhmm.slice(0, 2));
      if (!NEWS_HOURS.includes(h)) { console.log('skip news hour', h); return; }
      await dispatch(env, 'hourly news', 'news.yml');
      return;
    }
    const now = israelNow(new Date(event.scheduledTime));
    const slot = SLOTS.find((s) => s.hhmm === now.hhmm && s.days.includes(now.wd));
    if (!slot) {
      console.log('skip (not this DST variant):', now.hhmm, now.wd);
      return;
    }
    await dispatch(env, `${slot.hhmm} ${slot.why}`);
  },
  // בדיקת חיים: GET מחזיר את השעה בישראל, המועדים ותוצאת ההפעלה האחרונה.
  // /test — מפעיל עכשיו את איסוף החדשות (פעולה לא מזיקה) ומחזיר את קוד התשובה של GitHub, כדי לראות שגיאות.
  async fetch(req, env) {
    const url = new URL(req.url);
    if (url.pathname === '/test') {
      let res;
      try { res = await dispatch(env, 'manual test', 'news.yml'); } catch (e) { res = { error: String(e) }; }
      res.token_present = Boolean(env.GH_TOKEN);
      return new Response(JSON.stringify(res, null, 1), { headers: { 'content-type': 'application/json; charset=utf-8' } });
    }
    const now = israelNow(new Date());
    return new Response(JSON.stringify({ ok: true, israel: now, slots: SLOTS, last: LAST }, null, 1), {
      headers: { 'content-type': 'application/json; charset=utf-8' },
    });
  },
};
