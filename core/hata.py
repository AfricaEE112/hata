#!/usr/bin/env python3
"""Hata — панель домашнього сервера. Працює від звичайного користувача hata.

До першого налаштування показує майстер (пароль → диски → папки → Tailscale →
ноутбук → готово), потім — панель зі станом сервера. Усе, що потребує root,
просить у gazda (див. gazda.py). Лише стандартна бібліотека Python.

Запуск для перевірки без системи:  HATA_DEMO=1 HATA_PORT=8080 python3 hata.py
"""
import hashlib
import hmac
import http.cookies
import http.server
import json
import math
import mimetypes
import os
import re
import secrets
import shutil
import socket
import sys
import threading
import time
import subprocess
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import files   # noqa: E402 — модуль «Файли» поруч
import house   # noqa: E402 — розділ «Будинок» (заміри від ESP)
import backup  # noqa: E402 — розділ «Копії»
import domain  # noqa: E402 — «Мережа → Домен»: тунель Cloudflare і публічні двері
import health  # noqa: E402 — лише для демо (справжнє ТО — у gazda)
# «Організм» — окремий модуль у apps/organism/ (дані з браслета через телефон)
ORG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'apps', 'organism')
sys.path.insert(0, ORG_DIR)
import organism  # noqa: E402
MC_WEB = os.path.join(os.path.dirname(ORG_DIR), 'minecraft', 'web')     # сторінка «майнкрафт» (керує gazda)

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, 'web')
FONTS = os.path.join(WEB, 'fonts')      # ті самі шрифти, що й у VidBox
DATA = os.environ.get('HATA_DATA', '/var/lib/hata')
CFG = os.path.join(DATA, 'hata.json')
VB_DATA = os.path.join(DATA, 'vidbox')
VB_PORT = 8800
PORT = int(os.environ.get('HATA_PORT', '80'))
DEMO = os.environ.get('HATA_DEMO') == '1'       # без gazda: для перевірки інтерфейсу на будь-якому комп'ютері
BROWSE_ROOTS = ('/srv/disks', '/media', '/mnt', '/home')
SCHEMES = ('чай', 'ніч', 'lain', 'ягода', 'nothing', 'папір')    # кольорові схеми; ті самі імена в hata.css і screen.py
LOCK = threading.Lock()


# ───────────────────────── конфігурація ─────────────────────────

def load():
    try:
        with open(CFG, encoding='utf-8') as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    c.setdefault('secret', secrets.token_hex(16))
    c.setdefault('password_hash', '')
    c.setdefault('setup_done', False)
    c.setdefault('house_key', secrets.token_hex(12))     # ключ для плат ESP (X-Hata-Key)
    c.setdefault('domain', {})     # домен на Cloudflare (core/domain.py): токен API, зона, тунель, публічне ім'я
    return c


def save(c):
    os.makedirs(DATA, exist_ok=True)
    tmp = CFG + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(c, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, CFG)


CONF = load()


def pw_hash(pw, secret):
    return hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), secret.encode(), 120000).hex()


def token():
    h = CONF.get('password_hash')
    return hmac.new(CONF['secret'].encode(), h.encode(), hashlib.sha256).hexdigest() if h else ''


# ───────────────────────── gazda ─────────────────────────

def gazda(req, timeout=900):
    if DEMO:
        return demo_gazda(req)
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(timeout)
    try:
        s.connect('/run/hata/gazda.sock')
        s.sendall((json.dumps(req) + '\n').encode())
        data = b''
        while not data.endswith(b'\n'):
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
        return json.loads(data or b'{}') or {'ok': False, 'error': 'gazda не відповів'}
    except (OSError, ValueError):
        return {'ok': False, 'error': 'Служба gazda не відповідає. На сервері: sudo systemctl restart gazda'}
    finally:
        s.close()


DEMO_STATE = {'mounted': {}, 'ts': 'off', 'limit': 100}


DEMO_MC = {'installed': False}


def demo_mc(req):
    """Імітація сервера Minecraft для перевірки сторінки (CI і HATA_DEMO)."""
    op, m = req.get('op') or 'status', DEMO_MC
    if op == 'versions':
        return {'ok': True, 'latest': '26.3', 'newest': '26.4', 'versions': ['26.4', '26.3', '26.2', '26.1.1']}
    if op == 'install':
        m.update(installed=True, active=True, version=req.get('version') or '26.4', mods=['Lithium 0.20', 'FerriteCore 8.1'],
                 fabric='0.19.2', xmx=req.get('xmx') or '2G', winter=bool(req.get('winter', True)), winterBuilt=bool(req.get('winter', True)),
                 ny=True, backupsOn=True, whitelist=[], ops=[], mem=1610612736, whitelistOn=True, offline=False, auth=False, fabricOn=True, enchant=True, enchantBuilt=True,
                 props={'motd': '§b❄ §fХата §b❄ §7з Новим роком!', 'difficulty': 'normal', 'max-players': '10',
                        'view-distance': '8', 'pvp': 'true', 'gamemode': 'survival'},
                 backups=[{'name': 'world-20261205-0500.tar.gz', 'size': 48 * 1024 ** 2, 'at': int(time.time()) - 3600}])
    if op in ('start', 'stop', 'restart'):
        m['active'] = op != 'stop'
    if op == 'whitelist':
        n = req.get('nick')
        m['whitelist'] = [x for x in m['whitelist'] if x != n] + ([n] if req.get('on') else [])
    if op == 'op':
        n = req.get('nick')
        m['ops'] = [x for x in m['ops'] if x != n] + ([n] if req.get('on') else [])
    if op in ('ny', 'winter', 'enchant'):
        m[op] = bool(req.get('on'))
    if op == 'wlmode':
        m['whitelistOn'] = bool(req.get('on'))
    if op == 'offline':
        m.update(offline=bool(req.get('on')), auth=bool(req.get('on')))
    if op == 'settings':
        m['props'].update(req.get('props') or {})
        if req.get('xmx'):
            m['xmx'] = req['xmx']
        if 'backups' in req:
            m['backupsOn'] = bool(req['backups'])
    if op == 'events':
        m['events'] = bool(req.get('on'))
    if op in ('world', 'pregen', 'border'):
        if op == 'pregen' and req.get('what') == 'start':
            m['pg'] = {'radius': req.get('radius'), 'auto': True, 'at': time.time()}
        if op == 'pregen' and req.get('what') == 'cancel':
            m.pop('pg', None)
        pg = m.get('pg')
        pct = min(100.0, (time.time() - pg['at']) * 2) if pg else None
        return {'ok': True, 'size': 3 * 2 ** 30, 'free': 380 * 2 ** 30, 'seed': '-4172144997902289642', 'chunky': True, 'border': 59999968.0,
                'pregenCfg': pg, 'pregen': {'percent': pct, 'rate': 64.0, 'eta': '7:41:10', 'done': 1000} if pg else None, 'msg': 'ok',
                'upgrade': m.get('upgrade'), 'job': {'state': 'done', 'step': '', 'error': '', 'kind': ''}}
    if op == 'upgcheck':
        tr = {'keep': 1444, 'drop': 98765, 'files': 0} if req.get('x1') is not None else None
        miss = ['Tree Harvester'] if req.get('version') == '26.4' and not m.get('upg_ok') else []
        m['upg_ok'] = True                        # демо: перша перевірка 26.4 — мода ще нема, друга — усе є
        return {'ok': True, 'from': m.get('version'), 'to': req.get('version') or '26.4', 'latest': '26.4', 'missing': miss,
                'fabric': True, 'keep': [req.get('x1'), req.get('z1'), req.get('x2'), req.get('z2')], 'trim': tr,
                'regen': {'radius': 2500, 'x': 0, 'z': 0}, 'pack': '26.3', 'clientMissing': ['xaeros-minimap'] if miss else []}
    if op == 'upgrade':
        if req.get('confirm') != 'ОНОВИТИ':
            return {'ok': False, 'error': 'Підтверди словом ОНОВИТИ'}
        m.update(version=req.get('version'), upgrade={'from': m.get('version'), 'to': req.get('version'), 'backup': 'world-20261212-2130-upgrade-26.4',
                 'keep': [req.get('x1'), req.get('z1'), req.get('x2'), req.get('z2')], 'kept': 1444, 'dropped': 98765, 'radius': req.get('radius'),
                 'at': int(time.time())}, pg={'radius': req.get('radius'), 'auto': True, 'at': time.time()})
        return dict(m, ok=True)
    if op in ('restore', 'newworld'):
        return dict(m, ok=True, msg='ok')
    if op == 'op' and req.get('on') and req.get('nick') not in m['ops']:
        m['ops'].append(req.get('nick'))
        return dict(m, ok=True, msg='%s — адмін' % req.get('nick'))
    if op in ('tree', 'santa', 'gift', 'snow', 'fireworks', 'say', 'cmd', 'event'):
        return {'ok': True, 'msg': 'Executed (демо)'}
    if op == 'upnp':
        return {'ok': True, 'wan': '100.72.14.3', 'cgnat': True}
    if op == 'check':
        return {'ok': True, 'ip': '93.170.1.2', 'online': False}
    if op == 'tunnel':
        w = req.get('what')
        if w == 'connect':
            m['tun'] = time.time()
        if w == 'disconnect':
            m.pop('tun', None)
        t = m.get('tun')
        if not t:
            return {'ok': True, 'installed': False, 'claimed': False, 'job': {'state': 'idle'}}
        if time.time() - t < 6:
            return {'ok': True, 'installed': True, 'claimed': False, 'job': {'state': 'working', 'url': 'https://playit.gg/claim/3f9a1c2b7e', 'step': ''}}
        return {'ok': True, 'installed': True, 'claimed': True, 'active': True, 'job': {'state': 'done'},
                'tunnels': [{'address': 'hata-snowy.gl.joinmc.link', 'type': 'Minecraft Java', 'to': '127.0.0.1:25565', 'disabled': None}]}
    out = {'ok': True, 'port': 25565, 'lan': '192.168.3.200', 'pack': {'minecraft': '26.3', 'installer': 'https://github.com/AfricaEE112/hata/releases/download/mc-installer/HataMinecraft.exe'}, 'job': {'state': 'done' if m['installed'] else 'idle', 'step': '', 'error': ''}}
    out.update(m)
    if m['installed']:
        out['players'] = {'online': 1, 'max': 10, 'names': ['Katamaran']} if m.get('active') else None
        out['log'] = ['[12:00:01] [Server thread/INFO]: Done (8.214s)! For help, type "help"',
                      '[12:03:44] [Server thread/INFO]: Katamaran joined the game'] if m.get('active') else []
    return out


