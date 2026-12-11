#!/usr/bin/env python3
"""gazda — господар хати. Єдина частина Hata з правами root.

Панель (користувач hata) не може нічого зробити з системою напряму: вона просить
gazda через unix-сокет /run/hata/gazda.sock, а gazda виконує лише дії з білого
списку нижче і перевіряє кожен параметр. Довільних команд не приймає.

Запит і відповідь — один рядок JSON:  {"do": "status"}  →  {"ok": true, ...}

Те саме з терміналу:  gazda status | gazda disks | gazda update | gazda help
Забув пароль панелі:  sudo gazda password
"""
import glob
import json
import mmap
import os
import random
import re
import shutil
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time

SOCK = '/run/hata/gazda.sock'
STATE = '/var/lib/hata/gazda.json'          # стан, який gazda застосовує після перезавантаження
SRC = '/opt/hata/src'                       # код Hata і VidBox (належить root)
DISKS = '/srv/disks'                        # сюди монтуються диски за назвою
FSTAB = '/etc/fstab'
FSTAB_MARK = '# hata'
USER = 'hata'
SERVICES = {'vidbox', 'hata', 'hata-screen'}
NAME_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,31}$')
UUID_RE = re.compile(r'^[A-Za-z0-9-]{4,64}$')
LOCK = threading.Lock()
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
HEALTH = None          # сховище ТО (core/health.py), запускається в serve()
MC = None              # сервер Minecraft (apps/minecraft/mc.py), запускається в serve()


def run(cmd, timeout=60, check=False):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, text=True)
    if check and r.returncode:
        raise Fail((r.stderr or r.stdout).strip()[-400:] or 'команда завершилась з помилкою')
    return r


class Fail(Exception):
    """Помилка, яку можна показати людині як є."""


def load_state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(st):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(st, f, indent=1)
    os.replace(tmp, STATE)


# ───────────────────────── стан машини ─────────────────────────

def read(path, default=''):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def cpu_temp():
    best = None
    for z in sorted(os.listdir('/sys/class/thermal')) if os.path.isdir('/sys/class/thermal') else []:
        t = read(f'/sys/class/thermal/{z}/temp')
        kind = read(f'/sys/class/thermal/{z}/type')
        if t.isdigit() and (kind.startswith(('x86_pkg', 'acpitz', 'cpu')) or best is None):
            best = int(t) / 1000
            if kind.startswith('x86_pkg'):
                break
    return round(best, 1) if best is not None else None


def battery():
    for b in sorted(os.listdir('/sys/class/power_supply')) if os.path.isdir('/sys/class/power_supply') else []:
        p = f'/sys/class/power_supply/{b}'
        if read(f'{p}/type') == 'Battery':
            ac = any(read(f'/sys/class/power_supply/{a}/online') == '1' for a in os.listdir('/sys/class/power_supply'))
            limit = read(f'{p}/charge_control_end_threshold')
            return {'pct': int(read(f'{p}/capacity', '0') or 0), 'ac': ac, 'status': read(f'{p}/status'),
                    'limit': int(limit) if limit.isdigit() else None, 'limitSupported': bool(limit)}
    return None


def mem():
    info = {}
    for line in read('/proc/meminfo').splitlines():
        k, _, v = line.partition(':')
        info[k] = int(v.split()[0]) * 1024 if v.split() else 0
    return {'total': info.get('MemTotal', 0), 'avail': info.get('MemAvailable', 0)}


def usage(path):
    try:
        du = shutil.disk_usage(path)
        return {'total': du.total, 'free': du.free}
    except OSError:
        return None


def tz_name():
    p = os.path.realpath('/etc/localtime')
    return p.split('/zoneinfo/', 1)[1] if '/zoneinfo/' in p else 'UTC'


def do_status(_):
    # диски Hata — ті, що записані в fstab; порожні теки від відключених дисків не показуємо
    names = sorted({os.path.basename(l.split()[1]) for l in read(FSTAB).splitlines() if l.endswith(FSTAB_MARK) and len(l.split()) > 1})
    mounted = []
    for n in names:
        p = os.path.join(DISKS, n)
        mounted.append({'name': n, 'path': p, 'mounted': os.path.ismount(p), **(usage(p) if os.path.ismount(p) else {})})
    svc = {s: run(['systemctl', 'is-active', s], 10).stdout.strip() for s in sorted(SERVICES)}
    up = float(read('/proc/uptime', '0').split()[0] or 0)
    return {'host': socket.gethostname(), 'uptime': int(up), 'load': os.getloadavg()[0],
            'cpus': os.cpu_count(), 'cpu_model': next((l.split(':', 1)[1].strip() for l in read('/proc/cpuinfo').splitlines()
                                                      if l.startswith('model name')), ''), 'temp': cpu_temp(), 'mem': mem(), 'battery': battery(),
            'root': usage('/'), 'disks': mounted, 'services': svc,
            'os': read('/etc/os-release').split('PRETTY_NAME="')[-1].split('"')[0], 'version': git_version(), 'tz': tz_name()}


def do_timezone(a):
    tz = str(a.get('tz') or '')
    if not re.fullmatch(r'[A-Za-z_]+(/[A-Za-z0-9_+-]+){0,2}', tz) or not os.path.isfile('/usr/share/zoneinfo/' + tz):
        raise Fail('Невідомий часовий пояс: %s' % tz)
    run(['timedatectl', 'set-timezone', tz], 30, check=True)
    return {'tz': tz_name()}


# ───────────────────────── диски ─────────────────────────

def lsblk():
    r = run(['lsblk', '-J', '-b', '-o', 'NAME,PATH,SIZE,FSTYPE,LABEL,UUID,PARTUUID,MOUNTPOINT,TYPE,TRAN,MODEL,RM'], 20, check=True)
    return json.loads(r.stdout).get('blockdevices', [])


def full_model(kname, model):
    """Деякі USB-мости ріжуть модель на «виробника» й решту: ST33000650NS → vendor «ST330006» + model «50NS».
    Склеюємо назад, щоб у Хаті було видно справжню модель."""
    vendor = read('/sys/block/%s/device/vendor' % kname, '').strip()
    model = (model or '').strip()
    if re.match(r'^ST\d', vendor) and not model.startswith(vendor):
        return vendor + model
    return model


REAL_FS = ('ntfs', 'exfat', 'vfat', 'ext4', 'ext3', 'ext2', 'xfs', 'btrfs')


def ghost_fs(path):
    """Розділ, де blkid бачить кілька підписів і тому не каже нічого: справжня файлова система (зазвичай NTFS від
    Windows) плюс старі мітки ZFS/RAID від попереднього сервера. Диск не чіпаємо — повертаємо справжню ФС і що лишилось."""
    r = run(['wipefs', '-n', '-J', path], 20)
    try:
        sigs = json.loads(r.stdout or '{}').get('signatures', [])
    except ValueError:
        return None
    real = sorted((x for x in sigs if x.get('type') in REAL_FS), key=lambda x: int(str(x.get('offset') or '0'), 0))
    if not real or len({x['type'] for x in real}) > 1:
        return None
    left = ['%s%s' % (x.get('type'), ' «%s»' % x['label'] if x.get('label') else '') for x in sigs if x.get('type') not in REAL_FS]
    return {'fs': real[0]['type'], 'uuid': real[0].get('uuid') or '', 'label': real[0].get('label') or '', 'left': left}


def by_id(path):
    """Стабільне посилання на розділ за ідентифікатором диска (/dev/disk/by-id/…-part1). udev робить його з WWN чи
    серійного номера, навіть коли не розібрався з файловою системою (by-uuid і by-partuuid тоді немає)."""
    real = os.path.realpath(path)
    try:
        names = os.listdir('/dev/disk/by-id')
    except OSError:
        return None
    hits = [n for n in names if os.path.realpath('/dev/disk/by-id/' + n) == real]
    hits.sort(key=lambda n: (not n.startswith('wwn-'), not n.startswith(('ata-', 'usb-', 'scsi-')), n))
    return hits[0] if hits else None


GHOST_RULE = '/etc/udev/rules.d/61-hata-ghost.rules'
GHOST_DIR = '/dev/disk/by-hata/'
GHOST_CONF = '''# Хата (gazda): розділи, де blkid бачить і справжню ФС, і старі мітки ZFS/RAID, лишаються без /dev/disk/by-uuid.
# Тут питаємо лише про справжні ФС (мітки ZFS/RAID не дивимось) і робимо стабільне /dev/disk/by-hata/<UUID>.
# Нічого на дисках не змінює. by-id не годиться: мости в доках часто дають однакові ID різним дискам.
ACTION=="add|change", SUBSYSTEM=="block", ENV{DEVTYPE}=="partition", ENV{ID_FS_TYPE}=="", PROGRAM=="/usr/sbin/blkid -p -n %s -s UUID -o value $devnode", RESULT=="?*", SYMLINK+="disk/by-hata/%%c"
''' % ','.join(REAL_FS)


def ghost_rule():
    if read(GHOST_RULE, '') != GHOST_CONF:
        with open(GHOST_RULE, 'w') as f:
            f.write(GHOST_CONF)
        run(['udevadm', 'control', '--reload'], 20)
        return True
    return False


def ghost_link(path, uuid):
    """/dev/disk/by-hata/<UUID> для розділу зі старими мітками; якщо ще немає — просимо udev переглянути цей розділ."""
    if not uuid:
        return None
    link = GHOST_DIR + uuid
    if os.path.realpath(link) != os.path.realpath(path):
        ghost_rule()
        run(['udevadm', 'trigger', '--action=change', path], 20)
        run(['udevadm', 'settle', '-t', '5'], 10)
    return link if os.path.realpath(link) == os.path.realpath(path) else None


def fstab_src(line):
    """(ключ, шлях пристрою) з рядка fstab Хати: UUID=…, /dev/disk/by-hata/<UUID> чи /dev/disk/by-id/… (старі мітки ZFS)."""
    src = line.split()[0]
    if src.startswith(GHOST_DIR):
        return src[len(GHOST_DIR):], src
    if src.startswith('UUID='):
        return src[5:], '/dev/disk/by-uuid/' + src[5:]
    if src.startswith('PARTUUID='):
        return src[9:], '/dev/disk/by-partuuid/' + src[9:]
    if src.startswith('/dev/disk/by-id/'):
        return src[16:], src
    return None, None


