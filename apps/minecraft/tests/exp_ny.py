import glob, json, os, re, shutil, subprocess, sys, time, zipfile, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import mc
# ── формати клієнта 26.4 ──
rel = mc.releases(40); vj = mc.get_json(rel['_urls']['26.4'])
urllib.request.urlretrieve(vj['downloads']['client']['url'], '/tmp/client.jar')
z = zipfile.ZipFile('/tmp/client.jar')
names = z.namelist()
print('VERSIONJSON', z.read('version.json').decode()[:600])
for n in names:
    if re.search(r'(items/music_disc_cat\.json|models/item/music_disc_cat\.json|atlases/paintings\.json|textures/painting/kebab\.png\.mcmeta|items/painting\.json|equipment/|lang/uk_ua\.json$)', n) and 'equipment' not in n:
        d = z.read(n)
        print('FILE', n, len(d)); print(d.decode(errors='replace')[:700] if not n.endswith('uk_ua.json') else '')
print('ATLASES', [n for n in names if 'atlases/' in n][:40])
print('PAINTTEX', [n for n in names if 'textures/painting/' in n][:8], sum('textures/painting/' in n for n in names))
print('ANIM_ANY', [n for n in names if n.endswith('.png.mcmeta')][:5])
lang = json.loads(z.read('assets/minecraft/lang/uk_ua.json')) if 'assets/minecraft/lang/uk_ua.json' in names else {}
print('LANGLVL', {k: v for k, v in lang.items() if k.startswith('enchantment.level.')})
s = json.loads(z.read('assets/minecraft/sounds.json')) if 'assets/minecraft/sounds.json' in names else None
print('SOUNDS', 'music_disc.cat' in (s or {}), json.dumps((s or {}).get('music_disc.cat'))[:300])
print('PAINTINGJSON', [n for n in names if 'painting' in n and n.endswith('.json')][:10])
# ── дані сервера 26.4 ──
st = mc.prepare('26.4', winter=False)
java, jar = st['java'], os.path.join(mc.SRV, 'server.jar')
work = '/tmp/gen'; os.makedirs(work, exist_ok=True)
subprocess.run([java, '-DbundlerMainClass=net.minecraft.data.Main', '-jar', jar, '--server', '--output', 'out'], cwd=work, capture_output=True)
for pat in ('painting_variant/kebab.json', 'jukebox_song/cat.json', 'tags/painting_variant/placeable.json', 'recipe/painting.json', 'recipe/jukebox.json', 'enchantment/sharpness.json', 'enchantment/protection.json'):
    for f in glob.glob(work + '/out/**/' + pat, recursive=True):
        print('DATA', pat); print(open(f).read()[:900])
print('SONGS', sorted(os.path.basename(f) for f in glob.glob(work + '/out/**/jukebox_song/*.json', recursive=True)))
# ── BeyondEnchant ──
vs = mc.get_json('https://api.modrinth.com/v2/project/beyondenchant/version')
dp = [v for v in vs if 'datapack' in v.get('loaders', [])]
print('BE versions', [(v['version_number'], v['game_versions'][-3:]) for v in dp[:4]])
f = mc.mod_file(dp[0])
os.makedirs(mc.PACKS, exist_ok=True)
mc.download(f['url'], os.path.join(mc.PACKS, 'beyondenchant.zip'))
bz = zipfile.ZipFile(os.path.join(mc.PACKS, 'beyondenchant.zip'))
print('BE mcmeta', bz.read('pack.mcmeta').decode()[:400])
en = [n for n in bz.namelist() if '/enchantment/' in n and n.endswith('.json')]
print('BE files', len(en), [n for n in bz.namelist() if n.endswith('.mcfunction')][:5])
for n in en:
    if n.endswith('sharpness.json') or n.endswith('protection.json'):
        print('BE', n, bz.read(n).decode()[:500])
mc.props_write({'level-seed': '1', 'white-list': 'false'})
latest = os.path.join(mc.SRV, 'logs', 'latest.log')
p = subprocess.Popen([java, '-Xmx2G', '-jar', st['jar'], 'nogui'], cwd=mc.SRV, stdout=open('/tmp/c.log', 'w'), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
for _ in range(300):
    if os.path.exists(latest) and 'Done (' in open(latest, errors='replace').read(): break
    if p.poll() is not None: break
    time.sleep(2)
time.sleep(3)
print('PACKS', mc.rcon('datapack list')[0][:600])
print('SUMMON', mc.rcon('summon minecraft:armor_stand 0 100 0 {Tags:["t"],NoGravity:1b}')[0])
print('ITEM', mc.rcon('item replace entity @e[tag=t,limit=1] weapon.mainhand with minecraft:diamond_sword')[0])
print('ENCH10', mc.rcon('enchant @e[tag=t,limit=1] minecraft:sharpness 10')[0])
print('ENCH11', mc.rcon('enchant @e[tag=t,limit=1] minecraft:sharpness 11')[0])
print('PROT', mc.rcon('item replace entity @e[tag=t,limit=1] armor.chest with minecraft:diamond_chestplate')[0], mc.rcon('enchant @e[tag=t,limit=1] minecraft:protection 10')[0])
try: mc.rcon('stop', timeout=10)
except Exception: pass
p.wait(120)
txt = open(latest, errors='replace').read()
print('ERR', [l[:300] for l in txt.splitlines() if re.search('ERROR|WARN', l)][:25])