def demo_gazda(req):
    """Імітація gazda для перевірки інтерфейсу без root і без справжніх дисків."""
    d, G = req.get('do'), 1024 ** 3
    if d == 'disks':
        return {'ok': True, 'disks': [
            {'dev': '/dev/nvme0n1p2', 'size': 512 * G, 'fs': 'ext4', 'label': '', 'uuid': 'sys-1', 'mountpoint': '/',
             'model': 'SSD 512GB', 'usb': False, 'system': True, 'name': None},
            {'dev': '/dev/sda1', 'size': 2000 * G, 'fs': 'ntfs', 'label': 'Media', 'uuid': 'A1B2-C3D4', 'mountpoint': '',
             'model': 'ST2000LM015', 'usb': False, 'system': False, 'name': DEMO_STATE['mounted'].get('A1B2-C3D4')},
            {'dev': '/dev/sdb1', 'size': 3000 * G, 'fs': 'ext4', 'label': 'archive', 'uuid': 'E5F6-0718', 'mountpoint': '',
             'model': 'WD30EFRX', 'usb': True, 'system': False, 'name': DEMO_STATE['mounted'].get('E5F6-0718')},
            {'dev': '/dev/sdc1', 'size': 3000 * G, 'fs': 'ntfs', 'label': 'Новий том', 'uuid': '7012A44612A41360', 'mountpoint': '',
             'model': 'ST33000650NS', 'usb': True, 'system': False, 'name': DEMO_STATE['mounted'].get('7012A44612A41360'),
             'src': '/dev/disk/by-hata/7012A44612A41360', 'ghost': ['zfs_member «F_Pool»']}]}
    if d == 'mount':
        DEMO_STATE['mounted'][req['uuid']] = req['name']
        os.makedirs(os.path.join(DEMO_ROOT, req['name'], 'Фільми'), exist_ok=True)
        os.makedirs(os.path.join(DEMO_ROOT, req['name'], 'Аніме'), exist_ok=True)
        return {'ok': True, 'path': '/srv/disks/' + req['name']}
    if d == 'mc':
        return demo_mc(req)
    if d == 'share':
        if req.get('op') == 'enable':
            time.sleep(2)
            DEMO_STATE['share'] = True
        if req.get('op') == 'disable':
            DEMO_STATE['share'] = False
        on = DEMO_STATE.get('share', False)
        return {'ok': True, 'enabled': on, 'installed': on, 'user': 'hata',
                'shares': [{'name': n, 'path': '/srv/disks/' + n} for n in DEMO_STATE['mounted'].values()] if on else []}
    if d == 'static_ip':
        if req.get('op') == 'set':
            time.sleep(2)
            DEMO_STATE['static'] = {'iface': req.get('iface'), 'ip': req.get('ip')}
        if req.get('op') == 'clear':
            DEMO_STATE['static'] = {}
        return {'ok': True, 'static': DEMO_STATE.get('static') or {}}
    if d == 'net_failover':
        if req.get('op') == 'set':
            DEMO_STATE['failover'] = bool(req.get('on'))
        on = DEMO_STATE.get('failover', True)
        return {'ok': True, 'on': on, 'active': False, 'since': None, 'cable': 'enx00e04c680001', 'wifi': 'wlo1',
                'cableOk': True, 'wifiOk': None, 'checked': int(time.time()), 'ssid': 'Хатній'}
    if d == 'timezone':
        DEMO_STATE['tz'] = req.get('tz')
        return {'ok': True, 'tz': req.get('tz')}
    if d == 'unmount':
        DEMO_STATE['mounted'] = {k: v for k, v in DEMO_STATE['mounted'].items() if v != req.get('name')}
        return {'ok': True}
    if d == 'tunnel':
        op = req.get('op')
        if op in ('up', 'down'):
            DEMO_STATE['tunnel'] = op == 'up'
        on = DEMO_STATE.get('tunnel', False)
        return {'ok': True, 'installed': on, 'active': on, 'ready': on, 'configured': on}
    if d == 'tailscale':   # off → (up) чекає входу → (up ще раз) працює
        if req.get('op') == 'up':
            DEMO_STATE['ts'] = 'Running' if DEMO_STATE['ts'] == 'NeedsLogin' else 'NeedsLogin'
        if req.get('op') == 'https':
            DEMO_STATE['https'] = True
        st = DEMO_STATE['ts']
        if st == 'off':
            return {'ok': True, 'installed': False}
        run = st == 'Running'
        return {'ok': True, 'installed': True, 'state': st, 'name': 'hata.tail1234.ts.net' if run else '',
                'ips': ['100.64.0.7'] if run else [], 'url': '' if run else 'https://login.tailscale.com/a/demo123', 'https': bool(run and DEMO_STATE.get('https'))}
    if d == 'battery_limit':
        DEMO_STATE['limit'] = req['value']
        return {'ok': True, 'limit': req['value']}
    if d == 'wifi':
        op = req.get('op')
        if op == 'scan':
            time.sleep(1)
            return {'ok': True, 'iface': 'wlo1', 'networks': [
                {'ssid': 'Дім', 'signal': -45, 'secure': True, 'band': '5 ГГц'},
                {'ssid': 'TP-Link_4F2A', 'signal': -68, 'secure': True, 'band': '2,4 ГГц'},
                {'ssid': 'Кав\'ярня', 'signal': -81, 'secure': False, 'band': '2,4 ГГц'}]}
        if op == 'connect':
            time.sleep(2)
            if len(req.get('password') or '') < 8:
                return {'ok': False, 'error': 'Не вдалося підключитися до «%s». Перевір пароль.' % req.get('ssid')}
            DEMO_STATE['wifi'] = req['ssid']
        if op == 'forget':
            DEMO_STATE['wifi'] = None
        w = DEMO_STATE.get('wifi')
        return {'ok': True, 'iface': 'wlo1', 'ssid': w, 'signal': -45 if w else None, 'saved': w}
    if d == 'journal':
        now = int(time.time())
        lines = [{'t': now - 90000, 'unit': 'hata', 'msg': 'Hata: панель на порту 80', 'lvl': ''},
                 {'t': now - 1300, 'unit': 'vidbox', 'msg': 'anilist: Frieren — опис і жанри збережено', 'lvl': ''},
                 {'t': now - 900, 'unit': 'vidbox', 'msg': 'Субтитри ШІ: Frieren 07 — розпізнавання 61 %, переклад Gemma 4 26B (локально, ПК 192.168.3.50), '
                  'глосарій тайтлу 34 записи + набір «Аніме»; аналіз серії: 6 персонажів, 12 авто-термінів (довгий рядок — має переноситись)', 'lvl': ''},
                 {'t': now - 340, 'unit': 'gazda', 'msg': 'mount media → /srv/disks/media', 'lvl': ''},
                 {'t': now - 60, 'unit': 'vidbox', 'msg': 'Traceback: OSError [Errno 5] Input/output error', 'lvl': 'red'},
                 {'t': now - 2, 'unit': 'vidbox', 'msg': 'GET /api/anime 200', 'lvl': ''}]
        src = req.get('src') or ''
        lines = [l for l in lines if not src or l['unit'] == src]
        if src in ('', 'події'):
            lines += [{'t': e['ts'], 'unit': 'події', 'msg': e['text'], 'lvl': e['lvl'], 'kind': e['kind']}
                      for e in health.events(demo_health(), '1y', None, req.get('n') or 14)]
        lines.sort(key=lambda l: l['t'])
        return {'ok': True, 'lines': lines[-(req.get('n') or 14):]}
    if d == 'health':
        st = demo_health()
        if req.get('op') == 'set_limits':
            cur = health.limits_static(st)
            st.set_meta('limits', health.DEFAULT_LIMITS if req.get('reset') else dict(cur, **health.clean_limits(req.get('limits'))))
            req = dict(req, op='limits')
        try:
            if req.get('op') == 'set_energy':
                st.set_meta('energy', health.energy_set(st.meta('energy'), req, st))
                req = dict(req, op='energy')
            return dict(ok=True, **health.handle(st, req))
        except ValueError as e:
            return {'ok': False, 'error': str(e)}
    if d == 'update_check':
        return {'ok': True, 'version': 'cd4bff2 2026-11-19T15:00:00+02:00', 'commits': [
            {'hash': 'a1f3c2e', 'msg': 'Аніме: опис і жанри в апці'},
            {'hash': '7b9e011', 'msg': 'Майстер: швидкі кліки по теках'}]}
    if d == 'disk_health':
        if req.get('op') == 'sleep':
            DEMO_STATE.setdefault('sleep', {})[req.get('dev')] = req.get('minutes')
        if req.get('op') == 'ai_awake':
            DEMO_STATE['ai_awake'] = bool(req.get('on'))
        if req.get('op') == 'idle3':
            if req.get('value') is not None:
                DEMO_STATE['idle3'] = 0 if req['value'] == 'off' else req['value']
            v = DEMO_STATE.get('idle3', 80)
            return {'ok': True, 'idle3': v, 'idle3Text': 'вимкнено' if v == 0 else '%g с' % (v / 10) if v <= 128 else '%g хв' % ((v - 128) / 2),
                    'changed': req.get('value') is not None,
                    'note': 'Нове значення діє після повного вимкнення диска: вимкни док з розетки на 10 с (перезавантаження Хати не досить).' if req.get('value') is not None else ''}
        sl = DEMO_STATE.get('sleep', {})
        names = list(DEMO_STATE['mounted'].values())
        disks = [{'dev': '/dev/nvme0n1', 'names': ['система'], 'model': 'SAMSUNG MZVL2512HCJQ', 'serial': 'S6X1', 'size': 512 * G, 'rot': False,
                  'usb': False, 'system': True, 'loop': False, 'sleep': 0, 'idle': 3, 'sleepable': False, 'usage': {},
                  'smart': {'state': 'active', 'passed': True, 'temp': 41, 'hours': 6120, 'cycles': 1830, 'life': 96, 'media_errors': 0, 'spare': 100, 'at': time.time() - 120}}]
        if names:
            disks.append({'dev': '/dev/sda', 'names': names[:1], 'model': 'WDC WD20SPZX-22UA7T0', 'serial': 'WD-WX1', 'size': 2000 * G, 'rot': True,
                          'usb': True, 'system': False, 'loop': False, 'sleep': sl.get('/dev/sda', -1), 'tuned': None, 'idle': 140, 'sleepable': True,
                          'usage': {names[0]: {'total': 2000 * G, 'free': 640 * G}},
                          'smart': {'state': 'active', 'passed': True, 'temp': 38, 'hours': 14656, 'cycles': 6256, 'load_cycles': 599144, 'crc': 3, 'form': '2.5 inches', 'realloc': 0, 'pending': 0, 'uncorrect': 0, 'at': time.time() - 200}})
        if len(names) > 1:
            disks.append({'dev': '/dev/sdb', 'names': names[1:2], 'model': 'TOSHIBA MQ04ABF100', 'serial': 'TOS1', 'size': 1000 * G, 'rot': True,
                          'usb': True, 'system': False, 'loop': False, 'sleep': sl.get('/dev/sdb', -1), 'tuned': None, 'idle': 5400, 'sleepable': True,
                          'usage': {names[1]: {'total': 1000 * G, 'free': 120 * G}},
                          'smart': {'state': 'standby', 'passed': True, 'temp': 44, 'hours': 30311, 'cycles': 9800, 'load_cycles': 812500, 'realloc': 16, 'pending': 2, 'uncorrect': 0, 'crc': 0, 'at': time.time() - 900}})
        return {'ok': True, 'disks': disks, 'choices': [-1, 0, 10, 20, 30, 60, 120], 'aiAwake': DEMO_STATE.get('ai_awake', True), 'aiKeep': names[:1]}
    if d == 'status':
        return {'ok': True, 'host': 'hata', 'uptime': 93784, 'load': 0.42, 'cpus': 8, 'cpu_model': '11th Gen Intel(R) Core(TM) i5-1135G7 @ 2.40GHz', 'temp': 47.5,
                'mem': {'total': 8 * G, 'avail': 5.6 * G}, 'os': 'Ubuntu 24.04.1 LTS', 'version': 'cd4bff2 2026-11-19T15:00:00+02:00', 'tz': DEMO_STATE.get('tz', 'Europe/Kyiv'),
                'battery': {'pct': 80, 'ac': True, 'status': 'Not charging', 'limit': DEMO_STATE['limit'], 'limitSupported': True},
                'root': {'total': 512 * G, 'free': 430 * G},
                'disks': [{'name': n, 'path': '/srv/disks/' + n, 'mounted': True, 'total': 2000 * G, 'free': (600 + 900 * i) * G}
                          for i, n in enumerate(DEMO_STATE['mounted'].values())],
                'services': {'vidbox': 'active' if CONF.get('setup_done') else 'inactive', 'hata': 'active', 'hata-screen': 'active'}}
    return {'ok': True}


