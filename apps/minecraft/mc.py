"""Сервер Minecraft для Хати: ванільний Java-сервер (Fabric лише з серверними оптимізаціями — клієнтам нічого ставити
не треба) + новорічний набір даних (ялинка, Святий Миколай, щоденні подарунки, відлік і феєрверк опівночі) + за бажанням
«зимовий світ» (сніг і лід у всіх біомах суходолу).

Працює всередині gazda (root): ставить Java й сервер, пише налаштування, керує службою hata-mc і говорить із сервером
через RCON лише на 127.0.0.1. Сам сервер іде під окремим користувачем hata-mc у пісочниці systemd — бо його порт
відкритий назовні для друзів.

CI (minecraft.yml) кличе prepare() без root і systemd: HATA_MC_ROOT, HATA_MC_NOSYS=1, HATA_MC_JAVA."""
import datetime
import glob
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import tarfile
import uuid
import threading
import time
import urllib.error
import urllib.request
import zipfile

APP = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get('HATA_MC_ROOT', '/var/lib/hata-mc')
SRV = os.path.join(ROOT, 'server')
WORLD = os.path.join(SRV, 'world')
PACKS = os.path.join(WORLD, 'datapacks')
OFF = os.path.join(ROOT, 'packs-off')        # вимкнені набори даних (зимовий світ вимикається лише з перезапуском)
BK = os.path.join(ROOT, 'backups')
STATE = os.path.join(ROOT, 'hata.json')
ENVF = os.path.join(ROOT, 'env')
NOSYS = os.environ.get('HATA_MC_NOSYS') == '1'
USER = 'hata-mc'
UNIT = 'hata-mc.service'
PORT = 25565
RCON_PORT = 25575
UA = 'Hata/1.0 (github.com/AfricaEE112/hata; home server)'
MANIFEST = 'https://piston-meta.mojang.com/mc/game/version_manifest_v2.json'
FABRIC = 'https://meta.fabricmc.net/v2/versions'
MODRINTH = 'https://api.modrinth.com/v2/project/%s/version'
MODS = [('lithium', 'Lithium'), ('ferrite-core', 'FerriteCore'),  # лише серверні — клієнтам нічого ставити:
        ('tree-harvester', 'Tree Harvester'),                      # дерево падає цілком від сокири
        ('snow-under-trees', 'Snow Under Trees'),                  # сніг і під деревами (у зимовому світі — скрізь)
        ('skinrestorer', 'Skin Restorer'),                         # скіни й без ліцензії: /skin set …
        ('chunky', 'Chunky')]                                      # наперед згенерувати світ (панель → «світ»)
AUTH = 'easyauth'           # без ліцензії: пароль на нік (/register, /login), інакше будь-хто зайде під чужим ніком
NICK = re.compile(r'^[A-Za-z0-9_]{3,16}$')
NOT_LAND = ('ocean', 'nether', 'soul_sand', 'crimson', 'warped', 'basalt', 'end', 'the_void')
KEEP_BK = 7

G = None                     # модуль gazda (ensure_pkgs, run, Fail, LOCK)
JOB = {'state': 'idle', 'step': '', 'error': '', 'log': []}
JOB_LOCK = threading.Lock()


class Fail(Exception):
    pass


def _fail(msg):
    raise (G.Fail if G else Fail)(msg)


def run(cmd, timeout=60, check=False, cwd=None):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout, cwd=cwd)
    if check and r.returncode:
        _fail('Команда не вдалась: %s\n%s' % (' '.join(cmd[:3]), (r.stdout or '')[-600:]))
    return r


# ───────────────────────── стан ─────────────────────────

def state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(st):
    os.makedirs(ROOT, exist_ok=True)
    with open(STATE + '.tmp', 'w') as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.chmod(STATE + '.tmp', 0o600)          # тут пароль RCON — лише root
    os.replace(STATE + '.tmp', STATE)


def step(text):
    JOB['step'] = text
    JOB['log'].append(text)
    print('mc:', text, flush=True)


# ───────────────────────── мережа ─────────────────────────

def http(url, timeout=60):
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def get_json(url, timeout=30):
    return json.loads(http(url, timeout))


def download(url, dest, sha1=None, sha512=None):
    data = http(url, 600)
    if sha1 and hashlib.sha1(data).hexdigest() != sha1:
        _fail('Завантажений файл пошкоджений (не та контрольна сума): ' + os.path.basename(dest))
    if sha512 and hashlib.sha512(data).hexdigest() != sha512:
        _fail('Завантажений файл пошкоджений (не та контрольна сума): ' + os.path.basename(dest))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest + '.part', 'wb') as f:
        f.write(data)
    os.replace(dest + '.part', dest)


def pack():
    """Клієнтська збірка для друзів (apps/minecraft/pack.json): її версія гри — типова й для сервера."""
    try:
        with open(os.path.join(APP, 'pack.json'), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


INSTALLER_URL = 'https://github.com/AfricaEE112/hata/releases/download/mc-installer/HataMinecraft.exe'


def releases(n=12):
    m = get_json(MANIFEST)
    vs = [v for v in m['versions'] if v['type'] == 'release'][:n]
    ids = [v['id'] for v in vs]
    want = pack().get('minecraft')
    return {'latest': want if want in ids else m['latest']['release'], 'newest': m['latest']['release'], 'versions': ids,
            '_urls': {v['id']: v['url'] for v in vs}}


# ───────────────────────── Java ─────────────────────────

def java_bin(major):
    env = os.environ.get('HATA_MC_JAVA')
    if env:
        return env
    for p in sorted(glob.glob('/usr/lib/jvm/*/bin/java')):
        if re.search(r'(java|jdk|jre)-?%d\b' % major, p) or ('-%d-' % major) in p:
            return p
    return None


def ensure_java(major):
    j = java_bin(major)
    if j:
        return j
    if NOSYS or not G:
        _fail('Немає Java %d (HATA_MC_JAVA)' % major)
    step('Ставлю Java %d (openjdk-%d-jre-headless)…' % (major, major))
    G.ensure_pkgs('openjdk-%d-jre-headless' % major)
    j = java_bin(major)
    if not j:
        _fail('Java %d встановилась, але не знайшов її в /usr/lib/jvm' % major)
    return j


# ───────────────────────── набори даних ─────────────────────────

def pack_formats(jar):
    """Формат наборів даних цієї версії — з version.json усередині server.jar (у bundler-jar — і всередині вкладеного)."""
    def from_zip(z):
        if 'version.json' in z.namelist():
            return json.loads(z.read('version.json')).get('pack_version')
        for n in z.namelist():
            if n.startswith('META-INF/versions/') and n.endswith('.jar'):
                with zipfile.ZipFile(io.BytesIO(z.read(n))) as inner:
                    r = from_zip(inner)
                    if r:
                        return r
        return None
    with zipfile.ZipFile(jar) as z:
        pv = from_zip(z)
    if isinstance(pv, int):
        return pv, 0
    if not pv:
        _fail('Не знайшов формат наборів даних у server.jar')
    if 'data_major' in pv:
        return int(pv['data_major']), int(pv.get('data_minor', 0))
    return int(pv['data']), 0


def mcmeta(desc, fmt):
    major, minor = fmt
    if major >= 82:                              # 1.21.9+: min_format / max_format
        pack = {'description': desc, 'min_format': [major, minor], 'max_format': [major, minor]}
    else:
        pack = {'description': desc, 'pack_format': major}
    return json.dumps({'pack': pack}, ensure_ascii=False, indent=1)


def install_ny(fmt):
    """Новорічний набір даних з apps/minecraft/datapack/hata_ny (функції, подарунки) — завжди свіжа копія."""
    src = os.path.join(APP, 'datapack', 'hata_ny')
    on = not os.path.isdir(os.path.join(OFF, 'hata_ny'))
    dst = os.path.join(PACKS if on else OFF, 'hata_ny')
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst)
    with open(os.path.join(dst, 'pack.mcmeta'), 'w') as f:
        f.write(mcmeta('Хата: Новий рік — ялинка, Миколай, подарунки, феєрверк', fmt))


def install_decor(fmt):
    """Картини, платівки й рецепти (apps/minecraft/datapack/hata_decor) — увімкнені завжди: якщо прибрати, гра забуде
    повішені картини й платівки в скринях, і вони зникнуть. Тому окремо від новорічного, яке вимикається."""
    dst = os.path.join(PACKS, 'hata_decor')
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(os.path.join(APP, 'datapack', 'hata_decor'), dst)
    with open(os.path.join(dst, 'pack.mcmeta'), 'w') as f:
        f.write(mcmeta('Хата: новорічні картини й платівки', fmt))


# Текстури й музика — ресурспак, який сервер сам пропонує кожному гравцю при вході (друзям нічого ставити).
# Лежить у репозиторії; Хата оновлюється лише з main, тож файл тут = файл за посиланням, і sha1 рахуємо з нього.
RESPACK = os.path.join(APP, 'resourcepack', 'hata.zip')
RESPACK_URL = 'https://raw.githubusercontent.com/AfricaEE112/hata/main/apps/minecraft/resourcepack/hata.zip'


def set_respack():
    if not os.path.isfile(RESPACK):
        return
    sha = hashlib.sha1(open(RESPACK, 'rb').read()).hexdigest()
    props_write({'resource-pack': RESPACK_URL, 'resource-pack-sha1': sha, 'require-resource-pack': 'false',
                 'resource-pack-prompt': json.dumps({'text': 'Новорічні картини, гірлянди й платівки Хати ❄', 'color': 'aqua'},
                                                    ensure_ascii=False)})


def ny_hash():
    h = hashlib.sha1()
    for sub in (('datapack', 'hata_ny'), ('datapack', 'hata_decor')):
        src = os.path.join(APP, *sub)
        for root, _, files in sorted(os.walk(src)):
            for fn in sorted(files):
                p = os.path.join(root, fn)
                h.update(os.path.relpath(p, src).encode())
                h.update(open(p, 'rb').read())
    if os.path.isfile(RESPACK):
        h.update(open(RESPACK, 'rb').read())
    return h.hexdigest()[:12]


def enchant_later():
    """Сервер встановили/оновили ще до появи «Зачарувань до X» — збираємо набір у фоні (генератор даних, 1–3 хв),
    далі сервер перезапуститься сам, коли нікого не буде."""
    try:
        st = state()
        work = datagen(st['java'], os.path.join(SRV, 'server.jar'))
        n = build_enchant(work, tuple(st['fmt']))
        shutil.rmtree(work, ignore_errors=True)
        chown()
        st = state()
        st.update(enchant=n, need_restart=True)
        save(st)
        print('mc: зібрано зачарування до X (%d)' % n, flush=True)
    except Exception as e:
        print('mc: зачарування до X не зібрались:', repr(e), flush=True)


