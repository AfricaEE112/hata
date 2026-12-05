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
assert v.get('resourcepacks'), 'немає ресурспаків'
opts = open(os.path.join(dot, 'options.txt'), encoding='utf-8').read()
assert 'file/Hata - ' in opts, opts
lp = json.load(open(os.path.join(dot, 'launcher_profiles.json'), encoding='utf-8'))
assert lp['profiles']['hata']['lastVersionId'] == v['version']
print('OK')
