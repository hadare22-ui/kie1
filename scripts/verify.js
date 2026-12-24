// Usage: node scripts/verify.js <shell.html> <contentdir>   (contentdir has site/ companies/ stocks/ news/ il/ il-stocks/ *.json)
// Renders every route at 1300 and 390 against a mock db built from the files. Prints problems; last line "VERIFY OK" or "VERIFY FAIL n".
// זהה ל-claude/db-verify.js של האתר הנוכחי (מבוסס על window.claude מדומה), כך שאותה בדיקה רצה על המעטפת החדשה.
const {chromium}=require('playwright');const fs=require('fs');
const [shell,dir]=process.argv.slice(2);
const S={};for(const c of ['site','companies','stocks','news','il','il_stocks']){const p=dir+'/'+c.replace('_','-');S[c]=fs.existsSync(p)?fs.readdirSync(p).filter(f=>f.endsWith('.json')).map(f=>{let d=JSON.parse(fs.readFileSync(p+'/'+f,'utf8'));if(d&&d.data&&typeof d.data==='object'&&Object.keys(d).length<=4&&('version' in d))d=d.data;return {id:f.slice(0,-5),d};}):[];}
// פרק "מה יכול להזיז את המניה" מוצג רק כשיש זרז בחלון 30 הימים (שינוי יעד של בית השקעות או אירוע); בלי זרז הוא נעלם בכוונה ואין לדרוש אותו.
// הדוח הבא והאחרון מגיעים מנתונים שאין במעטפת המדומה, ולכן נבדקים כאן רק שינויי יעד ואירועים — כמו בקוד האתר.
const catExpected=(V,gen,site)=>{const ref=Date.parse(V.generated||gen||'')||Date.now(),dm=d=>{const m=/(\d+)\.(\d+)\.(\d+)/.exec(d||'');return m?Date.UTC(+m[3],+m[2]-1,+m[1]):NaN;};
 const notes=((V.ai||{}).notes||[]).filter(n=>n.target>0&&n.prev>0&&n.prev!==n.target&&dm(n.date)>=ref-30*864e5);
 const evs=(((site.find(x=>x.id==='events')||{d:{}}).d||{}).list||[]).filter(e=>(e.t||[]).some(x=>String(x).toUpperCase()===V.t)&&e.k!=='דוח'&&dm(e.d)>=ref-864e5); /* כמו באתר: רק אירוע שעוד לא עבר */
 return notes.length>0||evs.length>0;};
const meta=(S.site.find(x=>x.id==='meta')||{d:{}}).d;
// נתוני עמוד ישראל ועמודי המדדים (data/ ליד תיקיית התוכן; קובץ חסר — העמוד מציג "אין נתונים")
const DD=require('path').join(dir,'..','data'),DJ=f=>{try{return JSON.parse(fs.readFileSync(DD+'/'+f,'utf8'));}catch(e){return null;}};
const XD={IL_DATA:DJ('israel.json'),IDX_DATA:DJ('indices.json'),FX_DATA:DJ('fx.json'),IDX_PROF:DJ('index_profiles.json'),IDX_DRV:DJ('index_drivers.json'),IL_MACRO:DJ('israel_macro.json'),IL_HOT:DJ('hotnews_il.json'),IL_REV:DJ('israel_review.json'),CO_WEEK_IL:DJ('company_weekly_il.json'),CO_NEWS_IL:((DJ('company_news_il.json')||{}).tickers||{}),REG:DJ('regulation.json'),VAL:DJ('valuation.json'),VHIST:DJ('val_history.json'),INS:((DJ('insiders.json')||{}).tickers||{}),PFV:DJ('portfolio_overview.json'),REG_FIN:DJ('regional.json'),DEBT:DJ('debt.json'),ESUM:((DJ('earnings_summaries.json')||{}).items||{})};
// אותה שכבת מחירים שהאתר החי מניח מעל content/stocks (overlayStock ב-index.html): המחירים מ-data/stocks.json שנאסף בבדיקה.
// בלעדיה חברה חדשה בתיק (שעוד אין לה תמונת מחיר בתוכן) נעלמת מרשימת התיק רק בבדיקה, ולא באתר.
{const M=DJ('stocks.json'),okN=v=>typeof v==='number'&&isFinite(v);if(M&&M.tickers)for(const x of S.stocks){const m=M.tickers[x.id];if(!m)continue;const d=x.d;
 if(m.px&&okN(m.px.last)){const px=m.listed?{}:Object.assign({},d.px||{});for(const k of Object.keys(m.px))if(okN(m.px[k]))px[k]=m.px[k];if((m.listed?['last','d1']:['last','d1','w','m','ytd','y1']).every(k=>okN(px[k])))d.px=px;}
 if(m.w52&&okN(m.w52[0])&&okN(m.w52[1]))d.w52=m.w52;if(m.cd&&(m.cd.length>20||m.listed))d.cd=m.cd;if(m.pxDate)d.pxDate=String(m.pxDate).slice(0,5);}}
