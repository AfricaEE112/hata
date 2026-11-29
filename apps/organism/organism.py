"""Організм: дані з браслета (Mi Band → Mi Fitness → Health Connect → апка «Організм») на Хаті.

Окремий модуль: своя база /var/lib/hata/organism.db, свій ключ, свій API під /api/organism/…
Панель Хати лише підключає його (core/hata.py) і віддає сторінку apps/organism/web/organism.js.

Апка шле сирі записи Health Connect по добах: POST /api/organism/ingest, заголовок X-Hata-Key.
  {"device": "...", "app": "0.1.N", "from": ms, "to": ms, "kinds": ["sleep", "steps", ...],
   "records": [{"k": "sleep", "id": "...", "s": ms, "e": ms, "src": "com.xiaomi.wearable", "stages": [[s, e, type], ...]},
               {"k": "steps"|"distance"|"kcal", "id", "s", "e", "v": число},
               {"k": "hr", "id", "s", "e", "samples": [[ms, bpm], ...]},
               {"k": "rhr"|"spo2"|"hrv", "id", "s", "v"},
               {"k": "exercise", "id", "s", "e", "type": int, "title": "..."}]}
Синхронізація точна: записи з тим самим id замінюються, а записи тих видів (kinds), що лежать у вікні
[from, to), але яких у пакеті вже немає (Mi Fitness їх переписав чи видалив), прибираються.
Підсумки по добах рахуються з сирих записів під час читання: сон належить до доби, коли прокинувся.
"""
import csv
import io
import json
import math
import os
import re
import secrets
import sqlite3
import statistics
import threading
import time

DB_PATH = None
LOCK = threading.Lock()
_con = None

KINDS = ('sleep', 'steps', 'distance', 'kcal', 'hr', 'rhr', 'spo2', 'hrv', 'exercise')
ID_RE = re.compile(r'[A-Za-z0-9_.:\-]{1,80}')
MAX_RECORDS = 5000
MAX_SAMPLES = 20000
DAY_MS = 86400000

# Стадії сну Health Connect (SleepSessionRecord.STAGE_TYPE_*)
ST_AWAKE, ST_SLEEPING, ST_OUT, ST_LIGHT, ST_DEEP, ST_REM, ST_AWAKE_BED = 1, 2, 3, 4, 5, 6, 7

SCHEMA = '''
CREATE TABLE IF NOT EXISTS records(kind TEXT, id TEXT, src TEXT, start INTEGER, end INTEGER, value REAL, data TEXT,
  PRIMARY KEY(kind, id));
CREATE INDEX IF NOT EXISTS ix_records ON records(kind, start);
CREATE TABLE IF NOT EXISTS uploads(ts INTEGER, device TEXT, app TEXT, ip TEXT, wfrom INTEGER, wto INTEGER,
  n INTEGER, added INTEGER, removed INTEGER);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS days(date TEXT PRIMARY KEY, data TEXT, updated INTEGER);
'''


class Bad(Exception):
    pass


def init(data_dir):
    global DB_PATH, _con
    os.makedirs(data_dir, exist_ok=True)
    DB_PATH = os.path.join(data_dir, 'organism.db')
    _con = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=10)
    _con.row_factory = sqlite3.Row
    with LOCK:
        _con.execute('PRAGMA journal_mode=WAL')
        _con.execute('PRAGMA synchronous=NORMAL')
        _con.executescript(SCHEMA)
        if not _con.execute("SELECT 1 FROM meta WHERE k='key'").fetchone():
            _con.execute("INSERT INTO meta(k, v) VALUES('key', ?)", (secrets.token_hex(16),))
        _con.commit()
        v = _con.execute("SELECT v FROM meta WHERE k='days_v'").fetchone()
    if not v or v['v'] != DAYS_V:
        recompute_all()


def q(sql, a=()):
    with LOCK:
        return _con.execute(sql, a).fetchall()