def refresh_ny():
    """Після оновлення Хати новорічний набір даних у світі мав би лишитись старим (копіюється лише при встановленні) —
    тоді кнопки «Грінч» чи «Подарунок з неба» кликали б функції, яких у світі ще немає. Тож оновлюємо його самі."""
    st = state()
    if not st.get('version') or not os.path.isdir(WORLD):
        return False
    hv = ny_hash()
    if st.get('ny_hash') == hv:
        return False
    fmt = tuple(st['fmt']) if st.get('fmt') else pack_formats(os.path.join(SRV, 'server.jar'))
    install_ny(fmt)
    install_decor(fmt)
    set_respack()
    chown()
    st = state()
    st.update(ny_hash=hv, fmt=list(fmt), need_restart=True)   # картини й платівки гра бере лише при старті
    save(st)
    if not (os.path.isdir(os.path.join(PACKS, 'hata_enchant')) or os.path.isdir(os.path.join(OFF, 'hata_enchant'))):
        threading.Thread(target=enchant_later, daemon=True).start()
    if active():
        try:
            rcon('reload', timeout=60)
        except Exception:
            pass
    print('mc: новорічний набір даних оновлено', flush=True)
    return True


BAD = re.compile(r'Unknown (function|or incomplete command)|Incorrect argument|No (player|entity) was found|Unknown function|'
                 r'Couldn\'t find|Expected|Invalid', re.I)


def run_checked(cmd, what):
    """Команда через RCON, але з помилкою для панелі, якщо сервер її не виконав (раніше панель казала «готово» навмання)."""
    r = rcon(cmd)[0]
    if re.search(r'No (player|entity) was found', r):
        _fail('На сервері зараз нікого немає — %s нікуди поставити' % what)
    if re.search(r'Unknown function|Unknown or incomplete', r):
        if refresh_ny():
            r = rcon(cmd)[0]
        if re.search(r'Unknown function|Unknown or incomplete', r):
            _fail('Сервер не знає цієї функції — натисни «Оновити моди сервера» (%s)' % r[:120])
    if BAD.search(r):
        _fail('Сервер відповів: %s' % r[:200])
    return r


def datagen(java, jar):
    """Справжні файли даних цієї версії (генератор даних з server.jar): біоми, зачарування, звіти. Повертає теку."""
    work = os.path.join(ROOT, 'gen')
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    step('Генерую описи світу цієї версії (1–3 хв)…')
    r = run([java, '-Xmx1G', '-DbundlerMainClass=net.minecraft.data.Main', '-jar', jar, '--server', '--reports', '--output', 'out'],
            900, cwd=work)
    if not glob.glob(os.path.join(work, 'out', '**', 'worldgen', 'biome', '*.json'), recursive=True):
        _fail('Генератор даних не дав описів біомів:\n' + (r.stdout or '')[-500:])
    return work


def build_winter(work, fmt):
    """«Зимовий світ»: беремо справжні описи біомів цієї версії і робимо суходіл холодним —
    сніг замість дощу, сніговий покрив і лід на озерах і річках у нових чанках. Океани не чіпаємо."""
    files = glob.glob(os.path.join(work, 'out', '**', 'worldgen', 'biome', '*.json'), recursive=True)
    dst = os.path.join(OFF if os.path.isdir(os.path.join(OFF, 'hata_winter')) else PACKS, 'hata_winter')
    shutil.rmtree(dst, ignore_errors=True)
    out = os.path.join(dst, 'data', 'minecraft', 'worldgen', 'biome')
    os.makedirs(out)
    n = 0
    for f in files:
        name = os.path.basename(f)[:-5]
        if any(k in name for k in NOT_LAND):
            continue
        with open(f) as fh:
            b = json.load(fh)
        if 'temperature' not in b:
            continue
        b['temperature'] = min(float(b['temperature']), 0.0)
        b['has_precipitation'] = True
        b.pop('temperature_modifier', None)
        with open(os.path.join(out, name + '.json'), 'w') as fh:
            json.dump(b, fh, indent=1)
        n += 1
    ice = more_ice_caves(work, dst)
    with open(os.path.join(dst, 'pack.mcmeta'), 'w') as f:
        f.write(mcmeta('Хата: зимовий світ — сніг і лід на суходолі (%d біомів)%s' % (n, ', більше льодових печер' if ice else ''), fmt))
    return n


# ── зачарування до X ──
# З 1.21 зачарування — файли даних, тож межу рівня піднімає набір даних, без модів і без нічого в гравців (рівень X гра
# показує сама). Беремо файли саме цієї версії (готові набори на кшталт BeyondEnchant 26.2 з 26.4 не стартують).
# Стіл зачарувань сам вище ~V не дасть (вартість рівня росте за формулою) — X збирається книгами в ковадлі, як у звичайній грі.
ENCHANT_MAX = 10
ENCHANT_KEEP = {'lure', 'quick_charge'}   # вище ванільного ламаються: риба не клює / арбалет не стріляє


def build_enchant(work, fmt):
    files = glob.glob(os.path.join(work, 'out', '**', 'data', 'minecraft', 'enchantment', '*.json'), recursive=True)
    on = not os.path.isdir(os.path.join(OFF, 'hata_enchant'))
    dst = os.path.join(PACKS if on else OFF, 'hata_enchant')
    shutil.rmtree(dst, ignore_errors=True)
    out = os.path.join(dst, 'data', 'minecraft', 'enchantment')
    os.makedirs(out)
    n = 0
    for f in files:
        name = os.path.basename(f)[:-5]
        with open(f) as fh:
            e = json.load(fh)
        if e.get('max_level', 1) <= 1 or name in ENCHANT_KEEP:
            continue
        e['max_level'] = ENCHANT_MAX
        with open(os.path.join(out, name + '.json'), 'w') as fh:
            json.dump(e, fh, indent=1)
        n += 1
    with open(os.path.join(dst, 'pack.mcmeta'), 'w') as fh:
        fh.write(mcmeta('Хата: зачарування до %d рівня (%d зачарувань)' % (ENCHANT_MAX, n), fmt))
    return n


# Льодові печери (26.4+) гра ставить лише під дуже холодним океаном (континентальність ≤ −0,19, температура ≤ −0,8,
# дивність ≥ 0,5) — під суходолом їх майже нема. Розширюємо на весь найхолодніший пояс (температура ≤ −0,45, як у
# засніжених біомів) і на суходіл. Межі не налазять на інші печери (дрипстоун: континентальність ≥ 0,8; пишні: вологість
# ≥ 0,7; сірчані: дивність ≤ −0,85) — 26.4 забороняє накладання. Заміри на справжньому сервері 26.4 (сід 12345, 49 точок
# сіткою 12×12 тис.): до найближчої льодової печери медіана 1425 → 320 блоків, ближче 1000 блоків — 14 → 40 точок.
# Діє на нові чанки й уже наявного світу. Вимкнення «зимового світу» повертає звичайний розподіл (теж лише для нових).
ICE_CAVES = {'temperature': [-1.0, -0.45], 'continentalness': [-1.05, 0.79], 'weirdness': [-0.84, 1.1]}


def more_ice_caves(work, dst):
    """Опис Верхнього світу з розширеними льодовими печерами (з повного списку біомів версії, звіт генератора даних)."""
    f = os.path.join(work, 'out', 'reports', 'biome_parameters', 'minecraft', 'overworld.json')
    try:
        with open(f) as fh:
            rep = json.load(fh)
    except (OSError, ValueError):
        return False
    bs = rep.get('biomes') if isinstance(rep, dict) else rep
    ice = [e for e in bs or [] if e.get('biome') == 'minecraft:ice_caves']
    if not ice:                       # версія без льодових печер — опис світу не чіпаємо
        return False
    for e in ice:
        e['parameters'].update(ICE_CAVES)
    out = os.path.join(dst, 'data', 'minecraft', 'dimension')
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, 'overworld.json'), 'w') as fh:
        json.dump({'type': 'minecraft:overworld', 'generator': {'type': 'minecraft:noise', 'settings': 'minecraft:overworld',
                   'biome_source': {'type': 'minecraft:multi_noise', 'biomes': bs}}}, fh)
    return True


def modrinth(slug, version):
    """Остання реліз-версія мода під цю версію гри (Fabric) або None."""
    q = '?game_versions=%s&loaders=%s' % (urllib.request.quote(json.dumps([version])), urllib.request.quote(json.dumps(['fabric'])))
    vs = [v for v in get_json(MODRINTH % slug + q) if v.get('version_type') == 'release']
    return vs[0] if vs else None


def mod_file(v):
    return next((x for x in v['files'] if x.get('primary')), v['files'][0])


def resolve_mods(slugs, version):
    """Моди з обов'язковими залежностями; закріплену залежність (мод вимагає саме таку версію) беремо саме її.
    Повертає ({project_id: (slug, version_obj)}, [чого нема під цю версію])."""
    chosen, pinned, missing, queue = {}, set(), [], [(x, None) for x in slugs]
    while queue:
        ref, pin = queue.pop(0)
        v = get_json('https://api.modrinth.com/v2/version/%s' % pin) if pin else modrinth(ref, version)
        if not v:
            missing.append(ref)
            continue
        pid = v.get('project_id') or ref
        if pid in chosen and (pid in pinned or not pin):
            continue
        chosen[pid] = (ref, v)
        if pin:
            pinned.add(pid)
        queue += [(d['project_id'], d.get('version_id')) for d in v.get('dependencies') or []
                  if d.get('dependency_type') == 'required' and d.get('project_id')]
    return chosen, missing


def install_auth(version):
    """EasyAuth і його обов'язкові залежності. Повертає назви файлів (щоб прибрати, коли ліцензія знову обов'язкова)."""
    chosen, missing = resolve_mods([AUTH], version)
    if AUTH in missing:
        return None
    if missing:
        _fail('Для захисту паролем бракує %s під Minecraft %s' % (', '.join(missing), version))
    out = []
    for ref, v in chosen.values():
        f = mod_file(v)
        if not os.path.exists(os.path.join(SRV, 'mods', f['filename'])):
            download(f['url'], os.path.join(SRV, 'mods', f['filename']), sha512=(f.get('hashes') or {}).get('sha512'))
            out.append(f['filename'])
    return out


def remove_auth(st):
    for f in st.pop('auth_mods', None) or []:
        try:
            os.remove(os.path.join(SRV, 'mods', f))
        except OSError:
            pass


def offline_uuid(name):
    """UUID гравця без ліцензії — як у Java: nameUUIDFromBytes("OfflinePlayer:" + нік)."""
    h = bytearray(hashlib.md5(('OfflinePlayer:' + name).encode('utf-8')).digest())
    h[6] = h[6] & 0x0f | 0x30
    h[8] = h[8] & 0x3f | 0x80
    return str(uuid.UUID(bytes=bytes(h)))


def name_uuids():
    out = {}
    for fn in ('usercache.json', 'whitelist.json', 'ops.json'):
        try:
            for x in json.load(open(os.path.join(SRV, fn))):
                if x.get('name') and x.get('uuid'):
                    out.setdefault(x['name'], x['uuid'])
        except (OSError, ValueError):
            pass
    return out


