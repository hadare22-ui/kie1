// kie1-cron — מפעיל את איסוף הנתונים (collect-data) בשעה מדויקת לפי שעון ישראל, ואת איסוף החדשות (news) כל שעה.
// הסיבה: ריצות מתוזמנות של GitHub מתעכבות בשעות (נמדד 24–26.11.2026). ל-Cloudflare יש תזמון מדויק.
// ה-cron של Cloudflare הוא ב-UTC, לכן כל מועד מתוזמן פעמיים (שעון חורף וקיץ) והקוד בודק את השעה בישראל.

const SLOTS = [
  { hhmm: '23:05', days: [1, 2, 3, 4, 5], why: 'אחרי סגירת וול סטריט' }, // ב'–ו' (שני–שישי לפי UTC של יום המסחר)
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
  if (!r.ok) throw new Error(`GitHub dispatch ${r.status}: ${await r.text()}`);
  console.log(wf, 'dispatched:', reason);
}

export default {
  async scheduled(event, env) {
    // כל שעה (דקה 23): 10 החדשות החמות
    if (event.cron === '23 * * * *') {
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
  // בדיקת חיים: GET מחזיר את השעה בישראל ואת המועדים
  async fetch() {
    const now = israelNow(new Date());
    return new Response(JSON.stringify({ ok: true, israel: now, slots: SLOTS }, null, 1), {
      headers: { 'content-type': 'application/json; charset=utf-8' },
    });
  },
};
