"""Хата Minecraft — інсталятор і автооновлення клієнтської збірки для друзів (Windows; логіка працює й на Linux для CI).

Що робить:
  • бере опис збірки (apps/minecraft/pack.json з GitHub) — версія гри, моди, ресурспаки, шейдери, адреса сервера;
  • ставить Fabric як окрему версію «Хата <версія>» — її видно і в офіційному лаунчері, і в TLauncher;
  • моди кладе у свою теку .minecraft/hata/mods і підключає лише до цієї версії (-Dfabric.addMods), тож інші
    версії й чужі моди гравця не зачіпає;
  • ресурспаки й шейдери — у звичайні теки з префіксом «Hata - », новорічні ресурспаки одразу вмикає;
  • додає сервер «Хата» у список серверів;
  • запам'ятовує себе в автозапуску Windows і при кожному вході в систему тихо оновлює збірку, якщо ми щось змінили.

Запуск: без аргументів — вікно; --quiet — тихо (автозапуск); --uninstall — прибрати; --dot <тека> — інша .minecraft."""
import hashlib
import io
import json
import os
import shutil
import ssl
import struct
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request

VERSION = 4
EXE_URL = 'https://github.com/AfricaEE112/hata/releases/download/mc-installer/HataMinecraft.exe'
PACK_URLS = ['https://raw.githubusercontent.com/AfricaEE112/hata/main/apps/minecraft/pack.json',
             'https://cdn.jsdelivr.net/gh/AfricaEE112/hata@main/apps/minecraft/pack.json']
MODRINTH = 'https://api.modrinth.com/v2'
FABRIC = 'https://meta.fabricmc.net/v2/versions'
UA = 'Hata-Minecraft-Installer/%d (github.com/AfricaEE112/hata)' % VERSION
PREFIX = 'Hata - '
WIN = sys.platform == 'win32'


def say(msg):
    LOG(msg)


LOG = print


# ───────────────────────── мережа ─────────────────────────

