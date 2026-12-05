"""CI: інсталятор на чистій «.minecraft» — версія Fabric, моди, паки, options.txt, повторний запуск, видалення."""
import json, os, sys
dot, out = sys.argv[1], json.loads(sys.argv[2]) if len(sys.argv) > 2 else None
v = json.load(open(os.path.join(dot, 'hata', 'installed.json'), encoding='utf-8'))
print(json.dumps(v, ensure_ascii=False, indent=1))
vj = json.load(open(os.path.join(dot, 'versions', v['version'], v['version'] + '.json'), encoding='utf-8'))
assert any(str(a).startswith('-Dfabric.addMods=') for a in vj['arguments']['jvm']), 'немає addMods'
assert vj['inheritsFrom'] == v['minecraft']
mods = os.listdir(os.path.join(dot, 'hata', 'mods'))
assert any(m.lower().startswith('sodium') for m in mods), mods
assert any(m.lower().startswith('iris') for m in mods), mods
assert any('xaero' in m.lower() for m in mods), ('мінімапа', mods)
assert v.get('resourcepacks'), 'немає ресурспаків'
opts = open(os.path.join(dot, 'options.txt'), encoding='utf-8').read()
assert 'file/Hata - ' in opts, opts
lp = json.load(open(os.path.join(dot, 'launcher_profiles.json'), encoding='utf-8'))
assert lp['profiles']['hata']['lastVersionId'] == v['version']
# Iris вимагає конкретний Sodium — перевіряємо, що стоїть саме він (інакше Fabric: «Incompatible mods found»)
import urllib.request
def gj(u):
    return json.loads(urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'hata-ci'}), timeout=30).read())
iris = [m for m in mods if m.lower().startswith('iris')][0]
for ver in gj('https://api.modrinth.com/v2/project/iris/version?game_versions=%5B%22' + v['minecraft'] + '%22%5D&loaders=%5B%22fabric%22%5D'):
    if any(f['filename'] == iris for f in ver['files']):
        for d in ver['dependencies']:
            if d.get('version_id') and d.get('dependency_type') == 'required':
                need = [f['filename'] for f in gj('https://api.modrinth.com/v2/version/' + d['version_id'])['files']]
                assert any(n in mods for n in need), ('потрібна', need, 'є', mods)
                print('закріплена залежність Iris на місці:', need)
print('OK')
