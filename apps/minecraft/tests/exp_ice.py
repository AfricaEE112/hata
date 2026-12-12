import glob, json, os, re, shutil, subprocess, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import mc
st = mc.prepare('26.4', winter=False)
java, jar = st['java'], os.path.join(mc.SRV, 'server.jar')
work = os.path.join(mc.ROOT, 'gen2'); os.makedirs(work, exist_ok=True)
subprocess.run([java, '-DbundlerMainClass=net.minecraft.data.Main', '-jar', jar, '--reports', '--output', 'out'], cwd=work, capture_output=True)
rep = json.load(open(os.path.join(work, 'out', 'reports', 'biome_parameters', 'minecraft', 'overworld.json')))
bs = rep['biomes'] if isinstance(rep, dict) else rep
ICE = {'temperature': [-1.0, -0.45], 'continentalness': [-1.05, 0.79], 'weirdness': [-0.84, 1.1]}
for e in bs:
    if e['biome'] == 'minecraft:ice_caves':
        e['parameters'].update(ICE)
dim = {'type': 'minecraft:overworld', 'generator': {'type': 'minecraft:noise', 'settings': 'minecraft:overworld',
       'biome_source': {'type': 'minecraft:multi_noise', 'biomes': bs}}}
pk = os.path.join(mc.ROOT, 'hata_ice')
os.makedirs(os.path.join(pk, 'data', 'minecraft', 'dimension'))
json.dump(dim, open(os.path.join(pk, 'data', 'minecraft', 'dimension', 'overworld.json'), 'w'))
open(os.path.join(pk, 'pack.mcmeta'), 'w').write(mc.mcmeta('ice', st['fmt']))
mc.props_write({'level-seed': '12345', 'white-list': 'false'})
latest = os.path.join(mc.SRV, 'logs', 'latest.log')
def boot():
    if os.path.exists(latest): os.remove(latest)
    p = subprocess.Popen([java, '-Xmx2G', '-jar', st['jar'], 'nogui'], cwd=mc.SRV, stdout=open(os.path.join(mc.ROOT,'c.log'),'w'), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    for _ in range(300):
        if os.path.exists(latest) and 'Done (' in open(latest, errors='replace').read(): break
        if p.poll() is not None: break
        time.sleep(2)
    time.sleep(3); return p
def stop(p):
    try: mc.rcon('stop', timeout=10)
    except Exception: pass
    p.wait(120)
def survey(tag):
    ds = []
    for x in range(-6000, 6001, 2000):
        for z in range(-6000, 6001, 2000):
            o = mc.rcon('execute positioned %d -20 %d run locate biome minecraft:ice_caves' % (x, z), timeout=120)[0]
            m = re.search(r'\(([\d,]+) blocks away\)', o)
            ds.append(int(m.group(1).replace(',', '')) if m else 99999)
    ds.sort()
    print('SURVEY', tag, 'median', ds[len(ds)//2], 'within1000', sum(d < 1000 for d in ds), '/', len(ds), 'within300', sum(d < 300 for d in ds), flush=True)
    sn = mc.rcon('execute positioned 0 -20 0 run locate biome minecraft:snowy_plains', timeout=60)[0]
    print('  snowy', sn[:120])
p = boot(); survey('vanilla'); stop(p)
shutil.copytree(pk, os.path.join(mc.PACKS, 'hata_ice'))
p = boot()
print('packs', mc.rcon('datapack list enabled')[0][:400])
survey('pack-existing-world'); stop(p)
txt = open(latest, errors='replace').read()
print('ERR', [l for l in txt.splitlines() if re.search('ERROR|WARN.*(dimension|biome|datapack)', l)][:15])