def _contexts():
    """Перевірка сертифікатів так, як це робить сама Windows (truststore): бачить корені, які Windows довантажує
    лише на вимогу, і корені антивірусів, що перевіряють HTTPS. Python сам їх не бачить → «CERTIFICATE_VERIFY_FAILED».
    Запасні варіанти: сховище Windows + certifi, потім лише certifi."""
    out = []
    try:
        import truststore
        out.append(truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    except Exception:
        pass
    try:
        import certifi
        c = ssl.create_default_context()
        c.load_verify_locations(certifi.where())
        out.append(c)
        out.append(ssl.create_default_context(cafile=certifi.where()))
    except Exception:
        out.append(ssl.create_default_context())
    return out


CTX = _contexts()


def http(url, timeout=60):
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    last = None
    for attempt in range(3):
        for ctx in list(CTX):
            try:
                with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                    if ctx is not CTX[0]:          # цей спрацював — далі починаємо з нього
                        CTX.remove(ctx)
                        CTX.insert(0, ctx)
                    return r.read()
            except Exception as e:
                last = e
                if 'CERTIFICATE' not in str(e):
                    break
        time.sleep(1 + attempt * 2)
    if 'CERTIFICATE' in str(last):
        raise RuntimeError('Windows не довіряє сертифікату сайту (%s). Часто це антивірус, що перевіряє HTTPS, '
                           'або неправильні дата й час на ПК.' % url.split('/')[2])
    raise last


def get_json(url):
    return json.loads(http(url, 30))


def load_pack(override=None):
    if override:
        with open(override, encoding='utf-8') as f:
            return json.load(f)
    last = None
    for u in PACK_URLS:
        try:
            return json.loads(http(u + '?t=%d' % int(time.time() // 60), 20).decode('utf-8'))
        except Exception as e:
            last = e
    raise RuntimeError('Не вдалося завантажити опис збірки: %s' % last)


def modrinth_version(slug, mc, loaders):
    q = {'game_versions': json.dumps([mc])}
    if loaders:
        q['loaders'] = json.dumps(loaders)
    vs = get_json('%s/project/%s/version?%s' % (MODRINTH, urllib.parse.quote(slug), urllib.parse.urlencode(q)))
    rel = [v for v in vs if v.get('version_type') == 'release'] or vs
    return rel[0] if rel else None


def resolve(slugs, mc, loaders, kind):
    """Моди/паки з обов'язковими залежностями. Повертає [(slug, file)] і список того, чого немає під цю версію.
    Якщо мод вимагає конкретну версію залежності (Iris → певний Sodium), беремо саме її, а не найновішу —
    інакше Fabric не запуститься («Incompatible mods found»)."""
    chosen, order, missing = {}, [], []
    queue = [(x, None) for x in slugs]
    while queue:
        ref, pin = queue.pop(0)
        if pin:
            v = get_json('%s/version/%s' % (MODRINTH, pin))
        else:
            v = modrinth_version(ref, mc, loaders)
            if not v and kind != 'mod':            # ресурспаки й шейдери часто працюють і з новішою грою
                vs = get_json('%s/project/%s/version' % (MODRINTH, urllib.parse.quote(ref)))
                v = next((x for x in vs if x.get('version_type') == 'release'), vs[0] if vs else None)
        if not v:
            missing.append(ref)
            continue
        pid = v.get('project_id') or ref
        if pid in chosen and (chosen[pid][2] or not pin):
            continue                               # уже є (закріплена версія важливіша за «найновішу»)
        if pid not in chosen:
            order.append(pid)
        chosen[pid] = (ref, v, bool(pin))
        if kind == 'mod':
            queue += [(d['project_id'], d.get('version_id')) for d in v.get('dependencies') or []
                      if d.get('dependency_type') == 'required' and d.get('project_id')]
    out = []
    for pid in order:
        ref, v, _ = chosen[pid]
        f = next((x for x in v['files'] if x.get('primary')), v['files'][0])
        out.append((ref, f))
    return out, missing


def fetch(url, dest, sha512=None):
    if os.path.exists(dest) and sha512:
        with open(dest, 'rb') as f:
            if hashlib.sha512(f.read()).hexdigest() == sha512:
                return False
    data = http(url, 180)
    if sha512 and hashlib.sha512(data).hexdigest() != sha512:
        raise RuntimeError('Пошкоджений файл: ' + os.path.basename(dest))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest + '.part', 'wb') as f:
        f.write(data)
    os.replace(dest + '.part', dest)
    return True


# ───────────────────────── NBT (servers.dat) ─────────────────────────

def nbt_read(b):
    pos = [0]

    def take(n):
        v = b[pos[0]:pos[0] + n]
        pos[0] += n
        return v

    def s():
        n = struct.unpack('>H', take(2))[0]
        return take(n).decode('utf-8', 'replace')

    def payload(t):
        if t == 1: return struct.unpack('>b', take(1))[0]
        if t == 2: return struct.unpack('>h', take(2))[0]
        if t == 3: return struct.unpack('>i', take(4))[0]
        if t == 4: return struct.unpack('>q', take(8))[0]
        if t == 5: return struct.unpack('>f', take(4))[0]
        if t == 6: return struct.unpack('>d', take(8))[0]
        if t == 7: n = struct.unpack('>i', take(4))[0]; return bytes(take(n))
        if t == 8: return s()
        if t == 9:
            et, n = struct.unpack('>b', take(1))[0], struct.unpack('>i', take(4))[0]
            return ('list', et, [payload(et) for _ in range(n)])
        if t == 10:
            d = {}
            while True:
                tt = struct.unpack('>b', take(1))[0]
                if tt == 0:
                    return d
                k = s()
                d[k] = (tt, payload(tt))
        if t == 11: n = struct.unpack('>i', take(4))[0]; return list(struct.unpack('>%di' % n, take(4 * n)))
        if t == 12: n = struct.unpack('>i', take(4))[0]; return list(struct.unpack('>%dq' % n, take(8 * n)))
        raise ValueError('NBT %d' % t)

    t = struct.unpack('>b', take(1))[0]
    s()
    return payload(t)


def nbt_write(root):
    out = io.BytesIO()

    def s(v):
        e = v.encode('utf-8')
        out.write(struct.pack('>H', len(e)) + e)

    def payload(t, v):
        if t == 1: out.write(struct.pack('>b', v))
        elif t == 2: out.write(struct.pack('>h', v))
        elif t == 3: out.write(struct.pack('>i', v))
        elif t == 4: out.write(struct.pack('>q', v))
        elif t == 5: out.write(struct.pack('>f', v))
        elif t == 6: out.write(struct.pack('>d', v))
        elif t == 7: out.write(struct.pack('>i', len(v)) + v)
        elif t == 8: s(v)
        elif t == 9:
            _, et, items = v
            out.write(struct.pack('>b', et if items else 0) + struct.pack('>i', len(items)))
            for x in items:
                payload(et, x)
        elif t == 10:
            for k, (tt, vv) in v.items():
                out.write(struct.pack('>b', tt))
                s(k)
                payload(tt, vv)
            out.write(b'\0')
        elif t == 11: out.write(struct.pack('>i', len(v)) + struct.pack('>%di' % len(v), *v))
        elif t == 12: out.write(struct.pack('>i', len(v)) + struct.pack('>%dq' % len(v), *v))

    out.write(b'\x0a')
    s('')
    payload(10, root)
    return out.getvalue()


def add_server(dot, name, address):
    path = os.path.join(dot, 'servers.dat')
    root = {}
    if os.path.exists(path):
        try:
            root = nbt_read(open(path, 'rb').read())
        except Exception:
            shutil.copy2(path, path + '.hata-bak')
            root = {}
    lst = root.get('servers', (9, ('list', 10, [])))[1]
    items = [x for x in lst[2] if x.get('ip', (8, ''))[1] != address and x.get('name', (8, ''))[1] != name]
    items.insert(0, {'name': (8, name), 'ip': (8, address), 'acceptTextures': (1, 1)})
    root['servers'] = (9, ('list', 10, items))
    with open(path + '.tmp', 'wb') as f:
        f.write(nbt_write(root))
    os.replace(path + '.tmp', path)


def remove_server(dot, name):
    path = os.path.join(dot, 'servers.dat')
    try:
        root = nbt_read(open(path, 'rb').read())
    except Exception:
        return
    lst = root.get('servers', (9, ('list', 10, [])))[1]
    root['servers'] = (9, ('list', 10, [x for x in lst[2] if x.get('name', (8, ''))[1] != name]))
    with open(path, 'wb') as f:
        f.write(nbt_write(root))


# ───────────────────────── options.txt (увімкнути ресурспаки) ─────────────────────────

def set_packs(dot, names, remove=()):
    path = os.path.join(dot, 'options.txt')
    lines = open(path, encoding='utf-8', errors='replace').read().splitlines() if os.path.exists(path) else []

    def get(key):
        for l in lines:
            if l.startswith(key + ':'):
                try:
                    return json.loads(l[len(key) + 1:])
                except ValueError:
                    return []
        return None

    def put(key, val):
        txt = key + ':' + json.dumps(val, ensure_ascii=False, separators=(',', ':'))
        for i, l in enumerate(lines):
            if l.startswith(key + ':'):
                lines[i] = txt
                return
        lines.append(txt)

    ids = ['file/' + n for n in names]
    gone = ['file/' + n for n in remove]
    cur = get('resourcePacks') or ['vanilla']
    cur = [x for x in cur if x not in gone and x not in ids]
    put('resourcePacks', cur + ids)                       # останні в списку — зверху, наші поверх ванілі
    inc = [x for x in (get('incompatibleResourcePacks') or []) if x not in gone]
    put('incompatibleResourcePacks', inc + [x for x in ids if x not in inc])
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')


# ───────────────────────── лаунчери ─────────────────────────

def default_dot():
    if WIN:
        return os.path.join(os.environ.get('APPDATA', ''), '.minecraft')
    if sys.platform == 'darwin':
        return os.path.expanduser('~/Library/Application Support/minecraft')
    return os.path.expanduser('~/.minecraft')


def install_version(dot, pack, mods_dir):
    mc = pack['minecraft']
    loader = pack.get('fabric_loader')
    if not loader:
        ls = get_json('%s/loader/%s' % (FABRIC, mc))
        loader = next((x['loader']['version'] for x in ls if x['loader'].get('stable')), ls[0]['loader']['version'])
    prof = get_json('%s/loader/%s/%s/profile/json' % (FABRIC, mc, loader))
    vid = 'Hata-%s' % mc
    prof['id'] = vid
    args = prof.setdefault('arguments', {})
    jvm = [x for x in args.get('jvm', []) if not (isinstance(x, str) and x.startswith('-Dfabric.addMods='))]
    jvm.append('-Dfabric.addMods=' + mods_dir)
    args['jvm'] = jvm
    d = os.path.join(dot, 'versions', vid)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, vid + '.json'), 'w', encoding='utf-8') as f:
        json.dump(prof, f, indent=1)
    # офіційний лаунчер: профіль «Хата». TLauncher бачить версію з теки versions сам.
    lp = os.path.join(dot, 'launcher_profiles.json')
    try:
        data = json.load(open(lp, encoding='utf-8')) if os.path.exists(lp) else {'profiles': {}}
    except ValueError:
        data = {'profiles': {}}
    data.setdefault('profiles', {})['hata'] = {
        'name': pack.get('name', 'Хата'), 'type': 'custom', 'lastVersionId': vid, 'icon': 'Grass',
        'created': time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime()), 'lastUsed': time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime())}
    with open(lp, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    return vid, loader


# ───────────────────────── автозапуск ─────────────────────────

def home_dir():
    base = os.environ.get('LOCALAPPDATA') if WIN else os.path.expanduser('~/.local/share')
    return os.path.join(base or os.path.expanduser('~'), 'HataMinecraft')


def autostart(on, exe=None):
    if not WIN:
        return
    import winreg
    try:
        key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Run', 0, winreg.KEY_SET_VALUE)
    except OSError:
        return
    try:
        if on:
            winreg.SetValueEx(key, 'HataMinecraft', 0, winreg.REG_SZ, '"%s" --quiet' % exe)
        else:
            try:
                winreg.DeleteValue(key, 'HataMinecraft')
            except OSError:
                pass
    finally:
        winreg.CloseKey(key)


def keep_self():
    """Скопіювати себе в %LOCALAPPDATA%\\HataMinecraft — звідти працює автооновлення, хоч би де лежав завантажений файл."""
    if not getattr(sys, 'frozen', False):
        return None
    d = home_dir()
    os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, 'HataMinecraft.exe')
    if os.path.abspath(sys.executable).lower() != dst.lower():
        try:
            shutil.copy2(sys.executable, dst)
        except OSError:
            pass                     # копія зараз запущена (автозапуск) — нічого, лишається стара
    return dst