def do_disks(_):
    """Розділи з файловою системою, які можна підключити. Системний диск позначаємо, щоб не чіпати."""
    sysdev = run(['findmnt', '-no', 'SOURCE', '/'], 10).stdout.strip()
    ours = {}
    for line in read(FSTAB).splitlines():
        if line.endswith(FSTAB_MARK):
            parts = line.split()
            ours[fstab_src(line)[0]] = os.path.basename(parts[1])
    out = []
    for d in lsblk():
        if d.get('type') in ('rom',) or (d.get('name') or '').startswith('zram'):
            continue                 # CD і стиснена пам'ять — не диски з даними (snap-пакети відсіє squashfs нижче)
        model = full_model(d.get('name') or '', d.get('model'))
        for p in (d.get('children') or [d]):
            fs, uuid, label, ghost, key = p.get('fstype'), p.get('uuid') or '', p.get('label') or '', None, None
            if not fs and p.get('type') == 'part' and not p.get('children'):
                ghost = ghost_fs(p.get('path'))
                src = ghost and (ghost_link(p.get('path'), ghost['uuid']) or
                                 (lambda b: b and '/dev/disk/by-id/' + b)(by_id(p.get('path'))))
                if src:
                    fs, label, key = ghost['fs'], ghost['label'], fstab_src(src + ' x')[0]
                    uuid = ghost['uuid'] or key
            if not fs or fs in ('swap', 'LVM2_member', 'crypto_LUKS', 'squashfs', 'zfs_member', 'linux_raid_member'):
                continue
            system = p.get('path') == sysdev or (p.get('mountpoint') or '') in ('/', '/boot', '/boot/efi')
            out.append({'dev': p.get('path'), 'size': p.get('size'), 'fs': fs, 'label': label,
                        'uuid': uuid, 'mountpoint': p.get('mountpoint') or '', 'model': model,
                        'usb': d.get('tran') == 'usb', 'system': system, 'name': ours.get(key or uuid),
                        **({'src': src, 'ghost': ghost['left']} if key else {})})
    return {'disks': out}


def suggest_name(label, dev):
    n = re.sub(r'[^a-z0-9_-]+', '-', (label or os.path.basename(dev or 'disk')).lower()).strip('-_')
    return (n or 'disk')[:32]


def do_mount(a):
    uuid, name = str(a.get('uuid', '')), str(a.get('name', '')).lower()
    if not UUID_RE.match(uuid):
        raise Fail('Незрозумілий ідентифікатор диска')
    if not NAME_RE.match(name):
        raise Fail('Назва — лише латинські малі літери, цифри, «-» і «_», до 32 символів')
    disk = next((d for d in do_disks({})['disks'] if d['uuid'] == uuid), None)
    if not disk:
        raise Fail('Диск не знайдено — можливо, його відключили')
    if disk['system']:
        raise Fail('Це системний диск, його не підключаємо як диск з даними')
    point = os.path.join(DISKS, name)
    # розділ зі старими мітками ZFS/RAID: udev не робить by-uuid → у fstab за /dev/disk/by-hata/<UUID> і з явним типом
    src = disk.get('src') or 'UUID=%s' % uuid
    with LOCK:
        for l in read(FSTAB).splitlines():
            if l.endswith(FSTAB_MARK) and f' {point} ' in l and not l.startswith(src + ' '):
                raise Fail(f'Назва «{name}» вже зайнята іншим диском — дай цьому іншу (наприклад, {name}2)')
        lines = [l for l in read(FSTAB).splitlines() if not (l.endswith(FSTAB_MARK) and (l.startswith(src + ' ') or f' {point} ' in l))]
        fs = disk['fs']
        uidgid = 'uid={0},gid={0}'.format(USER_IDS()[0])
        if fs in ('ntfs', 'ntfs3'):
            opts, fstype = f'nofail,x-systemd.device-timeout=10s,{uidgid},umask=022,windows_names', 'ntfs3'
        elif fs in ('vfat', 'exfat'):
            opts, fstype = f'nofail,x-systemd.device-timeout=10s,{uidgid},umask=022', fs
        else:
            opts, fstype = 'nofail,x-systemd.device-timeout=10s,noatime', 'auto'
        if fstype == 'auto' and disk.get('src'):
            fstype = disk['fs']                  # тут без явного типу mount не впорається (кілька підписів)
        lines.append(f'{src} {point} {fstype} {opts} 0 2 {FSTAB_MARK}')
        with open(FSTAB + '.hata-tmp', 'w') as f:
            f.write('\n'.join(lines) + '\n')
        os.replace(FSTAB + '.hata-tmp', FSTAB)
        os.makedirs(point, exist_ok=True)
        run(['systemctl', 'daemon-reload'], 30)
        if disk['mountpoint'] and disk['mountpoint'] != point:
            run(['umount', disk['mountpoint']], 30)
        if not os.path.ismount(point):
            run(['mount', point], 60, check=True)
        if fstype == 'auto' and os.stat(point).st_uid == 0:
            # ext4 тощо: корінь нового диска належить root — дамо hata писати туди (файли, завантаження, Samba)
            os.chown(point, *USER_IDS())
    share_reload()
    return {'path': point}


def do_unmount(a):
    name = str(a.get('name', '')).lower()
    if not NAME_RE.match(name):
        raise Fail('Невідома назва диска')
    point = os.path.join(DISKS, name)
    with LOCK:
        lines = read(FSTAB).splitlines()
        keep = [l for l in lines if not (l.endswith(FSTAB_MARK) and f' {point} ' in l)]
        if len(keep) != len(lines):
            with open(FSTAB + '.hata-tmp', 'w') as f:
                f.write('\n'.join(keep) + '\n')
            os.replace(FSTAB + '.hata-tmp', FSTAB)
        if os.path.ismount(point):
            run(['umount', point], 60, check=True)
        run(['systemctl', 'daemon-reload'], 30)
    share_reload()
    return {}


def USER_IDS():
    import pwd
    p = pwd.getpwnam(USER)
    return p.pw_uid, p.pw_gid


# ───────────────────────── ноутбук ─────────────────────────

def apply_battery_limit(v):
    for b in os.listdir('/sys/class/power_supply') if os.path.isdir('/sys/class/power_supply') else []:
        p = f'/sys/class/power_supply/{b}/charge_control_end_threshold'
        if os.path.exists(p):
            with open(p, 'w') as f:
                f.write(str(v))
            return True
    return False


def do_battery_limit(a):
    v = a.get('value')
    if not isinstance(v, int) or not 50 <= v <= 100:
        raise Fail('Межа заряду — число від 50 до 100')
    if not apply_battery_limit(v):
        raise Fail('Цей ноутбук не дозволяє обмежити заряд з Linux')
    st = load_state()
    st['battery_limit'] = v
    save_state(st)
    return {'limit': v}


# ───────────────────────── служби й живлення ─────────────────────────

def do_service(a):
    name, op = a.get('name'), a.get('op')
    if name not in SERVICES or op not in ('start', 'stop', 'restart', 'enable', 'enable-now'):
        raise Fail('Невідома служба або дія')
    cmd = ['systemctl', 'enable', '--now', name] if op == 'enable-now' else ['systemctl', op, name]
    run(cmd, 60, check=True)
    return {}


def do_power(a):
    op = a.get('op')
    if op not in ('reboot', 'poweroff'):
        raise Fail('Невідома дія')
    print('gazda: %s з панелі' % op, flush=True)                      # ТО після запуску напише, як вимкнули
    threading.Timer(2, lambda: run(['systemctl', op], 30)).start()   # спершу відповідаємо панелі
    return {}


# ───────────────────────── Tailscale ─────────────────────────

TS = {'proc': None, 'url': ''}


def ts_status():
    if not shutil.which('tailscale'):
        return {'installed': False}
    r = run(['tailscale', 'status', '--json'], 15)
    try:
        j = json.loads(r.stdout)
    except ValueError:
        return {'installed': True, 'state': 'NoState'}
    me = j.get('Self') or {}
    https = False
    if j.get('BackendState') == 'Running':
        try:
            sv = json.loads(run(['tailscale', 'serve', 'status', '--json'], 15).stdout or '{}')
            https = '443' in (sv.get('TCP') or {})
        except (ValueError, OSError, subprocess.TimeoutExpired):
            pass
    return {'installed': True, 'state': j.get('BackendState'), 'name': (me.get('DNSName') or '').rstrip('.'),
            'ips': me.get('TailscaleIPs') or [], 'url': TS['url'] if j.get('BackendState') != 'Running' else '', 'https': https}


