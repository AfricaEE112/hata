"""CI: справжній сервер Minecraft з наборами даних Хати. Без root і systemd (HATA_MC_NOSYS=1).
Ставить останню версію (Fabric+моди, якщо є), збирає «зимовий світ», запускає сервер і через RCON перевіряє
ялинку, Миколая, подарунки, феєрверк, нічний відлік. Падає, якщо в журналі є помилки наших наборів даних."""
import glob
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import mc  # noqa: E402

FAILS = []


def check(name, ok, info=''):
    print(('OK   ' if ok else 'FAIL ') + name + (' — ' + info if info else ''), flush=True)
    if not ok:
        FAILS.append(name)


st = mc.prepare(os.environ.get('HATA_MC_VERSION') or None, winter=True)   # типово — версія з pack.json
print('версія', st['version'], 'java', st['java_major'], 'моди', st['mods'], 'біомів зимових', st.get('winter_biomes'))
check('зимовий світ зібрано', (st.get('winter_biomes') or 0) > 20, str(st.get('winter_biomes')))
mc.props_write({'level-seed': '12345', 'white-list': 'false'})

latest = os.path.join(mc.SRV, 'logs', 'latest.log')


def boot(jar):
    log = open(os.path.join(mc.ROOT, 'console.log'), 'w')
    if os.path.exists(latest):
        os.remove(latest)
    proc = subprocess.Popen([st['java'], '-Xms1G', '-Xmx2G', '-jar', jar, 'nogui'], cwd=mc.SRV, stdout=log,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    t0 = time.time()
    while time.time() - t0 < 900:
        if proc.poll() is not None:
            break
        if os.path.exists(latest) and 'Done (' in open(latest, errors='replace').read():
            break
        time.sleep(2)
    txt = open(latest, errors='replace').read() if os.path.exists(latest) else ''
    check('сервер стартував', 'Done (' in txt, '%.0f с' % (time.time() - t0))
    if 'Done (' not in txt:
        print(open(os.path.join(mc.ROOT, 'console.log'), errors='replace').read()[-5000:])
        sys.exit(1)
    time.sleep(3)
    return proc, txt


p, text = boot(st['jar'])


def r(c):
    out = mc.rcon(c, timeout=60)[0]
    print('  >', c[:90], '\n   ', out[:300].replace('\n', ' '))
    return out


en = r('datapack list enabled')
check('hata_ny увімкнено', 'file/hata_ny' in en)
check('hata_winter увімкнено', 'file/hata_winter' in en)
check('Fabric/моди', not st['mods'] or 'fabric' in text.lower(), ', '.join(st['mods']) or 'ваніль')
check('Tree Harvester на сервері', any('Tree Harvester' in m for m in st['mods']), ', '.join(st['mods']))
check('Skin Restorer на сервері', any('Skin Restorer' in m for m in st['mods']), ', '.join(st['mods']))
print('файли модів:', sorted(os.listdir(os.path.join(mc.SRV, 'mods'))))

# зимовий світ справді діє: випадкові точки суходолу далеко від спавну мають бути під снігом чи льодом
snowy, water, tot = 0, 0, 0
for i, (x, z) in enumerate([(1500, 1500), (-1800, 900), (2600, -2200), (-3000, -2500), (4100, 300), (300, 4200),
                            (-4400, 3100), (5200, -4800), (-900, -5600), (6300, 2100), (2100, 6600), (-6800, -700)]):
    r('forceload add %d %d' % (x, z))
    for _ in range(20):                               # чанк генерується кілька тіків
        time.sleep(1)
        if 'passed' in r('execute if loaded %d 64 %d' % (x, z)).lower():
            break
    pos = 'execute positioned %d 0 %d positioned over world_surface' % (x, z)
    tot += 1
    if any('passed' in r('%s if block ~ ~-1 ~ %s' % (pos, b)).lower() for b in ('minecraft:water', '#minecraft:ice')):
        water += 'passed' in r('%s if block ~ ~-1 ~ minecraft:water' % pos).lower()
        snowy += 'passed' in r('%s if block ~ ~-1 ~ #minecraft:ice' % pos).lower()
    elif any('passed' in r('%s if block ~ ~-1 ~ %s' % (pos, b)).lower() for b in ('#minecraft:snow', 'minecraft:snow_block')):
        snowy += 1
    else:
        what = [b for b in ('#minecraft:leaves', '#minecraft:sand', 'minecraft:grass_block', 'minecraft:stone', '#minecraft:logs',
                            'minecraft:mud', 'minecraft:mycelium', '#minecraft:terracotta', 'minecraft:dirt', 'minecraft:podzol',
                            'minecraft:short_grass', 'minecraft:tall_grass', 'minecraft:snow')
                if 'passed' in r('%s if block ~ ~-1 ~ %s' % (pos, b)).lower()]
        biome = [b for b in ('#minecraft:is_ocean', '#minecraft:is_beach', '#minecraft:is_river', '#minecraft:is_forest',
                             '#minecraft:is_jungle', '#minecraft:is_savanna', '#minecraft:is_badlands', '#minecraft:is_mountain',
                             '#minecraft:is_taiga', 'minecraft:plains', 'minecraft:desert', 'minecraft:swamp', 'minecraft:mushroom_fields')
                 if 'passed' in r('%s if biome ~ ~ ~ %s' % (pos, b)).lower()]
        print('   без снігу:', x, z, 'блок', what, 'біом', biome)
    r('forceload remove %d %d' % (x, z))
print('зимовий світ: точок %d, вода %d, під снігом/льодом %d' % (tot, water, snowy))
check('зимовий світ: суходіл під снігом', tot - water > 0 and snowy >= 0.6 * (tot - water), '%d з %d (у лісі сніг лягає на крони й траву, тож не всюди видно згори)' % (snowy, tot - water))

# більше льодових печер (версії з ними): опис світу з набору даних справді діє — печери недалеко від більшості точок
if os.path.exists(os.path.join(mc.PACKS, 'hata_winter', 'data', 'minecraft', 'dimension', 'overworld.json')):
    near = 0
    for x in range(-4000, 4001, 4000):
        for z in range(-4000, 4001, 4000):
            m = re.search(r'\(([\d,]+) blocks away\)', r('execute positioned %d -20 %d run locate biome minecraft:ice_caves' % (x, z)))
            near += bool(m and int(m.group(1).replace(',', '')) < 1000)
    check('льодові печери: ближче 1000 блоків з більшості точок', near >= 5, '%d з 9 (у звичайній грі ~3)' % near)

# ── картини, платівки, зачарування до X ──
packs = r('datapack list enabled')
check('набір картин і платівок увімкнено', 'hata_decor' in packs, packs[:300])
check('набір зачарувань до X увімкнено', 'hata_enchant' in packs and (st.get('enchant') or 0) > 15, str(st.get('enchant')))
check('картина з подарунка', 'Dropped' in r('loot spawn 0 120 0 loot hata:painting'))
check('платівка з подарунка', 'Dropped' in r('loot spawn 0 120 0 loot hata:disc'))
r('forceload add 0 0')
r('setblock 2 100 2 minecraft:jukebox')
ins = r('item replace block 2 100 2 container.0 with minecraft:music_disc_cat[minecraft:jukebox_playable="hata:shchedryk",minecraft:item_model="hata:disc_shchedryk"]')
rec = r('data get block 2 100 2')
check('платівка «Щедрик» у програвачі', 'hata:shchedryk' in rec, (ins + ' | ' + rec)[:300])
r('summon minecraft:armor_stand 0 120 0 {Tags:["hata.e"],NoGravity:1b}')
time.sleep(1)                                    # сутність з'являється наступним тіком
r('item replace entity @e[tag=hata.e,limit=1] weapon.mainhand with minecraft:diamond_sword')
e10, e11 = r('enchant @e[tag=hata.e,limit=1] minecraft:sharpness 10'), r('enchant @e[tag=hata.e,limit=1] minecraft:sharpness 11')
check('зачарування: Гострота X можна, XI — ні', 'pplied' in e10 and 'pplied' not in e11, e10[:120] + ' | ' + e11[:120])
r('item replace entity @e[tag=hata.e,limit=1] weapon.mainhand with minecraft:fishing_rod')
check('зачарування: Приманка лишилась до III', 'pplied' not in r('enchant @e[tag=hata.e,limit=1] minecraft:lure 4'))
r('kill @e[tag=hata.e]')
# ── передбачення, схованки Миколая, сани ──
r('summon minecraft:armor_stand 0 120 0 {Tags:["hata.w"],NoGravity:1b}')
time.sleep(1)
r('execute as @e[tag=hata.w,limit=1] run function hata:wish')
check('передбачення: випало й позначене на добу', '1' in r('scoreboard players get @e[tag=hata.w,limit=1] hata.wish'))
r('kill @e[tag=hata.w]')
r('forceload add -96 -96 96 96')
r('fill -48 99 -48 48 99 48 minecraft:snow_block')            # суходіл для тесту (біля 0,0 у тестовому світі може бути море)
hunt = r('execute positioned 0 100 0 run function hata:hunt')
time.sleep(1)
hn = r('execute store result score #n hata.rnd if entity @e[type=minecraft:marker,tag=hata.hunt]')
hn = r('scoreboard players get #n hata.rnd')
m = re.search(r'has (\d+)', hn)
check('Миколай сховав подарунки (скрині з маячками)', m and int(m.group(1)) >= 2, hunt[:120] + ' | ' + hn)
r('execute at @e[type=minecraft:marker,tag=hata.hunt,limit=1] run setblock ~ ~ ~ minecraft:air')
time.sleep(2)
hn2 = r('execute store result score #n hata.rnd if entity @e[type=minecraft:marker,tag=hata.hunt]')
hn2 = r('scoreboard players get #n hata.rnd')
m2 = re.search(r'has (\d+)', hn2)
check('схованку прибрано, коли скриню зламали', m and m2 and int(m2.group(1)) == int(m.group(1)) - 1, hn2)
r('execute positioned 0 100 0 run function hata:sleigh')
time.sleep(1)
check('сани в небі', 'passed' in r('execute if entity @e[type=minecraft:item_display,tag=hata.sleigh]').lower())
time.sleep(17)
print('подарунок із саней:', r('execute positioned 0 100 0 run data get entity @e[type=minecraft:item,sort=nearest,limit=1] Pos'))
check('сани відлетіли й скинули подарунок', 'passed' not in r('execute if entity @e[type=minecraft:item_display,tag=hata.sleigh]').lower()
      and 'passed' in r('execute positioned 0 100 0 if entity @e[type=minecraft:item,distance=..40]').lower())
props = mc.props_read()
check('сервер пропонує ресурспак', props.get('resource-pack') == mc.RESPACK_URL and len(props.get('resource-pack-sha1', '')) == 40, props.get('resource-pack', ''))

r('forceload add -16 -16 16 16')
r('fill -6 99 -6 6 99 6 minecraft:stone')
r('fill -6 100 -6 6 115 6 minecraft:air')
out = r('execute positioned 0 100 0 run function hata:tree')
check('ялинка: функція є', 'Unknown' not in out and 'unknown' not in out.lower())
check('ялинка: зірка', 'passed' in r('execute if block 0 109 0 minecraft:glowstone').lower())
check('ялинка: стовбур', 'passed' in r('execute if block 0 103 0 minecraft:spruce_log').lower())
check('ялинка: подарунок', 'passed' in r('execute if block 2 100 1 minecraft:red_wool').lower())
check('ялинка: кулька', 'passed' in r('execute if block 3 102 0 minecraft:pearlescent_froglight').lower())

FN = os.path.join(mc.PACKS, 'hata_ny', 'data', 'hata', 'function')
for line in open(os.path.join(FN, 'santa.mcfunction'), encoding='utf-8'):   # прямо — щоб побачити помилку, якщо є
    if line.startswith('summon'):                                             # (довший за межу RCON ~1,4 КБ — функцією)
        r(('execute positioned 8 100 8 run ' + line.strip()) if len(line.encode()) < 1300 else
          'execute positioned 8 100 8 run function hata:santa')
for line in open(os.path.join(FN, 'fireworks.mcfunction'), encoding='utf-8'):
    r('execute positioned 0 140 0 run ' + line.strip())
    break
r('kill @e[type=minecraft:wandering_trader]')
r('kill @e[type=minecraft:firework_rocket]')
r('execute positioned 8 100 8 run function hata:santa')
time.sleep(1)
check('Миколай є', 'passed' in r('execute if entity @e[type=minecraft:wandering_trader,tag=hata.santa]').lower())
o1 = r('data get entity @e[type=minecraft:wandering_trader,tag=hata.santa,limit=1] Offers.Recipes[0].sell.id')
o7 = r('data get entity @e[type=minecraft:wandering_trader,tag=hata.santa,limit=1] Offers.Recipes[6].sell.id')
check('Миколай: пряники', 'cookie' in o1, o1)
check('Миколай: 7 пропозицій (вугілля)', 'coal' in o7, o7)
o8 = r('data get entity @e[type=minecraft:wandering_trader,tag=hata.santa,limit=1] Offers.Recipes[7].sell.components')
o12 = r('data get entity @e[type=minecraft:wandering_trader,tag=hata.santa,limit=1] Offers.Recipes[11].sell.components')
check('Миколай: новорічні платівки', 'hata:shchedryk' in o8, o8[:200])
check('Миколай: гірлянди-картини', 'hata:garland_long' in o12, o12[:200])
o17 = r('data get entity @e[type=minecraft:wandering_trader,tag=hata.santa,limit=1] Offers.Recipes[16].sell.components')
check('Миколай: какао знімає замерзання 26.4', 'freezing' in o17, o17[:300])
check('Миколай не зникає', 'passed' in r('execute if entity @e[type=minecraft:wandering_trader,tag=hata.santa,nbt={DespawnDelay:0}]').lower())
r('execute positioned 8 100 8 run function hata:santa')
time.sleep(1)
cnt = r('execute if entity @e[type=minecraft:wandering_trader,tag=hata.santa]')
check('Миколай один', re.search(r'count:?\s*1\b', cnt) is not None or cnt.strip().endswith('1'), cnt)

r('execute positioned 0 120 0 run function hata:fireworks')
time.sleep(0.5)
fw = r('execute if entity @e[type=minecraft:firework_rocket]')
check('феєрверк: 6 ракет', any(int(n) >= 6 for n in re.findall(r'\d+', fw)), fw)
lo = r('loot spawn 0 101 -5 loot hata:gift')
check('подарунок: лут', 'Dropped' in lo or 'dropped' in lo.lower(), lo)
r('kill @e[type=minecraft:item]')
r('execute positioned 20 100 20 run function hata:sky_gift')
time.sleep(1)
check('подарунок з неба', 'passed' in r('execute if entity @e[type=minecraft:item,x=10,y=90,z=10,distance=..30]').lower())
r('execute positioned 30 100 30 run function hata:grinch')
time.sleep(1)
check('Грінч є', 'passed' in r('execute if entity @e[type=minecraft:zombie,tag=hata.grinch]').lower())
dc = r('data get entity @e[type=minecraft:zombie,tag=hata.grinch,limit=1] equipment.chest')
check('Грінч у зеленому', '3381555' in dc, dc)
hp = r('data get entity @e[type=minecraft:zombie,tag=hata.grinch,limit=1] Health')
check('Грінч на 40 HP', '40' in hp, hp)
check('сніжки в списку', 'Сніжки' in r('scoreboard objectives list'))
ny = r('function hata:ny')
check('новорічна функція', 'Unknown' not in ny, ny)
check('скидання подарунків', 'Unknown' not in r('scoreboard players reset * hata.got') and 'Unknown' not in r('scoreboard objectives list'))
check('заголовок відліку', 'Unknown' not in r('title @a title {text:"10",color:"aqua",bold:true}'))

time.sleep(2)
text = open(latest, errors='replace').read()
bad = [l for l in text.splitlines() if re.search(r'(ERROR|WARN).*(hata|datapack|data pack|function|loot|biome)', l, re.I)
       or re.search(r'Failed to (load|parse)|Couldn\'t (load|parse)', l)]
for l in bad[:40]:
    print('   журнал:', l)
check('журнал без помилок наших наборів даних', not bad, '%d рядків' % len(bad))

# ── попередня генерація (Chunky) і межа світу ──
pg_out = mc.pregen({'what': 'start', 'radius': 256, 'x': 4000, 'z': 4000, 'border': False, 'auto': True})
print('chunky start:', pg_out[:200])
done_pg = False
for _ in range(90):
    time.sleep(2)
    pr = mc.parse_progress(mc.rcon('chunky progress', timeout=20)[0])
    if pr is None or (pr.get('percent') or 0) >= 100:
        done_pg = True
        break
print('chunky progress:', pr)
check('генерація наперед завершилась', done_pg and 'Task finished' in open(latest, errors='replace').read()
      or done_pg, str(pr))
check('згенеровані регіони біля 4000,4000', os.path.exists(os.path.join(mc.WORLD, 'region', 'r.7.7.mca')) or
      os.path.exists(os.path.join(mc.WORLD, 'dimensions', 'minecraft', 'overworld', 'region', 'r.7.7.mca')),
      str(sorted(os.listdir(os.path.join(mc.WORLD, 'region')))[:12] if os.path.isdir(os.path.join(mc.WORLD, 'region')) else 'нема region'))
print('межа:', mc.handle({'op': 'border', 'size': 2048}).get('msg'))
check('межа світу 2048', '2048' in r('worldborder get'))

name = None
try:
    name = mc.backup_now()
except Exception as e:
    print(e)
check('копія світу (знімок)', bool(name) and os.path.isdir(os.path.join(mc.BK, name, 'datapacks')), str(name))

r('save-all flush')
try:
    mc.rcon('stop', timeout=10)
except Exception:
    pass
p.wait(120)
check('сервер зупинився', p.returncode is not None)

# ── знімки без дублювання, новий світ, відновлення ──
time.sleep(61)                                   # інша хвилина — інша назва знімка
name2 = mc.backup_now()
lv1, lv2 = (os.path.join(mc.BK, n, 'level.dat') for n in (name, name2))
files = [f for f in glob.glob(os.path.join(mc.BK, name, '**', '*'), recursive=True) if os.path.isfile(f)]
shared = [f for f in files if os.path.exists(f.replace(name, name2)) and os.stat(f).st_ino == os.stat(f.replace(name, name2)).st_ino]
print('знімки: файлів %d, спільних (не займають місця вдруге) %d' % (len(files), len(shared)))
same = len(shared) >= max(1, len(files) // 4)
check('другий знімок ділить незмінні файли з першим', bool(same), '%s → %s' % (name, name2))
mc.new_world('12345678')
check('новий світ: старий стерто, набори даних лишились', not os.path.exists(os.path.join(mc.WORLD, 'level.dat'))
      and os.path.isdir(os.path.join(mc.PACKS, 'hata_ny')) and os.path.isdir(os.path.join(mc.PACKS, 'hata_winter')))
check('новий світ: сід', mc.props_read().get('level-seed') == '12345678')
mc.restore(name)
check('відновлення з копії', os.path.exists(os.path.join(mc.WORLD, 'level.dat')) and os.path.isdir(os.path.join(mc.PACKS, 'hata_winter')))

# ── без ліцензії: перенесення гравця на offline-UUID, захист паролем (EasyAuth), білий список ──
import json  # noqa: E402
check('offline UUID як у Java', mc.offline_uuid('Notch') == 'b50ad385-829d-3141-a216-7e7d7539ba7f')
fake = '0f0e0d0c-0b0a-4909-8807-060504030201'
os.makedirs(os.path.join(mc.WORLD, 'playerdata'), exist_ok=True)
open(os.path.join(mc.WORLD, 'playerdata', fake + '.dat'), 'wb').write(b'test')
json.dump([{'uuid': fake, 'name': 'Tester'}], open(os.path.join(mc.SRV, 'whitelist.json'), 'w'))
msg, moved = mc.set_offline(True)
print('set_offline:', msg or 'ok', 'перенесено файлів', moved)
off = mc.offline_uuid('Tester')
check('гравця перенесено на offline-UUID', os.path.exists(os.path.join(mc.WORLD, 'playerdata', off + '.dat')))
check('whitelist з новим UUID', json.load(open(os.path.join(mc.SRV, 'whitelist.json')))[0]['uuid'] == off)
check('online-mode=false', mc.props_read().get('online-mode') == 'false')
st2 = mc.state()
print('захист паролем:', st2.get('auth_mods'))
check('EasyAuth встановлено (або чесне попередження)', bool(st2.get('auth_mods')) or bool(msg))
p, text = boot(st2['jar'])
if st2.get('auth_mods'):
    check('EasyAuth завантажився', 'easyauth' in text.lower(), '')
mc.handle({'op': 'whitelist', 'nick': 'NoLicense_Guy', 'on': True})
r('whitelist reload')
wl = json.load(open(os.path.join(mc.SRV, 'whitelist.json')))
check('білий список: гравець без ліцензії з точним ніком і UUID',
      any(x['name'] == 'NoLicense_Guy' and x['uuid'] == mc.offline_uuid('NoLicense_Guy') for x in wl), str(wl))
check('сервер бачить його в списку', 'NoLicense_Guy' in r('whitelist list'))
print('адмін без ліцензії:', mc.set_admin('NoLicense_Admin', True))
ops = json.load(open(os.path.join(mc.SRV, 'ops.json')))
check('адмін за ніком (без ліцензії) — точний нік і UUID', any(x['name'] == 'NoLicense_Admin' and x['uuid'] == mc.offline_uuid('NoLicense_Admin') for x in ops), str(ops))
check('адмін у черзі до входу', 'NoLicense_Admin' in (mc.state().get('pending_ops') or []))
mc.set_admin('NoLicense_Admin', False)
check('адміна знято', not any(x['name'] == 'NoLicense_Admin' for x in json.load(open(os.path.join(mc.SRV, 'ops.json')))))
mc.set_whitelist(False)
check('білий список вимкнено', mc.props_read().get('white-list') == 'false')
time.sleep(2)
text = open(latest, errors='replace').read()
bad = [l for l in text.splitlines() if re.search(r'(ERROR|FATAL)', l) and not re.search(r'Ambiguity between arguments', l)]
for l in bad[:30]:
    print('   журнал:', l)
check('журнал без помилок після перемикання', not bad, '%d рядків' % len(bad))
try:
    mc.rcon('stop', timeout=10)
except Exception:
    pass
p.wait(120)
msg, moved = mc.set_offline(False)
check('назад на ліцензію: UUID повернуто', json.load(open(os.path.join(mc.SRV, 'whitelist.json')))[0]['uuid'] in (fake, mc.offline_uuid('NoLicense_Guy')) and
      any(x['uuid'] == fake for x in json.load(open(os.path.join(mc.SRV, 'whitelist.json')))))
check('моди пароля прибрано', not mc.state().get('auth_mods'))

# ── нова версія з перегенерацією: лишити ділянку, решту стерти, сервер генерує заново ──
def has_chunk(cx, cz):
    f = os.path.join(mc.overworld(), 'region', 'r.%d.%d.mca' % (cx >> 5, cz >> 5))
    if not os.path.exists(f):
        return False
    h = open(f, 'rb').read(4096)
    i = (cx & 31) + (cz & 31) * 32
    return h[i * 4:i * 4 + 4] != b'\0\0\0\0'


def gen_until(chunks, limit=300):
    """Chunky довкола 4000,4000 і чекаємо, поки потрібні чанки справді ляжуть у файли."""
    mc.pregen({'what': 'start', 'radius': 256, 'x': 4000, 'z': 4000, 'border': False, 'auto': True})
    t0 = time.time()
    while time.time() - t0 < limit:
        time.sleep(5)
        mc.rcon('save-all flush', timeout=60)
        if all(has_chunk(*c) for c in chunks):
            return True
    print('chunky:', mc.rcon('chunky progress', timeout=20)[0][:300])
    return False


mc.props_write({'online-mode': 'true'})
probe = [(260, 260), (252, 251), (248, 248), (251, 251), (240, 240)]
p, text = boot(st['jar'])
check('перед стиранням: світ довкола 4000,4000 згенеровано', gen_until(probe))
try:
    mc.rcon('stop', timeout=10)
except Exception:
    pass
p.wait(120)
chk = mc.upgrade_check({'version': st['version'], 'x1': 3968, 'z1': 3968, 'x2': 4031, 'z2': 4031})
print('перевірка оновлення:', chk)
check('перевірка оновлення: моди під цю версію є', not chk['missing'] and chk['fabric'], str(chk['missing']))
check('перевірка оновлення: показує 16 чанків ділянки і нічого не стирає', chk['trim']['keep'] == 16 and chk['trim']['drop'] > 0
      and has_chunk(260, 260), str(chk['trim']))
res = mc.trim_world(3968, 3968, 4031, 4031)
print('стерто:', res)
check('стирання: лишилась лише ділянка 4×4 чанки', res['keep'] == 16 and has_chunk(248, 248) and has_chunk(251, 251)
      and not has_chunk(252, 251) and not has_chunk(260, 260) and not has_chunk(240, 240), str(res))
p, text = boot(st['jar'])
check('стерті чанки згенеровано заново', gen_until(probe))
check('ділянка лишилась', mc.trim_world(3968, 3968, 4031, 4031, apply=False)['keep'] == 16)
text = open(latest, errors='replace').read()
bad = [l for l in text.splitlines() if re.search(r'(ERROR|FATAL)|[Cc]orrupt|Couldn.t load chunk|Failed to read chunk', l)
       and not re.search(r'Ambiguity between arguments', l)]
for l in bad[:30]:
    print('   журнал:', l)
check('журнал без помилок після стирання чанків', not bad, '%d рядків' % len(bad))
try:
    mc.rcon('stop', timeout=10)
except Exception:
    pass
p.wait(120)
print('\nПІДСУМОК:', 'усе добре' if not FAILS else 'не пройшло: ' + ', '.join(FAILS))
sys.exit(1 if FAILS else 0)
