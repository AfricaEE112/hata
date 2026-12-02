"""Запасний інтернет через Wi-Fi: кабель підключений, а інтернету через нього немає — тимчасово пустити інтернет Wi-Fi.

Працює всередині gazda (root), окремим потоком раз на 20 с. g — модуль gazda.

Як уже було без цього модуля: кабель (метрика 1024) важливіший за Wi-Fi (2000). Висмикнули кабель — ядро саме
переходить на Wi-Fi. Але якщо кабель лишається «живим» (лінк є), а інтернету через нього немає — роутер/ONT/
провайдер на кабелі впав, — ядро про це не знає й далі шле все в кабель.

Тут:
  - раз на 20 с перевіряємо інтернет окремо через кабель (сокет прив'язаний до інтерфейсу, SO_BINDTODEVICE, —
    іде маршрутом саме цього інтерфейсу, хоч би який маршрут зараз головний): TCP до 1.1.1.1:443 і 8.8.8.8:53;
  - 3 невдачі поспіль (~1 хв), а через Wi-Fi інтернет є → маршрут за замовчуванням через Wi-Fi з метрикою 10
    (важливіший за кабель). Домашня мережа (сабнет) лишається на кабелі — панель і VidBox удома працюють як були;
  - кабель знову 3 рази поспіль з інтернетом (~1 хв) → прибираємо наш маршрут, усе знову кабелем;
  - події — у ТО й журнал. Маршрут лише в пам'яті ядра: після перезавантаження чи `netplan apply` його немає,
    потік додасть знову, якщо кабель і далі без інтернету.
Вимкнути — панель → мережа → «Запасний інтернет через Wi-Fi» (gazda.json `net_failover`).
"""
import json
import os
import socket
import subprocess
import threading
import time

METRIC = 10
FAILS = 3
OKS = 3
EVERY = 20
TARGETS = (('1.1.1.1', 443), ('8.8.8.8', 53))

S = {'switched': None, 'active': False, 'since': None, 'bad': 0, 'good': 0, 'cable': None, 'wifi': None, 'gw': None,
     'cableOk': None, 'wifiOk': None, 'checked': None, 'last': None}
G = None


def log(msg):
    print('gazda: ' + msg, flush=True)


def wireless(dev):
    return os.path.isdir('/sys/class/net/%s/wireless' % dev)


def routes():
    try:
        out = subprocess.run(['ip', '-j', '-4', 'route', 'show', 'default'], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, timeout=10).stdout
        return json.loads(out or '[]')
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def pick(rs):
    """(кабель, Wi-Fi) — найважливіший не-бездротовий маршрут і маршрут Wi-Fi від DHCP (не наш)."""
    wired = [r for r in rs if r.get('dev') and r.get('gateway') and not wireless(r['dev'])
             and not r['dev'].startswith(('tailscale', 'wg', 'tun'))]
    wifi = [r for r in rs if r.get('dev') and r.get('gateway') and wireless(r['dev']) and r.get('metric') != METRIC]
    key = lambda r: r.get('metric') or 0
    return (min(wired, key=key) if wired else None), (min(wifi, key=key) if wifi else None)


def ours(rs):
    return next((r for r in rs if r.get('metric') == METRIC and r.get('dev') and wireless(r['dev'])), None)


def probe(dev):
    """Чи є інтернет саме через цей інтерфейс."""
    for host, port in TARGETS:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if dev:          # None — звичайним маршрутом, як ходить увесь сервер
                s.setsockopt(socket.SOL_SOCKET, getattr(socket, 'SO_BINDTODEVICE', 25), dev.encode() + b'\0')
            s.settimeout(4)
            s.connect((host, port))
            return True
        except OSError:
            continue
        finally:
            s.close()
    return False


def diag(dev, gw):
    """Чому кабель без інтернету: лінк, швидкість, чи відповідає роутер через кабель, що каже ядро про адаптер."""
    carrier = (open('/sys/class/net/%s/carrier' % dev).read().strip() == '1') if os.path.exists('/sys/class/net/%s/carrier' % dev) else None
    try:
        speed = int(open('/sys/class/net/%s/speed' % dev).read())
    except (OSError, ValueError):
        speed = None
    gw_ok = None
    if gw:
        try:
            gw_ok = subprocess.run(['ping', '-c', '2', '-W', '1', '-I', dev, gw], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=8).returncode == 0
        except (OSError, subprocess.SubprocessError):
            pass
    kern = ''
    try:
        out = subprocess.run(['journalctl', '-k', '--since', '-5min', '-o', 'cat', '-q', '--no-pager'], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, timeout=10).stdout
        lines = [l for l in out.splitlines() if dev in l or 'r8152' in l or 'cdc_ncm' in l or 'ax88179' in l]
        kern = lines[-1][:160] if lines else ''
    except (OSError, subprocess.SubprocessError):
        pass
    bits = ['лінку немає' if carrier is False else 'лінк є' + (', %d Мбіт/с' % speed if speed and speed > 0 else '')]
    if gw_ok is not None:
        bits.append('роутер через кабель відповідає, а далі — ні' if gw_ok else 'роутер через кабель не відповідає')
    if kern:
        bits.append('ядро: ' + kern)
    return '; '.join(bits), {'carrier': carrier, 'speed': speed, 'gwOk': gw_ok, 'kernel': kern}


