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


def food_item(k):
    name, base, fn, nut, sat, secs, anim, effects, extra = art.FOODS[k]
    return {'id': base, 'count': 1, 'components': {
        'minecraft:item_name': {'text': name}, 'minecraft:item_model': 'hata:' + k, 'minecraft:max_stack_size': 16,
        'minecraft:food': {'nutrition': nut, 'saturation': sat},
        'minecraft:consumable': {'consume_seconds': secs, 'animation': anim,
                                 'sound': 'minecraft:entity.generic.' + ('drink' if anim == 'drink' else 'eat'),
                                 'has_consume_particles': anim == 'eat', 'on_consume_effects': effects},
        'minecraft:custom_data': {'hata': k}}}


def sparkler_item():
    """Бенгальський вогник: «запалюєш» (тримаєш 2 с) — тріщить, а ти світишся хвилину."""
    return {'id': 'minecraft:stick', 'count': 1, 'components': {
        'minecraft:item_name': {'text': 'Бенгальський вогник'}, 'minecraft:item_model': 'hata:sparkler',
        'minecraft:max_stack_size': 16,
        'minecraft:consumable': {'consume_seconds': 2.0, 'animation': 'toot_horn', 'sound': 'minecraft:entity.firework_rocket.twinkle',
                                 'has_consume_particles': False, 'on_consume_effects': [
                                     {'type': 'minecraft:apply_effects', 'effects': [{'id': 'minecraft:glowing', 'duration': 1200, 'amplifier': 0}]},
                                     {'type': 'minecraft:play_sound', 'sound': 'minecraft:entity.firework_rocket.twinkle_far'}]},
        'minecraft:custom_data': {'hata': 'sparkler'}}}


def gift_box_item():
    return {'id': 'minecraft:bundle', 'count': 1, 'components': {
        'minecraft:item_name': {'text': 'Подарункова коробка'}, 'minecraft:item_model': 'hata:gift_box',
        'minecraft:custom_data': {'hata': 'gift_box'}}}


COSTUME = {'chest': ('minecraft:leather_chestplate', 'Шуба Миколая', 13369344), 'legs': ('minecraft:leather_leggings', 'Шаровари Миколая', 13369344),
           'feet': ('minecraft:leather_boots', 'Валянки', 8421504)}


def costume(k):
    base, name, col = COSTUME[k]
    return {'id': base, 'count': 1, 'components': {'minecraft:item_name': {'text': name}, 'minecraft:dyed_color': col,
                                                   'minecraft:custom_data': {'hata': 'santa_' + k}}}


def grinch_hat():
    return {'id': 'minecraft:leather_helmet', 'count': 1, 'components': {
        'minecraft:item_name': {'text': 'Шапка Грінча'}, 'minecraft:dyed_color': 3381555, 'minecraft:rarity': 'epic',
        'minecraft:custom_data': {'hata': 'grinch_hat'}}}


def item_tex(k, im):
    im.save(os.path.join(PACK, 'assets', 'hata', 'textures', 'item', k + '.png'))
    jw(os.path.join(PACK, 'assets', 'hata', 'items', k + '.json'), {'model': {'type': 'minecraft:model', 'model': 'hata:item/' + k}})
    jw(os.path.join(PACK, 'assets', 'hata', 'models', 'item', k + '.json'),
       {'parent': 'minecraft:item/generated', 'textures': {'layer0': 'hata:item/' + k}})


def has(item):
    """Критерій «є в інвентарі» для предмета з нашими компонентами."""
    c = item['components']
    pred = {'items': item['id'], 'components': {k: v for k, v in c.items() if k in (
        'minecraft:custom_data', 'minecraft:jukebox_playable', 'minecraft:painting/variant')}}
    return {'trigger': 'minecraft:inventory_changed', 'conditions': {'items': [pred]}}


def ate(k):
    return {'trigger': 'minecraft:consume_item', 'conditions': {'item': {'items': art.FOODS[k][1],
                                                                          'components': {'minecraft:custom_data': {'hata': k}}}}}


