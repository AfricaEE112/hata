'use strict';
// «Майнкрафт» у панелі Хати: ванільний сервер для своїх і друзів + новорічне (ялинка, Миколай, подарунки, феєрверк).
// Окремий модуль (apps/minecraft/); панель вантажить цей файл і кличе mcPage(). Сервером керує gazda (mc.py).
// Користується будівельними блоками панелі (api, win, prompt, esc, toast, $, $$, panelTop, stopPanel) з core/web/hata.js.

const MC = {st: null, vers: null, timer: null, out: null, busy: false, tun: null};

(function mcStyle() {
  if (document.getElementById('mcCss')) return;
  const s = document.createElement('style');
  s.id = 'mcCss';
  s.textContent = `
.mc-log{margin:0;padding:10px 12px;border:1px solid var(--line);border-radius:6px;background:var(--field);font:12px/1.55 inherit;
  white-space:pre-wrap;overflow-wrap:anywhere;max-height:300px;overflow:auto;color:var(--dim)}
.mc-log b{color:var(--fg);font-weight:400}.mc-log i{color:var(--yel);font-style:normal}.mc-log u{color:var(--red);text-decoration:none}
.mc-pl{display:flex;flex-wrap:wrap;gap:6px;align-items:center;padding:8px 0;border-bottom:1px solid var(--off)}
.mc-pl:last-child{border-bottom:0}.mc-pl b{flex:1 1 120px;font-weight:600}
.mc-pl .btn{min-height:32px;padding:0 10px;font-size:13px}
.mc-chk{display:flex;gap:10px;align-items:flex-start;margin:10px 0 0;cursor:pointer}.mc-chk input{margin-top:3px}
.mc-chk small{display:block;color:var(--dim);font-size:12px}
.mc-form{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:12px}
.mc-form select,.mc-in{padding:8px 10px;border-radius:6px;border:1px solid var(--line);background:var(--field);color:var(--fg);font:inherit;min-height:40px}
.mc-row{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}.mc-row .mc-in{flex:1 1 180px}
.mc-steps{margin:10px 0 0;padding-left:18px;color:var(--dim);font-size:13px}.mc-steps li:last-child{color:var(--fg)}
.mc-addr{font-size:15px;color:var(--acc);user-select:all}`;
  document.head.appendChild(s);
})();

const mcBytes = b => b == null ? '—' : b >= 1 << 30 ? (b / (1 << 30)).toFixed(1).replace('.', ',') + ' ГБ' : Math.round(b / (1 << 20)) + ' МБ';
const mcAgo = t => typeof agoText === 'function' ? agoText(t) : new Date(t * 1000).toLocaleString('uk-UA');
const MC_DIFF = [['peaceful', 'мирна'], ['easy', 'легка'], ['normal', 'звичайна'], ['hard', 'важка']];
const MC_MODE = [['survival', 'виживання'], ['creative', 'творчий'], ['adventure', 'пригоди']];

async function mcPage() {
  stopPanel(); fromPanel = false;
  if (!$('.top nav a[data-mc]')) { bar.hidden = false; if (LAST) panelTop(LAST); }
  $$('.top nav a').forEach(x => x.classList.toggle('on', x.dataset.k === '7'));
  app.innerHTML = `<div class="wrap wide">${prompt('~/майнкрафт', 'systemctl status hata-mc')}<div id="mcBody"><p class="note"><span class="spin"></span></p></div></div>`;
  window.scrollTo(0, 0);
  MC.out = null;
  await mcLoad();
}

async function mcLoad(soft) {
  clearTimeout(MC.timer);
  if (!$('#mcBody')) return;
  const st = await api('/api/mc');
  if (!$('#mcBody')) return;
  if (st.ok === false) {
    if (!soft) $('#mcBody').innerHTML = win('помилка', `<p class="err">${esc(st.error)}</p>`, {c: 'red'});
  } else {
    const was = MC.st;
    MC.st = st;
    if (!st.installed || st.job.state === 'working' || st.job.state === 'error' && !st.version) {
      if (!soft || !$('#mcSetup') || st.job.state === 'working' || (was && was.job.state === 'working')) await mcSetup();
    } else {
      if (!soft || !$('#mcLive') || (was && was.job.state === 'working')) mcDraw(); else { mcLive(); mcWorld(); }
      const t = await api('/api/mc', {op: 'tunnel', what: 'status'});
      if (t.ok !== false) { MC.tun = t; mcTun(); }
    }
  }
  const tw = MC.tun && MC.tun.job && MC.tun.job.state === 'working';
  MC.timer = setTimeout(() => mcLoad(true), MC.st && MC.st.job.state === 'working' || tw ? 2000 : 10000);
}

