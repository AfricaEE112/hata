"""Домен на Cloudflare і тунель — розділ «Мережа → Домен».

Хата сама налаштовує все через API Cloudflare за одним API-токеном користувача:
тунель «hata» (керується з Cloudflare), правило «<ім'я>.<домен> → публічні двері Хати»
і DNS-запис CNAME на тунель. Сам cloudflared ставить і запускає gazda (потрібен root).

Безпека: тунель веде НЕ на панель, а на «публічні двері» — окремий порт Хати лише на 127.0.0.1,
який уміє тільки те, що в PUBLIC нижче (прийом даних від апок за їхніми ключами й /api/ping).
Панель і VidBox через тунель недоступні — так записано в принципах Хати.

Лише стандартна бібліотека Python. Адресу API можна підмінити (HATA_CF_API) — так CI перевіряє
модуль на імітації Cloudflare.
"""
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

API = os.environ.get('HATA_CF_API', 'https://api.cloudflare.com/client/v4').rstrip('/')
TUNNEL_NAME = 'hata'
PUBLIC_PORT = int(os.environ.get('HATA_PUBLIC_PORT', '8081'))
# Що пропускають публічні двері: (метод, шлях). Решта — 404.
PUBLIC = {('GET', '/api/ping'), ('POST', '/api/organism/ingest')}
SUB_RE = re.compile(r'^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$')
TOKEN_RE = re.compile(r'^[A-Za-z0-9_\-]{20,200}$')
PERMS = ('Account → Cloudflare Tunnel (або «Cloudflare One Connectors») → Edit; '
         'Zone → DNS → Edit; Zone → Zone → Read — для свого домену')


class Bad(Exception):
    """Помилка, яку можна показати людині як є."""


def api(token, method, path, body=None, timeout=25):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={
        'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json', 'User-Agent': 'Hata'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            j = json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read() or b'{}')
        except ValueError:
            j = {}
        msg = '; '.join(str(x.get('message', x)) for x in (j.get('errors') or []))[:300]
        if e.code in (401, 403):
            raise Bad('Cloudflare не дозволяє цю дію з цим токеном (%s). Потрібні дозволи: %s.' % (msg or e.code, PERMS))
        raise Bad('Cloudflare відповів помилкою %d: %s' % (e.code, msg or 'без пояснення'))
    except (urllib.error.URLError, OSError) as e:
        raise Bad('Немає зв’язку з Cloudflare: %s. Перевір інтернет на сервері.' % getattr(e, 'reason', e))
    except ValueError:
        raise Bad('Cloudflare повернув незрозумілу відповідь')
    if not j.get('success', True):
        raise Bad('Cloudflare: ' + '; '.join(str(x.get('message', x)) for x in (j.get('errors') or []))[:300])
    return j.get('result')


def zones(token):
    """Домени, які бачить токен: [{'name', 'id', 'account'}]."""
    r = api(token, 'GET', '/zones?per_page=50') or []
    return [{'name': z['name'], 'id': z['id'], 'account': (z.get('account') or {}).get('id', '')} for z in r]


def _tunnel(token, acc):
    """Наш тунель «hata»: беремо наявний або створюємо новий (керується з Cloudflare, без файлів на сервері)."""
    q = urllib.parse.urlencode({'name': TUNNEL_NAME, 'is_deleted': 'false'})
    found = api(token, 'GET', '/accounts/%s/cfd_tunnel?%s' % (acc, q)) or []
    if found:
        return found[0]['id']
    return api(token, 'POST', '/accounts/%s/cfd_tunnel' % acc, {'name': TUNNEL_NAME, 'config_src': 'cloudflare'})['id']


