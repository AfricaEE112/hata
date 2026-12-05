"""Hata: файли на дисках сервера — провідник: перегляд, завантаження з браузера, копіювання й перенесення
(з вибором, що робити, якщо таке вже є), перейменування, кошик, розмір вибраного.

Працює лише всередині ROOT (/srv/disks — диски, які підключила Hata), від імені користувача hata.
Копіювання й перенесення між дисками йдуть у фоні (прогрес, швидкість, скасування), панель питає про стан.
Кошик — на тому ж диску, у прихованій теці .hata-trash/<id>/ (+ <id>.json з тим, звідки й коли): «видалити»
лише перейменовує, тож миттєво; через 30 днів кошик чиститься сам. Копії Хати й VidBox цю теку пропускають.
"""
import json
import os
import shutil
import threading
import time
import uuid

ROOT = '/srv/disks'
CHUNK = 1 << 20                      # 1 МБ — і для завантаження, і для копіювання
JOBS, JOBS_LOCK = {}, threading.Lock()
TRASH = '.hata-trash'
TRASH_DAYS = 30
DEMO = False                         # демо: диски — звичайні теки, не точки монтування
BAD = set('\\/:*?"<>|\0')             # символи, які не люблять NTFS і Windows


class Error(Exception):
    """Помилка, яку можна показати людині як є."""


def inside(path, must_exist=True):
    """Справжній шлях, лише якщо він усередині ROOT (без виходу через .. чи посилання)."""
    p = os.path.realpath(path or ROOT)
    root = os.path.realpath(ROOT)
    if p != root and not p.startswith(root + os.sep):
        raise Error('Тут можна працювати лише з дисками Хати (%s)' % ROOT)
    if must_exist and not os.path.exists(p):
        raise Error('Такого вже немає — можливо, його перенесли чи видалили')
    return p


def clean_name(name):
    name = (name or '').strip()
    if not name or name in ('.', '..') or any(c in BAD for c in name) or len(name.encode()) > 240:
        raise Error('Назва не підходить: без символів \\ / : * ? " < > | і не довша за 240 байт')
    return name


def free_name(folder, name):
    """«Фільм.mkv» → «Фільм (2).mkv», якщо таке вже є."""
    base, ext = os.path.splitext(name)
    cand, k = name, 2
    while os.path.exists(os.path.join(folder, cand)):
        cand, k = '%s (%d)%s' % (base, k, ext), k + 1
    return cand


def kind(name):
    ext = os.path.splitext(name)[1].lower()
    if ext in ('.mkv', '.mp4', '.avi', '.mov', '.m4v', '.webm', '.ts', '.wmv', '.flv', '.mpg', '.mpeg'):
        return 'video'
    if ext in ('.srt', '.ass', '.ssa', '.vtt', '.sub'):
        return 'subs'
    if ext in ('.jpg', '.jpeg', '.png', '.webp', '.gif'):
        return 'image'
    if ext in ('.mp3', '.flac', '.m4a', '.ogg', '.wav', '.opus'):
        return 'audio'
    if ext in ('.zip', '.rar', '.7z', '.tar', '.gz'):
        return 'archive'
    return 'file'


def listing(path):
    root = os.path.realpath(ROOT)
    if not os.path.isdir(root):
        return {'path': root, 'root': root, 'items': [], 'disks': []}
    p = inside(path)
    if not os.path.isdir(p):
        raise Error('Це не тека')
    items = []
    try:
        names = os.listdir(p)
    except PermissionError:
        raise Error('Немає доступу до цієї теки')
    for n in names:
        if n.startswith('.') or n in ('$RECYCLE.BIN', 'System Volume Information', 'lost+found'):
            continue
        f = os.path.join(p, n)
        try:
            st = os.stat(f)
        except OSError:
            continue
        d = os.path.isdir(f)
        if n.endswith('.hata-part'):
            continue                 # недокачане завантаження
        items.append({'name': n, 'dir': d, 'size': 0 if d else st.st_size, 'mtime': int(st.st_mtime),
                      'kind': 'dir' if d else kind(n)})
    items.sort(key=lambda i: (not i['dir'], i['name'].lower()))
    du = shutil.disk_usage(p)
    return {'path': p, 'root': root, 'up': os.path.dirname(p) if p != root else '', 'items': items,
            'free': du.free, 'total': du.total, 'writable': os.access(p, os.W_OK), 'disks': disks()}


def disks():
    root = os.path.realpath(ROOT)
    out = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return out
    for n in names:
        d = os.path.join(root, n)
        if n.startswith('.') or not (os.path.ismount(d) or DEMO and os.path.isdir(d)):
            continue
        try:
            u = shutil.disk_usage(d)
        except OSError:
            continue
        out.append({'name': n, 'path': d, 'free': u.free, 'total': u.total})
    return out