DEMO_HEALTH = []


def demo_health():
    """Демо ТО: 35 днів правдоподібних замірів (створюються один раз за запуск, ~2 с)."""
    with LOCK:
        if not DEMO_HEALTH:
            DEMO_HEALTH.append(health.demo_fill(os.path.join(DATA, 'health-demo.db')))
    return DEMO_HEALTH[0]


DEMO_ROOT = os.path.join(DATA, 'demo-disks')
DISKS_ROOT = '/srv/disks'
if DEMO:
    BROWSE_ROOTS = (DEMO_ROOT,)
    files.ROOT = DEMO_ROOT
    files.DEMO = True
    DISKS_ROOT = DEMO_ROOT
    backup.MOUNTED = False


# ───────────────────────── копії ─────────────────────────
# Щодня у вибраний час: налаштування й бази Хати (/var/lib/hata без кешів) і вибрані теки → «Копії Хати» на іншому диску.

BK_DEFAULT = {'target': '', 'folders': [], 'time': '03:30', 'keep': 14, 'last': None}


def bk_conf():
    return dict(BK_DEFAULT, **(CONF.get('backup') or {}))


def bk_sources(c):
    src = [('hata', DATA)]
    for f in c['folders']:
        label = os.path.basename(f.rstrip('/')) or 'тека'
        while any(l == label for l, _ in src):
            label += '+'
        src.append((label, f))
    return src


def bk_done(info, err):
    with LOCK:
        c = bk_conf()
        c['last'] = {'at': int(time.time()), 'ok': err is None and not (info or {}).get('errors'), 'error': err,
                     **({k: info[k] for k in ('name', 'took', 'files', 'bytes', 'copied', 'linked', 'errors', 'errorList', 'links')} if info else {})}
        CONF['backup'] = c
        save(CONF)
    print('Копії: %s' % ('готово — %s, %d файлів' % (info['name'], info['files']) if info else 'не вдалося: %s' % err), flush=True)


def bk_start():
    c = bk_conf()
    if not c['target']:
        return {'ok': False, 'error': 'Спершу вибери диск для копій'}
    target = os.path.join(DISKS_ROOT, c['target'])
    if not backup.start(target, bk_sources(c), int(c['keep']), bk_done):
        return {'ok': False, 'error': 'Копія вже робиться'}
    return {'ok': True}


