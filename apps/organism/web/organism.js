'use strict';
// «Організм» у панелі Хати: дані з браслета, які шле Android-апка «Організм».
// Окремий модуль (apps/organism/); панель лише вантажить цей файл і кличе organismPage().
// Користується будівельними блоками панелі (api, win, prompt, esc, toast, $, $$) з core/web/hata.js.

const ORG = {n: +(localStorage.getItem('hata_orgn') || 30), st: null, days: null, key: null};
const ORG_NAMES = {sleep: 'сон', steps: 'кроки', distance: 'дистанція', kcal: 'калорії', hr: 'пульс', rhr: 'пульс спокою',
  spo2: 'SpO₂', hrv: 'HRV', exercise: 'тренування'};
const ORG_APPS = {'com.xiaomi.wearable': 'Mi Fitness', 'com.mi.health': 'Mi Fitness'};
const orgApp = x => ORG_APPS[x] || (x.startsWith('com.android.healthconnect.phone') ? 'сам телефон' : x);

(function orgStyle() {
  if (document.getElementById('orgCss')) return;
  const s = document.createElement('style');
  s.id = 'orgCss';
  s.textContent = `
.otable{width:100%;border-collapse:collapse;font-size:13px}
.otable th{color:var(--yel);font-weight:600;text-align:left;padding:4px 10px 6px 0;white-space:nowrap}
.otable td{padding:5px 10px 5px 0;border-top:1px solid var(--off);vertical-align:top;white-space:nowrap}
.otable td.dim,.otable .dim{color:var(--dim)}
.otable .short{color:var(--yel)}
.otable tr.today td:first-child{color:var(--acc)}
.oscroll{overflow-x:auto}
.ostages{display:flex;height:6px;width:110px;border-radius:2px;overflow:hidden;margin-top:4px;background:var(--off)}
.ostages i{display:block;height:100%}
.ostages .d{background:var(--acc)}.ostages .l{background:var(--wall)}.ostages .r{background:var(--vio)}.ostages .a{background:var(--yel)}
.opair{display:inline-flex;text-decoration:none}`;
  document.head.appendChild(s);
})();

const ohm = m => m == null ? '—' : `${Math.floor(m / 60)}:${String(Math.round(m % 60)).padStart(2, '0')}`;
const onum = n => n == null ? '—' : Math.round(n).toLocaleString('uk-UA');
const oago = ts => {
  const s = Date.now() / 1000 - ts;
  if (s < 90) return 'щойно';
  if (s < 3600) return `${Math.round(s / 60)} хв тому`;
  const d = new Date(ts * 1000), t = d.toLocaleTimeString('uk-UA', {hour: '2-digit', minute: '2-digit'});
  if (s < 86400 && d.getDate() === new Date().getDate()) return `сьогодні о ${t}`;
  return `${d.toLocaleDateString('uk-UA', {day: 'numeric', month: 'short'})} о ${t}`;
};

async function organismPage() {
  stopPanel(); fromPanel = false;
  if (!$('.top nav a[data-org]')) { bar.hidden = false; if (LAST) panelTop(LAST); }
  $$('.top nav a').forEach(x => x.classList.toggle('on', x.dataset.k === '6'));
  app.innerHTML = `<div class="wrap wide">${prompt('~/організм', 'health --days ' + ORG.n)}<div id="oBody"><p class="note"><span class="spin"></span></p></div></div>`;
  window.scrollTo(0, 0);
  await orgLoad();
}

async function orgLoad() {
  const [st, ds, key] = await Promise.all([api('/api/organism/status'), api('/api/organism/days?n=' + ORG.n),
    ORG.key ? null : api('/api/organism/key')]);
  if (!$('#oBody')) return;
  if (st.ok === false || ds.ok === false) { $('#oBody').innerHTML = win('помилка', `<p class="err">${esc(st.error || ds.error)}</p>`, {c: 'red'}); return; }
  ORG.st = st; ORG.days = ds; if (key) ORG.key = key;
  orgDraw();
}