def migrate_players(to_offline, st):
    """Перемикання ліцензії міняє UUID гравців → без перенесення в них «зникли» б речі, досягнення й місце.
    Копіюємо файли гравця на новий UUID (новіший виграє), а в whitelist/ops — нові UUID."""
    known = st.setdefault('online_uuids', {})
    cur = name_uuids()
    if to_offline:
        known.update({n: u for n, u in cur.items() if u != offline_uuid(n)})
    pairs = []
    for n in set(cur) | set(known):
        on, off = known.get(n), offline_uuid(n)
        if on:
            pairs.append((n, on, off) if to_offline else (n, off, on))
    moved = 0
    for n, src, dst in pairs:
        if src == dst:
            continue
        for f in glob.glob(os.path.join(WORLD, '**', src + '*'), recursive=True):
            target = f.replace(src, dst)
            if not os.path.exists(target) or os.path.getmtime(f) > os.path.getmtime(target):
                shutil.copy2(f, target)
                moved += 1
    m = {src: dst for _, src, dst in pairs}
    for fn in ('whitelist.json', 'ops.json'):
        path = os.path.join(SRV, fn)
        try:
            data = json.load(open(path))
        except (OSError, ValueError):
            continue
        for x in data:
            x['uuid'] = m.get(x.get('uuid'), x.get('uuid'))
        with open(path, 'w') as fh:
            json.dump(data, fh, indent=2)
    save(st)
    return moved


def set_offline(on):
    st = state()
    fabric = os.path.basename(st.get('jar') or '') == 'fabric-server-launch.jar'
    was = active()
    stop_quiet()
    msg = ''
    if on:
        files = install_auth(st['version']) if fabric else None
        if files:
            st['auth_mods'] = files
        else:
            msg = 'Захисту паролем під цю версію поки немає — будь-хто може зайти під чужим ніком. Тримай білий список увімкненим і не роздавай адмінку.'
    else:
        remove_auth(st)
    st['offline'] = bool(on)
    moved = migrate_players(on, st)
    props_write({'online-mode': 'false' if on else 'true'})
    save(st)
    chown()
    if was:
        run(['systemctl', 'start', UNIT], 120)
    return msg, moved


def set_whitelist(on):
    if active():
        rcon('whitelist %s' % ('on' if on else 'off'))
    props_write({'white-list': 'true' if on else 'false', 'enforce-whitelist': 'true' if on else 'false'})
    chown()


# ───────────────────────── налаштування ─────────────────────────

PROPS = {
    'motd': '\u00a7b\u2744 \u00a7fХата \u00a7b\u2744 \u00a77з Новим роком!',
    'difficulty': 'normal', 'max-players': '10', 'view-distance': '8', 'simulation-distance': '6',
    'white-list': 'true', 'enforce-whitelist': 'true', 'online-mode': 'true', 'pvp': 'true',
    'enable-rcon': 'true', 'rcon.port': str(RCON_PORT), 'server-port': str(PORT),
    'spawn-protection': '0', 'sync-chunk-writes': 'false', 'enable-command-block': 'false',
}
EDITABLE = {'motd', 'difficulty', 'max-players', 'view-distance', 'pvp', 'gamemode'}


def p_dec(v):
    """Значення з server.properties: Minecraft записує не-ASCII як \\uXXXX і екранує «:», «=»."""
    v = re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), v)
    return re.sub(r'\\(.)', r'\1', v)


def p_enc(v):
    return ''.join(c if 32 <= ord(c) < 127 and c not in '\\:=' else '\\' + c if c in '\\:=' else '\\u%04x' % ord(c) for c in v)


def props_read():
    out = {}
    try:
        with open(os.path.join(SRV, 'server.properties'), encoding='utf-8') as f:
            for line in f:
                if '=' in line and not line.startswith('#'):
                    k, v = line.rstrip('\n').split('=', 1)
                    out[k] = p_dec(v)
    except OSError:
        pass
    return out


def props_write(upd):
    p = props_read()
    p.update(upd)
    with open(os.path.join(SRV, 'server.properties') + '.tmp', 'w', encoding='utf-8') as f:
        f.write('# Записано Хатою (панель → майнкрафт). Ручні зміни лишаються, поки їх не змінять у панелі.\n')
        for k in sorted(p):
            f.write('%s=%s\n' % (k, p_enc(p[k])))
    os.replace(os.path.join(SRV, 'server.properties') + '.tmp', os.path.join(SRV, 'server.properties'))


def default_xmx():
    try:
        kb = int(open('/proc/meminfo').read().split()[1])
    except (OSError, ValueError, IndexError):
        kb = 8 << 20
    gb = kb / (1 << 20)
    return '2G' if gb < 10 else '4G' if gb < 20 else '6G'


def write_env(st):
    xmx = st.get('xmx') or default_xmx()
    with open(ENVF, 'w') as f:
        f.write('JAVA=%s\nXMX=%s\nJAR=%s\n' % (st['java'], xmx, st['jar']))
    if NOSYS:
        return
    # стеля пам'яті для всієї служби: Java понад -Xmx бере ще ~0,5–1 ГБ; більше — не віддаємо, щоб не задушити Хату й VidBox
    gb = int(xmx.rstrip('G'))
    d = '/etc/systemd/system/%s.d' % UNIT
    os.makedirs(d, exist_ok=True)
    conf = '[Service]\n# Записує Хата (пам\'ять сервера Minecraft у панелі)\nMemoryHigh=%dM\nMemoryMax=%dM\n' % (gb * 1024 + 768, gb * 1024 + 1536)
    path = os.path.join(d, 'hata-memory.conf')
    if read_file(path) != conf:
        with open(path, 'w') as f:
            f.write(conf)
        run(['systemctl', 'daemon-reload'], 60)