def key():
    return q("SELECT v FROM meta WHERE k='key'")[0]['v']


def new_key():
    k = secrets.token_hex(16)
    with LOCK:
        _con.execute("UPDATE meta SET v=? WHERE k='key'", (k,))
        _con.commit()
    return k


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


def _ms(v):
    v = _num(v)
    # розумні межі: 2015 … завтра
    if v is None or not 1.42e12 < v < time.time() * 1000 + DAY_MS:
        return None
    return int(v)


# ───────────────────────── прийом ─────────────────────────

def _record(r):
    """Запис з апки → рядок бази або None, якщо зіпсований."""
    if not isinstance(r, dict):
        return None
    k, rid = r.get('k'), str(r.get('id') or '')
    if k not in KINDS or not ID_RE.fullmatch(rid):
        return None
    s = _ms(r.get('s'))
    if s is None:
        return None
    e = _ms(r.get('e')) if r.get('e') is not None else s
    if e is None or e < s or e - s > 3 * DAY_MS:
        return None
    src = str(r.get('src') or '')[:80]
    v, data = None, None
    if k == 'sleep':
        st = []
        for x in (r.get('stages') or [])[:500]:
            if isinstance(x, list) and len(x) == 3:
                a, b, t = _ms(x[0]), _ms(x[1]), _num(x[2])
                if a is not None and b is not None and b >= a and t is not None:
                    st.append([a, b, int(t)])
        data = json.dumps(st, separators=(',', ':'))
    elif k == 'hr':
        sm = []
        for x in (r.get('samples') or [])[:MAX_SAMPLES]:
            if isinstance(x, list) and len(x) == 2:
                t, b = _ms(x[0]), _num(x[1])
                if t is not None and b is not None and 20 <= b <= 250:
                    sm.append([t, int(round(b))])
        if not sm:
            return None
        v = sum(b for _, b in sm) / len(sm)
        data = json.dumps(sm, separators=(',', ':'))
    elif k == 'exercise':
        t = _num(r.get('type'))
        v = int(t) if t is not None else 0
        data = json.dumps({'title': str(r.get('title') or '')[:80]}, ensure_ascii=False)
    else:
        v = _num(r.get('v'))
        if v is None or v < 0:
            return None
    return (k, rid, src, s, e, v, data)


def ingest(d, ip=''):
    """Пакет від апки → база. Повертає {added, removed, n}."""
    if not isinstance(d, dict):
        raise Bad('очікую JSON-об’єкт')
    wfrom, wto = _ms(d.get('from')), _ms(d.get('to'))
    if wfrom is None or wto is None or wto <= wfrom or wto - wfrom > 40 * DAY_MS:
        raise Bad('from/to: вікно в мілісекундах, не більше 40 днів')
    raw = d.get('records') or []
    if not isinstance(raw, list) or len(raw) > MAX_RECORDS:
        raise Bad('records: список до %d записів' % MAX_RECORDS)
    kinds = [k for k in (d.get('kinds') or []) if k in KINDS]
    rows = [x for x in map(_record, raw) if x]
    added = removed = 0
    with LOCK:
        cur = _con.cursor()
        for k in kinds:          # що зникло з Health Connect у цьому вікні — прибираємо
            keep = {r[1] for r in rows if r[0] == k}
            for (rid,) in cur.execute('SELECT id FROM records WHERE kind=? AND start>=? AND start<?', (k, wfrom, wto)).fetchall():
                if rid not in keep:
                    cur.execute('DELETE FROM records WHERE kind=? AND id=?', (k, rid))
                    removed += 1
        for row in rows:
            old = cur.execute('SELECT start, end, value, data FROM records WHERE kind=? AND id=?', row[:2]).fetchone()
            if old and tuple(old) == (row[3], row[4], row[5], row[6]):
                continue
            cur.execute('INSERT OR REPLACE INTO records(kind, id, src, start, end, value, data) VALUES(?,?,?,?,?,?,?)', row)
            added += 1
        cur.execute('INSERT INTO uploads(ts, device, app, ip, wfrom, wto, n, added, removed) VALUES(?,?,?,?,?,?,?,?,?)',
                    (int(time.time()), str(d.get('device') or '')[:60], str(d.get('app') or '')[:20], ip[:45],
                     wfrom, wto, len(rows), added, removed))
        cur.execute('DELETE FROM uploads WHERE ts < ?', (int(time.time()) - 90 * 86400,))
        _con.commit()
    _store(_compute(_span_dates(wfrom - DAY_MS, wto + DAY_MS)))
    return {'added': added, 'removed': removed, 'n': len(rows)}


