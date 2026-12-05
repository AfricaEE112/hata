"""CI: справжній сервер Minecraft з наборами даних Хати. Без root і systemd (HATA_MC_NOSYS=1).
Ставить останню версію (Fabric+моди, якщо є), збирає «зимовий світ», запускає сервер і через RCON перевіряє
ялинку, Миколая, подарунки, феєрверк, нічний відлік. Падає, якщо в журналі є помилки наших наборів даних."""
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


st = mc.prepare(winter=True)
print('версія', st['version'], 'java', st['java_major'], 'моди', st['mods'], 'біомів зимових', st.get('winter_biomes'))
check('зимовий світ зібрано', (st.get('winter_biomes') or 0) > 20, str(st.get('winter_biomes')))
mc.props_write({'level-seed': '12345', 'white-list': 'false'})

log = open(os.path.join(mc.ROOT, 'console.log'), 'w')
p = subprocess.Popen([st['java'], '-Xms1G', '-Xmx2G', '-jar', st['jar'], 'nogui'], cwd=mc.SRV, stdout=log,
                     stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
latest = os.path.join(mc.SRV, 'logs', 'latest.log')
t0 = time.time()
while time.time() - t0 < 900:
    if p.poll() is not None:
        break
    if os.path.exists(latest) and 'Done (' in open(latest, errors='replace').read():
        break
    time.sleep(2)
text = open(latest, errors='replace').read() if os.path.exists(latest) else ''
check('сервер стартував', 'Done (' in text, '%.0f с' % (time.time() - t0))
if 'Done (' not in text:
    print(open(os.path.join(mc.ROOT, 'console.log'), errors='replace').read()[-5000:])
    sys.exit(1)
time.sleep(3)


def r(c):
    out = mc.rcon(c, timeout=60)[0]
    print('  >', c[:90], '\n   ', out[:300].replace('\n', ' '))
    return out


en = r('datapack list enabled')
check('hata_ny увімкнено', 'file/hata_ny' in en)
check('hata_winter увімкнено', 'file/hata_winter' in en)
check('Fabric/моди', not st['mods'] or 'fabric' in text.lower(), ', '.join(st['mods']) or 'ваніль')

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
    if line.startswith('summon'):
        r('execute positioned 8 100 8 run ' + line.strip())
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
check('Миколай не зникає', 'passed' in r('execute if entity @e[type=minecraft:wandering_trader,tag=hata.santa,nbt={DespawnDelay:0}]').lower())
r('execute positioned 8 100 8 run function hata:santa')
time.sleep(1)
cnt = r('execute if entity @e[type=minecraft:wandering_trader,tag=hata.santa]')
check('Миколай один', re.search(r'count:?\s*1\b', cnt) is not None or cnt.strip().endswith('1'), cnt)

r('execute positioned 0 120 0 run function hata:fireworks')
time.sleep(0.5)
fw = r('execute if entity @e[type=minecraft:firework_rocket]')
check('феєрверк: 6 ракет', re.search(r'\b6\b', fw) is not None, fw)
lo = r('loot spawn 0 101 -5 loot hata:gift')
check('подарунок: лут', 'Dropped' in lo or 'dropped' in lo.lower(), lo)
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

name = None
try:
    name = mc.backup_now()
except Exception as e:
    print(e)
check('копія світу', bool(name) and os.path.getsize(os.path.join(mc.BK, name)) > 10000, str(name))

r('save-all flush')
try:
    mc.rcon('stop', timeout=10)
except Exception:
    pass
p.wait(120)
check('сервер зупинився', p.returncode is not None)
print('\nПІДСУМОК:', 'усе добре' if not FAILS else 'не пройшло: ' + ', '.join(FAILS))
sys.exit(1 if FAILS else 0)