def bk_scheduler():
    """Раз на хвилину: настав час і сьогодні ще не копіювали — копіюємо (сервер був вимкнений о 03:30 — зробимо, щойно ввімкнеться)."""
    while True:
        time.sleep(60)
        try:
            c = bk_conf()
            if not c['target'] or backup.JOB['running']:
                continue
            now = time.localtime()
            last = (c.get('last') or {}).get('at') or 0
            if time.strftime('%H:%M', now) >= c['time'] and time.strftime('%Y-%m-%d', time.localtime(last)) != time.strftime('%Y-%m-%d', now):
                bk_start()
        except Exception as e:
            print('Копії: планувальник:', repr(e), flush=True)


def bk_status():
    c = bk_conf()
    target = os.path.join(DISKS_ROOT, c['target']) if c['target'] else ''
    try:
        disks = sorted(n for n in os.listdir(DISKS_ROOT) if os.path.isdir(os.path.join(DISKS_ROOT, n)) and (DEMO or os.path.ismount(os.path.join(DISKS_ROOT, n))))
    except OSError:
        disks = []
    try:
        du = shutil.disk_usage(target) if target else None
    except OSError:
        du = None
    snaps = backup.snapshots(target) if target else []
    return {'conf': c, 'disks': disks, 'root': DISKS_ROOT, 'job': dict(backup.JOB), 'snapshots': snaps[:30],
            'free': du.free if du else None, 'total': du.total if du else None, 'data': DATA,
            'next': None if not c['target'] else c['time']}


def bk_save(d):
    c = bk_conf()
    if 'target' in d:
        t = str(d['target'] or '')
        if t and not os.path.isdir(os.path.join(DISKS_ROOT, t)):
            return {'ok': False, 'error': 'Диск не знайдено'}
        c['target'] = t
    if 'folders' in d:
        fs = []
        for f in d['folders'] if isinstance(d['folders'], list) else []:
            f = os.path.realpath(str(f))
            if not os.path.isdir(f) or not any(f == r or f.startswith(r + os.sep) for r in BROWSE_ROOTS):
                return {'ok': False, 'error': 'Теки не знайдено: %s' % f}
            if f not in fs:
                fs.append(f)
        c['folders'] = fs
    if 'time' in d:
        if not re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d', str(d['time'])):
            return {'ok': False, 'error': 'Час — у вигляді 03:30'}
        c['time'] = d['time']
    if 'keep' in d:
        try:
            c['keep'] = max(1, min(90, int(d['keep'])))
        except (TypeError, ValueError):
            return {'ok': False, 'error': 'Скільки копій тримати — число'}
    with LOCK:
        CONF['backup'] = c
        save(CONF)
    return {'ok': True}


SIDE = {'at': 0, 'sleep': {}, 'model': {}, 'purged': 0}


def files_side():
    """Бічна панель провідника: диски з роллю й станом сну, обране, кошик."""
    now = time.time()
    if now - SIDE['purged'] > 6 * 3600:            # старе з кошика (30 днів) — геть, не частіше кількох разів на добу
        SIDE['purged'] = now
        threading.Thread(target=files.purge_old, daemon=True).start()
    if now - SIDE['at'] > 20:
        r = gazda({'do': 'disk_health', 'op': 'status'}, 15)
        if r.get('disks'):
            SIDE['at'] = now
            SIDE['sleep'], SIDE['model'] = {}, {}
            for d in r['disks']:
                for n in d.get('names') or []:
                    st = (d.get('smart') or {}).get('state')
                    SIDE['sleep'][n] = st == 'standby'
                    SIDE['model'][n] = d.get('model') or ''
    target = bk_conf()['target']
    lib = set()
    try:
        with open(os.path.join(VB_DATA, 'config.json'), encoding='utf-8') as f:
            vc = json.load(f)
        for x in list(vc.get('folders') or []) + [vc.get('anime_folder') or '']:
            x = str(x or '')
            if x.startswith(DISKS_ROOT + '/'):
                lib.add(x[len(DISKS_ROOT) + 1:].split('/')[0])
    except (OSError, ValueError):
        pass
    out = []
    for d in files.disks():
        roles = (['бібліотека'] if d['name'] in lib else []) + (['копії'] if d['name'] == target else [])
        out.append(dict(d, roles=roles, asleep=SIDE['sleep'].get(d['name']), model=SIDE['model'].get(d['name'], '')))
    fav = [x for x in CONF.get('fav') or [] if os.path.isdir(x)]
    tr = files.trash_list()
    return {'disks': out, 'fav': fav, 'trash': {'n': len(tr['items']), 'size': tr['size']}}


def vidbox_rescan():
    """Після завантажень і перенесень — попросити VidBox переглянути теки (той самий секрет і пароль, тож той самий токен)."""
    def go():
        try:
            req = urllib.request.Request('http://127.0.0.1:%d/api/rescan' % VB_PORT, data=b'{}', method='POST',
                                         headers={'Content-Type': 'application/json', 'Cookie': 'vb=' + token()})
            urllib.request.urlopen(req, timeout=300).read()
        except OSError:
            pass
    threading.Thread(target=go, daemon=True).start()


# ───────────────────────── VidBox ─────────────────────────