const html='<!doctype html><html><head><meta charset=utf8></head><body>'+fs.readFileSync(shell,'utf8')+'</body></html>';
fs.writeFileSync('/tmp/dbv.html',html);
(async()=>{const b=await chromium.launch();let bad=0;
 const routes=['home','sectors','companies','reports','glossary','brief','news','calendar','regulation','asia','europe','method','scenarios','bonds','present','portfolio'];
 ((S.site.find(x=>x.id==='sectors')||{d:{list:[]}}).d.list||[]).forEach(s=>routes.push('sector-'+s.id));
 (meta.portfolio||[]).forEach(t=>routes.push('co-'+t.toLowerCase()));
 ['TATECH','TADEF','ALLBOND'].forEach(k=>{if(((XD.IDX_DATA||{}).items||{})[k])routes.push('idx-'+k.toLowerCase());}); /* מדדים חדשים — רק אחרי שנאספו */
 routes.push('vc','vc-vcx','vc-rvi');
 routes.push('israel','il-eslt','il-lumi','il-azrg','il-tase','il-harl','il-teva','il-icl','idx-ta35','idx-tabanks','idx-tains','idx-spx','idx-ndx','idx-vix');
 for(const c of S.companies) if(!(meta.portfolio||[]).includes(c.id)) {console.log('NOTE company not in portfolio:',c.id);}
 for(const t of meta.portfolio||[]){ if(!S.companies.find(c=>c.id===t)){bad++;console.log('MISSING companies/'+t);} if(!S.stocks.find(c=>c.id===t)){bad++;console.log('MISSING stocks/'+t);} }
 for(const w of [1300,390]){const p=await b.newPage({viewport:{width:w,height:900}});const errs=[];p.on('pageerror',e=>errs.push(e.message));
  await p.route(/fonts\.(googleapis|gstatic)/,r=>r.abort());
  await p.addInitScript(S=>{const mk=c=>({limit:()=>({get:async()=>{const docs=(S[c]||[]).map(x=>({id:x.id,data:()=>JSON.parse(JSON.stringify(x.d))}));return {docs,size:docs.length};}})});window.claude={use:async n=>n==='db'?{collection:mk}:null};},S);
  await p.addInitScript(X=>{Object.assign(window,X);},XD);
  await p.goto('file:///tmp/dbv.html');await p.waitForTimeout(500);
  for(const r of routes){await p.evaluate(h=>{location.hash=h},r);await p.waitForFunction(()=>!/^טוען את נתוני/.test(document.getElementById('view').innerText.trim()),null,{timeout:15000}).catch(()=>{});await p.waitForTimeout(80);
   const o=await p.evaluate(()=>{const t=document.getElementById('view').innerText;return {len:t.length,bad:(t.match(/undefined|NaN|\bnull\b|\[object/g)||[]).slice(0,3),sw:document.documentElement.scrollWidth,err:/שגיאה בטעינת/.test(t)}});
   {const bb=await p.evaluate(()=>{const e=document.getElementById('backBtn');return e?{h:e.hidden||getComputedStyle(e).display==='none',l:e.getAttribute('aria-label')}:null});if(!bb||bb.l!=='חזרה'||bb.h!==(r==='home')){bad++;console.log('PROBLEM',w,r,'כפתור חזרה',JSON.stringify(bb));}}
   if(o.len<300||o.bad.length||o.err||(w===390&&o.sw>392)){bad++;console.log('PROBLEM',w,r,JSON.stringify(o));}
   // מניות ישראל עם ניתוח (content/il) — העמוד מציג את הניתוח המלא; התיק נשאר רק מניות התיק
   if(r.startsWith('il-')&&S.il.find(x=>x.id===r.slice(3).toUpperCase())){const ok=await p.evaluate(()=>!!document.querySelector('#c-deep details')&&!!document.querySelector('#c-verdict .verdict')&&!!document.querySelector('#il-ov .kpi'));if(!ok){bad++;console.log('PROBLEM',w,r,'IL analysis not rendered');}}
   if((r.startsWith('il-')||r.startsWith('co-'))&&XD.VAL&&XD.VAL.items&&XD.VAL.items[r.slice(3).toUpperCase()]){const ok=await p.evaluate(()=>!!document.querySelector('.vx'));if(!ok){bad++;console.log('PROBLEM',w,r,'הערכת שווי לא הוצגה');}}
   if((r.startsWith('il-')||r.startsWith('co-'))&&XD.VAL&&XD.VAL.items&&(XD.VAL.items[r.slice(3).toUpperCase()]||{}).score){const ok=await p.evaluate(()=>!!document.querySelector('.sc-card .sc-b')&&/אינו מהווה ייעוץ השקעות/.test(document.getElementById('view').innerText));if(!ok){bad++;console.log('PROBLEM',w,r,'כרטיס הציון או כתב הוויתור לא הוצגו');}}
   if((r==='il-eslt'||r==='co-nvda')&&XD.VAL&&XD.VAL.items&&XD.VAL.items[r.slice(3).toUpperCase()]){const needCat=catExpected(XD.VAL.items[r.slice(3).toUpperCase()],XD.VAL.generated,S.site);const o=await p.evaluate(nc=>{const t=document.getElementById('view').innerText;return ['בשורה התחתונה','איך חושב השווי ההוגן','שלושה תרחישים','מה אומרים בתי ההשקעות','למה אנחנו שונים מהאנליסטים','מחיר מול שווי הוגן','אינו מהווה ייעוץ השקעות'].concat(nc?['מה יכול להזיז את המניה']:[]).filter(x=>t.indexOf(x)<0).concat(/מחיר סגירה \d\d\.\d\d/.test(t)?[]:['מחיר סגירה עם תאריך']);},needCat);if(o.length){bad++;console.log('PROBLEM',w,r,'חסרים בפרק הערכת השווי:',o.join(' | '));}}
   if(r==='co-nvda'&&XD.VAL&&XD.VAL.items&&XD.VAL.items.NVDA){const bad2=await p.evaluate(()=>{const t=document.getElementById('view').innerText;const o=[];if(/היעד הממוצע[^—\n]*סגירת \d\d\.\d\d/.test(t))o.push('מחיר ישן בניתוח הבתים');if(/קונצנזוס כלל האנליסטים/.test(t))o.push('מודל אנליסטים כפול');if(/\d%\u200E?-\d+%/.test(t))o.push('טווח אחוזים ללא כיוון');return o;});if(bad2.length){bad++;console.log('PROBLEM',w,r,bad2.join(' | '));}}
   if(r==='co-onds'&&XD.VAL&&XD.VAL.items&&XD.VAL.items.ONDS){const W2=XD.VAL.items.ONDS;const wide=W2.fair/W2.price>2||W2.fair/W2.price<0.5;if(wide){const ok=await p.evaluate(()=>{const t=document.getElementById('view').innerText;return /ביטחון בהערכה/.test(t)&&!/«אטרקטיבית»/.test(t);});if(!ok){bad++;console.log('PROBLEM',w,r,'שווי רחוק מהמחיר: לא הוצג כטווח בביטחון נמוך');}}}
   if(r==='israel'){const need=['il-deep'].concat(((XD.IDX_DATA||{}).items||{}).TATECH?['il-sect']:[],XD.IL_MACRO?['il-debt']:[]);const miss=await p.evaluate(ids=>ids.filter(id=>!document.getElementById(id)),need);if(miss.length){bad++;console.log('PROBLEM',w,'עמוד ישראל — חסרים פרקים',miss.join(','));}}
   if(r==='israel'&&XD.IL_REV&&(XD.IL_REV.sections||[]).length){const n=await p.evaluate(()=>{const e=document.getElementById('il-rev');return e?e.querySelectorAll('.panel').length:-1;});if(n!==XD.IL_REV.sections.length){bad++;console.log('PROBLEM',w,'סקירת ישראל לא הוצגה',n);}}
   if((r==='asia'||r==='europe')&&XD.REG_FIN&&XD.REG_FIN.countries){const R=((S.site.find(x=>x.id==='regions')||{d:{}}).d)[r]||{countries:[]};const exp=R.countries.filter(c=>(XD.REG_FIN.countries[c.id]||[]).length).length;const got=await p.evaluate(()=>[...document.querySelectorAll('#view h3')].filter(h=>h.textContent==='חברות מובילות: בנקים וביטוח').length);if(exp&&got!==exp){bad++;console.log('PROBLEM',w,r,'חברות מובילות: ציפיתי ל',exp,'קיבלתי',got);}}
   if(r==='regulation'&&XD.REG&&XD.REG.markets){const n=await p.evaluate(()=>document.querySelectorAll('.reg-ul li').length+(document.querySelectorAll('#view table tbody tr').length));const exp=(XD.REG.markets.us||[]).filter(x=>x.state==='ok').length;if(exp&&n<1){bad++;console.log('PROBLEM',w,'regulation: no items rendered');}}
   if(r.startsWith('co-')&&XD.REG&&XD.REG.by_ticker){const T=r.slice(3).toUpperCase();const okIds=new Set(Object.values(XD.REG.markets).flat().filter(x=>x.state==='ok').map(x=>x.id));const has=(XD.REG.by_ticker[T]||[]).some(id=>okIds.has(id));const got=await p.evaluate(()=>!!document.getElementById('c-reg'));if(has!==got){bad++;console.log('PROBLEM',w,r,'regulation section expected',has,'got',got);}}
   if(r==='bonds'&&XD.DEBT&&XD.DEBT.tickers){const miss=await p.evaluate(T=>{const rows=[...document.querySelectorAll('#b-debt tbody tr')].map(x=>x.innerText);return T.filter(t=>!rows.some(x=>x.indexOf(t)>=0));},Object.keys(XD.DEBT.tickers));if(miss.length){bad++;console.log('PROBLEM',w,r,'חברות חסרות בטבלת החוב',miss);}}
   if(r==='portfolio'&&XD.PFV){const ok=await p.evaluate(()=>document.querySelectorAll('#view .pf-r').length>0&&/משקל שווה|משקלים/.test(document.getElementById('view').innerText));if(!ok){bad++;console.log('PROBLEM',w,'מבט על התיק לא הוצג');}}
   if(r.startsWith('co-')&&Object.keys(XD.ESUM).length){const T=r.slice(3).toUpperCase();const got=await p.evaluate(()=>!!document.querySelector('#view .esum li'));const exp=Object.values(XD.ESUM).some(e=>e.t===T&&(e.bullets||[]).length);if(exp!==got){bad++;console.log('PROBLEM',w,r,'סיכום הדוח: ציפייה לא תואמת',got);}}
   if(r.startsWith('co-')&&XD.INS){const T=r.slice(3).toUpperCase();const got=await p.evaluate(()=>!!document.querySelector('#c-ins .ins-t'));const I_=XD.INS[T]||{},yr=(I_.hist||[]).filter(x=>(x.k==='buy'||x.k==='sell')&&(Date.now()-Date.parse(x.d))<365*864e5).length>=2;if(!!((I_.rows&&I_.rows.length)||yr)!==got){bad++;console.log('PROBLEM',w,r,'בעלי עניין: ציפייה לא תואמת',got);}}
   if(r==='companies'){const n=await p.evaluate(()=>{const P=window.PORTFOLIO_LIST||[];return {pf:P.length,il:P.filter(t=>(window.IL_CO||{})[t]&&!(window.META.portfolio||[]).includes(t)).length};});if(n.pf!==(meta.portfolio||[]).length||n.il){bad++;console.log('PROBLEM portfolio list',JSON.stringify(n));}}
  }
  if(errs.length){bad++;console.log('JS ERRORS',w,errs.slice(0,5));}await p.close();}
 /* שלב האתר החיצוני (VERIFY_DIST=dist): dist/ מוגש משרת מקומי; כל עמוד נפתח כקישור ישיר ואחריו ניווט פנימי, וממתינים לנתונים הנטענים בכניסה לעמוד */
 if(process.env.VERIFY_DIST){const http=require('http'),path=require('path'),root=path.resolve(process.env.VERIFY_DIST),T={'.html':'text/html; charset=utf-8','.json':'application/json','.js':'text/javascript','.png':'image/png','.webmanifest':'application/manifest+json'};
  const srv=http.createServer((q,res)=>{let u=decodeURIComponent(q.url.split('?')[0]);if(u.endsWith('/'))u+='index.html';const f=path.join(root,u);if(!f.startsWith(root)||!fs.existsSync(f)||fs.statSync(f).isDirectory()){res.writeHead(404);return res.end();}res.writeHead(200,{'content-type':T[path.extname(f)]||'application/octet-stream'});res.end(fs.readFileSync(f));}).listen(0);
  const base='http://localhost:'+srv.address().port,loaded=t=>t.length>300&&!/^טוען את נתוני/.test(t.trim());
  for(const w of [1300,390]){const errs=[];
   for(const r of routes){const p=await b.newPage({viewport:{width:w,height:900}});p.on('pageerror',e=>errs.push(r+' '+e.message));await p.route(/fonts\.(googleapis|gstatic)/,x=>x.abort());
    await p.goto(base+'/#'+r);await p.waitForFunction(()=>{const t=document.getElementById('view').innerText;return t.length>300&&!/^טוען את נתוני/.test(t.trim());},null,{timeout:20000}).catch(()=>{});
    const o=await p.evaluate(()=>{const t=document.getElementById('view').innerText;return {len:t.length,bad:(t.match(/undefined|NaN|\bnull\b|\[object/g)||[]).slice(0,3),err:/שגיאה בטעינת/.test(t),load:/^טוען את נתוני/.test(t.trim())};});
    if(o.len<300||o.bad.length||o.err||o.load){bad++;console.log('PROBLEM external',w,r,JSON.stringify(o));}await p.close();}
   /* ניווט פנימי רצוף מדף הבית — הקבוצות נטענות בכניסה הראשונה לכל עמוד */
   const p=await b.newPage({viewport:{width:w,height:900}});p.on('pageerror',e=>errs.push('nav '+e.message));await p.route(/fonts\.(googleapis|gstatic)/,x=>x.abort());await p.goto(base+'/#home');await p.waitForFunction(()=>window.META&&document.getElementById('view').innerText.length>300);
   for(const r of routes){await p.evaluate(h=>{location.hash=h},r);await p.waitForFunction(()=>!/^טוען את נתוני/.test(document.getElementById('view').innerText.trim()),null,{timeout:15000}).catch(()=>{});await p.waitForTimeout(60);
    const t=await p.evaluate(()=>document.getElementById('view').innerText);if(!loaded(t)||/undefined|NaN|\[object/.test(t)){bad++;console.log('PROBLEM external nav',w,r,t.length);}}
   await p.close();if(errs.length){bad++;console.log('JS ERRORS external',w,errs.slice(0,5));}}
  srv.close();}
 await b.close();console.log(bad?'VERIFY FAIL '+bad:'VERIFY OK');})();