function orgDraw() {
  const st = ORG.st, empty = !st.last;
  const pair = win('підключити телефон', orgPairHTML(), {c: empty ? 'yel' : 'dim', id: 'opair'});
  if (empty) {
    $('#oBody').innerHTML = `<div class="cols">${win('організм', `<p class="lead" style="margin-bottom:10px">Тут будуть сон, пульс, кроки й тренування з браслета: апка «Організм» на телефоні бере їх із Health Connect і щодня надсилає сюди.</p>
      <p class="note">Телефон ще нічого не надсилав. Відкрий цю сторінку на телефоні й натисни «Підключити» — апка сама запам’ятає адресу й ключ і надішле історію.</p>`, {n: '⁶'})}${pair}</div>`;
    orgBind(); return;
  }
  const l = st.last, s = ORG.days.summary;
  const counts = Object.entries(st.counts).map(([k, n]) => `${ORG_NAMES[k] || k} ${onum(n)}`).join(' · ');
  const phone = `<dl class="kv"><dt>надсилав</dt><dd>${esc(oago(l.ts))}${st.syncs_24h > 1 ? ` · за добу ${st.syncs_24h} рази` : ''}</dd>
    <dt>апка</dt><dd>Організм ${esc(l.app)} · ${esc(l.device)}</dd>
    <dt>дані</dt><dd>${esc(st.first || '—')} … ${esc(st.latest || '—')}</dd>
    <dt>джерела</dt><dd>${esc(st.sources.map(orgApp).join(', ') || '—')}</dd>
    <dt>записів</dt><dd class="dim">${esc(counts)}</dd></dl>`;
  const bed = s.bedtime ? `${s.bedtime.avg} · розкид ${ohm(s.bedtime.spread_min)}` : '—';
  const avg = `<div class="hchips" style="margin-bottom:12px">${[7, 30, 90].map(n => `<button class="chip${ORG.n === n ? ' on' : ''}" data-on="${n}">${n} днів</button>`).join('')}</div>
    <dl class="kv"><dt>сон</dt><dd>${s.sleep_min == null ? '—' : `${ohm(s.sleep_min)} · ночей ${s.nights}, коротших за 7 год: ${s.short_nights}`}</dd>
    <dt>відбій</dt><dd>${bed}</dd>
    <dt>кроки</dt><dd>${s.steps == null ? '—' : `${onum(s.steps)} на день · днів ${s.step_days}`}</dd>
    <dt>пульс спокою</dt><dd>${s.rhr == null ? '—' : Math.round(s.rhr) + ' уд/хв'}</dd>
    ${s.spo2 != null ? `<dt>SpO₂</dt><dd>${s.spo2} %</dd>` : ''}${s.hrv != null ? `<dt>HRV</dt><dd>${Math.round(s.hrv)} мс</dd>` : ''}
    <dt>тренування</dt><dd>${s.workouts} · ${ohm(s.workout_min)}</dd></dl>`;
  $('#oBody').innerHTML = `<div class="cols">${win('середнє за ' + ORG.n + ' днів', avg, {n: '⁶', id: 'oavg'})}${win('телефон', phone, {c: 'dim'})}</div>
    ${win('по добах', `<div class="oscroll">${orgTable(ORG.days.days.filter(d => !st.first || d.date >= st.first))}</div>`, {id: 'odays'})}
    <div class="cols">${win('експорт', orgExportHTML(), {c: 'acc', id: 'oexp'})}${pair}</div>`;
  orgBind();
}

function orgTable(ds) {
  const today = new Date().toLocaleDateString('sv');
  const day = d => new Date(d + 'T12:00').toLocaleDateString('uk-UA', {weekday: 'short', day: 'numeric', month: 'short'});
  const stages = d => {
    const t = (d.deep_min || 0) + (d.light_min || 0) + (d.rem_min || 0) + (d.awake_min || 0);
    if (!t) return '';
    const w = m => `style="width:${(m || 0) / t * 100}%"`;
    return `<span class="ostages" title="глибокий ${ohm(d.deep_min)} · легкий ${ohm(d.light_min)} · REM ${ohm(d.rem_min)} · пробудження ${ohm(d.awake_min)}"><i class="d" ${w(d.deep_min)}></i><i class="l" ${w(d.light_min)}></i><i class="r" ${w(d.rem_min)}></i><i class="a" ${w(d.awake_min)}></i></span>`;
  };
  const rows = ds.map(d => {
    const none = d.sleep_min == null && !d.steps && d.hr_avg == null;
    if (none) return `<tr${d.date === today ? ' class="today"' : ''}><td>${day(d.date)}</td><td class="dim" colspan="6">немає даних</td></tr>`;
    return `<tr${d.date === today ? ' class="today"' : ''}><td>${day(d.date)}</td>
      <td class="${d.sleep_min != null && d.sleep_min < 420 ? 'short' : ''}">${ohm(d.sleep_min)}${stages(d)}</td>
      <td class="dim">${d.bedtime ? `${d.bedtime}–${d.wakeup}` : '—'}</td>
      <td>${d.steps ? onum(d.steps) : '—'}${d.distance_km ? `<span class="dim"> · ${String(d.distance_km).replace('.', ',')} км</span>` : ''}</td>
      <td>${d.rhr != null ? d.rhr : '—'}<span class="dim">${d.hr_avg != null ? ` · ${d.hr_avg} (${d.hr_min}–${d.hr_max})` : ''}</span></td>
      <td>${d.spo2 != null ? Math.round(d.spo2) + ' %' : '—'}</td>
      <td>${d.workouts ? `${d.workouts} · ${ohm(d.workout_min)}` : '—'}</td></tr>`;
  }).join('');
  return `<table class="otable"><thead><tr><th>доба</th><th>сон</th><th>відбій–підйом</th><th>кроки</th><th>пульс: спокій · сер.</th><th>SpO₂</th><th>тренування</th></tr></thead><tbody>${rows}</tbody></table>`;
}