def write_vidbox(folders, anime):
    """Майстер налаштовує VidBox: папки, аніме й той самий пароль, що в Hata
    (VidBox хешує пароль так само, тож досить дати йому той самий секрет і хеш)."""
    os.makedirs(VB_DATA, exist_ok=True)
    p = os.path.join(VB_DATA, 'config.json')
    try:
        with open(p, encoding='utf-8') as f:
            vb = json.load(f)
    except (OSError, ValueError):
        vb = {}
    vb['folders'] = folders
    vb['anime_folder'] = anime or ''
    vb['open_browser'] = False
    vb.setdefault('theme', 'hata')      # VidBox під Хатою — у кольорах панелі
    vb['secret'] = CONF['secret']
    vb['password_hash'] = CONF['password_hash']
    with open(p + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(vb, f, ensure_ascii=False, indent=1)
    os.replace(p + '.tmp', p)


def list_dirs(path):
    path = os.path.realpath(path or '')
    roots = [r for r in BROWSE_ROOTS if os.path.isdir(r)]
    if not path or not any(path == r or path.startswith(r + os.sep) for r in roots):
        return {'path': '', 'dirs': [{'name': r, 'path': r} for r in roots]}
    try:
        names = sorted((n for n in os.listdir(path) if not n.startswith('.') and os.path.isdir(os.path.join(path, n))),
                       key=str.lower)
    except OSError:
        names = []
    up = os.path.dirname(path) if path not in roots else ''
    return {'path': path, 'up': up, 'dirs': [{'name': n, 'path': os.path.join(path, n)} for n in names[:500]]}


# ───────────────────────── живі цифри для панелі ─────────────────────────
# Читаємо /proc і /sys самі (без gazda) — це дешево, тож панель питає щосекунди-дві.

CPU_LAST = [0, 0]


def cpu_percent():
    try:
        with open('/proc/stat') as f:
            v = [int(x) for x in f.readline().split()[1:]]
    except (OSError, ValueError):
        return None
    idle, total = v[3] + (v[4] if len(v) > 4 else 0), sum(v)
    with LOCK:
        di, dt = idle - CPU_LAST[0], total - CPU_LAST[1]
        CPU_LAST[:] = [idle, total]
    return round(100 * (1 - di / dt)) if dt > 0 else None


def read_int(path):
    try:
        with open(path) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def live():
    mem = {}
    try:
        with open('/proc/meminfo') as f:
            for line in f:
                k, _, v = line.partition(':')
                if k in ('MemTotal', 'MemAvailable', 'SwapTotal', 'SwapFree'):
                    mem[k] = int(v.split()[0]) * 1024
    except OSError:
        pass
    temp = None
    base = '/sys/class/thermal'
    for z in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        t = read_int(os.path.join(base, z, 'temp'))
        try:
            kind = open(os.path.join(base, z, 'type')).read().strip()
        except OSError:
            kind = ''
        if t is not None and (temp is None or kind.startswith('x86_pkg')):
            temp = round(t / 1000, 1)
            if kind.startswith('x86_pkg'):
                break
    rx = tx = 0
    try:
        with open('/proc/net/dev') as f:
            for line in f.readlines()[2:]:
                name, _, v = line.partition(':')
                name, v = name.strip(), v.split()
                if name != 'lo' and not name.startswith(('docker', 'veth', 'br-')) and len(v) > 8:
                    rx += int(v[0])
                    tx += int(v[8])
    except (OSError, ValueError):
        pass
    if DEMO:                      # у демо — вигаданий трафік і температура, щоб графіки жили
        temp = temp if temp is not None else 41.0
        DEMO_NET[0] += int(abs(math.sin(time.time() / 9)) * 6e6 + secrets.randbelow(1500000))
        rx += DEMO_NET[0]
    return {'cpu': cpu_percent(), 'temp': temp, 'time': int(time.time()), 'net': {'rx': rx, 'tx': tx},
            'mem': {'total': mem.get('MemTotal', 0), 'avail': mem.get('MemAvailable', 0)},
            'swap': {'total': mem.get('SwapTotal', 0), 'free': mem.get('SwapFree', 0)}}


# ───────────────────────── мережа: інтерфейси й швидкість ─────────────────────────

def sysread(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ''


def net_ifaces():
    """Що є в мережі: кабель, Wi-Fi, телефон, Tailscale — з швидкістю лінку й USB (для діагностики)."""
    if DEMO:
        return {'route': 'enx00e04c680001', 'ifaces': [
            {'name': 'enx00e04c680001', 'kind': 'cable', 'up': True, 'ips': ['192.168.1.20'], 'speed': 1000, 'usb': 5000, 'driver': 'r8152'},
            {'name': 'wlo1', 'kind': 'wifi', 'up': DEMO_STATE.get('wifi') is not None, 'ips': ['192.168.1.21'] if DEMO_STATE.get('wifi') else []}]}
    addrs = {}
    try:
        out = subprocess.run(['ip', '-j', '-4', 'addr'], stdout=subprocess.PIPE, text=True, timeout=5).stdout
        for i in json.loads(out or '[]'):
            addrs[i['ifname']] = [a['local'] for a in i.get('addr_info', [])]
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    route = ''
    try:
        out = subprocess.run(['ip', '-j', 'route', 'get', '1.1.1.1'], stdout=subprocess.PIPE, text=True, timeout=5).stdout
        route = (json.loads(out or '[{}]') or [{}])[0].get('dev', '')
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    res = []
    for n in sorted(os.listdir('/sys/class/net')):
        if n == 'lo' or n.startswith(('docker', 'veth', 'br-', 'virbr')):
            continue
        base = '/sys/class/net/' + n
        dev = os.path.realpath(base + '/device') if os.path.exists(base + '/device') else ''
        drv = os.path.basename(os.path.realpath(base + '/device/driver')) if dev else ''
        if os.path.isdir(base + '/wireless') or os.path.exists(base + '/phy80211'):
            kind = 'wifi'
        elif n.startswith('tailscale'):
            kind = 'tailscale'
        elif drv in ('rndis_host', 'cdc_ether', 'ipheth') or n.startswith('usb'):
            kind = 'phone'
        elif dev:
            kind = 'cable'
        else:
            continue
        up = sysread(base + '/operstate') in ('up', 'unknown') and bool(addrs.get(n))
        i = {'name': n, 'kind': kind, 'up': up, 'ips': addrs.get(n, []), 'driver': drv}
        if kind == 'cable' and up:
            sp = sysread(base + '/speed')
            i['speed'] = int(sp) if sp.lstrip('-').isdigit() and int(sp) > 0 else None
        if '/usb' in dev:                # швидкість USB-шини: 480 = USB 2.0, 5000+ = USB 3
            sp = sysread(os.path.dirname(dev) + '/speed')
            i['usb'] = int(float(sp)) if sp.replace('.', '', 1).isdigit() else None
        res.append(i)
    return {'route': route, 'ifaces': res}


SPEED_LOCK = threading.Lock()


def speedtest():
    """Швидкість інтернету: затримка (найкраща з 3) і завантаження до ~10 с з Cloudflare."""
    if DEMO:
        time.sleep(3)
        return {'ok': True, 'mbit': 94.2, 'ms': 18, 'dev': 'enx00e04c680001'}
    if not SPEED_LOCK.acquire(blocking=False):
        return {'ok': False, 'error': 'Перевірка вже йде'}
    try:
        # curl — той самий, що й у терміналі: Cloudflare його пускає, а запити з Python часом відкидає (403)
        def curl(url, fmt, limit):
            r = subprocess.run(['curl', '-o', '/dev/null', '-s', '--max-time', str(limit), '-w', fmt, url],
                               stdout=subprocess.PIPE, text=True, timeout=limit + 5)
            return r.stdout.split()
        base = 'https://speed.cloudflare.com/__down?bytes='
        ms = []
        for _ in range(3):
            code, conn = curl(base + '1000', '%{http_code} %{time_connect}', 8)
            if code == '000':
                return {'ok': False, 'error': 'Немає зв\'язку з інтернетом'}
            ms.append(float(conn) * 1000)
        # 25 МБ: більші шматки Cloudflare відкидає (403); на 100 Мбіт це ~2 с, на повільному — обріже --max-time
        code, speed = curl(base + '25000000', '%{http_code} %{speed_download}', 12)
        if code not in ('200', '000'):
            return {'ok': False, 'error': 'Сервер перевірки (Cloudflare) відповів %s — спробуй пізніше' % code}
        return {'ok': True, 'mbit': round(float(speed) * 8 / 1e6, 1), 'ms': round(min(ms)), 'dev': net_ifaces()['route']}
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return {'ok': False, 'error': 'Не вдалося перевірити швидкість (%s)' % e}
    finally:
        SPEED_LOCK.release()


UPDATES = {'at': 0, 'data': None}
DEMO_NET = [0]


def updates(force=False):
    """Що нового на GitHub — питаємо gazda не частіше ніж раз на 10 хвилин."""
    if force or not UPDATES['data'] or time.time() - UPDATES['at'] > 600:
        UPDATES['data'] = gazda({'do': 'update_check'}, 660)
        UPDATES['at'] = time.time()
    return UPDATES['data']


def lan_ips():
    if DEMO:
        return ['192.168.1.20']
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('10.255.255.255', 1))
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return ips


# ───────────────────────── домен і тунель ─────────────────────────

def domain_status():
    """Для сторінки «Домен»: що налаштовано в Cloudflare, чи працює cloudflared на Хаті, чи відповідає адреса ззовні."""
    d = CONF.get('domain') or {}
    st = {'configured': bool(d.get('tunnel')), 'host': d.get('host', ''), 'zone': d.get('zone', ''), 'sub': d.get('sub', 'api'),
          'public': sorted(p for _, p in domain.PUBLIC), 'local': gazda({'do': 'tunnel', 'op': 'status'}, 20)}
    pn = d.get('panel') or {}
    st['panel'] = {'host': pn['host'], 'emails': pn.get('emails', []), 'team': pn.get('team', '')} if pn.get('aud') else None
    if st['configured']:
        try:
            st['remote'] = domain.remote(d)
        except domain.Bad as e:
            st['remote'] = {'status': 'помилка', 'error': str(e)}
        st['reachable'] = None if DEMO else domain.reachable(d['host'])
    return st


def domain_connect(d):
    try:
        prev = CONF.get('domain') or {}
        cfg, run_token = domain.connect(d.get('token') or prev.get('token', ''), d.get('sub'), d.get('zone'), prev)
    except domain.Bad as e:
        return {'ok': False, 'error': str(e)}
    with LOCK:
        CONF['domain'] = cfg
        save(CONF)
    r = gazda({'do': 'tunnel', 'op': 'up', 'token': run_token}, 1200)
    if r.get('ok') is False:
        return {'ok': False, 'error': 'У Cloudflare все готово, але на Хаті тунель не запустився: ' + r.get('error', '')}
    return dict(ok=True, **domain_status())


def domain_disconnect():
    r = gazda({'do': 'tunnel', 'op': 'down'}, 120)
    errs = domain.disconnect(CONF['domain']) if (CONF.get('domain') or {}).get('tunnel') else []
    with LOCK:
        CONF['domain'] = {}
        save(CONF)
    warn = ([r['error']] if r.get('ok') is False else []) + errs
    return {'ok': True, 'warn': ' '.join(warn)[:500]}


def domain_panel(d):
    """Панель з інтернету за Cloudflare Access: увімкнути, змінити список запрошених, вимкнути."""
    cfg = dict(CONF.get('domain') or {})
    if not cfg.get('tunnel'):
        return {'ok': False, 'error': 'Спершу підключи домен'}
    op = d.get('op')
    emails = d.get('emails') if isinstance(d.get('emails'), list) else []
    try:
        if op == 'panel_on':
            domain.panel_on(cfg, emails, d.get('sub') or 'hata')
            warn = ''
        elif op == 'panel_emails':
            if not cfg.get('panel'):
                return {'ok': False, 'error': 'Панель з інтернету не відкрито'}
            domain.panel_emails(cfg, emails)
            warn = ''
        else:
            warn = ' '.join(domain.panel_off(cfg))[:500]
    except domain.Bad as e:
        return {'ok': False, 'error': str(e)}
    with LOCK:
        CONF['domain'] = cfg
        save(CONF)
    return dict(ok=True, warn=warn, **domain_status())


def public_url():
    """https://<ім'я>.<домен>, якщо тунель налаштовано, — для апок, що мають працювати без Tailscale."""
    h = (CONF.get('domain') or {}).get('host')
    return 'https://' + h if h else ''


# ───────────────────────── HTTP ─────────────────────────

class Handler(http.server.BaseHTTPRequestHandler):
    server_version = 'Hata'
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        pass

    def send(self, code, body, ctype='application/json; charset=utf-8', extra=None):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def json(self, obj, code=200, extra=None):
        self.send(code, json.dumps(obj, ensure_ascii=False).encode(), extra=extra)

    def body(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n > 1 << 20:
            raise ValueError('завеликий запит')
        try:
            return json.loads(self.rfile.read(n) or b'{}')
        except ValueError:
            return {}

    def from_cloudflare(self):
        """Запит прийшов через Cloudflare (тунель). На порт панелі такого бути не повинно — хіба хтось вручну спрямував
        тунель на панель. Тоді пускаємо лише те, що вміють публічні двері, і нічого з панелі."""
        return bool(self.headers.get('Cf-Connecting-IP') or self.headers.get('Cf-Ray'))

    def access_ok(self):
        """Запит через Cloudflare на панель пускаємо лише з дійсним токеном Access запрошеного (перевіряємо підпис самі)."""
        jwt = self.headers.get('Cf-Access-Jwt-Assertion') or ''
        if not jwt:
            c = http.cookies.SimpleCookie(self.headers.get('Cookie', ''))
            jwt = c['CF_Authorization'].value if 'CF_Authorization' in c else ''
        return bool(domain.access_user(jwt, (CONF.get('domain') or {}).get('panel')))

    def refuse_public(self, method):
        if self.from_cloudflare() and not domain.is_public(method, urllib.parse.urlparse(self.path).path) \
                and not self.access_ok():
            if method in ('POST', 'PUT'):
                n = int(self.headers.get('Content-Length') or 0)
                if 0 < n <= 1 << 20:
                    self.rfile.read(n)
            self.close_connection = True
            self.json({'error': 'Панель Хати не відкривається з інтернету'}, 403)
            return True
        return False

    def authed(self):
        t = token()
        if not t:
            return True
        c = http.cookies.SimpleCookie(self.headers.get('Cookie', ''))
        return 'hata' in c and hmac.compare_digest(c['hata'].value, t)

    def cookie(self):
        return {'Set-Cookie': 'hata=%s; Max-Age=31536000; Path=/; HttpOnly; SameSite=Lax' % token()}

    def static(self, path):
        if path in ('', '/'):
            path = '/index.html'
        if path.startswith('/organism/'):
            base, rel = os.path.join(ORG_DIR, 'web'), path[len('/organism/'):]
        elif path.startswith('/mc/'):
            base, rel = MC_WEB, path[len('/mc/'):]
        elif path.startswith('/fonts/'):
            base, rel = FONTS, path[len('/fonts/'):]
        else:
            base, rel = WEB, path.lstrip('/')
        f = os.path.realpath(os.path.join(base, rel))
        if not f.startswith(os.path.realpath(base) + os.sep) or not os.path.isfile(f):
            return self.send(404, b'not found', 'text/plain')
        with open(f, 'rb') as fh:
            data = fh.read()
        ctype = mimetypes.guess_type(f)[0] or 'application/octet-stream'
        if ctype.startswith('text/') or ctype.endswith('javascript'):
            ctype += '; charset=utf-8'
        self.send(200, data, ctype)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if self.refuse_public('GET'):
            return
        u = urllib.parse.urlparse(self.path)
        p, qs = u.path, urllib.parse.parse_qs(u.query, keep_blank_values=True)
        if p == '/api/ping':
            return self.json({'ok': True})
        if p == '/api/state':
            return self.json({'setup': CONF['setup_done'], 'hasPassword': bool(CONF['password_hash']),
                              'authed': self.authed(), 'host': 'hata' if DEMO else socket.gethostname(), 'demo': DEMO,
                              'scheme': CONF.get('scheme', SCHEMES[0]), 'schemes': SCHEMES})
        if not p.startswith('/api/'):
            return self.static(p)
        if not self.authed():
            return self.json({'error': 'auth'}, 401)
        if p == '/api/status':
            st = gazda({'do': 'status'}, 30)
            st['vidbox'] = {'port': VB_PORT}
            st['ips'] = lan_ips()
            st['tailscale'] = gazda({'do': 'tailscale', 'op': 'status'}, 30)
            dd = CONF.get('domain') or {}
            st['domain'] = {'host': dd.get('host', ''), 'panel': (dd.get('panel') or {}).get('host', '')}
            return self.json(st)
        if p == '/api/disks':
            return self.json(gazda({'do': 'disks'}, 60))
        if p == '/api/dirs':
            return self.json(list_dirs(qs.get('path', [''])[0]))
        if p == '/api/tailscale':
            return self.json(gazda({'do': 'tailscale', 'op': 'status'}, 30))
        if p == '/api/domain':
            return self.json(domain_status())
        if p == '/api/net':
            r = net_ifaces()
            r['wifi'] = gazda({'do': 'wifi', 'op': 'status'}, 20)
            r['static'] = gazda({'do': 'static_ip', 'op': 'status'}, 20).get('static') or {}
            r['failover'] = gazda({'do': 'net_failover', 'op': 'status'}, 20)
            return self.json(r)
        if p == '/api/live':
            return self.json(live())
        if p == '/api/journal':
            try:
                n = max(1, min(300, int(qs.get('n', ['40'])[0])))
            except ValueError:
                n = 40
            return self.json(gazda({'do': 'journal', 'n': n, 'src': qs.get('src', [''])[0]}, 30))
        if p == '/api/health':
            g = lambda k, d='': qs.get(k, [d])[0]
            req = {'do': 'health', 'op': g('op', 'summary'), 'range': g('range', '24h')}
            if g('kinds'):
                req['kinds'] = g('kinds').split(',')
            if g('limit'):
                req['limit'] = g('limit')
            if g('keys'):
                req['keys'] = g('keys').split(',')[:24]
            return self.json(gazda(req, 90))
        if p == '/api/health/export':
            fmt = 'json' if qs.get('fmt', ['csv'])[0] == 'json' else 'csv'
            r = gazda({'do': 'health', 'op': 'export', 'fmt': fmt, 'range': qs.get('range', ['30d'])[0]}, 120)
            if not r.get('ok', True) or 'text' not in r:
                return self.json(r, 500)
            body = r['text'].encode('utf-8')
            if fmt == 'csv':
                body = b'\xef\xbb\xbf' + body          # BOM — щоб Excel побачив кирилицю
            return self.send(200, body, 'text/csv; charset=utf-8' if fmt == 'csv' else 'application/json; charset=utf-8',
                             {'Content-Disposition': 'attachment; filename="%s"' % r['name']})
        if p == '/api/updates':
            return self.json(updates('force' in qs))
        if p == '/api/files':
            return self.files_call(files.listing, qs.get('path', [''])[0])
        if p == '/api/files/jobs':
            return self.json({'jobs': files.jobs()})
        if p == '/api/files/side':
            return self.files_call(files_side)
        if p == '/api/files/trash':
            return self.files_call(files.trash_list)
        if p == '/api/files/zip':
            return self.zip_download(qs.get('path', []))
        if p == '/api/files/dl':
            return self.download(qs.get('path', [''])[0])
        if p == '/api/share':
            return self.json(gazda({'do': 'share', 'op': 'status'}, 30))
        if p == '/api/mc':
            op = (qs.get('op') or ['status'])[0]
            return self.json(gazda({'do': 'mc', 'op': op if op in ('status', 'versions') else 'status'}, 60))
        if p == '/api/disks/health':
            return self.json(gazda({'do': 'disk_health', 'op': 'status'}, 60))
        if p == '/api/backup':
            return self.json(bk_status())
        if p == '/api/house/now':
            return self.json(house.now_json())
        if p == '/api/house/series':
            g = lambda k, d='': qs.get(k, [d])[0]
            return self.json(house.series(g('device', 'room'), g('key', 'temp.room'), g('range', '24h')))
        if p == '/api/house/events':
            return self.json(house.events_json(qs.get('range', ['24h'])[0], qs.get('device', [None])[0]))
        if p == '/api/house/key':
            return self.json({'key': CONF['house_key'], 'url': 'http://%s/api/house/ingest' % (lan_ips() or ['<ip-хати>'])[0]})
        if p == '/api/organism/export':
            fmt = qs.get('fmt', ['md'])[0]
            try:
                n = int(qs.get('n', ['90'])[0])
            except ValueError:
                n = 90
            body, ctype, name = organism.export(n, fmt if fmt in ('md', 'csv', 'json') else 'md')
            extra = {} if 'inline' in qs else {'Content-Disposition': 'attachment; filename="%s"' % name}
            return self.send(200, body, ctype, extra)
        if p.startswith('/api/organism/'):
            r = organism.api_get(p, qs, public_url() or self.base_url())    # з доменом телефон шле дані й без Tailscale
            if r is not None:
                return self.json(r)
        return self.json({'error': 'not found'}, 404)

    def base_url(self):
        """Адреса Хати для телефона: Tailscale HTTPS (працює й поза домом), інакше — та, якою відкрили панель."""
        host = self.headers.get('X-Forwarded-Host') or self.headers.get('Host') or (lan_ips() or ['localhost'])[0]
        if host.endswith('.ts.net'):
            return 'https://' + host
        if not DEMO:
            ts = gazda({'do': 'tailscale', 'op': 'status'}, 20)
            if ts.get('state') == 'Running' and ts.get('https') and ts.get('name'):
                return 'https://' + ts['name']
        return 'http://' + host

    def files_call(self, fn, *args):
        try:
            return self.json(dict(ok=True, **(fn(*args) or {})))
        except files.Error as e:
            return self.json({'ok': False, 'error': str(e)})
        except OSError as e:
            return self.json({'ok': False, 'error': 'Помилка диска: %s' % (e.strerror or e)})

    def zip_download(self, paths):
        """Кілька файлів чи теки одним zip — потоком, без стискання (відео й так стиснуте), без тимчасових файлів."""
        import zipfile
        try:
            srcs = [files.inside(p) for p in paths if p]
        except files.Error as e:
            return self.json({'ok': False, 'error': str(e)}, 404)
        if not srcs:
            return self.json({'ok': False, 'error': 'Нічого не вибрано'}, 400)
        name = (os.path.basename(srcs[0]) if len(srcs) == 1 else os.path.basename(os.path.dirname(srcs[0])) or 'files') + '.zip'
        self.send_response(200)
        self.send_header('Content-Type', 'application/zip')
        self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(name))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True

        class Out:
            def __init__(s, w):
                s.w = w

            def write(s, b):
                s.w.write(b)
                return len(b)

            def flush(s):
                s.w.flush()
        try:
            with zipfile.ZipFile(Out(self.wfile), 'w', zipfile.ZIP_STORED, allowZip64=True) as z:
                for src in srcs:
                    base = os.path.dirname(src)
                    if os.path.isdir(src):
                        for dp, dns, fs in os.walk(src):
                            dns[:] = [d for d in dns if not d.startswith('.')]
                            for f in fs:
                                if not f.startswith('.'):
                                    full = os.path.join(dp, f)
                                    z.write(full, os.path.relpath(full, base))
                    else:
                        z.write(src, os.path.basename(src))
        except (BrokenPipeError, ConnectionResetError):
            return

    def download(self, path):
        try:
            f = files.inside(path)
        except files.Error as e:
            return self.json({'ok': False, 'error': str(e)}, 404)
        if not os.path.isfile(f):
            return self.json({'ok': False, 'error': 'Це не файл'}, 404)
        size = os.path.getsize(f)
        name = os.path.basename(f)
        self.send_response(200)
        self.send_header('Content-Type', mimetypes.guess_type(f)[0] or 'application/octet-stream')
        self.send_header('Content-Length', str(size))
        self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(name))
        self.end_headers()
        if self.command == 'HEAD':
            return
        with open(f, 'rb') as fh:
            while True:
                buf = fh.read(files.CHUNK)
                if not buf:
                    break
                try:
                    self.wfile.write(buf)
                except (BrokenPipeError, ConnectionResetError):
                    return

    def do_PUT(self):
        """Завантаження файла з браузера: PUT /api/files/upload?dir=…&name=… , тіло — сам файл."""
        if self.refuse_public('PUT'):
            return
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query, keep_blank_values=True)
        if u.path != '/api/files/upload':
            return self.json({'error': 'not found'}, 404)
        if not self.authed():
            return self.json({'error': 'auth'}, 401)
        try:
            n = int(self.headers.get('Content-Length') or -1)
        except ValueError:
            n = -1
        if n < 0:
            return self.json({'ok': False, 'error': 'Невідомий розмір файла'}, 411)
        try:
            r = files.upload(qs.get('dir', [''])[0], qs.get('name', [''])[0], n, self.rfile)
        except files.Error as e:
            self.close_connection = True      # тіло могло лишитись непрочитаним
            return self.json({'ok': False, 'error': str(e)})
        except OSError as e:
            self.close_connection = True
            return self.json({'ok': False, 'error': 'Помилка диска: %s' % (e.strerror or e)})
        return self.json(dict(ok=True, **r))

    def do_POST(self):
        if self.refuse_public('POST'):
            return
        p = urllib.parse.urlparse(self.path).path
        if p == '/api/house/ingest':       # від плат ESP: не за паролем панелі, а за ключем
            key = self.headers.get('X-Hata-Key') or ''
            if not key or not hmac.compare_digest(key, CONF.get('house_key') or ''):
                self.body()
                return self.json({'ok': False, 'error': 'key'}, 401)
            try:
                return self.json({'ok': True, 'added': house.ingest(self.body(), self.client_address[0])})
            except house.Bad as e:
                return self.json({'ok': False, 'error': str(e)}, 400)
        if p == '/api/organism/ingest':     # від апки «Організм» на телефоні: за своїм ключем
            k = self.headers.get('X-Hata-Key') or ''
            if not k or not hmac.compare_digest(k, organism.key()):
                self.body()
                return self.json({'ok': False, 'error': 'key'}, 401)
            try:
                return self.json(dict(ok=True, **organism.ingest(self.body(), self.client_address[0])))
            except organism.Bad as e:
                return self.json({'ok': False, 'error': str(e)}, 400)
        d = self.body()
        if p == '/api/login':
            pw = str(d.get('password') or '')
            if CONF['password_hash'] and hmac.compare_digest(pw_hash(pw, CONF['secret']), CONF['password_hash']):
                return self.json({'ok': True}, extra=self.cookie())
            time.sleep(1)       # повільніше підбирати пароль
            return self.json({'ok': False, 'error': 'Неправильний пароль'}, 401)
        if p == '/api/setup/password':
            pw = str(d.get('password') or '')
            with LOCK:
                if CONF['password_hash'] and not self.authed():
                    return self.json({'ok': False, 'error': 'Пароль уже встановлено — увійди з ним'}, 403)
                if len(pw) < 6:
                    return self.json({'ok': False, 'error': 'Пароль має бути щонайменше з 6 символів'})
                CONF['password_hash'] = pw_hash(pw, CONF['secret'])
                save(CONF)
            return self.json({'ok': True}, extra=self.cookie())
        if not self.authed():
            return self.json({'error': 'auth'}, 401)
        if p == '/api/logout':
            return self.json({'ok': True}, extra={'Set-Cookie': 'hata=; Max-Age=0; Path=/'})
        if p == '/api/mount':
            return self.json(gazda({'do': 'mount', 'uuid': d.get('uuid'), 'name': d.get('name')}, 120))
        if p == '/api/unmount':
            return self.json(gazda({'do': 'unmount', 'name': d.get('name')}, 120))
        if p == '/api/tailscale':
            return self.json(gazda({'do': 'tailscale', 'op': d.get('op', 'up')}, 700))
        if p == '/api/domain':
            op = d.get('op')
            if op == 'connect':
                return self.json(domain_connect(d))
            if op == 'disconnect':
                return self.json(domain_disconnect())
            if op in ('panel_on', 'panel_emails', 'panel_off'):
                return self.json(domain_panel(d))
            return self.json({'ok': False, 'error': 'Невідома дія'}, 400)
        if p == '/api/battery':
            return self.json(gazda({'do': 'battery_limit', 'value': d.get('value')}, 30))
        if p == '/api/service':
            return self.json(gazda({'do': 'service', 'name': d.get('name'), 'op': d.get('op')}, 90))
        if p == '/api/power':
            return self.json(gazda({'do': 'power', 'op': d.get('op')}, 30))
        if p == '/api/update':
            r = gazda({'do': 'update'}, 900)
            UPDATES['data'] = None
            return self.json(r)
        if p == '/api/wifi':
            if d.get('op') not in ('scan', 'connect', 'forget', 'status'):
                return self.json({'ok': False, 'error': 'Невідома дія'})
            return self.json(gazda({'do': 'wifi', 'op': d['op'], 'ssid': d.get('ssid'), 'password': d.get('password')}, 700))
        if p == '/api/static':
            if d.get('op') not in ('set', 'clear'):
                return self.json({'ok': False, 'error': 'Невідома дія'})
            return self.json(gazda({'do': 'static_ip', 'op': d['op'], 'iface': d.get('iface'), 'ip': d.get('ip')}, 200))
        if p == '/api/net/failover':
            return self.json(gazda({'do': 'net_failover', 'op': 'set', 'on': bool(d.get('on'))}, 30))
        if p == '/api/timezone':
            return self.json(gazda({'do': 'timezone', 'tz': d.get('tz')}, 60))
        if p == '/api/files':
            op = d.get('op')
            if op == 'mkdir':
                return self.files_call(files.mkdir, d.get('dir'), d.get('name'))
            if op == 'rename':
                return self.files_call(files.rename, d.get('path'), d.get('name'))
            paths = [str(x) for x in d.get('paths') or []]
            if op == 'delete':                 # типово — у кошик; forever — назавжди
                if d.get('forever'):
                    r = self.files_call(files.delete, paths)
                else:
                    try:
                        r = self.json(dict(ok=True, **files.to_trash(paths)))
                    except files.Error as e:
                        if str(e) != 'NOTRASH':
                            return self.json({'ok': False, 'error': str(e)})
                        return self.json({'ok': False, 'noTrash': True,
                                          'error': 'На цьому диску не вийшло зробити кошик (диск лише для читання чи без права писати в корінь).'})
                vidbox_rescan()
                return r
            if op in ('move', 'copy'):
                return self.files_call(files.transfer, paths, d.get('dir'), op, d.get('conflict') or 'ask')
            if op == 'restore':
                r = self.files_call(files.restore, [str(x) for x in d.get('ids') or []])
                vidbox_rescan()
                return r
            if op == 'purge':
                return self.files_call(files.purge, None if d.get('all') else [str(x) for x in d.get('ids') or []])
            if op == 'size':
                return self.files_call(files.size_of, paths)
            if op == 'cancel':
                return self.files_call(files.cancel, str(d.get('job') or ''))
            if op == 'fav':
                if d.get('on'):
                    try:
                        if not os.path.isdir(files.inside(d.get('path'))):
                            return self.json({'ok': False, 'error': 'В обране — лише теки'})
                    except files.Error as e:
                        return self.json({'ok': False, 'error': str(e)})
                with LOCK:
                    fav = [x for x in CONF.get('fav') or [] if x != d.get('path')]
                    if d.get('on'):
                        fav.append(str(d['path']))
                    CONF['fav'] = fav[-20:]
                    save(CONF)
                return self.json({'ok': True, 'fav': CONF['fav']})
            if op == 'rescan':
                vidbox_rescan()
                return self.json({'ok': True})
            return self.json({'ok': False, 'error': 'Невідома дія'})
        if p == '/api/mc':
            op = str(d.get('op') or '')
            if op in ('status', 'versions') or not re.match(r'^[a-z]{2,12}$', op):
                return self.json({'ok': False, 'error': 'Невідома дія'})
            return self.json(gazda(dict(d, do='mc'), 900 if op in ('backup', 'upnp', 'winter', 'restart', 'stop', 'settings', 'offline', 'op', 'restore', 'newworld', 'pregen', 'world', 'upgcheck') else 120))
        if p == '/api/share':
            if d.get('op') == 'enable':
                pw = str(d.get('password') or '')
                if not hmac.compare_digest(pw_hash(pw, CONF['secret']), CONF['password_hash'] or ''):
                    time.sleep(1)
                    return self.json({'ok': False, 'error': 'Неправильний пароль панелі'})
                return self.json(gazda({'do': 'share', 'op': 'enable', 'password': pw}, 700))
            if d.get('op') == 'disable':
                return self.json(gazda({'do': 'share', 'op': 'disable'}, 120))
            return self.json({'ok': False, 'error': 'Невідома дія'})
        if p == '/api/disks/health':
            if d.get('op') not in ('refresh', 'sleep', 'idle3', 'ai_awake'):
                return self.json({'ok': False, 'error': 'Невідома дія'})
            return self.json(gazda({'do': 'disk_health', 'op': d['op'], 'dev': d.get('dev'), 'minutes': d.get('minutes'),
                                    'value': d.get('value'), 'on': d.get('on')}, 700 if d['op'] == 'idle3' else 120))
        if p == '/api/backup':
            if d.get('op') == 'run':
                return self.json(bk_start())
            if d.get('op') == 'save':
                return self.json(bk_save(d))
            return self.json({'ok': False, 'error': 'Невідома дія'})
        if p == '/api/health':
            if d.get('op') == 'set_energy':
                return self.json(gazda({'do': 'health', 'op': 'set_energy', 'tariff': d.get('tariff'), 'meter_w': d.get('meter_w'),
                                        'reset_calib': bool(d.get('reset_calib'))}, 60))
            if d.get('op') != 'set_limits':
                return self.json({'ok': False, 'error': 'Невідома дія'})
            return self.json(gazda({'do': 'health', 'op': 'set_limits', 'limits': d.get('limits') or {}, 'reset': bool(d.get('reset'))}, 30))
        if p == '/api/house/key':
            with LOCK:
                CONF['house_key'] = secrets.token_hex(12)
                save(CONF)
            return self.json({'ok': True, 'key': CONF['house_key']})
        if p.startswith('/api/organism/'):
            r = organism.api_post(p, d)
            if r is not None:
                return self.json(r)
        if p == '/api/speedtest':
            return self.json(speedtest())
        if p == '/api/scheme':
            if d.get('scheme') not in SCHEMES:
                return self.json({'ok': False, 'error': 'Невідома схема'})
            with LOCK:
                CONF['scheme'] = d['scheme']
                save(CONF)
            return self.json({'ok': True})
        if p == '/api/finish':
            folders = [f for f in d.get('folders') or [] if isinstance(f, str) and os.path.isdir(f)]
            anime = d.get('anime') if isinstance(d.get('anime'), str) and os.path.isdir(d.get('anime')) else ''
            if not folders:
                return self.json({'ok': False, 'error': 'Обери хоча б одну папку з відео'})
            write_vidbox(folders, anime)
            r = gazda({'do': 'service', 'name': 'vidbox', 'op': 'enable-now'}, 90)
            if not DEMO:
                gazda({'do': 'service', 'name': 'vidbox', 'op': 'restart'}, 90)
            with LOCK:
                CONF['setup_done'] = True
                save(CONF)
            return self.json({'ok': r.get('ok', True), 'error': r.get('error'), 'vidbox': VB_PORT})
        return self.json({'error': 'not found'}, 404)


