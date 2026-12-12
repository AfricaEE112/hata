"""Збирає новорічний вміст Хати з art.py і music.py:
  • набір даних apps/minecraft/datapack/hata_decor — картини, платівки, рецепти (завжди ввімкнений: інакше після свят
    гра забула б повішені картини й платівки в скринях — і вони б зникли);
  • тег hata_ny: випадкові картини на свята — лише новорічні (вимикається разом з новорічним);
  • ресурспак apps/minecraft/resourcepack/hata.zip — текстури й музика; сервер пропонує його гравцям сам.
python3 build.py  (потрібні Pillow, numpy, ffmpeg з libvorbis)"""
import hashlib
import json
import os
import shutil
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import art    # noqa: E402
import music  # noqa: E402

MC = os.path.dirname(HERE)
DECOR = os.path.join(MC, 'datapack', 'hata_decor')
NY = os.path.join(MC, 'datapack', 'hata_ny')
PACK = os.path.join(HERE, 'pack')
ZIP = os.path.join(HERE, 'hata.zip')
RES_FORMAT = (104, 0)          # 26.4 (version.json → pack_version.resource_major); max — із запасом на майбутні версії


def jw(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def disc_item(k):
    title = art.DISCS[k][0]
    return {'id': 'minecraft:music_disc_cat', 'count': 1, 'components': {
        'minecraft:jukebox_playable': 'hata:' + k,
        'minecraft:item_model': 'hata:disc_' + k,
        'minecraft:item_name': {'text': 'Новорічна платівка'},
        'minecraft:rarity': 'rare'}}


def painting_item(k):
    return {'id': 'minecraft:painting', 'count': 1, 'components': {'minecraft:painting/variant': 'hata:' + k}}


def main():
    for d in (DECOR, PACK):
        shutil.rmtree(d, ignore_errors=True)
    tex = os.path.join(PACK, 'assets', 'hata', 'textures')
    os.makedirs(os.path.join(tex, 'painting'))
    os.makedirs(os.path.join(tex, 'item'))

    # картини
    for k, (fn, w, h, title, extra) in art.PAINTINGS.items():
        fn().save(os.path.join(tex, 'painting'), k, frametime=8)
        jw(os.path.join(DECOR, 'data', 'hata', 'painting_variant', k + '.json'), {
            'asset_id': 'hata:' + k, 'width': w, 'height': h,
            'title': {'text': title, 'color': 'yellow'}, 'author': {'text': 'Хата', 'color': 'gray'}})
        jw(os.path.join(DECOR, 'data', 'hata', 'recipe', 'painting_' + k + '.json'), {
            'type': 'minecraft:crafting_shapeless', 'category': 'misc', 'group': 'hata_painting',
            'ingredients': ['minecraft:painting'] + extra, 'result': painting_item(k)})
    # усі наші — у власному тезі (подарунки, Миколай), а на свята — замість звичайних при випадковому розвішуванні
    jw(os.path.join(DECOR, 'data', 'hata', 'tags', 'painting_variant', 'new_year.json'),
       {'values': ['hata:' + k for k in art.PAINTINGS]})
    jw(os.path.join(NY, 'data', 'minecraft', 'tags', 'painting_variant', 'placeable.json'),
       {'replace': True, 'values': ['#hata:new_year']})

    # платівки
    snd = os.path.join(PACK, 'assets', 'hata', 'sounds', 'records')
    os.makedirs(snd)
    sounds = {}
    for k, (desc, label, accent, extra) in art.DISCS.items():
        secs = music.SONGS[k]().save(os.path.join(snd, k + '.ogg'))
        sounds['music_disc.' + k] = {'sounds': [{'name': 'hata:records/' + k, 'stream': True}]}
        art.disc(label, accent).save(os.path.join(tex, 'item', 'disc_' + k + '.png'))
        jw(os.path.join(PACK, 'assets', 'hata', 'items', 'disc_' + k + '.json'),
           {'model': {'type': 'minecraft:model', 'model': 'hata:item/disc_' + k}})
        jw(os.path.join(PACK, 'assets', 'hata', 'models', 'item', 'disc_' + k + '.json'),
           {'parent': 'minecraft:item/template_music_disc', 'textures': {'layer0': 'hata:item/disc_' + k}})
        jw(os.path.join(DECOR, 'data', 'hata', 'jukebox_song', k + '.json'), {
            'comparator_output': 1 + list(art.DISCS).index(k), 'description': {'text': desc},
            'length_in_seconds': round(secs, 1), 'sound_event': {'sound_id': 'hata:music_disc.' + k}})
        jw(os.path.join(DECOR, 'data', 'hata', 'recipe', 'disc_' + k + '.json'), {
            'type': 'minecraft:crafting_shapeless', 'category': 'misc', 'group': 'hata_disc',
            'ingredients': ['minecraft:note_block', extra], 'result': disc_item(k)})
        print(k, '%.1f с' % secs)
    jw(os.path.join(PACK, 'assets', 'hata', 'sounds.json'), sounds)
    jw(os.path.join(DECOR, 'data', 'hata', 'loot_table', 'disc.json'), {'type': 'minecraft:command', 'pools': [{'rolls': 1, 'entries': [
        {'type': 'minecraft:item', 'name': 'minecraft:music_disc_cat', 'functions': [
            {'function': 'minecraft:set_components', 'components': disc_item(k)['components']}]} for k in art.DISCS]}]})
    jw(os.path.join(DECOR, 'data', 'hata', 'loot_table', 'painting.json'), {'type': 'minecraft:command', 'pools': [{'rolls': 1, 'entries': [
        {'type': 'minecraft:item', 'name': 'minecraft:painting', 'functions': [
            {'function': 'minecraft:set_components', 'components': painting_item(k)['components']}]} for k in art.PAINTINGS]}]})

    jw(os.path.join(PACK, 'pack.mcmeta'), {'pack': {
        'description': 'Хата ❄ — новорічні картини й платівки',
        'min_format': list(RES_FORMAT), 'max_format': [RES_FORMAT[0] + 100, 0]}})
    # однаковий zip з однакового вмісту: фіксовані дати й порядок
    with zipfile.ZipFile(ZIP, 'w', zipfile.ZIP_DEFLATED) as z:
        for root, _, files in sorted(os.walk(PACK)):
            for fn in sorted(files):
                p = os.path.join(root, fn)
                zi = zipfile.ZipInfo(os.path.relpath(p, PACK).replace(os.sep, '/'), (2026, 12, 24, 0, 0, 0))
                zi.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(zi, open(p, 'rb').read())
    print('hata.zip', os.path.getsize(ZIP) // 1024, 'КБ, sha1', hashlib.sha1(open(ZIP, 'rb').read()).hexdigest())


if __name__ == '__main__':
    main()