ORG.exn = 90;
function orgExportHTML() {
  return `<p class="note" style="margin:0 0 12px">Статистика по добах зберігається на Хаті (organism.db). Вивантаж її текстом і встав у чат Claude для аналізу — або таблицею для Excel.</p>
    <div class="hchips" style="margin-bottom:12px">${[[30, '30 днів'], [90, '90 днів'], [3650, 'усе']].map(([n, l]) => `<button class="chip${ORG.exn === n ? ' on' : ''}" data-exn="${n}">${l}</button>`).join('')}</div>
    <div class="acts" style="margin:0"><button class="btn primary" id="oclaude">Скопіювати для Claude</button>
    <a class="btn" href="/api/organism/export?fmt=md&n=${ORG.exn}">.md</a><a class="btn" href="/api/organism/export?fmt=csv&n=${ORG.exn}">CSV</a><a class="btn" href="/api/organism/export?fmt=json&n=${ORG.exn}">JSON</a></div>`;
}

function orgPairHTML() {
  const k = ORG.key || {};
  const link = `organism://pair?url=${encodeURIComponent(k.url || '')}&key=${encodeURIComponent(k.key || '')}`;
  return `<p class="note" style="margin:0 0 12px">Відкрий цю сторінку на телефоні (з апкою «Організм») і натисни «Підключити» — адреса й ключ підставляться самі. Або впиши їх в апці вручну.</p>
    <div class="acts" style="margin:0 0 12px"><a class="btn primary opair" href="${esc(link)}">Підключити телефон</a></div>
    <pre class="hcode" id="ocode">адреса: ${esc(k.url || '')}
ключ:   ${esc(k.key || '')}</pre>
    <div class="acts" style="margin-top:12px"><button class="btn" id="ocopy">Скопіювати ключ</button><span class="sp"></span><button class="btn danger" id="onew">Новий ключ</button></div>`;
}

function orgBind() {
  $$('[data-on]').forEach(b => b.onclick = async () => {
    ORG.n = +b.dataset.on; localStorage.setItem('hata_orgn', ORG.n);
    ORG.days = await api('/api/organism/days?n=' + ORG.n); orgDraw();
  });
  $$('[data-exn]').forEach(b => b.onclick = () => { ORG.exn = +b.dataset.exn; $('#oexp .wbody').innerHTML = orgExportHTML(); orgBind(); });
  if ($('#oclaude')) $('#oclaude').onclick = async () => {
    const r = await fetch(`/api/organism/export?fmt=md&n=${ORG.exn}&inline=1`);
    const text = await r.text();
    try { await navigator.clipboard.writeText(text); toast('Скопійовано — встав у чат Claude'); }
    catch (e) { location.href = `/api/organism/export?fmt=md&n=${ORG.exn}`; }
  };
  if ($('#ocopy')) $('#ocopy').onclick = async () => {
    try { await navigator.clipboard.writeText(ORG.key.key); toast('Ключ скопійовано'); }
    catch (e) { toast(ORG.key.key); }
  };
  if ($('#onew')) $('#onew').onclick = async () => {
    if (!confirm('Створити новий ключ? Телефон перестане надсилати дані, поки не підключиш його знову.')) return;
    const r = await api('/api/organism/key', {op: 'new'});
    if (r.ok) { ORG.key = {...ORG.key, key: r.key}; orgDraw(); toast('Новий ключ готовий'); }
  };
}