// ── встановлення ──
async function mcSetup() {
  const st = MC.st, job = st.job || {};
  if (job.state === 'working') {
    $('#mcBody').innerHTML = win('встановлення', `<p style="margin:0"><span class="spin"></span> ${esc(job.step || 'Починаю…')}</p>
      <p class="note">Завантаження сервера, Java й генерація біомів — кілька хвилин. Сторінку можна закрити, Хата доробить сама.</p>`, {c: 'yel', id: 'mcSetup'});
    return;
  }
  if (!MC.vers) MC.vers = await api('/api/mc?op=versions');
  if (!$('#mcBody')) return;
  const v = MC.vers.ok === false ? null : MC.vers;
  const ram = LAST && LAST.mem ? LAST.mem.total : 0;
  const rec = ram && ram < 10 * 2 ** 30 ? '2G' : ram && ram < 20 * 2 ** 30 ? '4G' : '6G';
  $('#mcBody').innerHTML = `<div class="cols">` + win('новий сервер', `
    <p style="margin-top:0">Ванільний Minecraft Java — друзі заходять звичайною грою, без модів. Хата додає лише невидимі оптимізації
      (Lithium, FerriteCore: швидше й менше пам'яті) і новорічне: ялинку, Святого Миколая з подарунками, щоденний подарунок,
      відлік і феєрверк опівночі 31 грудня.</p>
    ${job.state === 'error' ? `<p class="err">Минулого разу не вийшло: ${esc(job.error)}</p>` : ''}
    <div class="mc-form" style="margin-top:14px">
      <label class="fld"><span>версія</span><select id="mcVer">${v ? v.versions.map(x => `<option ${x === v.latest ? 'selected' : ''}>${esc(x)}</option>`).join('') : '<option value="">остання</option>'}</select></label>
      <label class="fld"><span>пам'ять серверу</span><select id="mcXmx">${['2G', '3G', '4G', '6G'].map(x => `<option value="${x}" ${x === rec ? 'selected' : ''}>${x.replace('G', ' ГБ')}</option>`).join('')}</select></label>
    </div>
    <label class="mc-chk"><input type="checkbox" id="mcWinter" checked><span>Зимовий світ
      <small>Сніг замість дощу, сніговий покрив і лід на озерах на всьому суходолі (океани як були). Діє на нові ділянки світу;
      після свят можна вимкнути — далі світ генеруватиметься звичайним.</small></span></label>
    <label class="mc-chk"><input type="checkbox" id="mcEula"><span>Погоджуюсь з <a href="https://aka.ms/MinecraftEULA" target="_blank" rel="noopener">EULA Minecraft</a>
      <small>Без цього Mojang не дозволяє запускати сервер.</small></span></label>
    <div class="err" id="mcErr" role="alert"></div>
    <div class="acts"><button class="btn primary" id="mcGo">Встановити сервер</button></div>
    <p class="note">Світ лежить на системному SSD (/var/lib/hata-mc), щодня о 05:00 — копія. Пам'ять: ${ram ? `у сервера ${mcBytes(ram)}` : ''}${rec === '2G' ? ' — 2 ГБ вистачить на 3–5 гравців; після нової планки пам\'яті можна дати більше' : ''}.</p>`,
  {c: 'acc', id: 'mcSetup', cls: 'w2'}) + `</div>`;
  $('#mcGo').onclick = async () => {
    if (!$('#mcEula').checked) { $('#mcErr').textContent = 'Постав галочку згоди з EULA'; return; }
    $('#mcGo').disabled = true;
    const r = await api('/api/mc', {op: 'install', eula: true, version: $('#mcVer').value, xmx: $('#mcXmx').value, winter: $('#mcWinter').checked});
    if (r.ok === false) { $('#mcErr').textContent = r.error; $('#mcGo').disabled = false; return; }
    MC.st = r; mcSetup(); clearTimeout(MC.timer); MC.timer = setTimeout(() => mcLoad(true), 1500);
  };
}