def advancements():
    """Вкладка досягнень «Новий рік на Хаті» (у новорічному наборі: вимкнеш після свят — вкладка зникне, а прогрес лишиться)."""
    base = os.path.join(NY, 'data', 'hata', 'advancement', 'ny')
    shutil.rmtree(base, ignore_errors=True)
    box = gift_box_item()

    def adv(k, parent, icon, title, desc, criteria, frame='task', req=None, hidden=False):
        a = {'display': {'icon': {'id': icon['id'], 'components': {x: y for x, y in icon.get('components', {}).items()
                                                                   if x in ('minecraft:item_model', 'minecraft:painting/variant')}},
                         'title': {'text': title}, 'description': {'text': desc}, 'frame': frame,
                         'show_toast': True, 'announce_to_chat': k != 'root', 'hidden': hidden},
             'criteria': criteria}
        if parent:
            a['parent'] = 'hata:ny/' + parent
        else:
            a['display']['background'] = 'hata:gui/advancements/backgrounds/snow'
            a['display']['show_toast'] = False
        if req:
            a['requirements'] = req
        jw(os.path.join(base, k + '.json'), a)

    manual = {'m': {'trigger': 'minecraft:impossible'}}           # видає Хата/функція командою advancement grant
    adv('root', None, box, 'Новий рік на Хаті', 'Свято, сніг і подарунки', {'t': {'trigger': 'minecraft:tick'}})
    adv('gift', 'root', box, 'Під ялинкою', 'Забери щоденний подарунок: /trigger podarunok', manual)
    adv('garland', 'root', painting_item('garland_long'), 'Хай світить!', 'Скрафти гірлянду з картини',
        {k: has(painting_item(k)) for k in ('garland_small', 'garland', 'garland_long')},
        req=[['garland_small', 'garland', 'garland_long']])
    adv('gallery', 'garland', painting_item('tree'), 'Новорічна галерея',
        'Збери гірлянду, ялинку, вінок, «З Новим роком!», сніговика й Миколая',
        {k: has(painting_item(k)) for k in ('garland_long', 'tree', 'wreath', 'happy_new_year', 'snowman', 'mykolai')}, frame='goal')
    adv('shchedryk', 'root', disc_item('shchedryk'), 'Щедрик-щедрик', 'Постав «Щедрика» в програвач',
        {'p': {'trigger': 'minecraft:item_used_on_block', 'conditions': {'location': {'type': 'minecraft:all_of', 'terms': [   # 26.4: «type», не «condition»
            {'type': 'minecraft:location_check', 'predicate': {'block': {'blocks': 'minecraft:jukebox'}}},
            {'type': 'minecraft:match_tool', 'predicate': {'items': 'minecraft:music_disc_cat',
                                                            'components': {'minecraft:jukebox_playable': 'hata:shchedryk'}}}]}}}})
    adv('dj', 'shchedryk', disc_item('jingle_bells'), 'Новорічний діджей', 'Збери всі чотири новорічні платівки',
        {k: has(disc_item(k)) for k in art.DISCS}, frame='goal')
    adv('kutia', 'root', food_item('kutia'), 'Святвечір', 'Скуштуй кутю', {'e': ate('kutia')})
    adv('feast', 'kutia', food_item('olivie'), 'Святковий стіл', "Скуштуй кутю, олів'є, мандаринку, узвар і какао",
        {k: ate(k) for k in art.FOODS}, frame='goal')
    adv('cocoa', 'kutia', food_item('cocoa'), 'Зігрівся', 'Випий гаряче какао — воно знімає замерзання', {'e': ate('cocoa')})
    adv('box', 'gift', box, 'Від щирого серця', 'Зроби подарункову коробку для друга',
        {'c': {'trigger': 'minecraft:recipe_crafted', 'conditions': {'recipes': 'hata:gift_box'}}})
    adv('santa', 'gift', costume('chest'), 'Вбрався Миколаєм', 'Купи в Миколая шубу, шаровари й валянки',
        {k: has(costume(k)) for k in COSTUME}, frame='goal')
    adv('grinch', 'root', grinch_hat(), 'Хто вкрав Різдво?', 'Перемож Грінча і забери його шапку',
        {'k': has(grinch_hat())}, frame='challenge')
    adv('sparkler', 'root', sparkler_item(), 'Бенгальський вогник', 'Запали бенгальський вогник (скрафти: паличка + порох + світлопил)',
        {'e': {'trigger': 'minecraft:consume_item', 'conditions': {'item': {'items': 'minecraft:stick',
                                                                            'components': {'minecraft:custom_data': {'hata': 'sparkler'}}}}}})
    adv('hunt', 'gift', {'id': 'minecraft:chest'}, 'Шукач скарбів', 'Знайди подарунок, який сховав Святий Миколай', manual)
    adv('wish', 'root', {'id': 'minecraft:amethyst_shard'}, 'Що чекає цього року?', 'Отримай новорічне передбачення: /trigger pobazhannia', manual)
    adv('snowballs', 'root', {'id': 'minecraft:snowball'}, 'Сніжкова війна', 'Кинь 100 сніжок', manual)
    adv('new_year', 'root', {'id': 'minecraft:firework_rocket'}, 'З Новим роком!', 'Зустрінь Новий рік на сервері опівночі',
        manual, frame='challenge')


