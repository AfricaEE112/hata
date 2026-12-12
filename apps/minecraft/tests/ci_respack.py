"""CI: ресурспак Хати (apps/minecraft/resourcepack) проти справжнього клієнта цієї версії: формат пакета, текстури для
кожної картини й платівки потрібного розміру (анімації — ціле число кадрів), моделі з батьком, що є в грі, звуки — моно
vorbis і є в sounds.json. І що hata.zip у репозиторії — саме зібрана тека pack/ (не забули перезібрати)."""
import io, json, os, sys, urllib.request, zipfile
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
MC = os.path.dirname(HERE)
sys.path.insert(0, MC)
import mc  # noqa: E402

FAILS = []


def check(name, ok, info=''):
    print(('OK   ' if ok else 'FAIL ') + name + (' — ' + str(info) if info else ''), flush=True)
    if not ok:
        FAILS.append(name)


ver = os.environ.get('HATA_MC_VERSION') or mc.pack().get('minecraft')
rel = mc.releases(40)
vj = mc.get_json(rel['_urls'][ver])
cz = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(vj['downloads']['client']['url']).read()))
cv = json.loads(cz.read('version.json'))['pack_version']
names = set(cz.namelist())
z = zipfile.ZipFile(os.path.join(MC, 'resourcepack', 'hata.zip'))
zn = set(z.namelist())
pack = os.path.join(MC, 'resourcepack', 'pack')
on_disk = {os.path.relpath(os.path.join(r, f), pack).replace(os.sep, '/') for r, _, fs in os.walk(pack) for f in fs}
check('hata.zip = тека pack/ (перезібрано)', zn == on_disk and all(z.read(n) == open(os.path.join(pack, n), 'rb').read() for n in zn),
      sorted(zn ^ on_disk)[:5])
meta = json.loads(z.read('pack.mcmeta'))['pack']
check('формат ресурспака підходить до %s (%s)' % (ver, cv['resource_major']),
      meta['min_format'][0] <= cv['resource_major'] <= meta['max_format'][0], meta)
check('атлас картин бере теку painting', 'assets/minecraft/atlases/paintings.json' in names and
      '"painting"' in cz.read('assets/minecraft/atlases/paintings.json').decode())
check('батьківська модель платівки є в грі', 'assets/minecraft/models/item/template_music_disc.json' in names)

dp = os.path.join(MC, 'datapack', 'hata_decor', 'data', 'hata')
for fn in sorted(os.listdir(os.path.join(dp, 'painting_variant'))):
    v = json.load(open(os.path.join(dp, 'painting_variant', fn)))
    ns, k = v['asset_id'].split(':')
    t = 'assets/%s/textures/painting/%s.png' % (ns, k)
    if t not in zn:
        check('текстура картини ' + k, False, t)
        continue
    im = Image.open(io.BytesIO(z.read(t)))
    fh = v['height'] * 16
    anim = t + '.mcmeta' in zn
    ok = im.width == v['width'] * 16 and (im.height == fh or anim and im.height % fh == 0)
    check('картина %s %d×%d%s' % (k, v['width'], v['height'], ' (%d кадрів)' % (im.height // fh) if anim else ''), ok, im.size)

sounds = json.loads(z.read('assets/hata/sounds.json'))
for fn in sorted(os.listdir(os.path.join(dp, 'jukebox_song'))):
    s = json.load(open(os.path.join(dp, 'jukebox_song', fn)))
    sid = s['sound_event']['sound_id'].split(':')[1]
    e = sounds.get(sid)
    ogg = 'assets/hata/sounds/%s.ogg' % e['sounds'][0]['name'].split(':')[1] if e else None
    data = z.read(ogg) if ogg in zn else b''
    i = data.find(b'\x01vorbis')
    ch = data[i + 11] if i >= 0 else 0
    check('пісня %s: звук є, моно vorbis, %s с' % (sid, s['length_in_seconds']), bool(data) and ch == 1 and e['sounds'][0].get('stream'), ch)
for fn in sorted(os.listdir(os.path.join(dp, 'recipe'))):
    r = json.load(open(os.path.join(dp, 'recipe', fn)))
    model = (r['result'].get('components') or {}).get('minecraft:item_model')
    if not model:
        continue
    ns, k = model.split(':')
    it = json.loads(z.read('assets/%s/items/%s.json' % (ns, k)))
    mm = it['model']['model'].split(':')
    m = json.loads(z.read('assets/%s/models/%s.json' % (mm[0], mm[1])))
    tx = m['textures']['layer0'].split(':')
    tp = 'assets/%s/textures/%s.png' % (tx[0], tx[1])
    im = Image.open(io.BytesIO(z.read(tp)))
    anim = tp + '.mcmeta' in zn
    check('предмет %s: модель → текстура 16×16%s' % (k, ' (анімація)' if anim else ''),
          im.mode == 'RGBA' and im.width == 16 and (im.height == 16 or anim and im.height % 16 == 0), im.size)
van = json.loads(cz.read('data/minecraft/advancement/story/root.json'))['display'].get('background', '')
check('тло досягнень задано так само, як у грі (%s)' % van, van.startswith('minecraft:gui/') or van.startswith('minecraft:block/'))
ours = json.load(open(os.path.join(MC, 'datapack', 'hata_ny', 'data', 'hata', 'advancement', 'ny', 'root.json')))['display']['background']
ns, path = ours.split(':')
check('тло досягнень є в ресурспаку', 'assets/%s/textures/%s.png' % (ns, path) in zn, ours)
print('\nПІДСУМОК:', 'усе добре' if not FAILS else 'не пройшло: ' + ', '.join(FAILS))
sys.exit(1 if FAILS else 0)