def disk_of(p):
    """Корінь диска (/srv/disks/<назва>), на якому лежить p."""
    root = os.path.realpath(ROOT)
    rel = os.path.relpath(p, root).split(os.sep)
    if rel[0] in ('.', '..', ''):
        raise Error('Це не на диску Хати')
    return os.path.join(root, rel[0])


def mkdir(folder, name):
    f = inside(folder)
    target = os.path.join(f, clean_name(name))
    if os.path.exists(target):
        raise Error('Тека «%s» уже є' % name)
    try:
        os.mkdir(target)
    except PermissionError:
        raise Error('Немає права писати в цю теку')
    return {'path': target}


def rename(path, name):
    src = inside(path)
    if src == os.path.realpath(ROOT) or os.path.dirname(src) == os.path.realpath(ROOT):
        raise Error('Диск перейменовується на сторінці «Диски»')
    dst = os.path.join(os.path.dirname(src), clean_name(name))
    if os.path.exists(dst) and os.path.normcase(dst) != os.path.normcase(src):
        raise Error('«%s» уже є в цій теці' % name)
    try:
        os.rename(src, dst)
    except PermissionError:
        raise Error('Немає права перейменувати')
    return {'path': dst}


def _guard(paths):
    root = os.path.realpath(ROOT)
    out = []
    for p in paths:
        p = inside(p)
        if p == root or os.path.dirname(p) == root:
            raise Error('Цілий диск так не видаляється')
        if TRASH in p.split(os.sep):
            raise Error('Це вже в кошику — відкрий «Кошик», щоб відновити чи видалити назавжди')
        out.append(p)
    return out


def to_trash(paths):
    """У кошик на тому ж диску: лише перейменування, тож миттєво й без копіювання."""
    srcs = _guard(paths)
    n = 0
    for p in srcs:
        t = os.path.join(disk_of(p), TRASH)
        try:
            os.makedirs(t, exist_ok=True)
        except OSError:
            raise Error('NOTRASH')
        tid = '%d-%s' % (time.time(), uuid.uuid4().hex[:6])
        try:
            size = tree_size(p)
            os.mkdir(os.path.join(t, tid))
            os.rename(p, os.path.join(t, tid, os.path.basename(p)))
        except PermissionError:
            raise Error('Немає права перенести «%s» у кошик' % os.path.basename(p))
        with open(os.path.join(t, tid + '.json'), 'w', encoding='utf-8') as f:
            json.dump({'orig': p, 'name': os.path.basename(p), 'at': int(time.time()), 'size': size,
                       'dir': os.path.isdir(os.path.join(t, tid, os.path.basename(p)))}, f, ensure_ascii=False)
        n += 1
    return {'trashed': n}