// ── сервер встановлено ──
function mcDraw() {
  const s = MC.st, p = s.props || {};
  const host = (LAST && LAST.host) || HOST;
  $('#mcBody').innerHTML = `<div class="cols">` +
    win('сервер', '<div id="mcLive"></div>', {c: s.active ? 'acc' : 'yel', id: 'mcSrv'}) +
    win('як зайти', `
      <dl class="kv"><dt>вдома</dt><dd class="mc-addr">${esc(s.lan || host + '.local')}</dd>
        <dt>Tailscale</dt><dd class="mc-addr">${esc(host)}</dd><dt>друзям</dt><dd id="mcPub">через тунель нижче</dd></dl>
      <p class="note">Minecraft → «Мережева гра» → «Додати сервер» → адреса. Порт ${s.port} стандартний, дописувати не треба.
        Заходять лише ніки зі списку гравців.</p>
      <div id="mcTun" style="margin-top:14px"></div>
      <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--off)"><p style="margin:0"><b>Збірка для друзів (Windows)</b></p>
        <p class="note">Один файл: ставить Fabric окремою версією «Hata-${esc((s.pack || {}).minecraft || '')}» (і в офіційному лаунчері, і в TLauncher),
          Sodium + Iris для FPS, новорічні текстури, шейдери (вимкнені) і сервер у списку. Далі оновлюється сам при вході в Windows.
          Без неї теж можна зайти — звичайною грою.</p>
        ${s.pack && s.pack.minecraft && s.pack.minecraft !== s.version ? `<p class="note" style="color:var(--yel)">Збірка під Minecraft ${esc(s.pack.minecraft)}, а сервер — ${esc(s.version)}: друзі з нею не зайдуть. Перевстанови сервер на ${esc(s.pack.minecraft)} (світ лишиться).</p>` : ''}
        <div class="acts" style="margin-top:8px"><a class="btn" href="${esc((s.pack || {}).installer || '#')}" target="_blank" rel="noopener">Завантажити HataMinecraft.exe</a>
          <button class="btn ghost" id="mcCopyInst">Скопіювати посилання</button></div></div>
      <details style="margin-top:12px"><summary class="note" style="cursor:pointer">якщо в тебе біла IP — без тунелю</summary>
        <div class="acts" style="margin-top:8px"><button class="btn" id="mcUpnp">Відкрити порт (UPnP)</button><button class="btn ghost" id="mcCheck">Перевірити ззовні</button></div>
        <div id="mcNet" class="note" role="status"></div></details>`, {c: 'vio'}) +
    win('гравці', `
      <form class="mc-row" id="mcWlF" style="margin-top:0"><input class="mc-in" id="mcNick" placeholder="нік у Minecraft" aria-label="Нік у Minecraft" autocomplete="off" maxlength="16">
        <button class="btn primary">Додати</button></form>
      <div id="mcWl" style="margin-top:8px"></div>
      <p class="note">★ — адмін: може /gamemode, /tp тощо. Скін без ліцензії: у грі <b>/skin set</b> — ніком ліцензійного гравця або посиланням на картинку скіна.</p>
      <form class="mc-row" id="mcOpF"><input class="mc-in" id="mcOpNick" placeholder="нік адміна" aria-label="Нік нового адміна" autocomplete="off" maxlength="16">
        <button class="btn">Зробити адміном</button></form>
      <div id="mcOps"></div>
      <div id="mcModes"></div>`, {id: 'mcPlayers'}) +
    win('свята', `
      <label class="mc-chk" style="margin-top:0"><input type="checkbox" id="mcNy" ${s.ny ? 'checked' : ''}><span>Новорічне
        <small>Щоденний подарунок (/trigger podarunok, оновлюється опівночі), відлік 10…1 і феєрверк о 00:00 1 січня. Ялинку й Миколая ставиш кнопками біля гравця вгорі.</small></span></label>
      ${s.winterBuilt ? `<label class="mc-chk"><input type="checkbox" id="mcWin" ${s.winter ? 'checked' : ''}><span>Зимовий світ
        <small>Сніг замість дощу всюди на суходолі, сніговий покрив і лід — у нових ділянках. Перемикання перезапускає сервер (~30 с).</small>
        <small id="mcWinNote" style="color:var(--yel)"></small></span></label>` : ''}
      ${s.enchantBuilt ? `<label class="mc-chk"><input type="checkbox" id="mcEnch" ${s.enchant ? 'checked' : ''}><span>Зачарування до X рівня
        <small>Гострота, захист, ефективність, удача та інші — до X. Стіл дає як звичайно, вище — книгами в ковадлі. Друзям нічого ставити. Перемикання перезапускає сервер (~30 с).</small></span></label>` : ''}
      <label class="mc-chk"><input type="checkbox" id="mcEv" ${s.events !== false ? 'checked' : ''}><span>Випадкові події
        <small>Поки хтось грає (10:00–23:00), раз на 35–70 хв: сани Святого Миколая пролітають у небі й скидають подарунок, Миколай ховає подарунки в скринях поблизу або губить подарунок біля гравця, а зрідка приходить Грінч — переможіть, і він віддасть украдене.</small></span></label>
      <div class="acts" style="margin-top:12px"><button class="btn" data-mcdo="snow">Сніг зараз</button><button class="btn" data-mcdo="fireworks">Феєрверк для всіх</button>
        <button class="btn ghost" data-mcev="sky_gift">Подарунок з неба</button><button class="btn ghost" data-mcev="grinch">Покликати Грінча</button>
        <button class="btn ghost" data-mcev="sleigh">Сани Миколая</button><button class="btn ghost" data-mcev="hunt">Сховати подарунки</button></div>
      <p class="note">Ще: у списку гравців (Tab) — хто кинув найбільше сніжок.</p>
      <form class="mc-row" id="mcSayF"><input class="mc-in" id="mcSay" placeholder="повідомлення всім у чат" aria-label="Повідомлення в чат" maxlength="200"><button class="btn">Написати</button></form>`, {c: 'red'}) +
    win('налаштування', `
      <div class="mc-form">
        <label class="fld" style="grid-column:1/-1"><span>назва в списку серверів (MOTD)</span><input id="mcMotd" value="${esc(p.motd || '')}" maxlength="120"></label>
        <label class="fld"><span>складність</span><select id="mcDiff">${MC_DIFF.map(([k, l]) => `<option value="${k}" ${p.difficulty === k ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
        <label class="fld"><span>режим</span><select id="mcMode">${MC_MODE.map(([k, l]) => `<option value="${k}" ${(p.gamemode || 'survival') === k ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
        <label class="fld"><span>гравців максимум</span><input id="mcMax" type="number" min="2" max="50" value="${esc(p['max-players'] || '10')}"></label>
        <label class="fld"><span>дальність прорисовки</span><input id="mcView" type="number" min="4" max="16" value="${esc(p['view-distance'] || '8')}"></label>
        <label class="fld"><span>пам'ять</span><select id="mcXmx2">${['2G', '3G', '4G', '6G', '8G'].map(x => `<option value="${x}" ${s.xmx === x ? 'selected' : ''}>${x.replace('G', ' ГБ')}</option>`).join('')}</select></label>
        <label class="fld"><span>PvP</span><select id="mcPvp"><option value="true" ${p.pvp !== 'false' ? 'selected' : ''}>так</option><option value="false" ${p.pvp === 'false' ? 'selected' : ''}>ні</option></select></label>
      </div>
      <div class="acts"><button class="btn primary" id="mcSave">Зберегти й перезапустити</button>
        <button class="btn ghost" id="mcReinst" title="Свіжі версії модів сервера (Lithium, FerriteCore, Tree Harvester, Snow Under Trees…). Світ і налаштування лишаються.">Оновити моди сервера</button></div>
      <p class="note">Перезапуск — ~30 с, гравців викине, світ зберігається.</p>`, {c: 'yel'}) +
    win('світ', '<div id="mcWorld"><p class="note"><span class="spin"></span></p></div>', {c: 'acc', id: 'mcWorldW'}) +
    win('копії світу', '<div id="mcBk"></div>') +
    win('консоль', `<pre class="mc-log" id="mcLog" aria-live="off"></pre>
      <form class="mc-row" id="mcCmdF"><input class="mc-in" id="mcCmd" placeholder="команда сервера, напр. time set night" aria-label="Команда сервера" autocomplete="off"><button class="btn">Виконати</button></form>
      <div class="note" id="mcOut" role="status"></div>`, {cls: 'w9'}) + `</div>`;
  mcLive();
  mcBind();
  mcWorld(true);
}

function mcLive() {
  const s = MC.st;
  if (!$('#mcLive')) return;
  const pl = s.players, names = (pl && pl.names) || [];
  $('#mcSrv').style.setProperty('--c', `var(--${s.active ? 'acc' : 'yel'})`);
  $('#mcLive').innerHTML = `<p style="margin:0 0 10px"><span class="okdot ${s.active ? '' : 'off'}"></span>${s.active ? 'працює' : 'зупинено'}
      ${s.active && pl ? ` · гравців ${pl.online} з ${pl.max}` : s.active ? ' · запускається…' : ''}</p>
    <dl class="kv"><dt>версія</dt><dd>${esc(s.version)}${s.fabric ? ` · Fabric ${esc(s.fabric)}` : ' · ваніль'}</dd>
      ${s.mods && s.mods.length ? `<dt>оптимізації</dt><dd>${esc(s.mods.join(', '))}</dd>` : ''}
      <dt>пам'ять</dt><dd>${s.active ? mcBytes(s.mem) + ' з ' : ''}${esc((s.xmx || '').replace('G', ' ГБ'))} для світу</dd></dl>
    ${names.length ? `<div style="margin-top:10px">${names.map(n => `<div class="mc-pl"><b>${esc(n)}</b>
      <button class="btn" data-mcp="tree" data-n="${esc(n)}" title="Ялинка за 4 блоки перед гравцем">Ялинка тут</button>
      <button class="btn" data-mcp="santa" data-n="${esc(n)}" title="Святий Миколай за 3 блоки перед гравцем">Миколай тут</button>
      <button class="btn ghost" data-mcp="gift" data-n="${esc(n)}">Подарунок</button></div>`).join('')}</div>` :
      s.active ? '<p class="note">Зараз нікого. Коли хтось зайде, тут з’являться кнопки «Ялинка тут» і «Миколай тут».</p>' : ''}
    <div class="acts">${s.active ? '<button class="btn" data-mcdo="restart">Перезапустити</button><button class="btn ghost" data-mcdo="stop">Зупинити</button>'
      : '<button class="btn primary" data-mcdo="start">Запустити</button>'}</div>`;
  const wl = s.whitelist || [];
  if ($('#mcWl')) $('#mcWl').innerHTML = wl.length ? wl.map(n => `<div class="mc-pl"><b>${(s.ops || []).includes(n) ? '★ ' : ''}${esc(n)}</b>
      <button class="btn ghost" data-mcop="${esc(n)}" data-on="${(s.ops || []).includes(n) ? '' : '1'}">${(s.ops || []).includes(n) ? 'Зняти адміна' : 'Зробити адміном'}</button>
      <button class="btn ghost" data-mcwl="${esc(n)}" aria-label="Прибрати ${esc(n)}">Прибрати</button></div>`).join('')
    : '<p class="note" style="margin:0">Список порожній — додай свій нік і ніки друзів.</p>';
  const extra = [...new Set([...(s.ops || []).filter(n => !wl.includes(n)), ...(s.pendingOps || [])])];
  if ($('#mcOps')) $('#mcOps').innerHTML = extra.map(n => `<div class="mc-pl"><b>★ ${esc(n)}</b>
      ${(s.pendingOps || []).includes(n) ? '<small style="color:var(--dim)">стане адміном, щойно зайде</small>' : ''}
      <button class="btn ghost" data-mcop="${esc(n)}" data-on="">Зняти адміна</button></div>`).join('');
  if ($('#mcModes')) $('#mcModes').innerHTML = `
    <label class="mc-chk"><input type="checkbox" id="mcWlOn" ${s.whitelistOn ? 'checked' : ''}><span>Лише гравці зі списку
      <small>${s.whitelistOn ? 'Інших сервер не пускає.' : '<span style="color:var(--yel)">Вимкнено — зайде будь-хто, хто знає адресу.</span>'}</small></span></label>
    <label class="mc-chk"><input type="checkbox" id="mcOff" ${s.offline ? 'checked' : ''}><span>Пускати без ліцензії
      <small>${!s.offline ? 'Зараз заходять лише з ліцензійною грою (TLauncher тощо — ні).'
        : s.auth ? 'Увімкнено. Кожен при першому вході задає пароль: <b>/register пароль пароль</b>, далі — <b>/login пароль</b>. Так ніхто не зайде під чужим ніком.'
        : '<span style="color:var(--yel)">Увімкнено без захисту паролем — будь-хто може зайти під чужим ніком, зокрема адміна. Тримай список гравців увімкненим.</span>'}</small></span></label>`;
  const bk = s.backups || [];
  const bkLabel = n => n.replace(/^world-|\.tar\.gz$/g, '').replace(/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)/, '$3.$2.$1 $4:$5')
    .replace('-before-restore', ' · перед відновленням').replace(/-upgrade-(.+)/, ' · перед переходом на $1').replace('-old', ' · старий світ');
  if ($('#mcBk')) $('#mcBk').innerHTML = (bk.length ? bk.map(b => `<div class="row"><div class="l"><b>${esc(bkLabel(b.name))}</b><small>${b.snap ? 'знімок' : mcBytes(b.size)} · ${esc(mcAgo(b.at))}</small></div>
      <button class="btn ghost" data-mcrest="${esc(b.name)}">Відновити</button></div>`).join('')
      : '<p class="note" style="margin:0">Копій ще немає.</p>') +
    `<label class="mc-chk"><input type="checkbox" id="mcBkOn" ${s.backupsOn ? 'checked' : ''}><span>Щодня о 05:00<small>Останні 7 знімків на SSD. Незмінені файли між знімками не дублюються — навіть великий світ займає місце майже один раз.</small></span></label>
     <div class="acts"><button class="btn" data-mcdo="backup">Зберегти копію зараз</button></div>`;
  const log = $('#mcLog');
  if (log && document.activeElement !== log) {
    const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 8;
    log.innerHTML = (s.log || []).map(l => {
      const m = l.match(/^(\[[^\]]*\]) (\[[^\]]*\]): (.*)$/);
      const cls = /\/(WARN)\]/.test(l) ? 'i' : /\/(ERROR|FATAL)\]/.test(l) ? 'u' : 'b';
      return m ? `${esc(m[1])} <${cls}>${esc(m[3])}</${cls}>` : esc(l);
    }).join('\n') || (s.active ? '' : 'Сервер зупинено.');
    if (atEnd) log.scrollTop = log.scrollHeight;
  }
  mcBindLive();
}