def dur(sec):
    m = max(1, round(sec / 60))
    return '%d хв' % m if m < 60 else '%d год %d хв' % (m // 60, m % 60) if m % 60 else '%d год' % (m // 60)


def ip(*args):
    try:
        r = subprocess.run(['ip', *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
        return r.returncode == 0, (r.stderr or '').strip()
    except (OSError, subprocess.SubprocessError) as e:
        return False, repr(e)


def loose_rp(dev):
    """Перевірка кабелю йде, поки головний маршрут — Wi-Fi: відповіді приходять кабелем «не тим шляхом». Строгий
    rp_filter (1) їх відкидав би, і кабель ніколи б не «ожив» — ставимо м'який (2, як типово в Ubuntu)."""
    for d in ('all', dev):
        p = '/proc/sys/net/ipv4/conf/%s/rp_filter' % d
        try:
            with open(p) as f:
                if f.read().strip() == '1':
                    with open(p, 'w') as w:
                        w.write('2')
        except OSError:
            pass


def route_add(wifi):
    return ip('route', 'replace', 'default', 'via', wifi['gateway'], 'dev', wifi['dev'], 'metric', str(METRIC), 'proto', 'static')


def route_del(dev):
    return ip('route', 'del', 'default', 'dev', dev, 'metric', str(METRIC))


def ssid(dev):
    try:
        return G.wifi_link(dev).get('ssid') if G else None
    except Exception:
        return None


def event(kind, lvl, text, dur=None, data=None):
    if G is not None and getattr(G, 'HEALTH', None) is not None:
        try:
            import health
            health.note_event(kind, 'net', lvl, text, dur, data)
        except Exception as e:
            log('ТО не записало подію мережі: ' + repr(e))


def enabled():
    try:
        return G.load_state().get('net_failover', True) is not False
    except Exception:
        return True


def back(now, why):
    """Повернути все на кабель (або просто прибрати наш маршрут)."""
    dev = S['wifi'] or (ours(routes()) or {}).get('dev')
    if dev:
        route_del(dev)
    took = now - S['since'] if S['since'] else None
    if why:
        log(why)
        event('net_cable', 'acc', why, took)
    S.update(active=False, since=None, good=0, bad=0, switched=now)


def step(now):
    rs = routes()
    cable, wifi = pick(rs)
    mine = ours(rs)
    if mine and not S['active']:              # лишилось від минулого запуску gazda
        S.update(active=True, since=now)
    S.update(cable=cable and cable['dev'], wifi=(wifi or mine or {}).get('dev'), gw=(wifi or mine or {}).get('gateway'))
    if not enabled():
        if S['active']:
            back(now, 'Запасний інтернет через Wi-Fi вимкнено в панелі — інтернет знову кабелем')
        return
    if not cable or not (wifi or mine):
        # кабель висмикнули (ядро й так іде через Wi-Fi) або Wi-Fi немає — наш маршрут не потрібен
        if S['active']:
            back(now, '' if not cable else 'Wi-Fi зник — запасний маршрут прибрано')
        S.update(bad=0, good=0, cableOk=None, wifiOk=None)
        return
    ok = probe(cable['dev'])
    S.update(cableOk=ok, checked=now)
    if not S['active'] and not ok and probe(None):
        ok = True        # сервер загалом в інтернеті — перемикати нема чого (прив'язана перевірка буває хибною)
    if not S['active']:
        S['bad'] = 0 if ok else S['bad'] + 1
        if S['bad'] < FAILS:
            return
        w = probe(wifi['dev'])
        S['wifiOk'] = w
        if not w:                             # немає ні там, ні там (найчастіше — один роутер без інтернету)
            if S['last'] != 'both':
                log('Інтернету немає ні через кабель, ні через Wi-Fi — чекаю')
                S['last'] = 'both'
            return
        why, wd = diag(cable['dev'], cable.get('gateway'))
        loose_rp(cable['dev'])
        done, err = route_add(wifi)
        if not done:
            log('Не вдалося пустити інтернет через Wi-Fi: ' + err[-200:])
            return
        S.update(active=True, since=now - EVERY * FAILS, good=0, last='wifi', switched=now)
        name = ssid(wifi['dev'])
        msg = 'Кабель без інтернету (%s) — інтернет тимчасово через Wi-Fi%s' % (why, ' «%s»' % name if name else '')
        log(msg)
        event('net_wifi', 'yel', msg, data=dict(wd, cable=cable['dev'], wifi=wifi['dev'], ssid=name))
        return
    # уже на Wi-Fi
    if wifi and not mine:                     # netplan apply / DHCP прибрали наш маршрут — повертаємо
        route_add(wifi)
    elif wifi and mine and mine.get('gateway') != wifi.get('gateway'):
        route_add(wifi)                       # Wi-Fi отримав інший шлюз
    S['good'] = S['good'] + 1 if ok else 0
    if S['good'] >= OKS:
        took = now - S['since'] if S['since'] else 0
        back(now, 'Інтернет через кабель повернувся — знову кабелем (на Wi-Fi був %s)' % dur(took))
        S['last'] = 'cable'


def loop():
    while True:
        try:
            step(int(time.time()))
        except Exception as e:
            log('запасний інтернет: ' + repr(e))
        time.sleep(EVERY)


def start(g):
    global G
    G = g
    threading.Thread(target=loop, daemon=True, name='netfail').start()


def status():
    return {'on': enabled(), 'active': S['active'], 'since': S['since'], 'cable': S['cable'], 'wifi': S['wifi'],
            'cableOk': S['cableOk'], 'wifiOk': S['wifiOk'], 'checked': S['checked'], 'ssid': ssid(S['wifi']) if S['wifi'] else None}


def handle(g, a):
    global G
    G = G or g
    if (a.get('op') or 'status') == 'set':
        with g.LOCK:
            st = g.load_state()
            st['net_failover'] = bool(a.get('on'))
            g.save_state(st)
        if not st['net_failover'] and S['active']:
            back(int(time.time()), 'Запасний інтернет через Wi-Fi вимкнено в панелі — інтернет знову кабелем')
    return status()