def trash_list():
    purge_old()
    items = []
    for d in disks():
        t = os.path.join(d['path'], TRASH)
        try:
            names = os.listdir(t)
        except OSError:
            continue
        for n in names:
            if not n.endswith('.json'):
                continue
            try:
                with open(os.path.join(t, n), encoding='utf-8') as f:
                    m = json.load(f)
            except (OSError, ValueError):
                continue
            tid = n[:-5]
            if not os.path.exists(os.path.join(t, tid, m.get('name', ''))):
                continue
            items.append(dict(m, id=d['name'] + '/' + tid, disk=d['name'], left=max(0, TRASH_DAYS - int((time.time() - m.get('at', 0)) // 86400))))
    items.sort(key=lambda i: -i.get('at', 0))
    return {'items': items, 'size': sum(i.get('size') or 0 for i in items), 'days': TRASH_DAYS}


def _trash_item(tid):
    disk, _, t = str(tid).partition('/')
    if not disk or not t or '/' in t or t.startswith('.') or disk.startswith('.'):
        raise Error('Не знайшов цього в кошику')
    base = os.path.join(inside(os.path.join(ROOT, disk)), TRASH)
    meta = os.path.join(base, t + '.json')
    try:
        with open(meta, encoding='utf-8') as f:
            m = json.load(f)
    except (OSError, ValueError):
        raise Error('Не знайшов цього в кошику')
    return base, t, meta, m


def restore(ids):
    n = 0
    for tid in ids:
        base, t, meta, m = _trash_item(tid)
        src = os.path.join(base, t, m['name'])
        orig = m['orig']
        folder = os.path.dirname(orig)
        inside(folder, must_exist=False)
        if disk_of(orig) != os.path.dirname(base):
            raise Error('Відновити можна лише на той самий диск')
        os.makedirs(folder, exist_ok=True)
        os.rename(src, os.path.join(folder, free_name(folder, m['name'])))
        shutil.rmtree(os.path.join(base, t), ignore_errors=True)
        os.remove(meta)
        n += 1
    return {'restored': n}


def purge(ids=None):
    """Видалити з кошика назавжди: вибране або (ids=None) усе."""
    if ids is None:
        ids = [i['id'] for i in trash_list()['items']]
    n = 0
    for tid in ids:
        base, t, meta, _ = _trash_item(tid)
        shutil.rmtree(os.path.join(base, t), ignore_errors=True)
        try:
            os.remove(meta)
        except OSError:
            pass
        n += 1
    return {'purged': n}


def purge_old():
    """Що лежить у кошику довше TRASH_DAYS — геть (викликається з переліку кошика й раз на добу з Хати)."""
    limit = time.time() - TRASH_DAYS * 86400
    for d in disks():
        t = os.path.join(d['path'], TRASH)
        try:
            names = os.listdir(t)
        except OSError:
            continue
        for n in names:
            if not n.endswith('.json'):
                continue
            try:
                with open(os.path.join(t, n), encoding='utf-8') as f:
                    at = json.load(f).get('at', 0)
            except (OSError, ValueError):
                continue
            if at < limit:
                shutil.rmtree(os.path.join(t, n[:-5]), ignore_errors=True)
                try:
                    os.remove(os.path.join(t, n))
                except OSError:
                    pass


def delete(paths):
    """Назавжди, без кошика."""
    srcs = _guard(paths)
    n = 0
    for p in srcs:
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
            else:
                os.remove(p)
            n += 1
        except PermissionError:
            raise Error('Немає права видалити «%s»' % os.path.basename(p))
    return {'deleted': n}


# ───────────────────────── перенесення (у фоні) ─────────────────────────

def tree_size(p):
    if not os.path.isdir(p):
        return os.path.getsize(p)
    total = 0
    for dp, _, fs in os.walk(p):
        for f in fs:
            try:
                total += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return total


def size_of(paths):
    """Скільки займає вибране (теки — разом із вмістом): для панелі «вибране»."""
    total = files = dirs = 0
    for p in paths:
        p = inside(p)
        if os.path.isdir(p):
            dirs += 1
            for dp, dns, fs in os.walk(p):
                dns[:] = [d for d in dns if d != TRASH]
                dirs += len(dns)
                for f in fs:
                    try:
                        total += os.path.getsize(os.path.join(dp, f))
                        files += 1
                    except OSError:
                        pass
        else:
            total += os.path.getsize(p)
            files += 1
    return {'size': total, 'files': files, 'dirs': dirs}


def transfer(paths, folder, op='move', conflict='ask'):
    """Копіювати чи перенести в іншу теку.
    conflict: 'ask' — якщо в теці вже є щось із такою назвою, нічого не робимо й повертаємо {'conflicts': [...]};
    'skip' — такі пропустити; 'replace' — старе в кошик, нове на його місце; 'keep' — лишити обидва («назва (2)»).
    Перенесення на тому ж диску — миттєве; копіювання і перенесення між дисками — у фоні з прогресом."""
    if op not in ('move', 'copy'):
        raise Error('Невідома дія')
    if conflict not in ('ask', 'skip', 'replace', 'keep'):
        raise Error('Невідомий вибір')
    dst_dir = inside(folder)
    if not os.path.isdir(dst_dir):
        raise Error('Куди — має бути тека')
    if dst_dir == os.path.realpath(ROOT):
        raise Error('Обери теку на диску, а не список дисків')
    srcs = _guard(paths) if op == 'move' else [inside(p) for p in paths]
    for s in srcs:
        if dst_dir == s or dst_dir.startswith(s + os.sep):
            raise Error('Не можна %s теку саму в себе' % ('перенести' if op == 'move' else 'скопіювати'))
    if op == 'move':
        srcs = [s for s in srcs if os.path.dirname(s) != dst_dir]      # уже тут
        if not srcs:
            return {'done': True, 'n': 0}
    same = [s for s in srcs if os.path.dirname(s) != dst_dir and os.path.lexists(os.path.join(dst_dir, os.path.basename(s)))]
    if conflict == 'ask' and same:
        return {'conflicts': [os.path.basename(s) for s in same]}
    plan = []                        # (джерело, ціль)
    for s in srcs:
        name = os.path.basename(s)
        if s in same:
            if conflict == 'skip':
                continue
            if conflict == 'keep':
                name = free_name(dst_dir, name)
        elif os.path.dirname(s) == dst_dir:          # копія поруч з оригіналом
            name = free_name(dst_dir, name)
        plan.append((s, os.path.join(dst_dir, name), s in same and conflict == 'replace'))
    if not plan:
        return {'done': True, 'n': 0}
    dev = os.stat(dst_dir).st_dev
    if op == 'move':
        fast = [x for x in plan if os.stat(x[0]).st_dev == dev]
        for s, t, rep_ in fast:
            if rep_:
                to_trash([t])
            os.rename(s, t)
        plan = [x for x in plan if x not in fast]
        if not plan:
            return {'done': True, 'n': len(fast)}
    total = sum(tree_size(s) for s, _, _ in plan)
    need = total
    if need > shutil.disk_usage(dst_dir).free:
        raise Error('На диску призначення не вистачає місця: потрібно %.1f ГБ, вільно %.1f ГБ'
                    % (need / (1 << 30), shutil.disk_usage(dst_dir).free / (1 << 30)))
    jid = uuid.uuid4().hex[:10]
    job = {'id': jid, 'op': op, 'total': total, 'done': 0, 'state': 'working', 'error': '', 'name': os.path.basename(plan[0][0]),
           'count': len(plan), 'started': time.time(), 'dst': dst_dir, 'cancel': False}
    with JOBS_LOCK:
        JOBS[jid] = job
    threading.Thread(target=_job, args=(job, plan), daemon=True).start()
    return {'done': False, 'job': jid}


def move(paths, folder):
    """Сумісність зі старою панеллю: перенести, однакові назви — лишити обидва."""
    return transfer(paths, folder, 'move', 'keep')


class Cancelled(Exception):
    pass


def _copy_file(src, dst, job):
    part = os.path.join(os.path.dirname(dst), '.' + os.path.basename(dst) + '.hata-part')
    try:
        with open(src, 'rb') as a, open(part, 'wb') as b:
            while True:
                if job.get('cancel'):
                    raise Cancelled()
                buf = a.read(CHUNK)
                if not buf:
                    break
                b.write(buf)
                job['done'] += len(buf)
        shutil.copystat(src, part)
        os.replace(part, dst)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise


def _job(job, plan):
    made = None                      # що створили для поточного пункту — прибрати, якщо скасовано чи помилка
    try:
        for s, target, rep_ in plan:
            job['name'] = os.path.basename(s)
            if rep_:
                to_trash([target])
            if os.path.isdir(s):
                made = target
                for dp, dns, fs in os.walk(s):
                    dns[:] = [d for d in dns if d != TRASH]
                    rel = os.path.relpath(dp, s)
                    os.makedirs(os.path.join(target, rel), exist_ok=True)
                    for f in fs:
                        _copy_file(os.path.join(dp, f), os.path.join(target, rel, f), job)
                made = None
                if job['op'] == 'move':
                    shutil.rmtree(s)
            else:
                _copy_file(s, target, job)
                if job['op'] == 'move':
                    os.remove(s)
        job['state'] = 'done'
    except Cancelled:
        if made:
            shutil.rmtree(made, ignore_errors=True)
        job['state'] = 'cancelled'
    except Exception as e:           # місце, права, відключений диск — показуємо як є
        if made:
            shutil.rmtree(made, ignore_errors=True)
        job.update(state='error', error=str(e)[-300:])
    job['finished'] = time.time()


def cancel(jid):
    with JOBS_LOCK:
        j = JOBS.get(jid)
        if not j:
            raise Error('Такого завдання вже немає')
        j['cancel'] = True
    return {}


def jobs():
    now = time.time()
    with JOBS_LOCK:
        for k in [k for k, j in JOBS.items() if j.get('finished') and now - j['finished'] > 600]:
            del JOBS[k]
        return [dict(j, now=now) for j in JOBS.values()]


# ───────────────────────── завантаження з браузера ─────────────────────────

def upload(folder, relname, length, stream):
    """Потокове завантаження: пишемо шматками в «.hata-part», у кінці перейменовуємо.
    relname може містити теки («Серіал/Сезон 1/01.mkv») — так перетягують цілу теку."""
    f = inside(folder)
    parts = [clean_name(x) for x in relname.replace('\\', '/').split('/') if x]
    if not parts:
        raise Error('Немає назви файла')
    target_dir = os.path.join(f, *parts[:-1])
    inside(target_dir, must_exist=False)
    if length + (64 << 20) > shutil.disk_usage(f).free:
        raise Error('На диску не вистачає місця: потрібно %.1f ГБ' % (length / (1 << 30)))
    if not os.access(f, os.W_OK):
        raise Error('У цю теку Хата не може писати (немає права або диск лише для читання)')
    try:
        os.makedirs(target_dir, exist_ok=True)
    except PermissionError:
        raise Error('Немає права писати в цю теку')
    name = free_name(target_dir, parts[-1])
    part = os.path.join(target_dir, '.' + name + '.hata-part')
    left = length
    try:
        with open(part, 'wb') as out:
            while left > 0:
                buf = stream.read(min(CHUNK, left))
                if not buf:
                    raise Error('З\'єднання обірвалось')
                out.write(buf)
                left -= len(buf)
        os.replace(part, os.path.join(target_dir, name))
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
    return {'path': os.path.join(target_dir, name), 'name': name}