def trophies():
    """Шапка Грінча — у його здобич (замість перевірки «кого вбив», яку 26.4 описує інакше)."""
    p = os.path.join(NY, 'data', 'hata', 'loot_table', 'grinch.json')
    g = json.load(open(p, encoding='utf-8'))
    g['pools'] = [x for x in g['pools'] if 'grinch_hat' not in json.dumps(x)]      # повторний запуск — без дублів
    g['pools'].append({'rolls': 1, 'entries': [{'type': 'minecraft:item', 'name': 'minecraft:leather_helmet', 'functions': [
        {'function': 'minecraft:set_components', 'components': grinch_hat()['components']}]}]})
    jw(p, g)


def main():
    for d in (DECOR, PACK):
        shutil.rmtree(d, ignore_errors=True)
    tex = os.path.join(PACK, 'assets', 'hata', 'textures')
    os.makedirs(os.path.join(tex, 'painting'))
    os.makedirs(os.path.join(tex, 'item'))

    # картини
    for k, (fn, w, h, title, extra) in art.PAINTINGS.items():
        pic = fn()
        pic.n, pic.fr = 1, pic.fr[:1]      # гра не анімує картини (кадри стали б стиснутою стрічкою) — лише перший кадр
        pic.save(os.path.join(tex, 'painting'), k)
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

    # святкова їжа й подарункова коробка: звичайні предмети гри з нашими властивостями й виглядом
    for k, (name, base, fn, nut, sat, secs, anim, effects, extra) in art.FOODS.items():
        item_tex(k, fn())
        jw(os.path.join(DECOR, 'data', 'hata', 'recipe', 'food_' + k + '.json'), {
            'type': 'minecraft:crafting_shapeless', 'category': 'misc', 'group': 'hata_food',
            'ingredients': extra, 'result': food_item(k)})
    item_tex('gift_box', art.gift_box())
    item_tex('sparkler', art.sparkler())
    jw(os.path.join(tex, 'item', 'sparkler.png.mcmeta'), {'animation': {'frametime': 2}})
    jw(os.path.join(DECOR, 'data', 'hata', 'recipe', 'sparkler.json'), {
        'type': 'minecraft:crafting_shapeless', 'category': 'misc',
        'ingredients': ['minecraft:stick', 'minecraft:gunpowder', 'minecraft:glowstone_dust'], 'result': dict(sparkler_item(), count=4)})
    item_tex('sleigh', art.sleigh())                       # лише для саней у небі (item_display)
    jw(os.path.join(DECOR, 'data', 'hata', 'recipe', 'gift_box.json'), {
        'type': 'minecraft:crafting_shapeless', 'category': 'misc',
        'ingredients': ['minecraft:paper', 'minecraft:paper', 'minecraft:red_dye', 'minecraft:string'], 'result': gift_box_item()})
    bg = os.path.join(tex, 'gui', 'advancements', 'backgrounds')
    os.makedirs(bg)
    art.adv_bg().save(os.path.join(bg, 'snow.png'))
    advancements()
    trophies()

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