def self_update(pack, argv):
    """pack.json каже, що потрібен новіший інсталятор → качаємо його поруч (HataMinecraft-new.exe) і передаємо йому
    роботу. Свій файл не чіпаємо: однофайловий .exe читає власні модулі зі свого файла під час роботи, і підміна
    на ходу ламала його («Error -3 while decompressing data» у v2). Новий сам дочекається, поки старий закриється,
    стане на його місце й запуститься звідти."""
    if not getattr(sys, 'frozen', False) or int(pack.get('installer') or 0) <= VERSION:
        return False
    me = sys.executable
    say('Є новіша версія інсталятора — оновлюю себе…')
    data = http(EXE_URL, 300)
    if len(data) < 1000000:
        raise RuntimeError('Завантажений інсталятор підозріло малий')
    new = os.path.join(os.path.dirname(me), 'HataMinecraft-new.exe')
    with open(new, 'wb') as f:
        f.write(data)
    subprocess.Popen([new, '--finish-update', me] + list(argv), close_fds=True)
    return True


def finish_update(target, argv):
    """Ми — свіжий HataMinecraft-new.exe: чекаємо, поки старий закриється, копіюємо себе на його місце й запускаємо."""
    for _ in range(60):
        try:
            if os.path.exists(target):
                os.replace(target, target + '.old')
            shutil.copy2(sys.executable, target)
            break
        except OSError:
            time.sleep(1)
    else:
        return False
    subprocess.Popen([target] + list(argv), close_fds=True)
    return True