async function mcAct(body, okMsg, btn) {
  if (MC.busy) return;
  MC.busy = true;
  const old = btn && btn.innerHTML;
  if (btn) { btn.disabled = true; btn.innerHTML = '<span class="spin"></span>'; }
  const r = await api('/api/mc', body, 900000);
  MC.busy = false;
  if (r && r.warn) toast(r.warn);
  if (btn && document.body.contains(btn)) { btn.disabled = false; btn.innerHTML = old; }
  if (r.ok === false) { toast(r.error); return r; }
  if (r.installed !== undefined) { MC.st = Object.assign(MC.st, r); mcLive(); }
  if (okMsg && !r.warn) toast(typeof okMsg === 'function' ? okMsg(r) : okMsg);
  clearTimeout(MC.timer); MC.timer = setTimeout(() => mcLoad(true), 1500);
  return r;
}

const MC_DONE = {start: 'Запускаю — хвилину', stop: 'Сервер зупинено, світ збережено', restart: 'Перезапускаю…', snow: 'Пішов сніг',
  fireworks: 'Феєрверк!', backup: r => r.msg || 'Копію збережено', tree: 'Ялинка стоїть', santa: 'Миколай прийшов', gift: 'Подарунок вручено'};

function mcBindLive() {
  $$('#mcBody [data-mcdo]').forEach(b => b.onclick = async () => {
    const op = b.dataset.mcdo;
    if (op === 'stop' && (MC.st.players || {}).online && !confirm('На сервері гравці — зупинити?')) return;
    mcAct({op}, MC_DONE[op], b);
  });
  $$('#mcBody [data-mcp]').forEach(b => b.onclick = () => mcAct({op: b.dataset.mcp, nick: b.dataset.n}, MC_DONE[b.dataset.mcp], b));
  $$('#mcBody [data-mcwl]').forEach(b => b.onclick = () => {
    if (confirm(`Прибрати ${b.dataset.mcwl} зі списку гравців?`)) mcAct({op: 'whitelist', nick: b.dataset.mcwl, on: false}, 'Прибрано', b);
  });
  $$('#mcBody [data-mcop]').forEach(b => b.onclick = () => mcAct({op: 'op', nick: b.dataset.mcop, on: !!b.dataset.on}, b.dataset.on ? 'Тепер адмін' : 'Більше не адмін', b));
  $$('#mcBody [data-mcrest]').forEach(b => b.onclick = () => {
    if (confirm('Повернути світ до копії «' + b.dataset.mcrest + '»? Поточний світ спершу збережеться окремою копією. Сервер перезапуститься.'))
      mcAct({op: 'restore', name: b.dataset.mcrest}, 'Світ відновлено', b);
  });
  const wlOn = $('#mcWlOn');
  if (wlOn) wlOn.onchange = () => {
    if (!wlOn.checked && !confirm(MC.st.offline && !MC.st.auth ? 'Без списку і без ліцензії будь-хто зайде під будь-яким ніком, зокрема адміна. Точно вимкнути?'
      : 'Вимкнути список? Зайде будь-хто, хто знає адресу сервера.')) { wlOn.checked = true; return; }
    mcAct({op: 'wlmode', on: wlOn.checked}, wlOn.checked ? 'Пускаю лише гравців зі списку' : 'Список вимкнено — заходять усі');
  };
  const wn = $('#mcWinNote');
  const ms = MC.st;
  if (wn) wn.textContent = ms.winter && ms.packs && !ms.packs.some(x => x.includes('hata_winter'))
    ? 'Зимовий світ ще не діє на сервері — перезапусти сервер, тоді замість дощу піде сніг.' : '';
  const off = $('#mcOff');
  if (off) off.onchange = async () => {
    if (!confirm(off.checked ? 'Сервер перезапуститься (~30 с) і пускатиме гравців без ліцензії. Хата поставить захист паролем (якщо є під цю версію) і перенесе речі вже знайомих гравців на нові ID. Продовжити?'
      : 'Сервер перезапуститься і знову пускатиме лише ліцензійних гравців. Речі перенесуться назад. Продовжити?')) { off.checked = !off.checked; return; }
    const r = await mcAct({op: 'offline', on: off.checked}, off.checked ? 'Без ліцензії — увімкнено' : 'Лише ліцензія');
    if (r && r.msg) toast(r.msg);
  };
  const bk = $('#mcBkOn');
  if (bk) bk.onchange = () => mcAct({op: 'settings', backups: bk.checked}, bk.checked ? 'Щоденні копії увімкнено' : 'Щоденні копії вимкнено');
}