def ts_serve(port, target):
    """tailscale serve у фоні. Якщо в мережі Tailscale не ввімкнено HTTPS — команда чекає й друкує посилання."""
    try:
        r = subprocess.run(['tailscale', 'serve', '--bg', '--https=%d' % port, target], timeout=25,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        out, code = r.stdout or '', r.returncode
    except subprocess.TimeoutExpired as e:
        out, code = (e.stdout or b'').decode() if isinstance(e.stdout, bytes) else (e.stdout or ''), -1
    if code:
        m = re.search(r'https://login\.tailscale\.com/\S+', out)
        if m:
            raise Fail('У Tailscale треба один раз дозволити HTTPS-адреси: відкрий ' + m.group(0) + ' , натисни «Enable» і повтори.')
        raise Fail('tailscale serve: ' + out.strip()[-300:])


def do_tailscale(a):
    op = a.get('op', 'status')
    if op == 'status':
        return ts_status()
    if op == 'up':
        if not shutil.which('tailscale'):
            r = subprocess.run('curl -fsSL https://tailscale.com/install.sh | sh', shell=True, timeout=600,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            if r.returncode or not shutil.which('tailscale'):
                raise Fail('Не вдалося встановити Tailscale: ' + r.stdout.strip()[-300:])
        st = ts_status()
        if st.get('state') == 'Running':
            return st
        if not (TS['proc'] and TS['proc'].poll() is None):
            TS['url'] = ''
            TS['proc'] = subprocess.Popen(['tailscale', 'up', '--qr=false'], stdout=subprocess.PIPE,
                                          stderr=subprocess.STDOUT, text=True)

            def watch(p=TS['proc']):
                for line in p.stdout:
                    m = re.search(r'https://login\.tailscale\.com/\S+', line)
                    if m:
                        TS['url'] = m.group(0)
            threading.Thread(target=watch, daemon=True).start()
        for _ in range(40):     # посилання для входу з'являється за секунду-дві
            if TS['url'] or ts_status().get('state') == 'Running':
                break
            time.sleep(0.25)
        return ts_status()
    if op == 'https':                   # https://<ім'я>.ts.net — панель, :8443 — VidBox (для встановлення як апки)
        if ts_status().get('state') != 'Running':
            raise Fail('Спершу підключи Tailscale')
        ts_serve(443, 'http://127.0.0.1:80')
        ts_serve(8443, 'http://127.0.0.1:8800')
        return ts_status()
    if op == 'down':
        run(['tailscale', 'down'], 30)
        return ts_status()
    raise Fail('Невідома дія з Tailscale')


# ───────────────────────── тунель Cloudflare ─────────────────────────
# Усе в Cloudflare (тунель, DNS) налаштовує панель через API (core/domain.py). gazda лише ставить cloudflared
# і запускає службу hata-tunnel з токеном тунелю. Токен лежить у /etc/hata/tunnel.env (лише root).

TUNNEL_ENV = '/etc/hata/tunnel.env'
TUNNEL_UNIT = 'hata-tunnel.service'
TUNNEL_TOKEN_RE = re.compile(r'^[A-Za-z0-9+/=_-]{40,4096}$')
CF_KEY = '/usr/share/keyrings/cloudflare-main.gpg'
CF_LIST = '/etc/apt/sources.list.d/cloudflared.list'


def tunnel_status():
    active = run(['systemctl', 'is-active', TUNNEL_UNIT], 15).stdout.strip()
    ready = False
    if active == 'active':
        try:
            import urllib.request
            with urllib.request.urlopen('http://127.0.0.1:20241/ready', timeout=3) as r:
                ready = r.status == 200
        except OSError:
            pass
    return {'installed': bool(shutil.which('cloudflared')), 'active': active == 'active', 'ready': ready,
            'configured': os.path.exists(TUNNEL_ENV)}


def tunnel_install():
    """cloudflared з офіційного репозиторію Cloudflare (оновлюється разом із системою)."""
    if shutil.which('cloudflared'):
        return
    os.makedirs(os.path.dirname(CF_KEY), exist_ok=True)
    run(['curl', '-fsSL', '-o', CF_KEY + '.tmp', 'https://pkg.cloudflare.com/cloudflare-main.gpg'], 120, check=True)
    os.chmod(CF_KEY + '.tmp', 0o644)
    os.replace(CF_KEY + '.tmp', CF_KEY)
    with open(CF_LIST, 'w') as f:
        f.write('deb [signed-by=%s] https://pkg.cloudflare.com/cloudflared any main\n' % CF_KEY)
    # оновлюємо лише цей список — швидше, і чужі зламані репозиторії не заважають
    run(['apt-get', 'update', '-o', 'Dir::Etc::sourcelist=' + CF_LIST, '-o', 'Dir::Etc::sourceparts=-',
         '-o', 'APT::Get::List-Cleanup=0'], 300, check=True)
    r = subprocess.run(['apt-get', 'install', '-y', '-o', 'DPkg::Lock::Timeout=300', 'cloudflared'], timeout=900,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                       env=dict(os.environ, DEBIAN_FRONTEND='noninteractive'))
    if r.returncode or not shutil.which('cloudflared'):
        raise Fail('Не вдалося встановити cloudflared: ' + r.stdout.strip()[-300:])


def do_tunnel(a):
    op = a.get('op', 'status')
    if op == 'status':
        return tunnel_status()
    if op == 'up':
        tok = str(a.get('token') or '')
        if not TUNNEL_TOKEN_RE.match(tok):
            raise Fail('Неправильний токен тунелю')
        with LOCK:
            tunnel_install()
            os.makedirs(os.path.dirname(TUNNEL_ENV), mode=0o755, exist_ok=True)
            old = os.umask(0o077)
            try:
                with open(TUNNEL_ENV + '.tmp', 'w') as f:
                    f.write('TUNNEL_TOKEN=%s\n' % tok)
            finally:
                os.umask(old)
            os.replace(TUNNEL_ENV + '.tmp', TUNNEL_ENV)
            unit = os.path.join('/etc/systemd/system', TUNNEL_UNIT)
            if not os.path.exists(unit):                         # служба з'явилась у цьому оновленні
                shutil.copy(os.path.join(SRC, 'core', 'systemd', TUNNEL_UNIT), unit)
            run(['systemctl', 'daemon-reload'], 60)
            run(['systemctl', 'enable', '-q', TUNNEL_UNIT], 60, check=True)
            run(['systemctl', 'restart', TUNNEL_UNIT], 60, check=True)
        for _ in range(30):                                       # з'єднання з Cloudflare — кілька секунд
            st = tunnel_status()
            if st['ready']:
                break
            time.sleep(1)
        return st
    if op == 'down':
        with LOCK:
            run(['systemctl', 'disable', '--now', '-q', TUNNEL_UNIT], 60)
            if os.path.exists(TUNNEL_ENV):
                os.remove(TUNNEL_ENV)
        return tunnel_status()
    raise Fail('Невідома дія з тунелем')


# ───────────────────────── оновлення з відкатом ─────────────────────────

def git(*args, timeout=600):
    try:
        return run(['git', '-C', SRC, *args], timeout)
    except subprocess.TimeoutExpired:
        raise Fail('GitHub не відповів за %d хв — дуже повільний інтернет. Перевір швидкість у блоці «мережа».' % (timeout // 60))


def fetch():
    """git fetch лише гілки, за якою йде сервер (зазвичай main), без службових гілок CI."""
    up = git('rev-parse', '--abbrev-ref', '@{u}', timeout=10).stdout.strip() or 'origin/main'
    br = up.split('/', 1)[-1]
    git('config', 'remote.origin.fetch', f'+refs/heads/{br}:refs/remotes/origin/{br}', timeout=10)
    return git('fetch', '--quiet', 'origin')


def git_version():
    r = git('log', '-1', '--format=%h %cI', timeout=10)
    return r.stdout.strip() if r.returncode == 0 else ''


def panel_alive(timeout=40):
    import urllib.request
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen('http://127.0.0.1/api/ping', timeout=3) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(1)
    return False


def do_update(_):
    """git pull; перезапуск служб; якщо панель не піднялась — повернення на попередню версію."""
    with LOCK:
        before = git('rev-parse', 'HEAD', timeout=10).stdout.strip()
        r = fetch()
        if r.returncode:
            raise Fail('Немає зв\'язку з GitHub: ' + r.stderr.strip()[-200:])
        target = git('rev-parse', '@{u}', timeout=10).stdout.strip()
        if not target or target == before:
            return {'changed': False, 'version': git_version()}
        n = git('rev-list', '--count', before + '..' + target, timeout=10).stdout.strip()
        if git('reset', '--hard', target).returncode:
            raise Fail('Не вдалося перейти на нову версію')
        health_note(before[:7], target[:7], int(n) if n.isdigit() else None)    # перезапуски служб далі — частина оновлення
        run(['systemctl', 'restart', 'hata'], 60)
        if not panel_alive():
            git('reset', '--hard', before)
            run(['systemctl', 'restart', 'hata'], 60)
            health_note(before[:7], target[:7], None, failed=True)
            raise Fail('Нова версія не запустилась — повернув попередню')
        run(['systemctl', 'try-restart', 'vidbox', 'hata-screen'], 60)
        threading.Timer(3, quit_gazda).start()   # systemd підніме gazda вже з новим кодом
        return {'changed': True, 'from': before[:7], 'version': git_version()}


def health_note(old, new, n, failed=False):
    if HEALTH is None:
        return
    try:
        import health
        health.note_update(old, new, n, failed)
    except Exception as e:
        print('gazda: ТО не записало оновлення:', repr(e), flush=True)


def quit_gazda():
    """Вийти так, щоб ТО дописало буфер замірів і свій стан (інакше після оновлення губились останні хвилини)."""
    try:
        if HEALTH is not None:
            import health
            health.stop()
    except Exception as e:
        print('gazda: ТО не встигло зберегтись:', repr(e), flush=True)
    os._exit(0)


def do_update_check(_):
    """Що прийде з оновленням: список нових комітів (без зміни коду)."""
    with LOCK:
        r = fetch()
        if r.returncode:
            raise Fail('Немає зв\'язку з GitHub')
        log = git('log', '--format=%h%x09%s', '-n', '20', 'HEAD..@{u}', timeout=10).stdout
    commits = [dict(zip(('hash', 'msg'), l.split('\t', 1))) for l in log.splitlines() if '\t' in l]
    return {'version': git_version(), 'commits': commits}


# ───────────────────────── журнал ─────────────────────────

JOURNAL_UNITS = ('hata', 'vidbox', 'gazda', 'hata-screen')


def do_journal(a):
    """Останні рядки журналу служб Hata й події ТО (диски, USB, світло, інтернет…) — для блоку «журнал» у панелі.
    src: '' — усе; назва служби — лише її; 'події' — лише події ТО."""
    n = min(max(int(a.get('n') or 14), 1), 300)
    src = a.get('src') or ''
    if src and src not in JOURNAL_UNITS and src != 'події':
        raise Fail('Невідоме джерело журналу')
    lines = [] if src == 'події' else journal_lines(n, [src] if src else JOURNAL_UNITS)
    if HEALTH is not None and src in ('', 'події'):
        try:
            import health
            HEALTH.flush()
            evs = health.events(HEALTH, '1y', None, n)
            lines = [l for l in lines if not (l['unit'] == 'gazda' and 'заснув після' in l['msg'])]
            lines += [{'t': e['ts'], 'unit': 'події', 'msg': e['text'], 'lvl': e['lvl'], 'kind': e['kind']} for e in evs]
        except Exception as e:
            print('gazda: події ТО для журналу:', repr(e), flush=True)
    lines.sort(key=lambda l: l['t'])
    return {'lines': lines[-n:]}


def journal_lines(n, units):
    cmd = ['journalctl', '--no-pager', '-o', 'json', '-n', str(n)]
    for u in units:
        cmd += ['-u', u]
    lines = []
    for raw in run(cmd, 20).stdout.splitlines():
        try:
            j = json.loads(raw)
        except ValueError:
            continue
        msg = j.get('MESSAGE')
        if isinstance(msg, list):          # не-UTF-8 повідомлення journald віддає байтами
            msg = bytes(msg).decode('utf-8', 'replace')
        unit = j.get('_SYSTEMD_UNIT') or j.get('SYSLOG_IDENTIFIER') or ''
        if unit == 'init.scope':         # повідомлення самого systemd про службу («Started vidbox.service…»)
            unit = j.get('UNIT') or unit
        unit = unit.replace('.service', '')
        lines.append({'t': int(j.get('__REALTIME_TIMESTAMP', 0)) // 1000000, 'unit': unit,
                      'msg': str(msg or '')[:1000], 'lvl': 'red' if str(j.get('PRIORITY', '6')) <= '3' else 'yel' if str(j.get('PRIORITY', '6')) == '4' else ''})
    return lines


# ───────────────────────── пароль (лише з термінала) ─────────────────────────

def reset_password():
    """sudo gazda password — новий пароль для панелі, VidBox і апки, якщо старий забуто."""
    import getpass
    import hashlib
    cfg = '/var/lib/hata/hata.json'
    try:
        with open(cfg, encoding='utf-8') as f:
            c = json.load(f)
    except (OSError, ValueError):
        print('Hata ще не налаштована — відкрий панель у браузері, там майстер.')
        return 1
    a = getpass.getpass('Новий пароль: ')
    if len(a) < 6:
        print('Щонайменше 6 символів.')
        return 1
    if getpass.getpass('Ще раз: ') != a:
        print('Паролі не збігаються.')
        return 1
    h = hashlib.pbkdf2_hmac('sha256', a.encode('utf-8'), c['secret'].encode(), 120000).hex()
    uid, gid = USER_IDS()
    for path, key_secret in ((cfg, False), ('/var/lib/hata/vidbox/config.json', True)):
        try:
            with open(path, encoding='utf-8') as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        d['password_hash'] = h
        if key_secret:
            d['secret'] = c['secret']
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.chown(tmp, uid, gid)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    run(['systemctl', 'try-restart', 'hata', 'vidbox'], 60)
    print('Готово. Увійди з новим паролем; телефони й апка попросять його ще раз.')
    return 0


# ───────────────────────── Wi-Fi ─────────────────────────
# Через netplan (як і решта мережі в Ubuntu Server): наш файл — 60-hata-wifi.yaml, решту не чіпаємо.

WIFI_NETPLAN = '/etc/netplan/60-hata-wifi.yaml'


def wifi_iface():
    for n in sorted(os.listdir('/sys/class/net')):
        if os.path.isdir(f'/sys/class/net/{n}/wireless') or os.path.exists(f'/sys/class/net/{n}/phy80211'):
            return n
    return None


def ensure_pkgs(*names):
    """Доставити пакети, яких бракує (оновлення Hata не запускає інсталятор заново)."""
    missing = [n for n in names if run(['dpkg-query', '-W', '-f=${Status}', n], 10).stdout.find('install ok installed') < 0]
    if missing:
        r = run(['apt-get', 'install', '-y', '-q', '--no-install-recommends'] + missing, 600)
        if r.returncode:
            raise Fail('Не вдалося встановити ' + ', '.join(missing) + ' — потрібен інтернет')


def iw_text(s):
    """iw показує не-ASCII байти як \\xNN — повертаємо нормальний UTF-8 (кириличні назви мереж)."""
    try:
        return re.sub(rb'\\x([0-9a-fA-F]{2})', lambda m: bytes([int(m.group(1), 16)]), s.encode('latin-1', 'replace')).decode('utf-8', 'replace')
    except Exception:
        return s


def wifi_saved():
    try:
        m = re.search(r'access-points:\s*\n\s*("(?:[^"\\]|\\.)*")', read(WIFI_NETPLAN))
        return json.loads(m.group(1)) if m else None
    except ValueError:
        return None


def wifi_link(iface):
    out = run(['iw', 'dev', iface, 'link'], 10).stdout if shutil.which('iw') else ''
    ssid = re.search(r'^\s*SSID: (.*)$', out, re.M)
    sig = re.search(r'signal: (-?\d+)', out)
    return {'ssid': iw_text(ssid.group(1)) if ssid else None, 'signal': int(sig.group(1)) if sig else None}


# ───────────────────────── здоров'я дисків (SMART), сон ─────────────────────────
# smartctl читаємо з -n standby: якщо диск спить, не будимо (лише кнопка «Оновити» будить).
# Сон HDD з даними — один з режимів:
#   -1 «як є»   — Хата не втручається: диск чи док засинають за своїм таймером;
#    0 «ніколи» — тримати розкрученим;
#    N хв       — не давати заснути раніше, а після N хв без читань/записів приспати самим (smartctl -s standby,now).
# Для 0 і N: власний таймер диска вимикаємо (standby,off; apm,254 — щоб 2,5" не паркували головки щосекунди),
# а таймер контролера в доці (з Linux не змінити; у MAIWO із заводу вимкнений, 06.12 виставили 20 хв) перебиваємо
# крихітним читанням раз на 50 с.
#
# «Тихі» мости (QUIET_BRIDGES, JMS578 у доці MAIWO): команду сну ігнорують, а БУДЬ-ЯКИЙ SMART-запит — навіть
# -n standby — будить сплячий диск і скидає таймер сну мосту (у NVRAM виставлено DOCK_TIMER, 06.12). Тому:
# SMART читаємо лише, коли на диску була робота за останні SMART_EVERY (або ми самі тримаємо його розкрученим);
# після DOCK_TIMER без жодних звернень вважаємо, що його приспав док (by='dock'), з останніми відомими даними;
# «N хв» = тримаємо читанням N − DOCK_TIMER, далі відпускаємо — решту відлічує док; команд сну не шлемо.

SMART = {}        # пристрій → останнє прочитане (з часом)
DISK_IO = {}      # sda → [ознака активності, з якого часу без змін, чи вже приспали]
SMART_EVERY = 300
SLEEP_CHOICES = (-1, 0, 10, 20, 30, 60, 120)
KEEPALIVE_EVERY = 50
TUNED = {}        # sda → (серійник, чи прийняв диск команду) — кому вже вимкнули власний таймер
PINGED = {}       # sda → коли востаннє «торкались»
TOUCHED = {}      # sda → скільки секторів прочитали ми самі (ТО не рахує це чужою роботою)
LC_HIST = {}      # пристрій → [(час, паркувань головок)] за останні ~2 год — щоб бачити, чи паркування вщухло
SLEEP_CHECK = 90  # через скільки секунд після команди сну перевірити, чи диск справді заснув
SLEEP_IGNORED = {}  # sda → серійник: міст відповів «ок» на команду сну, але диск крутиться далі (JMS578 у MAIWO)
QUIET_BRIDGES = {'152d:0578'}   # JMicron JMS578 (док MAIWO)
DOCK_TIMER = 20 * 60            # таймер сну мостів доку, с (JMMassProd, Standby Timer 20)
LAST_HIT = {}     # sda → коли востаннє до диска зверталися будь-як: робота, SMART, наше читання
BRIDGE = {}       # sda → (серійник, 'vvvv:pppp' USB-моста)


def usb_bridge(d):
    """VID:PID USB-моста, за яким стоїть диск (з sysfs), або ''."""
    k = d['kname']
    c = BRIDGE.get(k)
    if c and c[0] == d['serial']:
        return c[1]
    vid, p = '', os.path.realpath('/sys/block/%s/device' % k)
    while p and p != '/':
        if os.path.exists(os.path.join(p, 'idVendor')):
            vid = '%s:%s' % (read(os.path.join(p, 'idVendor')).strip(), read(os.path.join(p, 'idProduct')).strip())
            break
        p = os.path.dirname(p)
    BRIDGE[k] = (d['serial'], vid)
    return vid


def quiet_bridge(d):
    return bool(d.get('usb')) and not d.get('loop') and usb_bridge(d) in QUIET_BRIDGES


def lc_note(dev, s):
    if s.get('load_cycles') is None:
        return
    h = [x for x in LC_HIST.get(dev, []) if x[0] > time.time() - 7200]
    if not h or h[-1][1] != s['load_cycles'] or time.time() - h[-1][0] > 600:
        h.append((time.time(), s['load_cycles']))
    LC_HIST[dev] = h


def lc_rate(dev):
    """Паркувань за годину за останні 30–120 хв (None, якщо замало даних)."""
    h = LC_HIST.get(dev) or []
    if len(h) < 2 or h[-1][0] - h[0][0] < 1800:
        return None
    return round((h[-1][1] - h[0][1]) / (h[-1][0] - h[0][0]) * 3600)


def lsblk_tree():
    r = run(['lsblk', '-J', '-b', '-o', 'NAME,PATH,TYPE,TRAN,MODEL,SERIAL,SIZE,ROTA,MOUNTPOINT,FSTYPE'], 20)
    try:
        return json.loads(r.stdout or '{}').get('blockdevices', [])
    except ValueError:
        return []


IDENT = {}        # (пристрій, серійник від мосту, diskseq) → справжній серійник диска з ATA IDENTIFY
DSEQ = {}         # sda → diskseq ядра: змінюється щоразу, коли під цим ім'ям з'являється (інший) диск


def disk_seq(kname):
    return read('/sys/block/%s/diskseq' % kname).strip() or None


def forget_disk(dev, kname):
    """Під ім'ям sdX тепер інший диск (док перепідключився, імена перемішались) — забути все, що знали про старий."""
    for d in (SMART, LC_HIST):
        d.pop(dev, None)
    for d in (DISK_IO, TUNED, PINGED, TOUCHED, SLEEP_IGNORED, LAST_HIT, BRIDGE):
        d.pop(kname, None)


def true_serial(dev, bridge):
    """Справжній серійник диска (smartctl -i через SAT). Мости в доках часто дають усім дискам однаковий серійник
    (у Maiwo — 000000004BA8 на всі чотири) — тоді ТО змішувало диски в один, а налаштування сну були спільні.
    IDENTIFY відповідає електроніка диска — платтери не розкручує. Запам'ятовуємо до перепідключення."""
    key = (dev, bridge, disk_seq(os.path.basename(dev)))
    if key in IDENT:
        return IDENT[key]
    sn = ((SMART.get(dev) or {}).get('serial') or '').strip()     # кеш чистий: phys_disks скидає його при зміні diskseq
    if not sn:
        for extra in ([], ['-d', 'sat'], ['-d', 'sat,12']):
            try:
                j = json.loads(run(['smartctl', '-j', '-i'] + extra + [dev], 30).stdout or '{}')
            except (OSError, ValueError, subprocess.TimeoutExpired):
                continue
            sn = (j.get('serial_number') or '').strip()
            if sn:
                break
    if sn:
        IDENT[key] = sn
    return sn or None


def phys_disks():
    """Фізичні диски Хати: системний і ті, що підключені в /srv/disks (з усіма їхніми розділами)."""
    out = []
    for d in lsblk_tree():
        mounts = []

        def walk(n):
            if n.get('mountpoint'):
                mounts.append(n['mountpoint'])
            for c in n.get('children') or []:
                walk(c)
        walk(d)
        system = any(m in ('/', '/boot', '/boot/efi') for m in mounts)
        ours = [os.path.basename(m) for m in mounts if m.startswith(DISKS + '/')]
        if not system and not ours:
            continue
        out.append({'dev': d.get('path'), 'kname': d.get('name'), 'names': (['система'] if system else []) + ours,
                    'model': full_model(d.get('name') or '', d.get('model')), 'serial': (d.get('serial') or '').strip(),
                    'size': int(d.get('size') or 0), 'rot': str(d.get('rota')) in ('1', 'True', 'true'),
                    'usb': d.get('tran') == 'usb', 'system': system, 'loop': d.get('type') == 'loop'})
    for d in out:
        if d['loop'] or not d['kname']:
            continue
        sq = disk_seq(d['kname'])
        if sq and DSEQ.get(d['kname']) not in (None, sq):
            forget_disk(d['dev'], d['kname'])   # інакше дані й серійник попереднього диска «переїдуть» на цей
        if sq:
            DSEQ[d['kname']] = sq
    seen = {}
    for d in out:
        seen[d['serial']] = seen.get(d['serial'], 0) + 1
    for d in out:
        if d['serial'] and seen[d['serial']] > 1 and not d['loop']:       # міст дав однаковий серійник кільком дискам
            real = true_serial(d['dev'], d['serial'])
            d['bridge_serial'] = d['serial']
            d['serial'] = real or '%s-%s' % (d['serial'], d['kname'])
    return out


ATTR = {4: 'spinups', 5: 'realloc', 9: 'hours', 12: 'cycles', 193: 'load_cycles', 187: 'uncorrect_rep', 188: 'timeout', 194: 'temp', 190: 'temp_air',
        196: 'realloc_ev', 197: 'pending', 198: 'uncorrect', 199: 'crc', 177: 'wear_level', 231: 'life_left', 233: 'media_wear'}


def parse_smart(j):
    s = {'state': 'active', 'model': j.get('model_name') or j.get('model_family') or '', 'serial': j.get('serial_number') or '',
         'firmware': j.get('firmware_version') or '', 'rpm': j.get('rotation_rate'),
         'passed': (j.get('smart_status') or {}).get('passed'), 'temp': (j.get('temperature') or {}).get('current'),
         'hours': (j.get('power_on_time') or {}).get('hours'), 'cycles': j.get('power_cycle_count'),
         'form': (j.get('form_factor') or {}).get('name')}
    for a in (j.get('ata_smart_attributes') or {}).get('table') or []:
        k = ATTR.get(a.get('id'))
        if not k:
            continue
        raw = (a.get('raw') or {}).get('value')
        if k in ('temp', 'temp_air'):
            raw = raw & 0xFF if isinstance(raw, int) else raw     # у старших байтах — мін/макс
            if s['temp'] is None:
                s['temp'] = raw
            continue
        if k in ('wear_level', 'life_left', 'media_wear'):
            s['life'] = a.get('value')                # нормалізоване 100 → 0
            continue
        s[k] = raw
        if a.get('when_failed'):
            s.setdefault('failing', []).append(a.get('name'))
    nv = j.get('nvme_smart_health_information_log')
    if nv:
        s.update(temp=s['temp'] if s['temp'] is not None else nv.get('temperature'), hours=nv.get('power_on_hours', s['hours']),
                 cycles=nv.get('power_cycles', s['cycles']), life=100 - int(nv.get('percentage_used') or 0),
                 media_errors=nv.get('media_errors'), spare=nv.get('available_spare'), critical=nv.get('critical_warning'))
    return s


def smart_read(dev, wake=False):
    """Прочитати SMART. Повертає словник зі state: active | standby | none (недоступно) і причиною."""
    msgs, empty = '', None
    for extra in ([], ['-d', 'sat'], ['-d', 'sat,12']):     # sat,12 — для частини мостів ASMedia/JMicron
        cmd = ['smartctl', '-j', '-a'] + ([] if wake else ['-n', 'standby']) + extra + [dev]
        try:
            r = run(cmd, 60)
        except (OSError, subprocess.TimeoutExpired) as e:
            return {'state': 'none', 'why': 'smartctl не запустився: %s' % e}
        try:
            j = json.loads(r.stdout or '{}')
        except ValueError:
            j = {}
        sc = j.get('smartctl') or {}
        ex = sc.get('exit_status', r.returncode)
        msgs = ' '.join(m.get('string', '') for m in sc.get('messages') or []).strip()
        if re.search(r'STANDBY|SLEEP', msgs, re.I):
            return {'state': 'standby'}
        if ex & 3 and not (j.get('smart_status') or j.get('ata_smart_attributes') or j.get('nvme_smart_health_information_log')):
            continue                     # не відкрився або не той тип — пробуємо як SAT (USB-адаптери)
        s = parse_smart(j)
        if s['passed'] is None and s['temp'] is None and s['hours'] is None:
            empty = {'state': 'none', 'why': msgs or 'SMART вимкнено або не підтримується', 'model': s['model']}
            continue                     # міст відповів, але без даних — пробуємо інший спосіб
        return s
    if empty:
        return empty
    return {'state': 'none', 'why': msgs or 'SMART недоступний (адаптер не передає дані диска)'}


def disk_io(kname):
    for line in read('/proc/diskstats').splitlines():
        p = line.split()
        if len(p) > 9 and p[2] == kname:
            return (p[5], p[9])          # прочитано й записано секторів
    return None


def sleep_key(d):
    return d['serial'] or d['dev']


def sleep_mode(sleep, d):
    v = sleep.get(sleep_key(d))
    if v is None and d.get('bridge_serial'):      # до розрізнення дисків у доці налаштування було спільне — беремо його
        v = sleep.get(d['bridge_serial'])
    return -1 if v is None else int(v)


def smartctl_set(dev, *sets):
    args = [x for v in sets for x in ('-s', v)]
    r = run(['smartctl'] + args + [dev], 30)
    if r.returncode & 3:
        r = run(['smartctl', '-d', 'sat'] + args + [dev], 30)
    return not r.returncode & 7         # 4 — диск не прийняв якусь із команд


def touch_disk(dev, size):
    """Прочитати 4 КБ з випадкового місця напряму з диска (повз кеш), щоб док бачив роботу."""
    buf = mmap.mmap(-1, 4096)           # вирівняний буфер для O_DIRECT
    fd = os.open(dev, os.O_RDONLY | getattr(os, 'O_DIRECT', 0))
    try:
        os.preadv(fd, [buf], random.randrange(0, max(1, size // 4096 - 1)) * 4096)
    finally:
        os.close(fd)
        buf.close()


def smart_woke(dev):
    """Диск отримав запит — він уже не спить (SMART прочитаємо за розкладом)."""
    c = SMART.get(dev)
    if c and c.get('state') == 'standby':
        c['state'] = 'active'
        c.pop('by', None)
        c.pop('by_min', None)
        c.pop('check_at', None)


def disk_care(now):
    """Раз на 20 с з keeper: SMART раз на 5 хв (не будячи), приспати бездіяльні HDD."""
    sleep = load_state().get('sleep') or {}
    disks = phys_disks()
    import guard
    keep_ai = guard.ai_keep(sys.modules[__name__], now)      # субтитри ШІ в роботі — диски з бібліотекою не засинають
    for k in set(TUNED) - {d['kname'] for d in disks}:      # диск зник — при поверненні налаштуємо знову
        TUNED.pop(k, None)
    for d in disks:
        dev, kname = d['dev'], d['kname']
        quiet = quiet_bridge(d)
        io = disk_io(kname)
        st = DISK_IO.setdefault(kname, [io, now, False])
        if io != st[0]:
            DISK_IO[kname] = st = [io, now, False]
            LAST_HIT[kname] = now
            smart_woke(dev)
        LAST_HIT.setdefault(kname, now)
        mins = sleep_mode(sleep, d)
        ai = bool(keep_ai & set(d['names']))
        hold = max(0, mins * 60 - DOCK_TIMER) if quiet else mins * 60   # скільки тримаємо читанням після роботи
        holding = d['rot'] and (ai or mins == 0 or mins > 0 and not st[2] and now - st[1] < hold)
        cache = SMART.get(dev) or {}
        check = cache.get('check_at')       # після нашої команди сну ще не перевірили, чи диск справді заснув
        # приспали ми, перевірили, що спить, і ніхто не звертався — не питаємо: деякі мости від цього будять диск
        slept = cache.get('state') == 'standby' and cache.get('by') == 'hata' and not check
        due = now >= check if check else now - cache.get('at', 0) > SMART_EVERY
        if quiet:
            # кожен запит будить диск і скидає таймер доку — питаємо, лише коли диск і так працює
            due = due and (now - st[1] < SMART_EVERY or holding) and cache.get('by') != 'dock'
        if not d['loop'] and not slept and due:
            got = smart_read(dev)
            if quiet:
                LAST_HIT[kname] = time.time()
            # хто приспав: Хата (запам'ятали, коли приспала) чи сам диск або док — для ТО
            by = cache.get('by') if cache.get('state') == 'standby' and cache.get('by') else 'disk'
            if got.get('state') == 'standby' and cache.get('state') not in (None, 'none'):
                cache = dict(cache, state='standby', at=now, by=by)        # спить — лишаємо останні значення
                cache.pop('check_at', None)
            else:
                if check and got.get('state') not in (None, 'none'):
                    # міст сказав «ок», а диск крутиться: команда до диска не дійшла. Не вдаємо, що спить,
                    # і більше не командуємо — приспить власний таймер доку, якщо він є
                    if SLEEP_IGNORED.get(kname) != d['serial']:
                        print('gazda: диск %s не заснув за командою — міст її не передає; чекаю власного таймера доку'
                              % '/'.join(d['names']), flush=True)
                    SLEEP_IGNORED[kname] = d['serial']
                cache = dict(got, at=now, **({'by': by} if got.get('state') == 'standby' else {}))
                lc_note(dev, cache)
            SMART[dev] = cache
        if quiet and d['rot'] and cache.get('state') == 'active' and not holding and now - LAST_HIT[kname] >= DOCK_TIMER + 60:
            # без жодних звернень довше за таймер доку — док його приспав; не перевіряємо (запит розбудив би)
            SMART[dev] = dict(cache, state='standby', by='dock', at=now)
        if not d['rot'] or d['system'] or d['loop'] or mins < 0 and not ai:
            TUNED.pop(kname, None)
            continue
        if mins >= 0 and not quiet and (TUNED.get(kname) or (None,))[0] != d['serial']:
            ok = smartctl_set(dev, 'standby,off', 'apm,254')
            TUNED[kname] = (d['serial'], ok)
            print('gazda: диск %s — власний таймер сну %s' % ('/'.join(d['names']), 'вимкнено' if ok else 'вимкнути не вдалося (тримаю читанням)'), flush=True)
        if (ai or mins == 0 or not st[2] and now - st[1] < hold) and now - PINGED.get(kname, 0) >= KEEPALIVE_EVERY:
            PINGED[kname] = now
            if ai:
                st[2] = False             # після черги рахуємо простій заново, а не «вже приспали»
            try:
                touch_disk(dev, d['size'])
                LAST_HIT[kname] = now
                TOUCHED[kname] = TOUCHED.get(kname, 0) + 8
                st[0] = disk_io(kname)            # своє читання за роботу не рахуємо
                smart_woke(dev)
            except OSError as e:
                if KEEPER_SAID.get(dev) != str(e):
                    print('gazda: не вдалося торкнутись диска %s: %s' % (dev, e), flush=True)
                    KEEPER_SAID[dev] = str(e)
        if mins > 0 and not ai and not st[2] and now - st[1] >= hold:
            st[2] = True                  # далі не «торкаємось» — диск може заснути
            if quiet or SLEEP_IGNORED.get(kname) == d['serial']:
                continue                  # команду цей міст ігнорує — лишаємо сон таймеру доку
            r = run(['smartctl', '-s', 'standby,now', dev], 30)
            if r.returncode & 3:
                r = run(['smartctl', '-d', 'sat', '-s', 'standby,now', dev], 30)
            if not r.returncode & 3:
                # «спить» лише після перевірки: міст може відповісти «ок», не передавши команду диску
                SMART.setdefault(dev, {}).update(state='standby', by='hata', by_min=mins, check_at=now + SLEEP_CHECK)
                print('gazda: диск %s — команда сну після %d хв без роботи' % ('/'.join(d['names']), mins), flush=True)


def do_disk_health(a):
    op = a.get('op') or 'status'
    disks = {d['dev']: d for d in phys_disks()}
    if op == 'refresh':                  # кнопка «Оновити»: читаємо зараз, навіть якщо диск спить
        dev = a.get('dev')
        if dev not in disks:
            raise Fail('Диск не знайдено')
        if disks[dev]['loop']:
            raise Fail('Це не фізичний диск — SMART тут немає')
        SMART[dev] = dict(smart_read(dev, wake=True), at=time.time())
        lc_note(dev, SMART[dev])
        DISK_IO[disks[dev]['kname']] = [disk_io(disks[dev]['kname']), time.time(), False]
        LAST_HIT[disks[dev]['kname']] = time.time()
    elif op == 'sleep':
        dev, mins = a.get('dev'), a.get('minutes')
        if dev not in disks:
            raise Fail('Диск не знайдено')
        if mins not in SLEEP_CHOICES:
            raise Fail('Невідомий час')
        if disks[dev]['system'] or not disks[dev]['rot']:
            raise Fail('Засинання — лише для жорстких дисків з даними')
        with LOCK:
            st = load_state()
            if mins < 0:
                st.setdefault('sleep', {}).pop(sleep_key(disks[dev]), None)
            else:
                st.setdefault('sleep', {})[sleep_key(disks[dev])] = mins
            save_state(st)
        if disks[dev]['kname'] in DISK_IO:
            DISK_IO[disks[dev]['kname']][2] = False
    elif op == 'ai_awake':
        with LOCK:
            st = load_state()
            st['ai_awake'] = bool(a.get('on'))
            save_state(st)
        import guard
        guard.G['ai_at'] = 0
    elif op == 'idle3':
        dev = a.get('dev')
        if dev not in disks or not disks[dev]['rot']:
            raise Fail('Диск не знайдено')
        if not re.match(r'(?i)^(WDC|WD)', disks[dev]['model'] or (SMART.get(dev) or {}).get('model') or ''):
            raise Fail('Таймер idle3 є лише в дисках Western Digital')
        v = a.get('value')
        if v not in (None, 'off') and not (isinstance(v, int) and 1 <= v <= 255):
            raise Fail('Невідоме значення таймера')
        import guard
        return guard.idle3(sys.modules[__name__], dev, v)
    elif op != 'status':
        raise Fail('Невідома дія')
    sleep = load_state().get('sleep') or {}
    now = time.time()
    out = []
    for d in disks.values():
        io = DISK_IO.get(d['kname'])
        sm = dict(SMART.get(d['dev']) or {})
        if d['loop']:
            sm = {'state': 'none', 'why': 'віртуальний диск (файл) — SMART немає'}
        elif lc_rate(d['dev']) is not None:
            sm['lc_rate'] = lc_rate(d['dev'])
        tuned = TUNED.get(d['kname'])
        out.append(dict(d, smart=sm, sleep=sleep_mode(sleep, d), tuned=tuned[1] if tuned else None,
                        idle=int(now - io[1]) if io else None, sleepable=d['rot'] and not d['system'] and not d['loop'], sleep_ignored=SLEEP_IGNORED.get(d['kname']) == d['serial'],
                        dock=DOCK_TIMER // 60 if quiet_bridge(d) else None,
                        usage={n: usage(os.path.join(DISKS, n)) for n in d['names'] if n != 'система'}))
    out.sort(key=lambda d: (not d['system'], d['names']))
    import guard
    return {'disks': out, 'choices': list(SLEEP_CHOICES), 'aiAwake': load_state().get('ai_awake', True) is not False,
            'aiKeep': sorted(guard.G['ai_disks'])}


KEEPER_SAID = {}


def do_health(a):
    """ТО: зведення, графіки, події, таблиця за період, пороги, експорт, енергія (core/health.py)."""
    import health
    if HEALTH is None:
        raise Fail('ТО ще запускається — спробуй за хвилину')
    op = a.get('op') or 'summary'
    if op == 'set_limits':
        with LOCK:
            st = load_state()
            if a.get('reset'):
                st.pop('health_limits', None)
            else:
                st['health_limits'] = dict(st.get('health_limits') or {}, **health.clean_limits(a.get('limits')))
            save_state(st)
        op = 'limits'
    if op == 'set_energy':           # тариф і звірка з ватметром
        with LOCK:
            st = load_state()
            try:
                st['energy'] = health.energy_set(st.get('energy'), a, HEALTH)
            except ValueError as e:
                raise Fail(str(e))
            save_state(st)
        op = 'energy'
    try:
        return health.handle(HEALTH, dict(a, op=op), sys.modules[__name__])
    except ValueError as e:
        raise Fail(str(e))


# Режим продуктивності на час субтитрів ШІ: VidBox у режимі «максимальна швидкість» кладе файл з PID розпізнавання;
# поки цей процес живий — профіль Asus «performance» (якщо є), EPP процесора «performance» і вентилятори на 100 %
# (asus-nb-wmi: pwm1_enable 0 — на повну, 2 — авто); потім — як було. Попередні значення зберігаємо в стані gazda,
# щоб повернути їх і після перезапуску gazda посеред розпізнавання.
BOOST_FLAG = '/var/lib/hata/vidbox/whisper/boost'
BOOST = {'on': None}


def boost_targets():
    """[(файл, значення на час розпізнавання)] — лише те, що є на цьому ноутбуці."""
    out = []
    pp = '/sys/firmware/acpi/platform_profile'
    if os.path.exists(pp) and 'performance' in read(pp + '_choices').split():
        out.append((pp, 'performance'))
    out += [(p, 'performance') for p in sorted(glob.glob('/sys/devices/system/cpu/cpu[0-9]*/cpufreq/energy_performance_preference'))]
    for h in glob.glob('/sys/class/hwmon/hwmon*'):
        if read(h + '/name') == 'asus' and os.path.exists(h + '/pwm1_enable'):
            out.append((h + '/pwm1_enable', '0'))
    return out


def boost_write(p, v):
    try:
        with open(p, 'w') as f:
            f.write(v)
        return True
    except OSError:
        return False


def boost_care():
    want = False
    try:
        pid = int(read(BOOST_FLAG) or 0)
        want = pid > 0 and 'whisper_worker' in read('/proc/%d/cmdline' % pid)
    except ValueError:
        pass
    if want == BOOST['on']:
        return
    with LOCK:
        st = load_state()
        saved = st.get('boost_saved') or {}
        if want and not saved:
            done = []
            for p, v in boost_targets():
                old = read(p)
                if old and boost_write(p, v):
                    saved[p] = old
                    done.append('вентилятори 100 %' if p.endswith('pwm1_enable') else os.path.basename(p))
            st['boost_saved'] = saved
            save_state(st)
            print('gazda: субтитри ШІ — режим продуктивності (%s)' % ', '.join(sorted(set(done))), flush=True)
        elif not want and saved:
            for p, v in saved.items():
                boost_write(p, v)
            st.pop('boost_saved', None)
            save_state(st)
            print('gazda: субтитри ШІ — режим продуктивності вимкнено, усе як було', flush=True)
    BOOST['on'] = want


def keeper():
    """Фонова турбота, раз на 20 с:
    - диск з fstab з'явився пізніше за завантаження (USB, док без живлення) — підмонтувати;
    - енергозбереження Wi-Fi знову ввімкнулось (після перепідключення) — вимкнути: серверу воно лише ріже швидкість;
    - SMART дисків раз на 5 хв (не будячи сплячих) і сон бездіяльних HDD."""
    while True:
        try:
            for line in read(FSTAB).splitlines():
                if not line.endswith(FSTAB_MARK):
                    continue
                key, devpath = fstab_src(line)
                point = line.split()[1]
                if devpath and os.path.exists(devpath) and not os.path.ismount(point):
                    with LOCK:
                        r = run(['mount', point], 60)
                    msg = 'з запізненням' if r.returncode == 0 else '— не вдалося: ' + r.stderr.strip()[-200:]
                    if KEEPER_SAID.get(point) != msg:      # не засмічуємо журнал однаковою помилкою щоразу
                        print('gazda: підмонтував' if r.returncode == 0 else 'gazda: не підмонтував', point, msg, flush=True)
                        KEEPER_SAID[point] = msg
            try:
                import guard
                guard.care(sys.modules[__name__], time.time())
            except Exception as e:
                print('gazda сторож:', repr(e), flush=True)
            if shutil.which('smartctl'):
                disk_care(time.time())
            boost_care()
            try:
                static_follow()
            except Exception as e:
                print('gazda постійна адреса:', repr(e), flush=True)
            iface = wifi_iface()
            if iface and shutil.which('iw') and 'on' in run(['iw', 'dev', iface, 'get', 'power_save'], 10).stdout:
                run(['iw', 'dev', iface, 'set', 'power_save', 'off'], 10)
        except Exception as e:      # турбота не має валити gazda
            print('gazda keeper:', repr(e), flush=True)
        time.sleep(20)


def do_wifi(a):
    op = a.get('op') or 'status'
    iface = wifi_iface()
    if not iface:
        return {'iface': None}
    if op == 'status':
        return dict(wifi_link(iface), iface=iface, saved=wifi_saved())
    ensure_pkgs('iw', 'wpasupplicant')
    if op == 'scan':
        run(['ip', 'link', 'set', iface, 'up'], 10)
        for _ in range(3):
            r = run(['iw', 'dev', iface, 'scan'], 40)
            if r.returncode == 0:
                break
            time.sleep(1.5)          # «Device or resource busy» — адаптер ще шукає сам
        nets = {}
        for block in re.split(r'^BSS ', r.stdout, flags=re.M)[1:]:
            m = re.search(r'^\s*SSID: (.+)$', block, re.M)
            if not m or not m.group(1).strip():
                continue
            ssid = iw_text(m.group(1).strip())
            sig = re.search(r'signal: (-?[\d.]+)', block)
            freq = re.search(r'freq: (\d+)', block)
            n = {'ssid': ssid, 'signal': int(float(sig.group(1))) if sig else -100,
                 'secure': bool(re.search(r'^\s*(RSN|WPA):', block, re.M)),
                 'band': '5 ГГц' if freq and int(freq.group(1)) > 4000 else '2,4 ГГц'}
            if ssid not in nets or n['signal'] > nets[ssid]['signal']:
                nets[ssid] = n
        return {'iface': iface, 'networks': sorted(nets.values(), key=lambda n: -n['signal'])}
    if op == 'connect':
        ssid, pw = str(a.get('ssid') or ''), str(a.get('password') or '')
        if not 0 < len(ssid.encode()) <= 32:
            raise Fail('Назва мережі — від 1 до 32 символів')
        if pw and not 8 <= len(pw) <= 63:
            raise Fail('Пароль Wi-Fi — від 8 до 63 символів')
        ap = ('\n          password: ' + json.dumps(pw, ensure_ascii=False)) if pw else ' {}'
        text = ('# Записано Hata (панель → мережа → Wi-Fi). Змінюй через панель.\nnetwork:\n  version: 2\n  wifis:\n'
                f'    {iface}:\n      dhcp4: true\n      optional: true\n'
                '      dhcp4-overrides:\n        route-metric: 2000\n'        # кабель (1024) завжди важливіший за Wi-Fi
                '      access-points:\n'
                f'        {json.dumps(ssid, ensure_ascii=False)}:{ap}\n')
        old = read(WIFI_NETPLAN, None)
        with LOCK:
            fd = os.open(WIFI_NETPLAN + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                f.write(text)
            os.replace(WIFI_NETPLAN + '.tmp', WIFI_NETPLAN)
            r = run(['netplan', 'apply'], 90)
        if r.returncode:
            raise Fail('netplan: ' + (r.stderr or r.stdout).strip()[-300:])
        for _ in range(30):              # до ~30 с на підключення й адресу
            time.sleep(1)
            if wifi_link(iface)['ssid'] == ssid and 'inet ' in run(['ip', '-4', 'addr', 'show', 'dev', iface], 10).stdout:
                return dict(wifi_link(iface), iface=iface, saved=ssid)
        if old is None:                  # не вийшло — прибираємо, щоб не лишати зламану мережу
            os.remove(WIFI_NETPLAN)
        else:
            with open(WIFI_NETPLAN, 'w', encoding='utf-8') as f:
                f.write(old)
        run(['netplan', 'apply'], 90)
        raise Fail('Не вдалося підключитися до «%s». Перевір пароль і чи ловить мережа біля ноутбука.' % ssid)
    if op == 'forget':
        with LOCK:
            if os.path.exists(WIFI_NETPLAN):
                os.remove(WIFI_NETPLAN)
            run(['netplan', 'apply'], 90)
        return {'iface': iface, 'saved': None}
    raise Fail('Невідома дія з Wi-Fi')


# ───────────────────────── постійна адреса вдома ─────────────────────────
# Кабельному підключенню — фіксована адреса (Wi-Fi лишається на DHCP як запасний).
# Файл 90-… читається останнім, тож перекриває dhcp4 з файлу інсталятора Ubuntu для того ж інтерфейсу.

STATIC_NETPLAN = '/etc/netplan/90-hata-static.yaml'


def ip_json(*args):
    try:
        return json.loads(run(['ip', '-j', *args], 10).stdout or '[]')
    except ValueError:
        return []


def static_status():
    t = read(STATIC_NETPLAN, '')
    m = re.search(r'^    (\S+):\n(?:.*\n)*?      addresses: \[([\d.]+)/(\d+)\]', t, re.M)
    return {'iface': m.group(1), 'ip': m.group(2)} if m else {}


STATIC_GONE = {}


def own_addr(ip, but=None):
    """На якому з власних інтерфейсів (крім but) уже є ця адреса — або None."""
    for i in ip_json('-4', 'addr', 'show'):
        if i.get('ifname') != but and any(x.get('local') == ip for x in i.get('addr_info', [])):
            return i.get('ifname')
    return None


def free_from_wifi(addr, plen, cable):
    """Роутер видав Wi-Fi сервера ту саму адресу, яку ми закріплюємо за кабелем (так було 30.11: старий адаптер
    зник разом з .200, і роутер віддав .200 Wi-Fi). Дві однакові адреси на двох інтерфейсах — роутер плутає, куди
    слати. Знімаємо її з Wi-Fi й просимо в роутера нову: кабель уже відповідає на .200, і роутер зазвичай
    її більше не пропонує. Повертає текст попередження, якщо Wi-Fi однаково лишився на цій адресі."""
    wl = own_addr(addr, but=cable)
    if not wl or not os.path.isdir('/sys/class/net/%s/wireless' % wl):
        return ''
    run(['ip', 'addr', 'del', '%s/%d' % (addr, plen), 'dev', wl], 10)
    if shutil.which('networkctl'):
        run(['networkctl', 'reconfigure', wl], 30)
    for _ in range(20):
        time.sleep(1)
        if any(x.get('local') and x.get('local') != addr for i in ip_json('-4', 'addr', 'show', 'dev', wl) for x in i.get('addr_info', [])):
            break
    if own_addr(addr, but=cable) == wl:
        mac = read('/sys/class/net/%s/address' % cable, '').strip()
        return ('Wi-Fi сервера знову отримав %s від роутера. Закріпи цю адресу в роутері за кабелем (MAC %s) — '
                'тоді Wi-Fi отримуватиме іншу.' % (addr, mac))
    return ''


ARP_SYSCTL = '/etc/sysctl.d/90-hata-arp.conf'
ARP_CONF = '''# Хата (gazda): кабель і Wi-Fi в одній домашній мережі. Без цього сервер відповідає на ARP за адресу кабелю
# ще й через Wi-Fi, роутер час від часу запам'ятовує не той MAC — і відповіді для кабелю приходять у Wi-Fi.
net.ipv4.conf.all.arp_filter = 1
net.ipv4.conf.all.arp_announce = 2
'''


def arp_tune():
    if read(ARP_SYSCTL, '') != ARP_CONF:
        with open(ARP_SYSCTL, 'w') as f:
            f.write(ARP_CONF)
    run(['sysctl', '-q', '-w', 'net.ipv4.conf.all.arp_filter=1', 'net.ipv4.conf.all.arp_announce=2'], 10)


def static_follow():
    """Кабельний адаптер замінили (новий хаб/док — нове ім'я enx<MAC>), а постійна адреса записана на старий:
    переносимо її на новий, щойно старого ~40 с немає, а підключений кабельний адаптер рівно один."""
    st = static_status()
    if not st or os.path.exists('/sys/class/net/' + st['iface']):
        STATIC_GONE.clear()
        return
    if STATIC_GONE.setdefault(st['iface'], time.time()) > time.time() - 40:
        return
    cands = []
    for n in os.listdir('/sys/class/net'):
        p = '/sys/class/net/' + n
        if (n.startswith(('en', 'eth')) and os.path.exists(p + '/device') and not os.path.isdir(p + '/wireless')
                and read(p + '/carrier', '0').strip() == '1'):
            cands.append(n)
    if len(cands) != 1:
        return
    old, new = st['iface'], cands[0]
    with LOCK:
        t = read(STATIC_NETPLAN, '')
        t2 = t.replace('    %s:\n' % old, '    %s:\n' % new, 1)
        if t2 == t:
            return
        fd = os.open(STATIC_NETPLAN + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as f:
            f.write(t2)
        os.replace(STATIC_NETPLAN + '.tmp', STATIC_NETPLAN)
        run(['netplan', 'apply'], 90)
    STATIC_GONE.clear()
    m = re.search(r'addresses: \[[\d.]+/(\d+)\]', t2)
    warn = free_from_wifi(st['ip'], int(m.group(1)) if m else 24, new)
    if warn:
        print('gazda: ' + warn, flush=True)
    msg = 'Кабельний адаптер змінився (%s → %s) — постійну адресу %s перенесено на новий' % (old, new, st['ip'])
    print('gazda: ' + msg, flush=True)
    if HEALTH is not None:
        try:
            import health
            health.note_event('ip_change', 'net', 'acc', msg)
        except Exception:
            pass


def do_static_ip(a):
    op = a.get('op') or 'status'
    if op == 'status':
        return {'static': static_status()}
    if op == 'clear':
        with LOCK:
            if os.path.exists(STATIC_NETPLAN):
                os.remove(STATIC_NETPLAN)
            run(['netplan', 'apply'], 90)
        return {'static': {}}
    if op != 'set':
        raise Fail('Невідома дія')
    iface, want = str(a.get('iface') or ''), str(a.get('ip') or '')
    if not re.fullmatch(r'[\w.-]{1,15}', iface) or not os.path.exists('/sys/class/net/' + iface):
        raise Fail('Невідоме підключення')
    if os.path.isdir('/sys/class/net/%s/wireless' % iface):
        raise Fail('Постійну адресу ставимо кабелю; Wi-Fi лишається запасним на DHCP')
    cur = next((x for i in ip_json('-4', 'addr', 'show', 'dev', iface) for x in i.get('addr_info', [])), None)
    gw = next((r.get('gateway') for r in ip_json('route', 'show', 'default', 'dev', iface) if r.get('gateway')), None)
    if not cur or not gw:
        raise Fail('Кабель зараз без адреси від роутера — підключи його й спробуй ще раз')
    plen = int(cur['prefixlen'])
    try:
        import ipaddress
        net = ipaddress.ip_network('%s/%d' % (cur['local'], plen), strict=False)
        addr = ipaddress.ip_address(want)
    except ValueError:
        raise Fail('Незрозуміла адреса: %s' % want)
    if addr not in net or addr in (net.network_address, net.broadcast_address) or str(addr) == gw:
        raise Fail('Адреса має бути в домашній мережі %s і не збігатися з роутером' % net)
    mine = own_addr(str(addr), but=iface)       # це не «інший пристрій», а сам сервер (наприклад, його Wi-Fi)
    if str(addr) != cur['local'] and not mine:
        # зайнята? телефони часто не відповідають на ping, тож дивимось ще й таблицю сусідів (ARP)
        pong = run(['ping', '-c', '2', '-W', '1', str(addr)], 10).returncode == 0
        neigh = 'lladdr' in run(['ip', 'neigh', 'show', str(addr)], 5).stdout
        if pong or neigh:
            raise Fail('%s уже зайнята іншим пристроєм — вибери іншу' % addr)
    text = ('# Записано Hata (панель → мережа → постійна адреса). Змінюй через панель.\nnetwork:\n  version: 2\n  ethernets:\n'
            f'    {iface}:\n      dhcp4: false\n      optional: true\n      addresses: [{addr}/{plen}]\n'
            f'      routes:\n        - to: default\n          via: {gw}\n          metric: 1024\n'
            f'      nameservers:\n        addresses: [{gw}, 1.1.1.1]\n')
    with LOCK:
        fd = os.open(STATIC_NETPLAN + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as f:
            f.write(text)
        os.replace(STATIC_NETPLAN + '.tmp', STATIC_NETPLAN)
        r = run(['netplan', 'apply'], 90)
        ok = r.returncode == 0
        for _ in range(15):          # чи працює: роутер відповідає з нової адреси
            if ok and run(['ping', '-c', '1', '-W', '1', '-I', iface, gw], 5).returncode == 0 and any(
                    x.get('local') == str(addr) for i in ip_json('-4', 'addr', 'show', 'dev', iface) for x in i.get('addr_info', [])):
                return {'static': static_status(), 'warn': free_from_wifi(str(addr), plen, iface) if mine else ''}
            time.sleep(1)
        os.remove(STATIC_NETPLAN)    # не вийшло — повертаємо як було, щоб не лишитись без мережі
        run(['netplan', 'apply'], 90)
    raise Fail('З адресою %s роутер не відповідає — повернув як було. %s' % (addr, (r.stderr or '').strip()[-200:]))


# ───────────────────────── спільні папки (Samba) ─────────────────────────
# Кожен диск Хати — окрема спільна папка: \\hata\<диск> у Windows, smb://hata.local у Finder.
# Вхід — користувач hata з паролем панелі (той самий, що на всьому). Лише вдома й через Tailscale.

SMB_CONF = '/etc/samba/smb.conf'
AVAHI_SMB = '/etc/avahi/services/hata-smb.service'


def hata_disks():
    return sorted({os.path.basename(l.split()[1]) for l in read(FSTAB).splitlines()
                   if l.endswith(FSTAB_MARK) and len(l.split()) > 1})


def write_smb_conf():
    host = socket.gethostname()
    shares = ''.join(f'''
[{n}]
   comment = Диск {n} (Хата)
   path = {DISKS}/{n}
   valid users = hata
   force user = hata
   force group = hata
   read only = no
   browseable = yes
   create mask = 0664
   directory mask = 0775
''' for n in hata_disks())
    text = f'''# Записано Hata (панель → файли → спільні папки). Змінюй через панель — ручні зміни буде перезаписано.
[global]
   workgroup = WORKGROUP
   server string = Хата
   netbios name = {host.upper()[:15]}
   server role = standalone server
   map to guest = never
   server min protocol = SMB2
   hosts allow = 127. 10. 172.16.0.0/12 192.168. 100.64.0.0/10 fd7a:115c:a1e0::/48
   hosts deny = 0.0.0.0/0
   load printers = no
   printing = bsd
   printcap name = /dev/null
   disable spoolss = yes
   log file = /var/log/samba/log.%m
   max log size = 1000
   veto files = /._*/.DS_Store/Thumbs.db/
   delete veto files = yes
{shares}'''
    if os.path.exists(SMB_CONF) and not os.path.exists(SMB_CONF + '.orig') and 'Записано Hata' not in read(SMB_CONF):
        shutil.copy2(SMB_CONF, SMB_CONF + '.orig')
    with open(SMB_CONF + '.tmp', 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(SMB_CONF + '.tmp', SMB_CONF)
    if os.path.isdir('/etc/avahi/services'):     # щоб Хата з'являлась у бічній панелі Finder
        with open(AVAHI_SMB, 'w') as f:
            f.write('<?xml version="1.0" standalone="no"?>\n<!DOCTYPE service-group SYSTEM "avahi-service.dtd">\n'
                    '<service-group><name replace-wildcards="yes">%h</name>'
                    '<service><type>_smb._tcp</type><port>445</port></service>'
                    '<service><type>_device-info._tcp</type><port>0</port><txt-record>model=Xserve</txt-record></service>'
                    '</service-group>\n')


def share_on():
    return bool(load_state().get('share'))


def share_reload():
    """Диски змінились — оновити список спільних папок (якщо вони ввімкнені)."""
    if share_on() and shutil.which('smbd'):
        write_smb_conf()
        run(['systemctl', 'reload-or-restart', 'smbd'], 60)


def do_share(a):
    op = a.get('op') or 'status'
    if op == 'status':
        on = share_on()
        active = run(['systemctl', 'is-active', 'smbd'], 10).stdout.strip() == 'active' if shutil.which('smbd') else False
        return {'enabled': on, 'active': active, 'installed': bool(shutil.which('smbd')), 'user': 'hata',
                'shares': [{'name': n, 'path': f'{DISKS}/{n}'} for n in hata_disks()] if on else []}
    if op == 'enable':
        pw = str(a.get('password') or '')
        if len(pw) < 6:
            raise Fail('Потрібен пароль панелі')
        ensure_pkgs('samba')
        try:
            ensure_pkgs('wsdd')          # щоб Хата сама з'являлась у «Мережі» Windows (є не в кожній версії Ubuntu)
        except Fail:
            pass
        with LOCK:
            write_smb_conf()
            r = subprocess.run(['smbpasswd', '-a', '-s', 'hata'], input=f'{pw}\n{pw}\n', text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
            if r.returncode:
                raise Fail('Не вдалося задати пароль Samba: ' + (r.stderr or r.stdout).strip()[-200:])
            run(['smbpasswd', '-e', 'hata'], 30)
            for svc in ('smbd', 'nmbd', 'wsdd'):
                if run(['systemctl', 'cat', svc], 10).returncode == 0:
                    run(['systemctl', 'enable', '--now', svc], 60)
            run(['systemctl', 'restart', 'smbd'], 60)
            run(['systemctl', 'try-restart', 'avahi-daemon'], 30)
            if shutil.which('ufw') and 'Status: active' in run(['ufw', 'status'], 10).stdout:
                run(['ufw', 'allow', 'Samba'], 30)
            st = load_state()
            st['share'] = True
            save_state(st)
        return do_share({'op': 'status'})
    if op == 'disable':
        with LOCK:
            for svc in ('wsdd', 'nmbd', 'smbd'):
                run(['systemctl', 'disable', '--now', svc], 60)
            if os.path.exists(AVAHI_SMB):
                os.remove(AVAHI_SMB)
                run(['systemctl', 'try-restart', 'avahi-daemon'], 30)
            st = load_state()
            st['share'] = False
            save_state(st)
        return do_share({'op': 'status'})
    raise Fail('Невідома дія зі спільними папками')


ACTIONS = {
    'ping': lambda a: {'pong': True},
    'status': do_status,
    'disks': do_disks,
    'mount': do_mount,
    'unmount': do_unmount,
    'battery_limit': do_battery_limit,
    'service': do_service,
    'power': do_power,
    'tailscale': do_tailscale,
    'tunnel': do_tunnel,
    'update': do_update,
    'update_check': do_update_check,
    'journal': do_journal,
    'wifi': do_wifi,
    'timezone': do_timezone,
    'static_ip': do_static_ip,
    'net_failover': lambda a: __import__('netfail').handle(sys.modules[__name__], a),
    'share': do_share,
    'disk_health': do_disk_health,
    'health': do_health,
    'mc': lambda a: mc_do(a),
}


def mc_do(a):
    if not MC:
        raise Fail('Модуль Minecraft не завантажився — глянь журнал gazda')
    return MC.handle(a)


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        line = self.rfile.readline(64 * 1024)
        req = {}
        try:
            req = json.loads(line or b'{}')
            act = ACTIONS.get(req.get('do'))
            if not act:
                raise Fail('Невідома дія')
            res = {'ok': True, **(act(req) or {})}
        except Fail as e:
            res = {'ok': False, 'error': str(e)}
        except Exception as e:   # не падаємо через одну погану дію
            print('gazda: помилка в дії', (req.get('do') if isinstance(req, dict) else '?'), repr(e), flush=True)   # без аргументів: там бувають паролі
            res = {'ok': False, 'error': 'Внутрішня помилка gazda: %s' % e}
        try:
            self.wfile.write((json.dumps(res, ensure_ascii=False) + '\n').encode())
        except (BrokenPipeError, ConnectionResetError):
            pass    # панель не дочекалась (довга дія) — результат уже застосовано, просто нема кому сказати


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def sync_units():
    """Оновлення Hata міняє лише код у /opt/hata/src, а служби systemd лежать копіями в /etc — звіряємо при старті gazda
    (а він перезапускається після кожного оновлення) і перезапускаємо ті служби, чиї файли змінились."""
    src_dir = os.path.join(SRC, 'core', 'systemd')
    changed = []
    for name in sorted(os.listdir(src_dir)) if os.path.isdir(src_dir) else []:
        if not name.endswith('.service'):
            continue
        new, dst = read(os.path.join(src_dir, name)), os.path.join('/etc/systemd/system', name)
        if new and new != read(dst):
            with open(dst + '.tmp', 'w', encoding='utf-8') as f:
                f.write(new)
            os.chmod(dst + '.tmp', 0o644)
            os.replace(dst + '.tmp', dst)
            changed.append(name)
    if changed:
        run(['systemctl', 'daemon-reload'], 60)
        for name in changed:
            if name != 'gazda.service':          # себе не перезапускаємо: нове застосується з наступним стартом
                run(['systemctl', 'try-restart', name], 60)
        print('gazda: оновив служби', ', '.join(changed), flush=True)


def serve():
    os.makedirs(os.path.dirname(SOCK), exist_ok=True)
    if os.path.exists(SOCK):
        os.remove(SOCK)
    try:
        sync_units()
    except Exception as e:
        print('gazda: не вдалося звірити служби:', repr(e), flush=True)
    st = load_state()
    if st.get('battery_limit'):
        apply_battery_limit(st['battery_limit'])
    try:
        import guard
        guard.ensure_udev(sys.modules[__name__])
    except Exception as e:
        print('gazda: правило udev:', repr(e), flush=True)
    threading.Thread(target=keeper, daemon=True).start()
    try:
        arp_tune()
        ghost_rule()
    except Exception as e:
        print('gazda: ARP-налаштування:', repr(e), flush=True)
    try:
        import netfail                 # кабель без інтернету — тимчасово через Wi-Fi
        netfail.start(sys.modules[__name__])
    except Exception as e:
        print('gazda: запасний інтернет не запустився:', repr(e), flush=True)
    global HEALTH, MC
    try:
        sys.path.insert(0, os.path.join(SRC, 'apps', 'minecraft'))
        import mc                      # сервер Minecraft: свята за годинником, копії світу
        mc.start(sys.modules[__name__])
        MC = mc
    except Exception as e:
        print('gazda: Minecraft не завантажився:', repr(e), flush=True)
    try:
        import health
        HEALTH = health.start(sys.modules[__name__])

        signal.signal(signal.SIGTERM, lambda *_: quit_gazda())     # вимкнення/перезапуск: дописати буфер ТО
    except Exception as e:     # без ТО gazda однаково має працювати
        print('gazda: ТО не запустилось:', repr(e), flush=True)
    srv = Server(SOCK, Handler)
    gid = USER_IDS()[1]
    os.chown(SOCK, 0, gid)
    os.chmod(SOCK, 0o660)      # лише root і група hata
    print('gazda слухає', SOCK, flush=True)
    srv.serve_forever()


def ask(req, timeout=900):
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(timeout)
    s.connect(SOCK)
    s.sendall((json.dumps(req) + '\n').encode())
    data = b''
    while not data.endswith(b'\n'):
        chunk = s.recv(65536)
        if not chunk:
            break
        data += chunk
    s.close()
    return json.loads(data) if data else {'ok': False, 'error': 'gazda не відповів'}


def cli(argv):
    cmd = argv[0] if argv else 'help'
    if cmd == 'serve':
        return serve()
    if cmd == 'password':
        if os.geteuid():
            print('Потрібні права: sudo gazda password')
            return 1
        return reset_password()
    simple = {'status': {'do': 'status'}, 'disks': {'do': 'disks'}, 'update': {'do': 'update'},
              'tailscale': {'do': 'tailscale', 'op': argv[1] if len(argv) > 1 else 'status'},
              'restart': {'do': 'service', 'name': argv[1] if len(argv) > 1 else 'vidbox', 'op': 'restart'}}
    if cmd not in simple:
        print(__doc__.strip())
        print('\nКоманди: status, disks, update, password, tailscale [up|down], restart [vidbox|hata|hata-screen]')
        return 0
    try:
        r = ask(simple[cmd])
    except PermissionError:
        print('gazda керує системою, тож потрібні права: sudo gazda %s' % ' '.join(argv))
        return 1
    except (OSError, ValueError) as e:
        print('gazda не відповідає (%s). Перевір: systemctl status gazda' % e)
        return 1
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0 if r.get('ok') else 1


if __name__ == '__main__':
    sys.exit(cli(sys.argv[1:]) or 0)
