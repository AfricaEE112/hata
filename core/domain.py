"""Домен на Cloudflare і тунель — розділ «Мережа → Домен».

Хата сама налаштовує все через API Cloudflare за одним API-токеном користувача:
тунель «hata» (керується з Cloudflare), правило «<ім'я>.<домен> → публічні двері Хати»
і DNS-запис CNAME на тунель. Сам cloudflared ставить і запускає gazda (потрібен root).

Безпека: api.<домен> веде НЕ на панель, а на «публічні двері» — окремий порт Хати лише на 127.0.0.1,
який уміє тільки те, що в PUBLIC нижче (прийом даних від апок за їхніми ключами й /api/ping).

Панель з інтернету (необов'язково, кнопкою): hata.<домен> → порт панелі, а перед ним Cloudflare Access
(вхід кодом на пошту лише для запрошених адрес). Панель сама перевіряє підписаний Access токен (JWT, RS256)
кожного запиту з Cloudflare — без нього 403, навіть якщо Access колись вимкнуть чи зламають налаштування.
VidBox через Cloudflare не відкривається ніколи (відео заборонене правилами Cloudflare).

Лише стандартна бібліотека Python. Адресу API можна підмінити (HATA_CF_API) — так CI перевіряє
модуль на імітації Cloudflare.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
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
PANEL_PERMS = ('Account → Access: Apps and Policies → Edit і Account → Access: Organizations, Identity Providers, '
               'and Groups → Read (додай їх у той самий токен — вставляти його заново не треба)')
EMAIL_RE = re.compile(r'^[^@\s<>"\',;]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$')
PANEL_PORT = int(os.environ.get('HATA_PORT', '80'))
TEAM_URL = os.environ.get('HATA_CF_TEAM_URL', '')      # лише для CI: адреса імітації замість https://<команда>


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
            err = Bad('Cloudflare не дозволяє цю дію з цим токеном (%s). Потрібні дозволи: %s.' % (msg or e.code, PERMS))
            err.cf = '%d %s' % (e.code, msg or '')
            raise err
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


def connect(token, sub='api', zone='', prev=None):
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
    old = prev if (prev or {}).get('tunnel') == tid else {}
    rec = _dns(token, z['id'], host, tid)
    run_token = api(token, 'GET', '/accounts/%s/cfd_tunnel/%s/token' % (z['account'], tid))
    if not isinstance(run_token, str) or not run_token:
        raise Bad('Cloudflare не віддав токен тунелю')
    cfg = {'token': token, 'zone': z['name'], 'zone_id': z['id'], 'account': z['account'],
           'sub': sub, 'host': host, 'tunnel': tid, 'record': rec}
    if old.get('panel'):
        cfg['panel'] = old['panel']
    ingress(cfg)
    return cfg, run_token


def ingress(cfg):
    """Правила тунелю: api.<домен> → публічні двері; hata.<домен> → панель (лише коли її відкрито за Access);
    усе інше — 404. Відео (VidBox) сюди не потрапляє ніколи."""
    rules = [{'hostname': cfg['host'], 'service': 'http://127.0.0.1:%d' % PUBLIC_PORT}]
    p = cfg.get('panel') or {}
    if p.get('host') and p.get('aud'):
        rules.append({'hostname': p['host'], 'service': 'http://127.0.0.1:%d' % PANEL_PORT,
                      'originRequest': {'access': {'required': True, 'teamName': p['team'].split('.')[0],
                                                   'audTag': [p['aud']]}}})
    rules.append({'service': 'http_status:404'})
    api(cfg['token'], 'PUT', '/accounts/%s/cfd_tunnel/%s/configurations' % (cfg['account'], cfg['tunnel']),
        {'config': {'ingress': rules}})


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
    """Прибирає в Cloudflare усе наше: панель за Access (якщо була), DNS-записи й тунель.
    Помилки не зупиняють (наприклад, токен уже відкликано)."""
    errs, p = [], cfg.get('panel') or {}
    steps = [('DELETE', '/zones/%s/dns_records/%s' % (cfg.get('zone_id'), p['record']))] if p.get('record') else []
    steps += [('DELETE', '/accounts/%s/access/apps/%s' % (cfg.get('account'), p['app']))] if p.get('app') else []
    steps += [('DELETE', '/accounts/%s/access/policies/%s' % (cfg.get('account'), p['policy']))] if p.get('policy') else []
    for method, path in steps + [('DELETE', '/zones/%s/dns_records/%s' % (cfg.get('zone_id'), cfg.get('record'))),
                         ('DELETE', '/accounts/%s/cfd_tunnel/%s/connections' % (cfg.get('account'), cfg.get('tunnel'))),
                         ('DELETE', '/accounts/%s/cfd_tunnel/%s' % (cfg.get('account'), cfg.get('tunnel')))]:
        try:
            api(cfg.get('token', ''), method, path)
        except Bad as e:
            errs.append(str(e))
    return errs


# ───────────────────────── панель з інтернету (Cloudflare Access) ─────────────────────────

def clean_emails(emails):
    out = []
    for e in emails or []:
        e = str(e).strip().lower()
        if not EMAIL_RE.match(e):
            raise Bad('«%s» не схоже на адресу пошти' % e[:80])
        if e not in out:
            out.append(e)
    if not out:
        raise Bad('Потрібна хоча б одна адреса — інакше в панель з інтернету не зайде ніхто')
    if len(out) > 50:
        raise Bad('Не більше 50 адрес')
    return out


def _policy_body(emails):
    return {'name': 'Хата: запрошені', 'decision': 'allow', 'session_duration': '720h',
            'include': [{'email': {'email': e}} for e in emails]}


STEP = {'organizations': 'прочитати налаштування Zero Trust (потрібен Access: Organizations, Identity Providers, and Groups → Read)',
        'identity_providers': 'прочитати способи входу (Access: Organizations, Identity Providers, and Groups → Read)',
        'policies': 'створити чи змінити політику Access (потрібен Access → Edit)',
        'apps': 'створити чи змінити застосунок Access (потрібен Access → Edit)'}


def _access_api(cfg, method, path, body=None):
    try:
        return api(cfg['token'], method, '/accounts/%s/access/%s' % (cfg['account'], path), body)
    except Bad as e:
        if 'не дозволяє' in str(e):
            why = getattr(e, 'cf', '')
            raise Bad('Cloudflare не дав %s. Відповідь Cloudflare: %s. Дозволи Access додаються в політику '
                      '«Entire Account» токена, після змін — «Update token».' % (STEP.get(path.split('/')[0], path), why or '—'))
        raise


def panel_on(cfg, emails, sub='hata'):
    """Відкриває панель на <sub>.<домен> за Cloudflare Access. Повертає cfg['panel']."""
    emails = clean_emails(emails)
    sub = (sub or 'hata').strip().lower()
    if not SUB_RE.match(sub) or sub == cfg.get('sub'):
        raise Bad('Ім’я для панелі — латиниця, цифри й дефіс, і не те саме, що для апок (%s)' % cfg.get('sub'))
    try:
        org = _access_api(cfg, 'GET', 'organizations') or {}
    except Bad as e:
        if 'не дав' in str(e):
            raise
        raise Bad('Схоже, Zero Trust ще не ввімкнено. Відкрий dash.cloudflare.com → Zero Trust, обери назву команди '
                  'й план Free, потім повтори. (%s)' % e)
    team = (org.get('auth_domain') or '').strip().lower()
    if not team:
        raise Bad('Zero Trust ще не ввімкнено: dash.cloudflare.com → Zero Trust → назва команди → план Free, потім повтори.')
    try:
        idps = _access_api(cfg, 'GET', 'identity_providers') or []
    except Bad:
        idps = None             # не можемо прочитати — не заважаємо: One-time PIN користувач міг додати сам
    if idps is not None and not any(i.get('type') == 'onetimepin' for i in idps):
        raise Bad('У Zero Trust немає входу кодом на пошту. Увімкни: Zero Trust → Settings → Authentication → '
                  'Login methods → Add new → One-time PIN, потім повтори.')
    otp = [i['id'] for i in (idps or []) if i.get('type') == 'onetimepin' and i.get('id')]
    host = '%s.%s' % (sub, cfg['zone'])
    old = dict(cfg.get('panel') or {})
    # Попередня невдала спроба могла лишити політику чи застосунок — підхоплюємо їх, а не створюємо дублікати.
    if not old.get('policy'):
        old['policy'] = next((x['id'] for x in (_access_api(cfg, 'GET', 'policies') or [])
                              if x.get('name') == 'Хата: запрошені'), None)
    if not old.get('app'):
        old['app'] = next((x['id'] for x in (_access_api(cfg, 'GET', 'apps') or [])
                           if x.get('domain') == host), None)
    pid = old.get('policy')
    if pid:
        _access_api(cfg, 'PUT', 'policies/' + pid, _policy_body(emails))
    else:
        pid = _access_api(cfg, 'POST', 'policies', _policy_body(emails))['id']
    app_body = {'name': 'Хата — панель', 'domain': host, 'type': 'self_hosted', 'session_duration': '720h',
                'app_launcher_visible': False, 'policies': [{'id': pid, 'precedence': 1}]}
    if otp:             # одразу на вхід кодом, без зайвого екрана вибору (Cloudflare вимагає рівно один спосіб входу)
        app_body.update(allowed_idps=otp[:1], auto_redirect_to_identity=True)
    app = _access_api(cfg, 'PUT', 'apps/' + old['app'], app_body) if old.get('app') else \
        _access_api(cfg, 'POST', 'apps', app_body)
    panel = {'host': host, 'sub': sub, 'app': app['id'], 'aud': app['aud'], 'policy': pid, 'team': team, 'emails': emails}
    cfg['panel'] = panel
    panel['record'] = _dns(cfg['token'], cfg['zone_id'], host, cfg['tunnel'])
    ingress(cfg)
    return panel


def panel_emails(cfg, emails):
    """Новий список запрошених (діє одразу: Access перевіряє політику при кожному вході)."""
    emails = clean_emails(emails)
    _access_api(cfg, 'PUT', 'policies/' + cfg['panel']['policy'], _policy_body(emails))
    cfg['panel']['emails'] = emails
    return cfg['panel']


def panel_off(cfg):
    """Прибирає панель з інтернету: правило тунелю, DNS-запис, застосунок і політику Access."""
    p, errs = cfg.pop('panel', None) or {}, []
    for step in (lambda: ingress(cfg),
                 lambda: p.get('record') and api(cfg['token'], 'DELETE', '/zones/%s/dns_records/%s' % (cfg['zone_id'], p['record'])),
                 lambda: p.get('app') and _access_api(cfg, 'DELETE', 'apps/' + p['app']),
                 lambda: p.get('policy') and _access_api(cfg, 'DELETE', 'policies/' + p['policy'])):
        try:
            step()
        except Bad as e:
            errs.append(str(e))
    return errs


# Перевірка токена Access (JWT RS256) без сторонніх бібліотек: ключі команди беремо з
# https://<команда>/cdn-cgi/access/certs (кеш на годину), підпис — RSA PKCS#1 v1.5 з SHA-256.
_CERTS = {'team': '', 'at': 0, 'keys': {}}
_CLOCK = threading.Lock()
_SHA256_PREFIX = bytes.fromhex('3031300d060960864801650304020105000420')


def _b64(s):
    return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))


def _certs(team, force=False):
    with _CLOCK:
        if not force and _CERTS['team'] == team and time.time() - _CERTS['at'] < 3600:
            return _CERTS['keys']
        url = (TEAM_URL or 'https://' + team) + '/cdn-cgi/access/certs'
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'Hata'}), timeout=10) as r:
                j = json.loads(r.read())
        except (OSError, ValueError):
            return _CERTS['keys'] if _CERTS['team'] == team else {}
        keys = {}
        for k in j.get('keys') or []:
            if k.get('kty') == 'RSA' and k.get('kid'):
                keys[k['kid']] = (int.from_bytes(_b64(k['n']), 'big'), int.from_bytes(_b64(k['e']), 'big'))
        _CERTS.update(team=team, at=time.time(), keys=keys)
        return keys


def _rsa_ok(n, e, msg, sig):
    k = (n.bit_length() + 7) // 8
    if len(sig) != k:
        return False
    em = pow(int.from_bytes(sig, 'big'), e, n).to_bytes(k, 'big')
    t = _SHA256_PREFIX + hashlib.sha256(msg).digest()
    want = b'\x00\x01' + b'\xff' * (k - len(t) - 3) + b'\x00' + t
    return hmac.compare_digest(em, want)


def access_user(jwt, panel):
    """Адреса пошти з дійсного токена Access для нашої панелі, або '' (тоді запит не пускаємо)."""
    if not jwt or not panel or not panel.get('aud') or jwt.count('.') != 2 or len(jwt) > 8192:
        return ''
    try:
        h64, p64, s64 = jwt.split('.')
        head, claims, sig = json.loads(_b64(h64)), json.loads(_b64(p64)), _b64(s64)
    except (ValueError, TypeError):
        return ''
    if head.get('alg') != 'RS256':
        return ''
    team = panel['team']
    key = _certs(team).get(head.get('kid')) or _certs(team, force=True).get(head.get('kid'))
    if not key or not _rsa_ok(key[0], key[1], (h64 + '.' + p64).encode(), sig):
        return ''
    aud = claims.get('aud')
    aud = aud if isinstance(aud, list) else [aud]
    now = time.time()
    if panel['aud'] not in aud or not isinstance(claims.get('exp'), (int, float)) or claims['exp'] < now - 30:
        return ''
    if claims.get('iss') != (TEAM_URL or 'https://' + team) or claims.get('nbf', 0) > now + 30:
        return ''
    email = str(claims.get('email') or '').lower()
    return email if email in (panel.get('emails') or []) else ''


def is_public(method, path):
    return (method, path) in PUBLIC