def clean_old():
    if getattr(sys, 'frozen', False):
        me = sys.executable
        for f in (me + '.old', os.path.join(os.path.dirname(me), 'HataMinecraft-new.exe')):
            if os.path.abspath(f).lower() != os.path.abspath(me).lower():
                try:
                    os.remove(f)
                except OSError:
                    pass


# ───────────────────────── синхронізація ─────────────────────────

def sync(dot=None, pack_file=None):
    dot = dot or default_dot()
    if not os.path.isdir(dot):
        os.makedirs(dot, exist_ok=True)
    pack = load_pack(pack_file)
    mc = pack['minecraft']
    say('Збірка «%s», Minecraft %s' % (pack.get('name', 'Хата'), mc))
    base = os.path.join(dot, 'hata')
    mods_dir = os.path.join(base, 'mods')
    os.makedirs(mods_dir, exist_ok=True)
    state_f = os.path.join(base, 'installed.json')
    try:
        old = json.load(open(state_f, encoding='utf-8'))
    except (OSError, ValueError):
        old = {}

    vid, loader = install_version(dot, pack, mods_dir)
    say('Fabric %s → версія «%s»' % (loader, vid))

    mods, miss = resolve(pack.get('mods') or [], mc, ['fabric'], 'mod')
    keep = set()
    for slug, f in mods:
        new = fetch(f['url'], os.path.join(mods_dir, f['filename']), (f.get('hashes') or {}).get('sha512'))
        keep.add(f['filename'])
        say(('↓ ' if new else '✓ ') + f['filename'])
    for fn in os.listdir(mods_dir):
        if fn.endswith('.jar') and fn not in keep:
            os.remove(os.path.join(mods_dir, fn))
            say('✗ прибрано ' + fn)

    packs = {}
    for kind, folder, loaders in (('resourcepacks', 'resourcepacks', ['minecraft']), ('shaderpacks', 'shaderpacks', ['iris', 'optifine'])):
        got, m2 = resolve(pack.get(kind) or [], mc, loaders, 'pack')
        miss += m2
        names = []
        for slug, f in got:
            name = PREFIX + slug + '.zip'
            new = fetch(f['url'], os.path.join(dot, folder, name), (f.get('hashes') or {}).get('sha512'))
            names.append(name)
            say(('↓ ' if new else '✓ ') + name)
        for name in old.get(kind, []):
            if name not in names:
                try:
                    os.remove(os.path.join(dot, folder, name))
                    say('✗ прибрано ' + name)
                except OSError:
                    pass
        packs[kind] = names
    set_packs(dot, packs.get('resourcepacks', []), [n for n in old.get('resourcepacks', []) if n not in packs.get('resourcepacks', [])])

    srv = pack.get('server') or {}
    if srv.get('address'):
        add_server(dot, srv.get('name') or 'Хата', srv['address'])
        say('Сервер у списку: %s' % srv['address'])
    if miss:
        say('Немає під Minecraft %s (пропущено): %s' % (mc, ', '.join(miss)))
    with open(state_f, 'w', encoding='utf-8') as f:
        json.dump({'version': vid, 'minecraft': mc, 'mods': sorted(keep), 'at': int(time.time()), **packs}, f, indent=1)
    if old.get('version') and old['version'] != vid:
        shutil.rmtree(os.path.join(dot, 'versions', old['version']), ignore_errors=True)
    return {'version': vid, 'mods': sorted(keep), 'missing': miss, **packs}