# ───────────────────────── підсумки по добах ─────────────────────────
# Підсумки кожної доби зберігаються в таблиці days (перераховуються після кожного пакета за його вікно),
# щоб статистику можна було будь-коли вивантажити (експорт) без телефона.
DAYS_V = '2'            # змінилась логіка підрахунку → при запуску перераховуємо всі доби
BAND_APPS = ('com.xiaomi.wearable', 'com.mi.health')   # браслет має перевагу над кроками самого телефона


def _date(ms):
    return time.strftime('%Y-%m-%d', time.localtime(ms / 1000))


def _clock(ms):
    return time.strftime('%H:%M', time.localtime(ms / 1000))


def _midnight_ms(date):
    return int(time.mktime(time.strptime(date, '%Y-%m-%d'))) * 1000


def _span_dates(a_ms, b_ms):
    out, t = [], _midnight_ms(_date(a_ms)) + DAY_MS // 2
    while t <= b_ms + DAY_MS // 2:
        out.append(_date(t))
        t += DAY_MS
    return out


def _pick_src(by_src):
    """Одне джерело на добу: браслет, якщо він щось записав, інакше — те, де найбільше."""
    for a in BAND_APPS:
        if by_src.get(a):
            return a
    return max(by_src, key=by_src.get)


def _compute(dates):
    """Рахує підсумки для вказаних діб із сирих записів. Повертає {дата: dict}."""
    if not dates:
        return {}
    lo, hi = _midnight_ms(min(dates)) - 2 * DAY_MS, _midnight_ms(max(dates)) + 3 * DAY_MS
    rows = q('SELECT kind, src, start, end, value, data FROM records WHERE start >= ? AND start < ? ORDER BY start', (lo, hi))
    D = {x: {'date': x} for x in dates}
    add_ = {}                                # (kind, day) → {src: сума}
    hr, singles, ex, sleeps = {}, {}, [], []
    for r in rows:
        k = r['kind']
        if k in ('steps', 'distance', 'kcal'):
            m = add_.setdefault((k, _date(r['start'])), {})
            m[r['src']] = m.get(r['src'], 0) + r['value']
        elif k == 'hr':
            for t, b in json.loads(r['data']):
                hr.setdefault(_date(t), {})[t] = b          # той самий момент з двох записів — один раз
        elif k in ('rhr', 'spo2', 'hrv'):
            singles.setdefault((k, _date(r['start'])), []).append(r['value'])
        elif k == 'exercise':
            ex.append(r)
        elif k == 'sleep':
            sleeps.append(r)

    for (k, day), m in add_.items():
        if day in D:
            src = _pick_src(m)
            D[day][k] = m[src]
            if k == 'steps':
                D[day]['steps_src'] = src

    kept = []                                # тренування, що накладаються більш ніж наполовину, — дублікати
    for r in ex:
        if any(min(r['end'], o['end']) - max(r['start'], o['start']) > (r['end'] - r['start']) / 2 for o in kept):
            continue
        kept.append(r)
        d = D.get(_date(r['start']))
        if d is not None:
            d['workouts'] = d.get('workouts', 0) + 1
            d['workout_min'] = d.get('workout_min', 0) + (r['end'] - r['start']) / 60000

    # сон: сесії, що накладаються, — одна ніч, переписана кілька разів; беремо найкращий запис
    clusters = []
    for r in sleeps:
        if clusters and r['start'] < clusters[-1]['end']:
            clusters[-1]['end'] = max(clusters[-1]['end'], r['end'])
            clusters[-1]['rs'].append(r)
        else:
            clusters.append({'end': r['end'], 'rs': [r]})
    for c in clusters:
        r = max(c['rs'], key=lambda x: (x['src'] in BAND_APPS, len(json.loads(x['data'] or '[]')), x['end'] - x['start']))
        day = _date(r['end'])
        if day not in D:
            continue
        d = D[day]
        stages = json.loads(r['data'] or '[]')
        mins = {}
        for a, b, t in stages:
            mins[t] = mins.get(t, 0) + (b - a) / 60000
        total = (r['end'] - r['start']) / 60000
        awake = mins.get(ST_AWAKE, 0) + mins.get(ST_AWAKE_BED, 0) + mins.get(ST_OUT, 0)
        asleep = total - awake if stages else total
        if asleep > d.get('_longest', 0):
            d['_longest'] = asleep
            d['bedtime'], d['wakeup'] = _clock(r['start']), _clock(r['end'])
            d['_win'] = (r['start'], r['end'])
        for key, v in (('sleep_min', asleep), ('deep_min', mins.get(ST_DEEP, 0)), ('rem_min', mins.get(ST_REM, 0)),
                       ('light_min', mins.get(ST_LIGHT, 0) + mins.get(ST_SLEEPING, 0)), ('awake_min', awake)):
            d[key] = d.get(key, 0) + v
        d['sleeps'] = d.get('sleeps', 0) + 1

    for day, d in D.items():
        samples = hr.get(day) or {}
        if samples:
            bpm = list(samples.values())
            d['hr_avg'], d['hr_min'], d['hr_max'] = round(sum(bpm) / len(bpm)), min(bpm), max(bpm)
        # пульс спокою: із запису, якщо є; інакше — найнижчі 10 % пульсу під час головного сну
        if singles.get(('rhr', day)):
            d['rhr'] = round(statistics.mean(singles[('rhr', day)]))
        elif d.get('_win'):
            a, b = d['_win']
            pool = {**hr.get(_date(a), {}), **samples}
            night = sorted(v for t, v in pool.items() if a <= t <= b)
            if len(night) >= 10:
                low = night[:max(3, len(night) // 10)]
                d['rhr'], d['rhr_sleep'] = round(sum(low) / len(low)), True
        for k in ('spo2', 'hrv'):
            if singles.get((k, day)):
                d[k] = round(statistics.mean(singles[(k, day)]), 1)
        for k in ('steps', 'kcal', 'sleep_min', 'deep_min', 'light_min', 'rem_min', 'awake_min', 'workout_min'):
            if k in d:
                d[k] = round(d[k])
        if 'distance' in d:
            d['distance_km'] = round(d.pop('distance') / 1000, 2)
        for k in [k for k in d if k.startswith('_')]:
            del d[k]
    return D


def _store(D):
    now = int(time.time())
    with LOCK:
        for day, d in D.items():
            if len(d) > 1:
                _con.execute('INSERT OR REPLACE INTO days(date, data, updated) VALUES(?,?,?)',
                             (day, json.dumps(d, ensure_ascii=False, separators=(',', ':')), now))
            else:
                _con.execute('DELETE FROM days WHERE date=?', (day,))
        _con.commit()


def recompute_all():
    span = q('SELECT MIN(start) a, MAX(end) b FROM records')[0]
    if span['a']:
        dates = _span_dates(span['a'] - DAY_MS, span['b'] + DAY_MS)
        for i in range(0, len(dates), 31):
            _store(_compute(dates[i:i + 31]))
    with LOCK:
        _con.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('days_v', ?)", (DAYS_V,))
        _con.commit()


def days(n=30):
    """Останні n діб (новіші першими) з таблиці days."""
    n = max(1, min(int(n), 3650))
    today = _date(time.time() * 1000)
    dates = _span_dates(_midnight_ms(today) - (n - 1) * DAY_MS, _midnight_ms(today))[-n:]
    stored = {r['date']: json.loads(r['data']) for r in q('SELECT date, data FROM days WHERE date >= ?', (dates[0],))}
    return [stored.get(x, {'date': x}) for x in reversed(dates)]


def summary(ds):
    """Середні за період — лише по днях, де дані є."""
    def avg(k, cond=lambda v: True):
        xs = [d[k] for d in ds if d.get(k) is not None and cond(d[k])]
        return (round(sum(xs) / len(xs), 1), len(xs)) if xs else (None, 0)
    sl, nights = avg('sleep_min')
    beds = [d['bedtime'] for d in ds if d.get('bedtime')]
    bed = None
    if beds:      # після 18:00 — «учора», щоб 23:30 і 00:30 дали 00:00
        m = [int(x[:2]) * 60 + int(x[3:]) for x in beds]
        m = [x - 1440 if x >= 1080 else x for x in m]
        a = round(sum(m) / len(m)) % 1440
        bed = {'avg': '%02d:%02d' % (a // 60, a % 60), 'spread_min': max(m) - min(m)}
    steps, sdays = avg('steps', lambda v: v > 0)
    return {
        'days': len(ds), 'sleep_min': sl, 'nights': nights,
        'short_nights': sum(1 for d in ds if d.get('sleep_min') is not None and d['sleep_min'] < 420),
        'bedtime': bed, 'steps': steps, 'step_days': sdays,
        'rhr': avg('rhr')[0], 'spo2': avg('spo2')[0], 'hrv': avg('hrv')[0],
        'workouts': sum(d.get('workouts', 0) for d in ds), 'workout_min': sum(d.get('workout_min', 0) for d in ds),
    }


def _syncs(since):
    """Скільки разів телефон синхронізувався: пакети (по одному на добу), що йшли підряд, — один сеанс."""
    ts = [r['ts'] for r in q('SELECT ts FROM uploads WHERE ts > ? ORDER BY ts', (since,))]
    return sum(1 for i, t in enumerate(ts) if i == 0 or t - ts[i - 1] > 300)


def status():
    last = q('SELECT * FROM uploads ORDER BY rowid DESC LIMIT 1')
    counts = {r['kind']: r['n'] for r in q('SELECT kind, COUNT(*) n FROM records GROUP BY kind')}
    span = q('SELECT MIN(start) a, MAX(end) b FROM records')[0]
    srcs = sorted({r['src'] for r in q('SELECT DISTINCT src FROM records') if r['src']})
    return {
        'last': dict(last[0]) if last else None,
        'syncs_24h': _syncs(int(time.time()) - 86400),
        'counts': counts, 'sources': srcs,
        'first': _date(span['a']) if span['a'] else None, 'latest': _date(span['b']) if span['b'] else None,
    }


# ───────────────────────── експорт ─────────────────────────

COLS = [('date', 'дата'), ('sleep_min', 'сон, хв'), ('deep_min', 'глибокий, хв'), ('light_min', 'легкий, хв'),
        ('rem_min', 'REM, хв'), ('awake_min', 'пробудження, хв'), ('bedtime', 'відбій'), ('wakeup', 'підйом'),
        ('steps', 'кроки'), ('distance_km', 'км'), ('kcal', 'активні ккал'), ('rhr', 'пульс спокою'),
        ('hr_avg', 'пульс сер.'), ('hr_min', 'пульс мін'), ('hr_max', 'пульс макс'), ('spo2', 'SpO2, %'),
        ('hrv', 'HRV, мс'), ('workouts', 'тренувань'), ('workout_min', 'тренування, хв')]


def export(n, fmt):
    """Статистика по добах для вивантаження. fmt: md (текст для ШІ), csv, json. → (байти, тип, ім'я файла)"""
    ds = [d for d in reversed(days(n)) if len(d) > 1]          # старші першими, лише доби з даними
    stamp = time.strftime('%Y-%m-%d')
    if fmt == 'json':
        body = json.dumps({'exported': stamp, 'summary': summary(ds), 'days': ds}, ensure_ascii=False, indent=1)
        return body.encode(), 'application/json; charset=utf-8', 'organism-%s.json' % stamp
    cols = [c for c in COLS if any(d.get(c[0]) is not None for d in ds)] or COLS[:1]
    cell = lambda d, k: '' if d.get(k) is None else str(d[k])
    if fmt == 'csv':
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator='\n')
        w.writerow([h for _, h in cols])
        w.writerows([[cell(d, k) for k, _ in cols] for d in ds])
        return ('\ufeff' + buf.getvalue()).encode(), 'text/csv; charset=utf-8', 'organism-%s.csv' % stamp
    s = summary(ds)
    out = ['# Організм: дані з браслета за %d діб (%s … %s)' % (len(ds), ds[0]['date'] if ds else '—', ds[-1]['date'] if ds else '—'),
           '',
           'Джерело: Xiaomi Smart Band 10 → Mi Fitness → Health Connect → Хата. Вивантажено %s.' % stamp,
           'Як рахується: сон — до доби, коли прокинувся (без пробуджень; кілька записів однієї ночі — один раз);',
           'пульс спокою — середнє найнижчих 10 % пульсу під час головного сну; кроки — з браслета, якщо є, інакше з телефона.',
           'Порожня клітинка — даних немає (браслет не носився або Mi Fitness не передав).',
           '',
           '## Середнє',
           '- сон: %s (ночей %d, коротших за 7 год: %d)' % (_hm(s['sleep_min']), s['nights'], s['short_nights']),
           '- відбій: %s' % ('%s, розкид %s' % (s['bedtime']['avg'], _hm(s['bedtime']['spread_min'])) if s['bedtime'] else '—'),
           '- кроки: %s на день (днів %d)' % (int(s['steps']) if s['steps'] else '—', s['step_days']),
           '- пульс спокою: %s' % (s['rhr'] or '—'),
           '- тренувань: %d, разом %s' % (s['workouts'], _hm(s['workout_min'])),
           '',
           '## По добах',
           '| ' + ' | '.join(h for _, h in cols) + ' |',
           '|' + '---|' * len(cols)]
    out += ['| ' + ' | '.join(cell(d, k) for k, _ in cols) + ' |' for d in ds]
    out += ['', 'Проаналізуй: як я сплю (тривалість, регулярність, фази), активність, пульс спокою — що добре, що погіршується, '
            'з чим це може бути пов’язано і 3–5 конкретних порад. Це не медична діагностика.']
    return ('\n'.join(out) + '\n').encode(), 'text/markdown; charset=utf-8', 'organism-%s.md' % stamp


def _hm(m):
    return '—' if m is None else '%d:%02d' % (m // 60, round(m % 60))


# ───────────────────────── HTTP (викликає core/hata.py) ─────────────────────────

def api_get(path, qs, base_url):
    """GET /api/organism/… під паролем панелі. Повертає об'єкт для JSON або None (не наше)."""
    g = lambda k, d='': qs.get(k, [d])[0]
    if path == '/api/organism/status':
        return status()
    if path == '/api/organism/days':
        try:
            n = int(g('n', '30'))
        except ValueError:
            n = 30
        ds = days(n)
        return {'days': ds, 'summary': summary(ds)}
    if path == '/api/organism/key':
        return {'key': key(), 'url': base_url}
    return None


def api_post(path, d):
    if path == '/api/organism/key':
        return {'ok': True, 'key': new_key()}
    return None