def read_file(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return None


def chown():
    if NOSYS:
        return
    run(['chown', '-R', '%s:%s' % (USER, USER), SRV, BK], 300)


def ensure_user():
    if NOSYS:
        return
    if run(['id', '-u', USER], 10).returncode:
        run(['useradd', '--system', '--home-dir', ROOT, '--no-create-home', '--shell', '/usr/sbin/nologin', USER], 30, check=True)


# ───────────────────────── встановлення ─────────────────────────

def prepare(version=None, winter=True, xmx=None):
    """Все, крім служби: Java, server.jar, Fabric і моди (якщо є під цю версію), набори даних, налаштування."""
    os.makedirs(PACKS, exist_ok=True)
    os.makedirs(BK, exist_ok=True)
    st = state()
    step('Дивлюсь версії Minecraft…')
    rel = releases(40)
    version = version or rel['latest']
    if version not in rel['_urls']:
        _fail('Невідома версія Minecraft: %s' % version)
    vj = get_json(rel['_urls'][version])
    major = int((vj.get('javaVersion') or {}).get('majorVersion') or 21)
    java = ensure_java(major)
    jar = os.path.join(SRV, 'server.jar')
    if st.get('version') != version or not os.path.isfile(jar):
        step('Завантажую сервер Minecraft %s…' % version)
        d = vj['downloads']['server']
        download(d['url'], jar, sha1=d['sha1'])
    fmt = pack_formats(jar)

    # Fabric + серверні оптимізації; якщо під цю версію ще немає — чиста ваніль.
    launch, mods = jar, []
    for f in glob.glob(os.path.join(SRV, 'mods', '*.jar')):
        os.remove(f)
    try:
        step('Шукаю Fabric під %s…' % version)
        loaders = get_json('%s/loader/%s' % (FABRIC, version))
        installers = get_json('%s/installer' % FABRIC)
        loader = next((x['loader']['version'] for x in loaders if x['loader'].get('stable')), None) or \
            (loaders[0]['loader']['version'] if loaders else None)
        inst = next((x['version'] for x in installers if x.get('stable')), None)
        if loader and inst:
            titles = dict(MODS)
            chosen, missing = resolve_mods([m for m, _ in MODS], version)
            if missing:
                step('Немає під %s (пропускаю): %s' % (version, ', '.join(missing)))
            if any(ref in titles for ref, _ in chosen.values()):    # без жодного мода Fabric нічого не дає
                step('Завантажую Fabric %s і моди…' % loader)
                launch = os.path.join(SRV, 'fabric-server-launch.jar')
                download('%s/loader/%s/%s/%s/server/jar' % (FABRIC, version, loader, inst), launch)
                for ref, v in chosen.values():
                    f = mod_file(v)
                    download(f['url'], os.path.join(SRV, 'mods', f['filename']), sha512=(f.get('hashes') or {}).get('sha512'))
                    if ref in titles:
                        mods.append('%s %s' % (titles[ref], v['version_number']))
                st['fabric'] = loader
    except Exception as e:           # Fabric — лише прискорення; без нього сервер однаково працює
        step('Fabric не вдався (%s) — буде чиста ваніль' % str(e)[:120])
        launch, mods = jar, []
    if launch != jar and st.get('offline'):
        try:
            st['auth_mods'] = install_auth(version) or []
        except Exception as e:
            step('Захист паролем не встановився (%s)' % str(e)[:120])
            st['auth_mods'] = []
    if launch == jar:
        st.pop('fabric', None)
        st['auth_mods'] = []
        for f in ('fabric-server-launch.jar',):
            if os.path.exists(os.path.join(SRV, f)):
                os.remove(os.path.join(SRV, f))

    step('Новорічний набір даних, картини й платівки…')
    install_ny(fmt)
    install_decor(fmt)
    st['fmt'], st['ny_hash'] = list(fmt), ny_hash()
    work = datagen(java, jar)
    if winter:
        st['winter_biomes'] = build_winter(work, fmt)
    elif os.path.isdir(os.path.join(PACKS, 'hata_winter')):
        shutil.rmtree(os.path.join(PACKS, 'hata_winter'))
    st['enchant'] = build_enchant(work, fmt)
    shutil.rmtree(work, ignore_errors=True)

    step('Налаштування сервера…')
    with open(os.path.join(SRV, 'eula.txt'), 'w') as f:
        f.write('# Погоджено в панелі Хати: https://aka.ms/MinecraftEULA\neula=true\n')
    shutil.copy2(os.path.join(APP, 'server-icon.png'), os.path.join(SRV, 'server-icon.png'))
    st['rcon_pw'] = st.get('rcon_pw') or secrets.token_urlsafe(24)
    fresh = not os.path.exists(os.path.join(SRV, 'server.properties'))
    upd = {'enable-rcon': 'true', 'rcon.port': str(RCON_PORT), 'rcon.password': st['rcon_pw'], 'server-port': str(PORT)}
    props_write(dict(PROPS, **upd) if fresh else upd)
    set_respack()
    st.update({'version': version, 'java': java, 'java_major': major, 'jar': launch, 'mods': mods,
               'winter': bool(winter), 'xmx': xmx or st.get('xmx') or default_xmx(), 'installed': int(time.time()),
               'ny': st.get('ny', True), 'backups': st.get('backups', True)})
    save(st)
    write_env(st)
    return st


def install_job(a):
    try:
        if not a.get('eula'):
            _fail('Потрібна згода з EULA Minecraft')
        ensure_user()
        stop_quiet()
        prepare(a.get('version') or None, bool(a.get('winter', True)), a.get('xmx'))
        chown()
        if not NOSYS:
            step('Запускаю сервер…')
            if G and getattr(G, 'sync_units', None):
                G.sync_units()
            run(['systemctl', 'daemon-reload'], 60)
            run(['systemctl', 'enable', '--now', UNIT], 120, check=True)
            open_firewall()
        JOB.update(state='done', step='Готово')
    except Exception as e:
        JOB.update(state='error', error=str(e)[:600])
        print('mc: встановлення не вдалось:', repr(e), flush=True)


def start_job(fn, *args):
    with JOB_LOCK:
        if JOB['state'] == 'working':
            _fail('Вже йде встановлення чи оновлення — зачекай')
        JOB.update(state='working', step='', error='', log=[], kind=fn.__name__)
    threading.Thread(target=fn, args=args, daemon=True).start()


def open_firewall():
    if shutil.which('ufw') and 'Status: active' in run(['ufw', 'status'], 10).stdout:
        run(['ufw', 'allow', '%d/tcp' % PORT], 30)


# ───────────────────────── служба й RCON ─────────────────────────

def active():
    if NOSYS:
        return False
    return run(['systemctl', 'is-active', UNIT], 10).stdout.strip() == 'active'


def stop_quiet():
    if not NOSYS and active():
        step('Зупиняю сервер (зберігаю світ)…')
        run(['systemctl', 'stop', UNIT], 180)


def rcon(*cmds, timeout=6):
    pw = state().get('rcon_pw')
    if not pw:
        _fail('Сервер ще не встановлено')
    try:
        s = socket.create_connection(('127.0.0.1', RCON_PORT), timeout)
    except OSError:
        _fail('Сервер не відповідає — він запускається або зупинений')
    s.settimeout(timeout)

    def readn(n):
        b = b''
        while len(b) < n:
            c = s.recv(n - len(b))
            if not c:
                raise OSError('rcon closed')
            b += c
        return b

    def send(i, t, body):
        d = struct.pack('<ii', i, t) + body.encode('utf-8') + b'\0\0'
        s.sendall(struct.pack('<i', len(d)) + d)

    def recv():
        n = struct.unpack('<i', readn(4))[0]
        d = readn(n)
        return struct.unpack('<i', d[:4])[0], d[8:-2].decode('utf-8', 'replace')

    try:
        send(1, 3, pw)
        if recv()[0] == -1:
            _fail('RCON не прийняв пароль')
        out = []
        for k, c in enumerate(cmds, 2):
            send(k, 2, c)
            out.append(recv()[1])
        return out
    except OSError:
        _fail('Сервер не відповідає — він запускається або зупинений')
    finally:
        s.close()


def players():
    try:
        r = rcon('list')[0]
    except Exception:
        return None
    m = re.search(r'(\d+)\D+(\d+).*?:\s*(.*)$', r, re.S)
    if not m:
        return None
    names = [x.strip() for x in m.group(3).split(',') if x.strip()]
    return {'online': int(m.group(1)), 'max': int(m.group(2)), 'names': names}


def read_list(name):
    try:
        with open(os.path.join(SRV, name)) as f:
            return [x.get('name') for x in json.load(f) if x.get('name')]
    except (OSError, ValueError):
        return []


def tail(n=60):
    try:
        with open(os.path.join(SRV, 'logs', 'latest.log'), encoding='utf-8', errors='replace') as f:
            lines = f.readlines()[-n:]
    except OSError:
        return []
    return [re.sub(r'/\d+\.\d+\.\d+\.\d+:\d+', '/…', x.rstrip()) for x in lines]   # IP гравців у панель не тягнемо


def mem_used():
    if NOSYS:
        return None
    r = run(['systemctl', 'show', UNIT, '-p', 'MemoryCurrent', '--value'], 10).stdout.strip()
    return int(r) if r.isdigit() else None


# ───────────────────────── копії світу ─────────────────────────

def backups():
    """Копії світу: знімки-теки (rsync з жорсткими посиланнями — незмінні файли не займають місця вдруге, а для
    наперед згенерованого світу на десятки ГБ інакше не вийде) і старі архіви .tar.gz."""
    out = []
    for f in sorted(glob.glob(os.path.join(BK, 'world-*')), reverse=True):
        if f.endswith('.part'):
            continue
        out.append({'name': os.path.basename(f), 'size': os.path.getsize(f) if os.path.isfile(f) else None,
                    'at': int(os.path.getmtime(f)), 'snap': os.path.isdir(f)})
    return out


def dir_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for fn in files:
            try:
                total += os.lstat(os.path.join(root, fn)).st_size
            except OSError:
                pass
    return total


def backup_now(tag=''):
    if not os.path.isdir(WORLD):
        _fail('Світу ще немає')
    if not shutil.which('rsync'):
        if G and not NOSYS:
            G.ensure_pkgs('rsync')
        else:
            _fail('Немає rsync')
    os.makedirs(BK, exist_ok=True)
    on = active()
    if on:
        rcon('save-off', 'save-all flush', timeout=120)
    name = 'world-%s%s' % (datetime.datetime.now().strftime('%Y%m%d-%H%M'), tag)
    path = os.path.join(BK, name)
    try:
        last = next((b for b in backups() if b['snap']), None)
        cmd = ['rsync', '-a', '--delete', '--exclude', 'session.lock']
        if last:
            cmd.append('--link-dest=' + os.path.join(BK, last['name']))
        r = run(cmd + [WORLD + '/', path + '.part/'], 7200)
        if r.returncode:
            shutil.rmtree(path + '.part', ignore_errors=True)
            _fail('Копія не вдалась: %s' % (r.stdout or '')[-300:])
        os.replace(path + '.part', path)
    finally:
        if on:
            try:
                rcon('save-on')
            except Exception:
                pass
    keep, kept_up = 0, 0
    for old in backups():
        if '-upgrade-' in old['name']:      # світ до переходу на нову версію не витісняють щоденні копії (лишаємо 2 останні)
            kept_up += 1
            if kept_up <= 2:
                continue
        else:
            keep += 1
        if keep > KEEP_BK or kept_up > 2:
            p = os.path.join(BK, old['name'])
            shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else os.remove(p)
    if not NOSYS:
        run(['chown', '-R', '%s:%s' % (USER, USER), path], 600)
    return name


def restore(name):
    """Повернути світ з копії. Поточний світ перед цим теж зберігається копією («…-before-restore»)."""
    src = os.path.join(BK, os.path.basename(name or ''))
    if not name or not os.path.exists(src):
        _fail('Немає такої копії')
    was = active()
    if os.path.isdir(WORLD):
        backup_now('-before-restore')
    stop_quiet()
    packs = _save_packs()
    shutil.rmtree(WORLD, ignore_errors=True)
    if os.path.isdir(src):
        r = run(['rsync', '-a', src + '/', WORLD + '/'], 7200)
        if r.returncode:
            _fail('Не вдалося відновити: %s' % (r.stdout or '')[-300:])
    else:
        with tarfile.open(src) as t:
            t.extractall(SRV, filter='data')
    _restore_packs(packs)
    chown()
    if was:
        run(['systemctl', 'start', UNIT], 120)


def _save_packs():
    """Набори даних Хати живуть у world/datapacks — при новому світі чи відновленні їх треба перенести."""
    tmp = os.path.join(ROOT, 'packs-keep')
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    for n in ('hata_ny', 'hata_winter'):
        if os.path.isdir(os.path.join(PACKS, n)):
            shutil.copytree(os.path.join(PACKS, n), os.path.join(tmp, n))
    return tmp


def _restore_packs(tmp):
    os.makedirs(PACKS, exist_ok=True)
    for n in os.listdir(tmp):
        shutil.rmtree(os.path.join(PACKS, n), ignore_errors=True)
        shutil.copytree(os.path.join(tmp, n), os.path.join(PACKS, n))
    shutil.rmtree(tmp, ignore_errors=True)


def new_world(seed=''):
    """Новий світ: старий — у копію, світ стирається, сервер генерує новий (з нашими наборами даних, тим самим режимом зими)."""
    seed = str(seed or '').strip()[:64]
    if os.path.isdir(WORLD):
        backup_now('-old')
    was = active()
    stop_quiet()
    packs = _save_packs()
    shutil.rmtree(WORLD, ignore_errors=True)
    _restore_packs(packs)
    props_write({'level-seed': seed})
    st = state()
    st.pop('pregen', None)
    save(st)
    chown()
    if was:
        run(['systemctl', 'start', UNIT], 120)


# ───────────────────────── світ: межа й попередня генерація (Chunky) ─────────────────────────
KB_PER_CHUNK = 9           # з досвіду: ~8–12 КБ на чанк у файлах регіонів


def world_info():
    out = {'size': dir_size(WORLD) if os.path.isdir(WORLD) else 0, 'free': shutil.disk_usage(ROOT).free,
           'seed': props_read().get('level-seed') or None, 'chunky': any('chunky' in f.lower() for f in os.listdir(os.path.join(SRV, 'mods')))
           if os.path.isdir(os.path.join(SRV, 'mods')) else False}
    if active():
        try:
            sd, wb, pr = rcon('seed', 'worldborder get', 'chunky progress' if out['chunky'] else 'list', timeout=15)
            m = re.search(r'\[(-?\d+)\]', sd)
            out['seed'] = m.group(1) if m else out['seed']
            m = re.search(r'([\d.]+) block', wb)
            out['border'] = float(m.group(1)) if m else None
            out['pregen'] = parse_progress(pr) if out['chunky'] else None
        except Exception:
            pass
    st = state()
    out['pregenCfg'] = st.get('pregen')
    out['upgrade'] = st.get('upgrade')
    out['job'] = {k: JOB.get(k, '') for k in ('state', 'step', 'error', 'kind')}
    return out


def parse_progress(txt):
    """«chunky progress» → {percent, done, eta, rate} або None (нема задачі)."""
    if not txt or re.search(r'No tasks|no task', txt, re.I):
        return None
    m = re.search(r'([\d.]+)%', txt)
    p = {'percent': float(m.group(1)) if m else None, 'text': re.sub(r'\s+', ' ', re.sub(r'§.', '', txt)).strip()[:300]}
    m = re.search(r'Processed:?\s*([\d,]+)', txt)
    p['done'] = int(m.group(1).replace(',', '')) if m else None
    m = re.search(r'ETA:?\s*([\d:]+)', txt)
    p['eta'] = m.group(1) if m else None
    m = re.search(r'Rate:?\s*([\d.]+)', txt)
    p['rate'] = float(m.group(1)) if m else None
    return p


def pregen(a):
    what = a.get('what')
    if what == 'start':
        try:
            r = int(a.get('radius'))
        except (TypeError, ValueError):
            _fail('Розмір — число блоків')
        if not 256 <= r <= 30000:
            _fail('Радіус — від 256 до 30 000 блоків')
        cx, cz = int(a.get('x') or 0), int(a.get('z') or 0)
        need = (2 * r // 16 + 1) ** 2 * KB_PER_CHUNK * 1024
        free = shutil.disk_usage(ROOT).free
        if need > free - 20 * 1024 ** 3:
            _fail('Не вистачить місця: треба ~%d ГБ, вільно %d ГБ (лишаю 20 ГБ запасу)' % (need // 1024 ** 3, free // 1024 ** 3))
        cmds = ['chunky world minecraft:overworld', 'chunky shape square', 'chunky center %d %d' % (cx, cz), 'chunky radius %d' % r]
        if a.get('border'):
            cmds += ['worldborder center %d %d' % (cx, cz), 'worldborder set %d' % (2 * r)]
        rcon(*cmds, timeout=30)
        out = rcon('chunky start', timeout=30)[0]
        if re.search(r'confirm', out, re.I):
            out = rcon('chunky confirm', timeout=30)[0]
        st = state()
        st['pregen'] = {'radius': r, 'x': cx, 'z': cz, 'auto': bool(a.get('auto', True)), 'at': int(time.time()), 'byHata': False}
        save(st)
        return out
    if what in ('pause', 'continue', 'cancel'):
        out = rcon('chunky %s' % what, timeout=30)[0]
        if what == 'cancel' and re.search(r'confirm', out, re.I):
            out = rcon('chunky confirm', timeout=30)[0]
        st = state()
        if st.get('pregen'):
            st['pregen']['byHata'] = False
            if what == 'cancel':
                st.pop('pregen')
            save(st)
        return out
    if what == 'auto':
        st = state()
        if st.get('pregen'):
            st['pregen']['auto'] = bool(a.get('on'))
            save(st)
        return 'ok'
    _fail('Невідома дія генерації')


def pregen_tick():
    """Генерація навантажує процесор — поки хтось грає, ставимо на паузу (якщо так обрано), коли всі вийшли — продовжуємо."""
    st = state()
    pg = st.get('pregen')
    if not pg or not pg.get('auto'):
        return
    online = (players() or {}).get('online') or 0
    if online and not pg.get('byHata'):
        out = rcon('chunky pause', timeout=30)[0]
        if not re.search(r'No tasks|no task', out, re.I):
            pg['byHata'] = True
            save(st)
    elif not online and pg.get('byHata'):
        rcon('chunky continue', timeout=30)
        pg['byHata'] = False
        save(st)


# ───────────────────────── нова версія + перегенерація світу довкола бази ─────────────────────────
# Нові печери й біоми з'являються лише в нових чанках. Щоб отримати їх у вже згенерованому світі, лишаємо прямокутник,
# де живуть гравці, а решту чанків стираємо — сервер нової версії згенерує їх заново (Chunky — наперед).
REGION = re.compile(r'^r\.(-?\d+)\.(-?\d+)\.mca$')


def overworld():
    """Тека Верхнього світу з region/ (розклад тек між версіями може змінитись)."""
    for d in (WORLD, os.path.join(WORLD, 'dimensions', 'minecraft', 'overworld')):
        if os.path.isdir(os.path.join(d, 'region')):
            return d
    return None


def keep_rect(a):
    """Прямокутник, що лишається (у блоках, включно): x1 z1 x2 z2."""
    try:
        x1, z1, x2, z2 = (int(a.get(k)) for k in ('x1', 'z1', 'x2', 'z2'))
    except (TypeError, ValueError):
        _fail('Межі ділянки — цілі числа (X і Z від/до)')
    x1, x2, z1, z2 = min(x1, x2), max(x1, x2), min(z1, z2), max(z1, z2)
    if x2 - x1 < 16 or z2 - z1 < 16 or x2 - x1 > 20000 or z2 - z1 > 20000:
        _fail('Ділянка — від 16 до 20 000 блоків по кожній стороні')
    return x1, z1, x2, z2


def trim_world(x1, z1, x2, z2, apply=True):
    """Лишає у Верхньому світі лише чанки, що зачіпають прямокутник (блоки, включно), решту стирає на всю висоту.
    Чанк стирається обнуленням його запису в заголовку файлу регіону — так гра сама позначає відсутній чанк і генерує
    його наново; місце в файлі гра потім використає повторно. Файли регіонів цілком поза ділянкою видаляються.
    Сервер має бути зупинений. Повертає {'keep': чанків лишилось, 'drop': чанків стерто, 'files': файлів видалено}."""
    d = overworld()
    if not d:
        _fail('Не знайшов файлів світу (region)')
    cx1, cz1, cx2, cz2 = x1 >> 4, z1 >> 4, x2 >> 4, z2 >> 4
    out = {'keep': 0, 'drop': 0, 'files': 0}
    for sub in ('region', 'entities', 'poi'):
        p = os.path.join(d, sub)
        if not os.path.isdir(p):
            continue
        for fn in sorted(os.listdir(p)):
            m = REGION.match(fn)
            if not m:
                continue
            rx, rz, f = int(m.group(1)), int(m.group(2)), os.path.join(p, fn)
            with open(f, 'rb') as fh:
                head = bytearray(fh.read(8192))
            if len(head) < 8192:           # порожній чи недописаний файл — гра створить новий
                if apply and not (cx1 <= rx * 32 + 31 and rx * 32 <= cx2 and cz1 <= rz * 32 + 31 and rz * 32 <= cz2):
                    os.remove(f)
                continue
            drop = []
            for i in range(1024):
                if head[i * 4:i * 4 + 4] == b'\0\0\0\0':
                    continue
                cx, cz = rx * 32 + i % 32, rz * 32 + i // 32
                if cx1 <= cx <= cx2 and cz1 <= cz <= cz2:
                    out['keep'] += sub == 'region'
                else:
                    drop.append((i, cx, cz))
            if sub == 'region':
                out['drop'] += len(drop)
            if not drop or not apply:
                continue
            for i, cx, cz in drop:
                head[i * 4:i * 4 + 4] = b'\0\0\0\0'            # де лежить чанк
                head[4096 + i * 4:4096 + i * 4 + 4] = b'\0\0\0\0'  # коли змінено
                mcc = os.path.join(p, 'c.%d.%d.mcc' % (cx, cz))    # завеликий чанк — у окремому файлі
                if os.path.exists(mcc):
                    os.remove(mcc)
            if not any(head[:4096]):
                os.remove(f)
                out['files'] += 1
            else:
                with open(f, 'r+b') as fh:
                    fh.write(head)
        for fn in os.listdir(p) if apply else ():          # завеликі чанки поза ділянкою, навіть без свого регіону
            m = re.match(r'^c\.(-?\d+)\.(-?\d+)\.mcc$', fn)
            if m and not (cx1 <= int(m.group(1)) <= cx2 and cz1 <= int(m.group(2)) <= cz2):
                os.remove(os.path.join(p, fn))
    return out


OPTIONAL = {'snow-under-trees'}   # краса, а не робота сервера: без нього можна оновитись, прийде з «Оновити моди сервера»


def needed_mods():
    """Моди, без яких на нову версію не переходимо: серверні (крім OPTIONAL) + захист паролем, якщо без ліцензії."""
    return [m for m, _ in MODS if m not in OPTIONAL] + ([AUTH] if state().get('offline') else [])


def upgrade_check(a):
    """Що буде: версія, чого з модів ще нема під неї, скільки світу лишиться. Нічого не змінює."""
    st = state()
    rel = releases(40)
    version = a.get('version') or rel['newest']
    if version not in rel['_urls']:
        _fail('Невідома версія Minecraft: %s' % version)
    out = {'from': st.get('version'), 'to': version, 'latest': rel['newest'], 'missing': [], 'fabric': True}
    if st.get('fabric'):
        try:
            out['fabric'] = bool(get_json('%s/loader/%s' % (FABRIC, version)))
        except Exception:
            out['fabric'] = False
        titles = dict(MODS, **{AUTH: 'EasyAuth (пароль без ліцензії)'})
        _, missing = resolve_mods(needed_mods() + sorted(OPTIONAL), version)
        out['missing'] = [titles.get(x, x) for x in missing if x not in OPTIONAL]
        out['optionalMissing'] = [titles.get(x, x) for x in missing if x in OPTIONAL]
    pk = pack()
    out['pack'] = pk.get('minecraft')               # збірка друзів має бути на тій самій версії, інакше не зайдуть
    try:
        _, cm = resolve_mods(pk.get('mods') or [], version)
        out['clientMissing'] = cm
    except Exception:
        out['clientMissing'] = None
    if a.get('x1') is not None and overworld():
        out['keep'] = list(keep_rect(a))
        out['trim'] = trim_world(*out['keep'], apply=False)
    pg = st.get('pregen') or {}
    out['regen'] = {'radius': pg.get('radius') or 2500, 'x': pg.get('x') or 0, 'z': pg.get('z') or 0}
    return out


def broken_packs():
    """Які наші набори даних зламали старт (журнал: «Failed to parse … from pack file/hata_…»)."""
    try:
        txt = open(os.path.join(SRV, 'logs', 'latest.log'), errors='replace').read()
    except OSError:
        return []
    if 'Failed to load registries' not in txt and 'Registry loading errors' not in txt and 'Failed to load datapacks' not in txt:
        return []
    return sorted({m for m in re.findall(r'pack file/(hata_\w+)', txt) if os.path.isdir(os.path.join(PACKS, m))})


def wait_ready(limit=900):
    """Чекає, поки сервер відповість по RCON (перший старт нової версії оновлює світ — це довше)."""
    t0 = time.time()
    while time.time() - t0 < limit:
        try:
            rcon('list', timeout=10)
            return True
        except Exception:
            time.sleep(5)
    return False


def upgrade_job(a):
    bk = None
    try:
        rect = keep_rect(a)
        step('Перевіряю моди під нову версію…')
        chk = upgrade_check(dict(a, x1=None))
        version = chk['to']
        if chk['missing'] or not chk['fabric']:
            _fail('Під %s ще нема: %s. Нічого не змінено — спробуй за кілька днів.' %
                  (version, ', '.join(chk['missing'] or ['Fabric'])))
        if not overworld():
            _fail('Не знайшов файлів світу (region)')
        st = state()
        winter = os.path.isdir(os.path.join(PACKS, 'hata_winter')) or os.path.isdir(os.path.join(OFF, 'hata_winter'))
        step('Копія світу перед оновленням…')
        bk = backup_now('-upgrade-' + version)
        stop_quiet()
        prepare(version, winter, st.get('xmx'))
        if st.get('fabric') and len(state().get('mods') or []) < len(MODS) - len(OPTIONAL):
            _fail('Встановились не всі моди (%s) — світ не чіпав' % ', '.join(state().get('mods') or []))
        x1, z1, x2, z2 = rect
        step('Стираю світ поза ділянкою X %d…%d, Z %d…%d…' % rect)
        res = trim_world(*rect)
        try:
            radius = max(256, min(30000, int(a.get('radius') or chk['regen']['radius'])))
        except (TypeError, ValueError):
            radius = chk['regen']['radius']
        st = state()
        st['upgrade'] = {'from': chk['from'], 'to': version, 'keep': list(rect), 'backup': bk, 'at': int(time.time()),
                         'kept': res['keep'], 'dropped': res['drop'], 'radius': radius}
        st.pop('pregen', None)
        save(st)
        chown()
        if not NOSYS:
            step('Запускаю сервер %s (перший старт довший — оновлюється світ)…' % version)
            run(['systemctl', 'start', UNIT], 180, check=True)
            if not wait_ready():
                bad = broken_packs()
                if not bad:
                    _fail('Сервер не піднявся за 15 хв — глянь консоль. Копія до оновлення: %s' % bk)
                # 26.4+: помилка в будь-якому наборі даних не дає серверу стартувати — вимикаємо наш несумісний набір
                step('Набори %s несумісні з %s — вимикаю й запускаю без них…' % (', '.join(bad), version))
                run(['systemctl', 'stop', UNIT], 180)
                os.makedirs(OFF, exist_ok=True)
                for n in bad:
                    shutil.rmtree(os.path.join(OFF, n), ignore_errors=True)
                    shutil.move(os.path.join(PACKS, n), os.path.join(OFF, n))
                chown()
                run(['systemctl', 'start', UNIT], 180, check=True)
                if not wait_ready():
                    _fail('Сервер не піднявся навіть без наборів %s. Копія до оновлення: %s' % (', '.join(bad), bk))
                st = state()
                st['upgrade']['disabled'] = bad
                save(st)
            step('Запускаю генерацію наперед…')
            pregen({'what': 'start', 'radius': radius, 'x': chk['regen']['x'], 'z': chk['regen']['z'], 'border': False, 'auto': True})
        JOB.update(state='done', step='Готово: %s, лишилось %d чанків, %d згенеруються заново' % (version, res['keep'], res['drop']))
    except Exception as e:
        err = str(e)[:500]
        if bk:
            err += ' · Копія світу до оновлення: %s (вікно «копії» → «Відновити»)' % bk
        JOB.update(state='error', error=err)
        print('mc: оновлення не вдалось:', repr(e), flush=True)


# ───────────────────────── доступ ззовні ─────────────────────────

def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('1.1.1.1', 53))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def public_ip():
    try:
        return http('https://api.ipify.org', 10).decode().strip()
    except Exception:
        return None


def cgnat(ip):
    if not ip:
        return None
    a, b = [int(x) for x in ip.split('.')[:2]]
    return a == 10 or (a == 100 and 64 <= b < 128) or (a == 172 and 16 <= b < 32) or (a == 192 and b == 168)


def upnp():
    G.ensure_pkgs('miniupnpc')
    ip = lan_ip()
    r = run(['upnpc', '-e', 'Hata Minecraft', '-a', ip, str(PORT), str(PORT), 'TCP'], 30)
    s = run(['upnpc', '-s'], 20).stdout
    m = re.search(r'ExternalIPAddress\s*=\s*([\d.]+)', s)
    wan = m.group(1) if m else None
    ok = r.returncode == 0 and 'is redirected to internal' in (r.stdout or '')
    return {'ok': ok, 'wan': wan, 'cgnat': cgnat(wan), 'out': (r.stdout or '')[-400:]}


def check_outside():
    ip = public_ip()
    if not ip:
        _fail('Не вдалося дізнатись зовнішню адресу')
    try:
        j = get_json('https://api.mcsrvstat.us/3/%s:%d' % (ip, PORT), 30)
    except Exception as e:
        _fail('Сервіс перевірки не відповів: %s' % str(e)[:100])
    return {'ip': ip, 'online': bool(j.get('online')), 'players': (j.get('players') or {}).get('online')}



# ───────────────────────── тунель playit.gg (друзям без білої IP) ─────────────────────────
# Провайдер дає сіру адресу (CGNAT) — порт у роутері не допоможе. playit.gg тримає вихідне з'єднання з сервера і дає
# друзям адресу на кшталт щось.joinmc.link. Агент — офіційний пакет playit (служба playit, свій користувач).
# Прив'язка до акаунта — як у `playit setup`: код → посилання для користувача → секрет у /etc/playit/playit.toml;
# тунель «Minecraft Java» → 127.0.0.1:25565 користувач додає на сайті, Хата показує його адресу.
PLAYIT_API = 'https://api.playit.gg'
PLAYIT_KEY = 'https://packages.playit.gg/keys/playit.gpg'
PLAYIT_LIST = 'deb [signed-by=/usr/share/keyrings/playit.gpg] https://packages.playit.gg/data/debian ./\n'
PLAYIT_TOML = '/etc/playit/playit.toml'
TUN = {'state': 'idle', 'url': '', 'error': '', 'step': ''}
TUN_CACHE = {'at': 0, 'data': None}


def playit_call(path, body, key=None, timeout=20):
    h = {'User-Agent': UA, 'Content-Type': 'application/json'}
    if key:
        h['Authorization'] = 'Agent-Key ' + key.strip()
    req = urllib.request.Request(PLAYIT_API + path, data=json.dumps(body).encode(), headers=h, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            j = json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read() or b'{}')
        except ValueError:
            j = {'status': 'error', 'data': 'HTTP %d' % e.code}
    return j.get('status'), j.get('data')


def playit_secret():
    try:
        m = re.search(r'secret_key\s*=\s*"([^"]+)"', open(PLAYIT_TOML).read())
        return m.group(1) if m else None
    except OSError:
        return None


def playit_install():
    if shutil.which('playit') and os.path.exists('/opt/playit/playitd'):
        return
    TUN['step'] = 'Ставлю агент playit…'
    key = http(PLAYIT_KEY, 30)
    os.makedirs('/usr/share/keyrings', exist_ok=True)
    if not shutil.which('gpg'):
        G.ensure_pkgs('gnupg')
    r = subprocess.run(['gpg', '--dearmor'], input=key, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    if r.returncode or not r.stdout:
        _fail('Не вдалося розпакувати ключ репозиторію playit')
    with open('/usr/share/keyrings/playit.gpg', 'wb') as f:
        f.write(r.stdout)
    os.chmod('/usr/share/keyrings/playit.gpg', 0o644)
    with open('/etc/apt/sources.list.d/playit.list', 'w') as f:
        f.write(PLAYIT_LIST)
    run(['apt-get', 'update', '-q', '-o', 'Dir::Etc::sourcelist=sources.list.d/playit.list',
         '-o', 'Dir::Etc::sourceparts=-', '-o', 'APT::Get::List-Cleanup=0'], 300)
    G.ensure_pkgs('playit')


def tunnel_job():
    try:
        playit_install()
        code = secrets.token_hex(5)
        TUN['step'] = 'Чекаю підтвердження на playit.gg…'
        deadline = time.time() + 1800
        while True:
            # «assignable», як у `playit setup`: тунелі створюються на сайті playit.gg («self-managed» мусить робити їх сам)
            st, data = playit_call('/claim/setup', {'code': code, 'agent_type': 'assignable', 'version': 'hata 1.0'})
            if st != 'success':
                _fail('playit.gg: %s' % data)
            if data in ('WaitingForUserVisit', 'WaitingForUser'):
                TUN['url'] = 'https://playit.gg/claim/' + code
            elif data == 'UserAccepted':
                break
            elif data == 'UserRejected':
                _fail('Підключення відхилено на сайті playit.gg')
            if time.time() > deadline:
                _fail('Минуло 30 хв, а посилання так і не підтвердили — спробуй ще раз')
            time.sleep(2)
        TUN.update(step='Отримую ключ…', url='')
        for _ in range(60):
            st, data = playit_call('/claim/exchange', {'code': code})
            if st == 'success' and isinstance(data, dict) and data.get('secret_key'):
                secret = data['secret_key']
                break
            time.sleep(2)
        else:
            _fail('playit.gg не видав ключ — спробуй ще раз')
        os.makedirs('/etc/playit', exist_ok=True)
        with open(PLAYIT_TOML + '.tmp', 'w') as f:
            f.write('secret_key = "%s"\n' % secret)
        run(['chown', 'playit:playit', PLAYIT_TOML + '.tmp'], 10)
        os.chmod(PLAYIT_TOML + '.tmp', 0o640)
        os.replace(PLAYIT_TOML + '.tmp', PLAYIT_TOML)
        TUN['step'] = 'Запускаю агент…'
        run(['systemctl', 'enable', 'playit'], 30)
        run(['systemctl', 'restart', 'playit'], 60)
        TUN_CACHE.update(at=0, data=None)
        TUN.update(state='done', step='')
    except Exception as e:
        TUN.update(state='error', error=str(e)[:400], url='')
        print('mc: тунель:', repr(e), flush=True)


def rundata(secret, fresh=False):
    if not fresh and TUN_CACHE['data'] and time.time() - TUN_CACHE['at'] < 30:
        return TUN_CACHE['data']
    st, data = playit_call('/v1/agents/rundata', {}, secret)
    if st != 'success' or not isinstance(data, dict):
        return None
    TUN_CACHE.update(at=time.time(), data=data)
    return data




def tunnel_status():
    secret = playit_secret()
    out = {'installed': bool(shutil.which('playit')), 'claimed': bool(secret), 'job': dict(TUN), 'port': PORT}
    if secret:
        out['active'] = run(['systemctl', 'is-active', 'playit'], 10).stdout.strip() == 'active'
        rd = rundata(secret)
        if rd:
            out['tunnels'] = [{'address': t.get('display_address'), 'type': t.get('tunnel_type_display') or t.get('tunnel_type'),
                               'to': ':'.join(f['value'] for f in (t.get('agent_config') or {}).get('fields', [])
                                              if f.get('name') in ('local_ip', 'local_port')),
                               'disabled': t.get('disabled_reason')} for t in rd.get('tunnels', [])]
            out['pending'] = [p.get('status_msg') for p in rd.get('pending', [])]
            out['notices'] = [n.get('message') for n in rd.get('notices', [])][:3]
            out['selfManaged'] = bool((rd.get('permissions') or {}).get('is_self_managed'))
    return out


def tunnel(a):
    op = a.get('what') or 'status'
    if op == 'connect':
        if TUN['state'] == 'working':
            return tunnel_status()
        TUN.update(state='working', url='', error='', step='Готую…')
        threading.Thread(target=tunnel_job, daemon=True).start()
        time.sleep(3)
        return tunnel_status()
    if op == 'disconnect':
        run(['systemctl', 'disable', '--now', 'playit'], 60)
        if os.path.exists(PLAYIT_TOML):
            os.remove(PLAYIT_TOML)
        TUN.update(state='idle', url='', error='', step='')
        TUN_CACHE.update(at=0, data=None)
        return tunnel_status()
    return tunnel_status()


# ───────────────────────── адміни ─────────────────────────

def set_admin(n, on):
    """Адмін за ніком — навіть якщо гравця немає в списку. Без ліцензії сервер, не знайшовши нік у Mojang, записав би його
    малими літерами з чужим UUID; тому: гравець онлайн → op через RCON (сервер знає його точний профіль), інакше —
    у ops.json з offline-UUID і в чергу: щойно зайде, Хата дасть op через RCON (ops.json сервер читає лише при старті)."""
    st = state()
    pend = [x for x in st.get('pending_ops', []) if x.lower() != n.lower()]
    offline = props_read().get('online-mode') == 'false'
    online = [x.lower() for x in ((players() or {}).get('names') or [])] if active() else []
    if not on:
        st['pending_ops'] = pend
        save(st)
        _ops_file(n, None)
        return rcon('deop %s' % n)[0] if active() else 'Знято (діє після запуску сервера)'
    if active() and (not offline or n.lower() in online):
        r = rcon('op %s' % n)[0]
        if 'does not exist' in r:
            _fail('Такого гравця немає в Minecraft. Якщо він без ліцензії — увімкни «пускати без ліцензії»')
        return r
    if offline:
        _ops_file(n, offline_uuid(n))
    st['pending_ops'] = pend + [n]
    save(st)
    return '%s стане адміном, щойно зайде на сервер' % n


def _ops_file(n, uid):
    path = os.path.join(SRV, 'ops.json')
    try:
        data = json.load(open(path))
    except (OSError, ValueError):
        data = []
    data = [x for x in data if (x.get('name') or '').lower() != n.lower()]
    if uid:
        data.append({'uuid': uid, 'name': n, 'level': 4, 'bypassesPlayerLimit': False})
    with open(path, 'w') as fh:
        json.dump(data, fh, indent=2)
    chown()


def apply_pending_ops():
    st = state()
    pend = st.get('pending_ops') or []
    if not pend:
        return
    online = {x.lower(): x for x in ((players() or {}).get('names') or [])}
    left = []
    for n in pend:
        if n.lower() in online:
            rcon('op %s' % online[n.lower()])
        else:
            left.append(n)
    if left != pend:
        st['pending_ops'] = left
        save(st)


# ───────────────────────── випадкові новорічні події ─────────────────────────
NEXT_EVENT = {'at': 0}


EVENTS = {'sky_gift': 'подарунок', 'grinch': 'Грінча', 'sleigh': 'сани Миколая', 'hunt': 'подарунки'}


def fire_event(what):
    return run_checked('execute as @r at @s run function hata:%s' % what, EVENTS[what])


def enabled_packs():
    try:
        r = rcon('datapack list enabled')[0]
    except Exception:
        return None
    return re.findall(r'\[([^\]]+)\]', r)


def winter_on():
    """Чи справді діє зимовий світ: тека є і сервер його ввімкнув (біоми читаються лише при старті)."""
    if not os.path.isdir(os.path.join(PACKS, 'hata_winter')):
        return False
    en = enabled_packs() if active() else None
    return en is None or any('hata_winter' in x for x in en)


def maybe_event(t, st):
    """Поки хтось грає — раз на 35–70 хв: подарунок з неба (частіше) або Грінч (рідше, лише 10:00–23:00)."""
    import random
    now = time.time()
    if not NEXT_EVENT['at']:
        NEXT_EVENT['at'] = now + random.randint(35, 70) * 60
        return
    if now < NEXT_EVENT['at']:
        return
    NEXT_EVENT['at'] = now + random.randint(35, 70) * 60
    if not 10 <= t.hour < 23 or not ((players() or {}).get('online')):
        return
    r = random.random()          # Грінч 25 %, сани 30 %, схованки 15 %, подарунок з неба — решта
    fire_event('grinch' if r < 0.25 else 'sleigh' if r < 0.55 else 'hunt' if r < 0.7 else 'sky_gift')


# ───────────────────────── свята за годинником ─────────────────────────
DONE = set()


def countdown_bar(t):
    """31.12: смуга вгорі екрана «До Нового року: 5 год 12 хв» — щохвилини менше; остання година червона."""
    left = 24 * 60 - (t.hour * 60 + t.minute)
    txt = 'До Нового року: %d год %d хв' % (left // 60, left % 60) if left >= 60 else 'До Нового року: %d хв!' % left
    return ['bossbar add hata:ny {text:"До Нового року"}', 'bossbar set hata:ny max 1440', 'bossbar set hata:ny value %d' % left,
            'bossbar set hata:ny color %s' % ('red' if left <= 60 else 'yellow'), 'bossbar set hata:ny style notched_12',
            'bossbar set hata:ny name {text:"🎆 %s 🎆",color:"%s",bold:true}' % (txt, 'red' if left <= 60 else 'gold'),
            'bossbar set hata:ny players @a', 'bossbar set hata:ny visible true']


HOLIDAYS = {
    (12, 6, 9, 0): ['title @a times 10 80 20', 'title @a subtitle {text:"Під подушкою — подарунок!",color:"yellow"}',
                    'title @a title {text:"З днем Святого Миколая!",color:"red",bold:true}',
                    'execute as @a at @s run loot give @s loot hata:gift',
                    'execute as @a at @s run playsound minecraft:entity.player.levelup player @s ~ ~ ~ 1 1.5'],
    (12, 24, 17, 0): ['title @a times 10 100 30', 'title @a subtitle {text:"Зійшла перша зірка — час до куті",color:"yellow"}',
                      'title @a title {text:"Святвечір ✦",color:"gold",bold:true}',
                      'execute as @a at @s run particle minecraft:end_rod ~ ~12 ~ 0.3 0.3 0.3 0.02 80 force @s',
                      'execute as @a at @s run playsound minecraft:block.bell.use master @s ~ ~ ~ 1 1.2',
                      'tellraw @a {text:"✦ Кутю можна скрафтити: пшениця ×2, мед, мак і миска — або купити в Миколая.",color:"gold"}'],
    (12, 25, 0, 0): ['title @a times 10 100 30', 'title @a subtitle {text:"Христос народився! — Славімо Його!",color:"yellow"}',
                     'title @a title {text:"З Різдвом Христовим!",color:"gold",bold:true}',
                     'execute at @a run function hata:fireworks',
                     'execute as @a at @s run playsound hata:music_disc.deck_the_halls record @s ~ ~ ~ 1 1'],
}


def tick(now=None):
    """Раз на секунду: відлік і феєрверк опівночі 31.12, нові подарунки щодня о 00:00, копія світу о 05:00."""
    st = state()
    if not st.get('version') or not active():
        return
    t = now or datetime.datetime.now()
    key = lambda k: '%s-%s' % (k, t.strftime('%Y%m%d'))
    try:
        if st.get('ny', True) and not os.path.isdir(os.path.join(OFF, 'hata_ny')):
            if t.month == 12 and t.day == 31 and t.hour == 23 and t.minute == 59 and t.second >= 50:
                n = 60 - t.second
                if key('cd%d' % n) not in DONE:
                    DONE.add(key('cd%d' % n))
                    rcon('title @a times 0 25 5', 'title @a title {text:"%d",color:"aqua",bold:true}' % n,
                         'execute at @a run playsound minecraft:block.note_block.bell master @a ~ ~ ~ 1 %s' % ('2' if n <= 3 else '1'))
            if t.month == 1 and t.day == 1 and t.hour == 0 and t.minute == 0 and key('ny') not in DONE:
                DONE.add(key('ny'))
                rcon('title @a times 10 100 30', 'title @a subtitle {text:"Щастя, миру й перемоги!",color:"yellow"}',
                     'title @a title {text:"З Новим %d роком!",color:"gold",bold:true}' % t.year, 'function hata:ny',
                     'execute as @a at @s run playsound hata:music_disc.shchedryk record @s ~ ~ ~ 1 1')
            if t.month == 12 and t.day == 31 and t.second == 0 and key('bb%d' % (t.hour * 60 + t.minute)) not in DONE:
                DONE.add(key('bb%d' % (t.hour * 60 + t.minute)))
                rcon(*countdown_bar(t))
            if t.month == 1 and t.day == 1 and t.hour == 0 and t.minute == 1 and key('bbx') not in DONE:
                DONE.add(key('bbx'))
                rcon('bossbar remove hata:ny')
            for (mo, d, h, mi), cmds in HOLIDAYS.items():               # свята за новим календарем
                if (t.month, t.day, t.hour, t.minute) == (mo, d, h, mi) and key('hol%d%d' % (mo, d)) not in DONE:
                    DONE.add(key('hol%d%d' % (mo, d)))
                    rcon(*cmds)
            if t.hour == 0 and t.minute == 0 and key('gift') not in DONE:
                DONE.add(key('gift'))
                rcon('scoreboard players reset * hata.got', 'scoreboard players reset * hata.wish',
                     'tellraw @a {text:"❄ Під ялинкою нові подарунки — /trigger podarunok",color:"aqua"}')
            if st.get('events', True):
                maybe_event(t, st)
        if st.get('need_restart') and t.second == 30 and not (players() or {}).get('online'):
            st['need_restart'] = False                            # нові картини/платівки — лише після перезапуску,
            save(st)                                              # тож перезапускаємо, коли нікого нема
            rcon('save-all flush', timeout=60)
            run(['systemctl', 'restart', UNIT], 180)
            return
        if st.get('pending_ops') and t.second % 10 == 0:
            apply_pending_ops()
        if st.get('pregen') and t.second % 30 == 5:
            pregen_tick()
        if st.get('backups', True) and t.hour == 5 and t.minute == 0 and key('bk') not in DONE:
            DONE.add(key('bk'))
            backup_now()
    except Exception as e:
        print('mc: свята/копія:', repr(e), flush=True)


def loop():
    while True:
        time.sleep(1 - (time.time() % 1) + 0.05)
        try:
            tick()
        except Exception as e:
            print('mc: tick:', repr(e), flush=True)
            time.sleep(30)


def start(gazda):
    global G
    G = gazda
    try:
        refresh_ny()
    except Exception as e:
        print('mc: набір даних:', repr(e), flush=True)
    threading.Thread(target=loop, daemon=True).start()


# ───────────────────────── дії з панелі ─────────────────────────

def nick(a):
    n = str(a.get('nick') or '').strip()
    if not NICK.match(n):
        _fail('Нік у Minecraft — 3–16 символів: латиниця, цифри, «_»')
    return n


def status(full=True):
    st = state()
    out = {'installed': bool(st.get('version')), 'job': {k: JOB[k] for k in ('state', 'step', 'error')},
           'port': PORT, 'lan': lan_ip(), 'pack': {'minecraft': pack().get('minecraft'), 'installer': INSTALLER_URL}}
    if not out['installed']:
        return out
    on = active()
    p = props_read()
    out.update({'active': on, 'version': st['version'], 'mods': st.get('mods') or [], 'fabric': st.get('fabric'),
                'xmx': st.get('xmx'), 'winter': os.path.isdir(os.path.join(PACKS, 'hata_winter')),
                'winterBuilt': os.path.isdir(os.path.join(PACKS, 'hata_winter')) or os.path.isdir(os.path.join(OFF, 'hata_winter')),
                'enchant': os.path.isdir(os.path.join(PACKS, 'hata_enchant')),
                'enchantBuilt': os.path.isdir(os.path.join(PACKS, 'hata_enchant')) or os.path.isdir(os.path.join(OFF, 'hata_enchant')),
                'ny': not os.path.isdir(os.path.join(OFF, 'hata_ny')), 'backupsOn': st.get('backups', True),
                'props': dict({k: p.get(k, '') for k in EDITABLE}, motd=re.sub('\u00a7.', '', p.get('motd', ''))), 'mem': mem_used(),
                'whitelist': read_list('whitelist.json'), 'ops': read_list('ops.json'), 'pendingOps': st.get('pending_ops') or [],
                'events': st.get('events', True),
                'whitelistOn': p.get('white-list', 'true') == 'true', 'offline': p.get('online-mode') == 'false',
                'auth': bool(st.get('auth_mods')), 'fabricOn': os.path.basename(st.get('jar') or '') == 'fabric-server-launch.jar'})
    if full:
        out['packs'] = enabled_packs() if on else None
        out['players'] = players() if on else None
        out['backups'] = backups()
        out['log'] = tail()
    return out


def handle(a):
    op = a.get('op') or 'status'
    if op == 'status':
        return status()
    if op == 'versions':
        r = releases()
        r.pop('_urls')
        return r
    if op == 'install':
        start_job(install_job, a)
        return status(False)
    st = state()
    if not st.get('version'):
        _fail('Сервер ще не встановлено')
    if op in ('start', 'stop', 'restart'):
        run(['systemctl', op, UNIT], 180, check=True)
        return status(False)
    if op == 'whitelist':
        n, on = nick(a), bool(a.get('on'))
        if on and props_read().get('online-mode') == 'false':
            # без ліцензії сервер шукає нік у Mojang, не знаходить і пише його малими літерами — а UUID гравця
            # рахується з ніка як є. Тож пишемо самі: точний нік і його offline-UUID.
            path = os.path.join(SRV, 'whitelist.json')
            try:
                data = json.load(open(path))
            except (OSError, ValueError):
                data = []
            data = [x for x in data if (x.get('name') or '').lower() != n.lower()] + [{'uuid': offline_uuid(n), 'name': n}]
            with open(path, 'w') as fh:
                json.dump(data, fh, indent=2)
            chown()
            r = rcon('whitelist reload')[0] if active() else ''
            return dict(status(False), msg='%s може заходити (нік — саме так, з великими й малими літерами)' % n)
        r = rcon('whitelist %s %s' % ('add' if on else 'remove', n))[0]
        if on and 'does not exist' in r:
            _fail('Такого гравця немає в Minecraft (перевір нік). Для гравців без ліцензії спершу увімкни «пускати без ліцензії»')
        return dict(status(False), msg=r)
    if op == 'wlmode':
        set_whitelist(bool(a.get('on')))
        return status(False)
    if op == 'offline':
        msg, moved = set_offline(bool(a.get('on')))
        return dict(status(False), msg=msg, moved=moved)
    if op == 'op':
        return dict(status(False), msg=set_admin(nick(a), bool(a.get('on'))))
    if op == 'reinstall':              # оновити моди (і за бажанням версію), світ і налаштування лишаються
        start_job(install_job, {'eula': True, 'version': a.get('version') or st['version'], 'winter': os.path.isdir(os.path.join(PACKS, 'hata_winter'))
                                or os.path.isdir(os.path.join(OFF, 'hata_winter')), 'xmx': st.get('xmx')})
        return status(False)
    if op == 'events':
        st['events'] = bool(a.get('on'))
        save(st)
        return status(False)
    if op == 'event':
        what = a.get('what')
        if what not in EVENTS:
            _fail('Невідома подія')
        return {'ok': True, 'msg': fire_event(what)}
    if op == 'tree':
        n = nick(a)
        return {'ok': True, 'msg': run_checked('execute at %s positioned ^ ^ ^4 align xyz run function hata:tree' % n, 'ялинку')}
    if op == 'santa':
        n = nick(a)
        return {'ok': True, 'msg': run_checked('execute at %s positioned ^ ^ ^3 run function hata:santa' % n, 'Миколая')}
    if op == 'gift':
        n = nick(a)
        return {'ok': True, 'msg': run_checked('execute as %s at @s run function hata:gift' % n, 'подарунок')}
    if op == 'snow':
        r = rcon('weather rain 12000')[0]
        if not winter_on():
            return {'ok': True, 'msg': r, 'warn': 'Зимовий світ на сервері не діє — тому падає дощ. Увімкни «Зимовий світ» (сервер перезапуститься).'}
        return {'ok': True, 'msg': r}
    if op == 'fireworks':
        return {'ok': True, 'msg': run_checked('execute at @a run function hata:fireworks', 'феєрверк')}
    if op == 'say':
        text = str(a.get('text') or '').strip()[:200]
        if not text:
            _fail('Порожнє повідомлення')
        return {'ok': True, 'msg': rcon('tellraw @a ' + json.dumps({'text': '[Хата] ' + text, 'color': 'yellow'}, ensure_ascii=False))[0]}
    if op == 'cmd':
        c = str(a.get('cmd') or '').strip().lstrip('/')[:300]
        if not c:
            _fail('Порожня команда')
        if c.split()[0] == 'stop':
            _fail('Зупиняй кнопкою «Зупинити» — тоді Хата знає, що це навмисно')
        return {'ok': True, 'msg': rcon(c)[0]}
    if op == 'ny':                       # новорічне: лише функції, вмикається без перезапуску
        on, src, dst = bool(a.get('on')), os.path.join(PACKS, 'hata_ny'), os.path.join(OFF, 'hata_ny')
        os.makedirs(OFF, exist_ok=True)
        if on and os.path.isdir(dst):
            shutil.move(dst, src)
            if active():
                rcon('reload', 'datapack enable "file/hata_ny"')
        elif not on and os.path.isdir(src):
            if active():
                rcon('datapack disable "file/hata_ny"')
            shutil.move(src, dst)
        return status(False)
    if op == 'enchant':                  # зачарування — реєстр гри, лише з перезапуском
        on, src, dst = bool(a.get('on')), os.path.join(PACKS, 'hata_enchant'), os.path.join(OFF, 'hata_enchant')
        if not (os.path.isdir(src) or os.path.isdir(dst)):
            _fail('Набір ще не зібрано — натисни «Оновити моди сервера»')
        was = active()
        stop_quiet()
        os.makedirs(OFF, exist_ok=True)
        if on and os.path.isdir(dst):
            shutil.move(dst, src)
        elif not on and os.path.isdir(src):
            shutil.move(src, dst)
        if was:
            run(['systemctl', 'start', UNIT], 120)
        return status(False)
    if op == 'winter':                   # світ генерується при старті — тут лише з перезапуском
        on, src, dst = bool(a.get('on')), os.path.join(PACKS, 'hata_winter'), os.path.join(OFF, 'hata_winter')
        if not (os.path.isdir(src) or os.path.isdir(dst)):
            _fail('Зимовий світ не зібрано — встанови сервер ще раз з галочкою «зимовий світ»')
        was = active()
        stop_quiet()
        os.makedirs(OFF, exist_ok=True)
        if on and os.path.isdir(dst):
            shutil.move(dst, src)
        elif not on and os.path.isdir(src):
            shutil.move(src, dst)
        if was:
            run(['systemctl', 'start', UNIT], 120)
        return status(False)
    if op == 'settings':
        upd = {}
        for k, v in (a.get('props') or {}).items():
            if k not in EDITABLE:
                continue
            v = str(v).strip()
            if k == 'difficulty' and v not in ('peaceful', 'easy', 'normal', 'hard'):
                continue
            if k == 'gamemode' and v not in ('survival', 'creative', 'adventure'):
                continue
            if k == 'pvp' and v not in ('true', 'false'):
                continue
            if k in ('max-players', 'view-distance') and not (v.isdigit() and 2 <= int(v) <= (50 if k == 'max-players' else 16)):
                continue
            if k == 'motd':           # у панелі — без кодів кольору; зберігаємо білим з голубими сніжинками
                v = v[:120].replace('\n', ' ').replace('\u00a7', '')
                if re.sub(r'\u00a7.', '', props_read().get('motd', '')) == v:
                    continue
                v = '\u00a7f' + v.replace('\u2744', '\u00a7b\u2744\u00a7f')
            upd[k] = v
        if a.get('xmx') in ('2G', '3G', '4G', '6G', '8G'):
            st['xmx'] = a['xmx']
            save(st)
            write_env(st)
        if 'backups' in a:
            st['backups'] = bool(a['backups'])
            save(st)
        if upd:
            props_write(upd)
            chown()
        if a.get('restart') and active():
            run(['systemctl', 'restart', UNIT], 180)
        return status(False)
    if op == 'backup':
        name = backup_now()
        return dict(status(), msg='Копію збережено: ' + name)
    if op == 'world':
        return world_info()
    if op == 'pregen':
        return dict(world_info(), msg=pregen(a))
    if op == 'border':
        try:
            size = int(a.get('size'))
        except (TypeError, ValueError):
            _fail('Розмір межі — число блоків')
        if size <= 0:
            return dict(world_info(), msg=rcon('worldborder set 59999968')[0])
        if not 128 <= size <= 200000:
            _fail('Межа — від 128 до 200 000 блоків')
        return dict(world_info(), msg=rcon('worldborder center %d %d' % (int(a.get('x') or 0), int(a.get('z') or 0)), 'worldborder set %d' % size)[1])
    if op == 'upgcheck':          # нова версія з перегенерацією світу: спершу подивитись, що буде
        return upgrade_check(a)
    if op == 'upgrade':
        if a.get('confirm') != 'ОНОВИТИ':
            _fail('Підтверди словом ОНОВИТИ')
        keep_rect(a)
        start_job(upgrade_job, a)
        return status(False)
    if op == 'restore':
        restore(a.get('name'))
        return dict(status(), msg='Світ відновлено')
    if op == 'newworld':
        if a.get('confirm') != 'НОВИЙ':
            _fail('Підтверди словом НОВИЙ')
        new_world(a.get('seed'))
        return dict(status(), msg='Новий світ — старий збережено в копіях')
    if op == 'upnp':
        return upnp()
    if op == 'check':
        return check_outside()
    if op == 'tunnel':
        return tunnel(a)
    _fail('Невідома дія з Minecraft')