def uninstall(dot=None):
    dot = dot or default_dot()
    try:
        old = json.load(open(os.path.join(dot, 'hata', 'installed.json'), encoding='utf-8'))
    except (OSError, ValueError):
        old = {}
    for kind in ('resourcepacks', 'shaderpacks'):
        for n in old.get(kind, []):
            try:
                os.remove(os.path.join(dot, kind, n))
            except OSError:
                pass
    set_packs(dot, [], old.get('resourcepacks', []))
    if old.get('version'):
        shutil.rmtree(os.path.join(dot, 'versions', old['version']), ignore_errors=True)
    shutil.rmtree(os.path.join(dot, 'hata'), ignore_errors=True)
    lp = os.path.join(dot, 'launcher_profiles.json')
    try:
        data = json.load(open(lp, encoding='utf-8'))
        data.get('profiles', {}).pop('hata', None)
        json.dump(data, open(lp, 'w', encoding='utf-8'), indent=2, ensure_ascii=False)
    except (OSError, ValueError):
        pass
    remove_server(dot, 'Хата ❄')
    autostart(False)


# ───────────────────────── вікно ─────────────────────────

def gui(dot):
    import tkinter as tk
    from tkinter import scrolledtext
    root = tk.Tk()
    root.title('Хата Minecraft')
    root.geometry('560x420')
    root.configure(bg='#191713')
    tk.Label(root, text='❄ Хата Minecraft', fg='#7cc6b1', bg='#191713', font=('Segoe UI', 16, 'bold')).pack(pady=(14, 2))
    tk.Label(root, text='Fabric, моди для FPS, новорічні текстури й сервер «Хата» — в один клік.\n'
             'Далі оновлюється сам при вході в Windows.', fg='#d8d2c4', bg='#191713', font=('Segoe UI', 10)).pack()
    box = scrolledtext.ScrolledText(root, height=12, bg='#22201b', fg='#d8d2c4', insertbackground='#d8d2c4',
                                    relief='flat', font=('Consolas', 9))
    box.pack(fill='both', expand=True, padx=14, pady=10)
    row = tk.Frame(root, bg='#191713')
    row.pack(pady=(0, 12))

    def log(msg):
        root.after(0, lambda: (box.insert('end', msg + '\n'), box.see('end')))

    global LOG
    LOG = log

    def work(fn):
        def go():
            for b in (b1, b2):
                b.config(state='disabled')
            try:
                fn()
            except Exception as e:
                log('Помилка: %s' % e)
                log(traceback.format_exc(limit=2))
            finally:
                root.after(0, lambda: [b.config(state='normal') for b in (b1, b2)])
        threading.Thread(target=go, daemon=True).start()

    def do_install():
        if self_update(load_pack(), []):
            log('Новий інсталятор завантажено — це вікно закриється, відкриється нове. Натисни там кнопку ще раз.')
            root.after(1200, lambda: os._exit(0))
            return
        r = sync(dot)
        exe = keep_self()
        if exe:
            autostart(True, exe)
        log('\nГотово! Відкрий лаунчер і вибери версію «%s» (в офіційному — профіль «Хата»).' % r['version'])
        log('Шейдери: у грі Налаштування → Відео → Shader Packs (на слабкому ПК краще без них).')

    def do_remove():
        uninstall(dot)
        log('Прибрано: версія, моди, наші ресурспаки, сервер у списку й автооновлення. Решта гри не змінювалась.')

    b1 = tk.Button(row, text='Встановити / оновити', command=lambda: work(do_install), bg='#7cc6b1', fg='#191713',
                   relief='flat', padx=16, pady=6, font=('Segoe UI', 10, 'bold'))
    b1.pack(side='left', padx=6)
    b2 = tk.Button(row, text='Видалити', command=lambda: work(do_remove), bg='#2c2924', fg='#d8d2c4', relief='flat', padx=16, pady=6)
    b2.pack(side='left', padx=6)
    log('Тека гри: ' + dot)
    root.mainloop()