// ── нова версія з новими печерами: ділянку з базою лишити, решту світу згенерувати заново ──
const mcN = n => Math.round(n).toLocaleString('uk-UA');
function mcUpgHtml(w, r) {
  const u = MC.upg || (MC.upg = {x1: -300, x2: 300, z1: -300, z2: 300, radius: w.upgrade ? w.upgrade.radius : r, open: false, chk: null});
  const job = w.job || {}, last = w.upgrade, c = u.chk;
  const ok = c && !c.missing.length && c.fabric && c.trim;
  const upErr = job.state === 'error' && job.kind === 'upgrade_job';
  return `<details style="margin-top:14px" id="mcUpg" ${u.open || upErr ? 'open' : ''}>
    <summary class="note" style="cursor:pointer">нова версія Minecraft з новими печерами</summary>
    <p class="note" style="margin-top:8px">Нові печери й біоми бувають лише в нових чанках. Хата зробить копію світу, поставить нову версію з модами,
      лишить ділянку з вашою базою (на всю висоту) і зітре решту — сервер згенерує її заново вже на новій версії, Chunky — наперед.</p>
    ${upErr ? `<p class="err">Оновлення не вдалось: ${esc(job.error)}</p>` : ''}
    ${last ? `<p class="note">Останнє оновлення: ${esc(last.from || '?')} → ${esc(last.to)}, лишено X ${last.keep[0]}…${last.keep[2]}, Z ${last.keep[1]}…${last.keep[3]}
      (${mcN(last.kept)} чанків), заново — ${mcN(last.dropped)} чанків. Копія до оновлення: ${esc((last.backup || '').replace(/^world-(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)/, '$3.$2.$1 $4:$5'))}.${last.disabled && last.disabled.length ? `<br><span style="color:var(--yel)">Несумісні з ${esc(last.to)} набори вимкнено: ${esc(last.disabled.join(', '))} — сервер працює без них, онови Хату й натисни «Оновити моди сервера».</span>` : ''}</p>` : ''}
    <div class="mc-form">
      <label class="fld"><span>версія</span><select id="mcUpVer">${(MC.vers && MC.vers.versions || []).map(x => `<option ${x === (u.ver || MC.vers.newest || MC.vers.latest) ? 'selected' : ''}>${esc(x)}</option>`).join('') || '<option value="">остання</option>'}</select></label>
    </div>
    <p class="note" style="margin:10px 0 6px">Ділянка, що лишається (координати з F3):</p>
    <div style="display:grid;grid-template-columns:auto 1fr 1fr;gap:6px 8px;align-items:center">
      <span class="note">X</span><input class="mc-in" id="mcUpX1" type="number" value="${u.x1}" aria-label="X від"><input class="mc-in" id="mcUpX2" type="number" value="${u.x2}" aria-label="X до">
      <span class="note">Z</span><input class="mc-in" id="mcUpZ1" type="number" value="${u.z1}" aria-label="Z від"><input class="mc-in" id="mcUpZ2" type="number" value="${u.z2}" aria-label="Z до">
    </div>
    <p class="note" style="margin:10px 0 6px">Після оновлення згенерувати наперед:</p>
    <div class="seg" id="mcUpSize" role="radiogroup" aria-label="Розмір генерації">${MC_SIZES.map(([v, l]) => `<button type="button" data-r="${v}" class="${v === u.radius ? 'on' : ''}" aria-pressed="${v === u.radius}">${l}</button>`).join('')}</div>
    ${c ? `<p class="note">${esc(c.from || '?')} → <b>${esc(c.to)}</b> · ${c.missing.length ? `<span style="color:var(--red)">ще нема під ${esc(c.to)}: ${esc(c.missing.join(', '))} — зачекай кілька днів</span>`
      : !c.fabric ? '<span style="color:var(--red)">ще нема Fabric під цю версію</span>'
      : c.optionalMissing && c.optionalMissing.length ? `<span style="color:var(--yel)">можна; поки без ${esc(c.optionalMissing.join(', '))} — підтягне «Оновити моди сервера», коли вийде</span>`
      : '<span style="color:var(--grn)">усі моди вже є</span>'}
      ${c.trim ? ` · лишиться ${mcN(c.trim.keep)} чанків, заново ${mcN(c.trim.drop)}` : ''}</p>
      ${c.pack && c.pack !== c.to ? `<p class="note" style="color:var(--yel)">Збірка друзів (pack.json) ще на ${esc(c.pack)} — після оновлення вони не зайдуть, поки її не переведуть на ${esc(c.to)}${
        c.clientMissing && c.clientMissing.length ? ` (а під ${esc(c.to)} ще нема: ${esc(c.clientMissing.join(', '))})` : c.clientMissing ? ' (клієнтські моди під неї вже є)' : ''}.</p>` : ''}` : ''}
    <div class="acts"><button class="btn ghost" id="mcUpChk">Перевірити</button><button class="btn primary" id="mcUpGo" ${ok ? '' : 'disabled'}>Оновити й перегенерувати</button></div>
  </details>`;
}
function mcUpgBind() {
  const u = MC.upg;
  if (!u || !$('#mcUpg')) return;
  if (!MC.vers) api('/api/mc?op=versions').then(v => { if (v.ok !== false) { MC.vers = v; mcWorld(true); } });
  const read = () => { ['x1', 'x2', 'z1', 'z2'].forEach(k => u[k] = +$('#mcUp' + k.toUpperCase()).value); u.ver = $('#mcUpVer').value; };
  $('#mcUpg').ontoggle = e => { u.open = e.target.open; };
  $$('#mcUpg input, #mcUpg select').forEach(i => i.onchange = () => { read(); u.chk = null; $('#mcUpGo').disabled = true; });
  $$('#mcUpSize button').forEach(b => b.onclick = () => { u.radius = +b.dataset.r; $$('#mcUpSize button').forEach(x => { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', x === b); }); });
  $('#mcUpChk').onclick = async () => {
    read();
    const res = await mcAct({op: 'upgcheck', version: u.ver, x1: u.x1, z1: u.z1, x2: u.x2, z2: u.z2}, null, $('#mcUpChk'));
    if (res && res.ok !== false) { u.chk = res; mcWorld(true); }
  };
  $('#mcUpGo').onclick = async () => {
    read();
    const c = u.chk;
    const word = window.prompt(`Оновити ${c.from} → ${c.to}? Лишиться X ${u.x1}…${u.x2}, Z ${u.z1}…${u.z2}, решта світу (${mcN(c.trim.drop)} чанків) згенерується заново. ` +
      'Перед цим Хата зробить копію світу. Щоб підтвердити, напиши ОНОВИТИ:');
    if (word !== 'ОНОВИТИ') return;
    u.chk = null;
    await mcAct({op: 'upgrade', confirm: word, version: c.to, x1: u.x1, z1: u.z1, x2: u.x2, z2: u.z2, radius: u.radius}, 'Оновлення почалось — сторінка покаже кроки');
    mcWorld(true);
  };
}

function mcBind() {
  $('#mcWlF').onsubmit = e => {
    e.preventDefault();
    const n = $('#mcNick').value.trim();
    if (!/^[A-Za-z0-9_]{3,16}$/.test(n)) return toast('Нік — 3–16 символів: латиниця, цифри, «_»');
    if (!MC.st.active) return toast('Спершу запусти сервер');
    mcAct({op: 'whitelist', nick: n, on: true}, `${n} може заходити`).then(r => { if (r && r.ok !== false) $('#mcNick').value = ''; });
  };
  $('#mcOpF').onsubmit = e => {
    e.preventDefault();
    const n = $('#mcOpNick').value.trim();
    if (!/^[A-Za-z0-9_]{3,16}$/.test(n)) return toast('Нік — 3–16 символів: латиниця, цифри, «_»');
    mcAct({op: 'op', nick: n, on: true}, r => r.msg || `${n} — адмін`).then(r => { if (r && r.ok !== false) $('#mcOpNick').value = ''; });
  };
  $('#mcEv').onchange = e => mcAct({op: 'events', on: e.target.checked}, e.target.checked ? 'Випадкові події увімкнено' : 'Випадкові події вимкнено');
  $$('#mcBody [data-mcev]').forEach(b => b.onclick = () => mcAct({op: 'event', what: b.dataset.mcev}, {grinch: 'Грінч прийшов!', sleigh: 'Сани в небі!', hunt: 'Подарунки сховано'}[b.dataset.mcev] || 'Подарунок полетів', b));
  $('#mcReinst').onclick = () => { if (confirm('Сервер зупиниться на 1–3 хв, завантажить свіжі моди й запуститься знову. Світ лишиться. Продовжити?')) mcAct({op: 'reinstall'}, 'Оновлюю моди — сторінка покаже, коли готово'); };
  $('#mcNy').onchange = e => mcAct({op: 'ny', on: e.target.checked}, e.target.checked ? 'Новорічне увімкнено' : 'Новорічне вимкнено');
  if ($('#mcEnch')) $('#mcEnch').onchange = e => {
    if (!confirm('Сервер перезапуститься (~30 с). Продовжити?')) { e.target.checked = !e.target.checked; return; }
    mcAct({op: 'enchant', on: e.target.checked}, e.target.checked ? 'Зачарування до X увімкнено' : 'Зачарування — як у звичайній грі');
  };
  if ($('#mcWin')) $('#mcWin').onchange = e => {
    if (!confirm('Сервер перезапуститься (~30 с). Продовжити?')) { e.target.checked = !e.target.checked; return; }
    mcAct({op: 'winter', on: e.target.checked}, e.target.checked ? 'Зимовий світ увімкнено' : 'Зимовий світ вимкнено');
  };
  $('#mcSayF').onsubmit = e => {
    e.preventDefault();
    const t = $('#mcSay').value.trim();
    if (t) mcAct({op: 'say', text: t}, 'Надіслано').then(() => $('#mcSay').value = '');
  };
  $('#mcCmdF').onsubmit = async e => {
    e.preventDefault();
    const c = $('#mcCmd').value.trim();
    if (!c) return;
    const r = await mcAct({op: 'cmd', cmd: c});
    if (r && r.ok !== false) { $('#mcOut').textContent = r.msg || 'Виконано'; $('#mcCmd').value = ''; }
  };
  $('#mcSave').onclick = () => mcAct({op: 'settings', restart: true, xmx: $('#mcXmx2').value, props: {
    motd: $('#mcMotd').value, difficulty: $('#mcDiff').value, gamemode: $('#mcMode').value, 'max-players': $('#mcMax').value,
    'view-distance': $('#mcView').value, pvp: $('#mcPvp').value}}, 'Збережено — сервер перезапускається', $('#mcSave'));
  $('#mcCopyInst').onclick = async () => {
    try { await navigator.clipboard.writeText(MC.st.pack.installer); toast('Посилання скопійовано — кидай друзям'); }
    catch (e) { window.prompt('Посилання на інсталятор', MC.st.pack.installer); }
  };
  $('#mcUpnp').onclick = async () => {
    const r = await mcAct({op: 'upnp'}, null, $('#mcUpnp'));
    if (!r || r.ok === false) return;
    $('#mcNet').innerHTML = r.cgnat ? `<span style="color:var(--yel)">Роутер отримує від провайдера сіру адресу (${esc(r.wan)}) — прямий доступ ззовні неможливий, навіть з відкритим портом.
      Користуйся тунелем playit.gg вище.</span>`
      : r.ok ? `Порт відкрито через UPnP${r.wan ? `, зовнішня адреса роутера ${esc(r.wan)}` : ''}. Тепер «Перевірити ззовні».`
      : 'Роутер не відкрив порт автоматично (UPnP вимкнено або не підтримується). Відкрий вручну: налаштування роутера → «Переадресація портів» / «Virtual Server» → TCP ' + MC.st.port + ' → ' + esc(MC.st.lan || '') + '.';
  };
  $('#mcCheck').onclick = async () => {
    const r = await mcAct({op: 'check'}, null, $('#mcCheck'));
    if (!r || r.ok === false) return;
    $('#mcPub').innerHTML = `<span class="mc-addr">${esc(r.ip)}</span>`;
    $('#mcNet').innerHTML = r.online ? `<span style="color:var(--acc)">Ззовні видно! Друзям — адреса ${esc(r.ip)}.</span> Якщо провайдер колись змінить адресу, перевір ще раз.`
      : '<span style="color:var(--yel)">Ззовні напряму не видно.</span> Порт у роутері не відкрито, або провайдер дає сіру адресу — тоді тунель playit.gg.';
  };
  mcBindLive();
}

// ── тунель playit.gg: друзям без білої IP ──
function mcTun() {
  const t = MC.tun, el = $('#mcTun');
  if (!el || !t) return;
  const j = t.job || {}, tun = (t.tunnels || []).find(x => /minecraft/i.test(x.type || '')) || (t.tunnels || [])[0];
  let h;
  if (j.state === 'working') {
    h = j.url ? `<p style="margin:0">Відкрий посилання і підтверди (потрібен безкоштовний акаунт playit.gg):</p>
        <p style="margin:8px 0"><a class="mc-addr" href="${esc(j.url)}" target="_blank" rel="noopener">${esc(j.url)}</a></p>
        <p class="note"><span class="spin"></span> Чекаю підтвердження — сторінка оновиться сама.</p>`
      : `<p style="margin:0"><span class="spin"></span> ${esc(j.step || 'Готую…')}</p>`;
  } else if (t.claimed && tun) {
    h = `<p style="margin:0 0 6px"><span class="okdot ${t.active && !tun.disabled ? '' : 'off'}"></span>Тунель playit.gg ${t.active ? 'працює' : 'зупинено'}${tun.disabled ? ` — вимкнено: ${esc(tun.disabled)}` : ''}</p>
      <p style="margin:0">Адреса для друзів: <span class="mc-addr">${esc(tun.address)}</span></p>
      <p class="note">Постійна — можна один раз дати друзям. Безкоштовний тунель playit іде через їхні сервери: пінг трохи вищий, але грати нормально.</p>
      <div class="acts"><button class="btn ghost" id="mcTunOff">Від’єднати playit.gg</button></div>`;
    if ($('#mcPub')) $('#mcPub').innerHTML = `<span class="mc-addr">${esc(tun.address)}</span>`;
  } else if (t.claimed && t.selfManaged) {
    h = `<p style="margin:0"><span class="okdot off"></span>Хату прив’язано до playit.gg старим способом — там тунель не додати.</p>
      <p class="note">Натисни «Від’єднати», потім «Підключити тунель» ще раз. Старого агента (from-key-…) на playit.gg можна видалити.</p>
      <div class="acts"><button class="btn primary" id="mcTunOff">Від’єднати</button></div>`;
  } else if (t.claimed) {
    h = `<p style="margin:0"><span class="okdot ${t.active ? '' : 'off'}"></span>playit.gg підключено — лишилось додати тунель${(t.pending || []).length ? ` (${esc(t.pending.join(', '))})` : ''}.</p>
      <p class="note">На сайті playit.gg: <a href="https://playit.gg/account/agents" target="_blank" rel="noopener">Agents</a> → агент Хати → «Add Tunnel» →
        тип <b>Minecraft Java</b>, Local Address <b>127.0.0.1</b>, Local Port <b>${t.port || 25565}</b> → «Add Tunnel». Адреса з’явиться тут за хвилину.</p>
      <div class="acts"><button class="btn ghost" id="mcTunOff">Від’єднати</button></div>`;
  } else {
    h = `<p style="margin:0"><b>Друзям ззовні — через тунель playit.gg</b></p>
      <p class="note">Біла IP не потрібна: сервер сам тримає з'єднання з playit.gg, а друзі отримують адресу на кшталт <i>щось.joinmc.link</i>. Безкоштовно.</p>
      ${j.state === 'error' ? `<p class="err">${esc(j.error)}</p>` : ''}
      <div class="acts"><button class="btn primary" id="mcTunGo">Підключити тунель</button></div>`;
  }
  if (el.dataset.h === h) return;
  el.dataset.h = h; el.innerHTML = h;
  const go = async (what, b) => {
    const r = await mcAct({op: 'tunnel', what}, null, b);
    if (r && r.ok !== false) { MC.tun = r; mcTun(); }
  };
  if ($('#mcTunGo')) $('#mcTunGo').onclick = e => go('connect', e.target);
  if ($('#mcTunOff')) $('#mcTunOff').onclick = e => { if (!t.tunnels || !t.tunnels.length ? true : confirm('Від’єднати тунель? Друзі не зможуть зайти, поки не підключиш знову (адреса може змінитись).')) go('disconnect', e.target); };
}

// ── світ: попередня генерація (Chunky), межа, новий світ ──
const MC_SIZES = [[2500, '5 × 5 тис.'], [5000, '10 × 10 тис.'], [10000, '20 × 20 тис.'], [15000, '30 × 30 тис.']];
const mcGB = b => (b / 2 ** 30).toFixed(b < 10 * 2 ** 30 ? 1 : 0).replace('.', ',') + ' ГБ';
function mcEst(r) {
  const ch = (2 * r / 16 + 1) ** 2;
  return {chunks: ch, bytes: ch * 9 * 1024, hours: ch / 60 / 3600};
}
async function mcWorld(force) {
  const el = $('#mcWorld');
  if (!el || (!force && el.contains(document.activeElement))) return;
  const w = await api('/api/mc', {op: 'world'});
  if (!$('#mcWorld') || w.ok === false) return;
  MC.world = w;
  const pg = w.pregen, cfg = w.pregenCfg, r = cfg ? cfg.radius : 5000, e = mcEst(r);
  const running = pg && pg.percent != null && pg.percent < 100;
  el.innerHTML = `
    <dl class="kv"><dt>розмір</dt><dd>${mcGB(w.size)} · вільно на SSD ${mcGB(w.free)}</dd>
      <dt>сід</dt><dd>${esc(w.seed || 'випадковий')}</dd>
      <dt>межа</dt><dd>${w.border && w.border < 5e7 ? Math.round(w.border).toLocaleString('uk-UA') + ' блоків' : 'немає'}</dd></dl>
    <p style="margin:14px 0 6px"><b>Згенерувати наперед</b></p>
    ${!w.chunky ? '<p class="note">Потрібен мод Chunky — натисни «Оновити моди сервера» в налаштуваннях.</p>' : pg ? `
      <div class="bar" style="height:8px;background:var(--off);border-radius:4px;overflow:hidden"><i style="display:block;height:100%;width:${pg.percent || 0}%;background:var(--acc)"></i></div>
      <p class="note">${pg.percent != null ? pg.percent.toFixed(1).replace('.', ',') + '%' : ''}${pg.rate ? ' · ' + Math.round(pg.rate) + ' чанків/с' : ''}${pg.eta ? ' · лишилось ~' + esc(pg.eta) : ''}
        ${cfg && cfg.byHata ? ' · <span style="color:var(--yel)">пауза, бо хтось грає</span>' : ''}</p>
      <label class="mc-chk"><input type="checkbox" id="mcPgAuto" ${cfg && cfg.auto ? 'checked' : ''}><span>Пауза, поки хтось грає<small>Генерація вантажить процесор — гравцям лагало б.</small></span></label>
      <div class="acts">${running ? '<button class="btn" data-mcpg="pause">Пауза</button>' : ''}<button class="btn ghost" data-mcpg="continue">Продовжити</button><button class="btn ghost" data-mcpg="cancel">Скасувати</button></div>` : `
      <div class="seg" id="mcPgSize" role="radiogroup" aria-label="Розмір">${MC_SIZES.map(([v, l]) => `<button type="button" data-r="${v}" class="${v === r ? 'on' : ''}" aria-pressed="${v === r}">${l}</button>`).join('')}</div>
      <p class="note" id="mcPgEst"></p>
      <label class="mc-chk"><input type="checkbox" id="mcPgBorder" checked><span>Поставити межу світу по краю<small>Тоді ніхто не забреде в незгенероване — лагів не буде взагалі.</small></span></label>
      <div class="acts"><button class="btn primary" id="mcPgGo">Почати генерацію</button></div>`}
    ${mcUpgHtml(w, r)}
    <details style="margin-top:14px"><summary class="note" style="cursor:pointer">межа світу й новий світ</summary>
      <form class="mc-row" id="mcBorderF"><input class="mc-in" id="mcBorder" type="number" min="0" max="200000" placeholder="межа, блоків (0 — прибрати)" aria-label="Межа світу в блоках"><button class="btn">Поставити межу</button></form>
      <form class="mc-row" id="mcNewF"><input class="mc-in" id="mcSeed" placeholder="сід (порожньо — випадковий)" aria-label="Сід нового світу" maxlength="64"><button class="btn ghost">Новий світ…</button></form>
      <p class="note">Новий світ: поточний спершу збережеться в копіях — до нього можна повернутись.</p></details>`;
  const est = v => { const x = mcEst(v); const t = x.hours < 1 ? Math.round(x.hours * 60) + ' хв' : '~' + Math.round(x.hours) + ' год';
    $('#mcPgEst').innerHTML = `${Math.round(x.chunks).toLocaleString('uk-UA')} чанків · ~${mcGB(x.bytes)} на диску · ${t} (≈60 чанків/с на цьому ноуті)` +
      (x.bytes > w.free - 20 * 2 ** 30 ? ' · <span style="color:var(--red)">не вистачить місця</span>' : ''); };
  let pick = r;
  if ($('#mcPgEst')) est(pick);
  $$('#mcPgSize button').forEach(b => b.onclick = () => { pick = +b.dataset.r; $$('#mcPgSize button').forEach(x => { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', x === b); }); est(pick); });
  if ($('#mcPgGo')) $('#mcPgGo').onclick = async () => {
    const x = mcEst(pick);
    if (!confirm(`Згенерувати ${MC_SIZES.find(s => s[0] === pick)[1]} блоків? Це ~${mcGB(x.bytes)} і кілька годин роботи процесора (кулер шумітиме). Можна ставити на паузу.`)) return;
    const res = await mcAct({op: 'pregen', what: 'start', radius: pick, border: $('#mcPgBorder').checked, auto: true}, 'Генерацію запущено', $('#mcPgGo'));
    if (res && res.ok !== false) mcWorld(true);
  };
  $$('#mcWorld [data-mcpg]').forEach(b => b.onclick = async () => {
    if (b.dataset.mcpg === 'cancel' && !confirm('Скасувати генерацію? Уже згенероване лишиться.')) return;
    await mcAct({op: 'pregen', what: b.dataset.mcpg}, null, b); mcWorld(true);
  });
  if ($('#mcPgAuto')) $('#mcPgAuto').onchange = e => mcAct({op: 'pregen', what: 'auto', on: e.target.checked});
  mcUpgBind();
  $('#mcBorderF').onsubmit = async e => { e.preventDefault(); await mcAct({op: 'border', size: $('#mcBorder').value || 0}, 'Межу змінено'); mcWorld(true); };
  $('#mcNewF').onsubmit = async e => {
    e.preventDefault();
    const word = window.prompt('Новий світ замість поточного (поточний збережеться в копіях). Щоб підтвердити, напиши НОВИЙ:');
    if (word !== 'НОВИЙ') return;
    await mcAct({op: 'newworld', seed: $('#mcSeed').value, confirm: word}, 'Новий світ створюється…');
    mcWorld(true);
  };
}