class PublicHandler(Handler):
    """Публічні двері (лише 127.0.0.1, сюди веде тунель Cloudflare): тільки domain.PUBLIC, решта — 404.
    Навіть якщо тунель налаштують неправильно, панель і файли звідси недоступні."""
    server_version = 'Hata-public'

    def _gate(self, method):
        if domain.is_public(method, urllib.parse.urlparse(self.path).path):
            ip = self.headers.get('Cf-Connecting-IP')
            if ip:
                self.client_address = (ip[:64], self.client_address[1])     # справжня адреса телефона — для журналу
            return True
        if method in ('POST', 'PUT'):
            n = int(self.headers.get('Content-Length') or 0)
            if 0 < n <= 1 << 20:
                self.rfile.read(n)
        self.close_connection = True
        self.json({'error': 'not found'}, 404)
        return False

    def from_cloudflare(self):
        return False            # двері й так пускають лише PUBLIC

    def do_GET(self):
        if self._gate('GET'):
            Handler.do_GET(self)

    def do_HEAD(self):
        self.json({'error': 'not found'}, 404)

    def do_POST(self):
        if self._gate('POST'):
            Handler.do_POST(self)

    def do_PUT(self):
        self._gate('PUT')


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    if DEMO:
        os.makedirs(DEMO_ROOT, exist_ok=True)
    save(CONF)
    house.init(DATA)
    organism.init(DATA)
    threading.Thread(target=bk_scheduler, daemon=True).start()
    try:                                   # публічні двері для тунелю; не піднялись — панель однаково працює
        pub = Server(('127.0.0.1', domain.PUBLIC_PORT), PublicHandler)
        threading.Thread(target=pub.serve_forever, daemon=True).start()
    except OSError as e:
        print('Hata: публічні двері на 127.0.0.1:%d не відкрились (%s) — домен для апок не працюватиме'
              % (domain.PUBLIC_PORT, e), flush=True)
    srv = Server(('0.0.0.0', PORT), Handler)
    print('Hata: панель на порту %d%s' % (PORT, ' (демо без gazda)' if DEMO else ''), flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    sys.exit(main())