def main(argv):
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass
    dot, pack_file = None, None
    if '--dot' in argv:
        dot = argv[argv.index('--dot') + 1]
    if '--pack' in argv:
        pack_file = argv[argv.index('--pack') + 1]
    if '--finish-update' in argv:
        i = argv.index('--finish-update')
        target, rest = argv[i + 1], argv[:i] + argv[i + 2:]
        return 0 if finish_update(target, rest) else 1
    dot = dot or default_dot()
    clean_old()
    if '--uninstall' in argv:
        uninstall(dot)
        return 0
    if '--quiet' in argv or '--cli' in argv:
        logf = os.path.join(home_dir(), 'update.log')
        os.makedirs(home_dir(), exist_ok=True)
        global LOG
        if '--quiet' in argv:
            fh = open(logf, 'w', encoding='utf-8')
            LOG = lambda m: (fh.write(time.strftime('%H:%M:%S ') + m + '\n'), fh.flush())
            LOG('старт, тека гри: ' + dot)
        try:
            if not pack_file and self_update(load_pack(), argv):
                LOG('оновив інсталятор, далі працює нова версія')
                return 0
            r = sync(dot, pack_file)
            LOG(json.dumps(r, ensure_ascii=False))
            return 0
        except Exception as e:
            LOG('Помилка: %s' % e)
            return 1
    gui(dot)
    return 0


if __name__ == '__main__':
    try:
        code = main(sys.argv[1:])
    except Exception:                  # у віконному .exe необроблена помилка — це вікно, що чекає клацання; не можна
        try:
            os.makedirs(home_dir(), exist_ok=True)
            with open(os.path.join(home_dir(), 'crash.log'), 'w', encoding='utf-8') as f:
                f.write(traceback.format_exc())
        except Exception:
            pass
        code = 1
    sys.exit(code)