def _dns(token, zone_id, host, tunnel_id):
    """CNAME host → <тунель>.cfargotunnel.com (через проксі Cloudflare). Наявний запис з тим самим ім'ям замінюємо."""
    rec = {'type': 'CNAME', 'name': host, 'content': tunnel_id + '.cfargotunnel.com', 'proxied': True,
           'comment': 'Хата: тунель (не редагуй вручну)'}
    old = api(token, 'GET', '/zones/%s/dns_records?%s' % (zone_id, urllib.parse.urlencode({'name': host}))) or []
    if old:
        return api(token, 'PUT', '/zones/%s/dns_records/%s' % (zone_id, old[0]['id']), rec)['id']
    return api(token, 'POST', '/zones/%s/dns_records' % zone_id, rec)['id']


def connect(token, sub='api', zone=''):
    """Налаштовує все в Cloudflare. Повертає (конфіг для hata.json, токен тунелю для gazda)."""
    token, sub, zone = (token or '').strip(), (sub or 'api').strip().lower(), (zone or '').strip().lower()
    if not TOKEN_RE.match(token):
        raise Bad('Це не схоже на API-токен Cloudflare. Скопіюй його повністю одразу після створення.')
    if not SUB_RE.match(sub):
        raise Bad('Ім’я — латиниця, цифри й дефіс (наприклад, api)')
    zs = zones(token)
    if zone:
        zs = [z for z in zs if z['name'] == zone]
    if not zs:
        raise Bad('Токен не бачить жодного домену%s. Дай йому доступ до свого домену: %s.' % (' «%s»' % zone if zone else '', PERMS))
    if len(zs) > 1:
        raise Bad('Токен бачить кілька доменів: %s. Обери один.' % ', '.join(z['name'] for z in zs))
    z = zs[0]
    host = '%s.%s' % (sub, z['name'])
    tid = _tunnel(token, z['account'])
    api(token, 'PUT', '/accounts/%s/cfd_tunnel/%s/configurations' % (z['account'], tid), {'config': {'ingress': [
        {'hostname': host, 'service': 'http://127.0.0.1:%d' % PUBLIC_PORT},
        {'service': 'http_status:404'}]}})
    rec = _dns(token, z['id'], host, tid)
    run_token = api(token, 'GET', '/accounts/%s/cfd_tunnel/%s/token' % (z['account'], tid))
    if not isinstance(run_token, str) or not run_token:
        raise Bad('Cloudflare не віддав токен тунелю')
    cfg = {'token': token, 'zone': z['name'], 'zone_id': z['id'], 'account': z['account'],
           'sub': sub, 'host': host, 'tunnel': tid, 'record': rec}
    return cfg, run_token


def remote(cfg):
    """Стан тунелю очима Cloudflare: healthy / degraded / down / inactive і скільки з'єднань."""
    t = api(cfg['token'], 'GET', '/accounts/%s/cfd_tunnel/%s' % (cfg['account'], cfg['tunnel']), timeout=15) or {}
    return {'status': t.get('status') or 'невідомо', 'conns': len(t.get('connections') or [])}


def reachable(host, timeout=8):
    """Чи відповідають публічні двері ззовні (запит іде в інтернет і назад через Cloudflare)."""
    try:
        req = urllib.request.Request('https://%s/api/ping' % host, headers={'User-Agent': 'Hata'})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def disconnect(cfg):
    """Прибирає DNS-запис і тунель у Cloudflare. Помилки не зупиняють (наприклад, токен уже відкликано)."""
    errs = []
    for method, path in (('DELETE', '/zones/%s/dns_records/%s' % (cfg.get('zone_id'), cfg.get('record'))),
                         ('DELETE', '/accounts/%s/cfd_tunnel/%s/connections' % (cfg.get('account'), cfg.get('tunnel'))),
                         ('DELETE', '/accounts/%s/cfd_tunnel/%s' % (cfg.get('account'), cfg.get('tunnel')))):
        try:
            api(cfg.get('token', ''), method, path)
        except Bad as e:
            errs.append(str(e))
    return errs


def is_public(method, path):
    return (method, path) in PUBLIC
