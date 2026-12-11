#!/usr/bin/env python3
"""Перевірка «Мережа → Домен» без справжнього Cloudflare: імітація API Cloudflare + Хата в демо-режимі.

Що перевіряємо:
- «Підключити»: тунель «hata» створено, правило веде на публічні двері (127.0.0.1), DNS — CNAME на тунель;
- публічні двері пускають лише /api/ping і прийом «Організму», на решту — 404;
- панель відмовляє запитам, що прийшли через Cloudflare (навіть якщо тунель вручну спрямують на неї);
- «Організм» дає телефону адресу домену;
- «Від'єднати» прибирає DNS-запис і тунель.

Запуск:  python3 core/ci/domain_test.py
"""
import http.server
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOKEN = 'cf_test_token_0123456789abcdef'
ACC, ZONE = 'acc1', 'zone1'
CF = {'tunnels': {}, 'config': {}, 'dns': {}, 'calls': []}


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


class FakeCF(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, result, code=200):
        body = json.dumps({'success': code < 400, 'errors': [] if code < 400 else [{'message': 'fake error'}],
                           'result': result}).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self, method):
        n = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(n) or b'null') if n else None
        path = self.path
        CF['calls'].append((method, path))
        if self.headers.get('Authorization') != 'Bearer ' + TOKEN:
            return self.reply(None, 403)
        if method == 'GET' and path.startswith('/zones?'):
            return self.reply([{'id': ZONE, 'name': 'example.com', 'account': {'id': ACC}}])
        m = re.match(r'^/accounts/%s/cfd_tunnel(?:/([\w-]+))?(/configurations|/token|/connections)?(?:\?(.*))?$' % ACC, path)
        if m:
            tid, sub, q = m.groups()
            if method == 'GET' and not tid:
                return self.reply([t for t in CF['tunnels'].values() if 'name=hata' in (q or '')])
            if method == 'POST' and not tid:
                assert body == {'name': 'hata', 'config_src': 'cloudflare'}, body
                t = {'id': 'tun-1', 'name': 'hata'}
                CF['tunnels'][t['id']] = t
                return self.reply(t)
            if tid not in CF['tunnels']:
                return self.reply(None, 404)
            if sub == '/configurations' and method == 'PUT':
                CF['config'][tid] = body
                return self.reply(body)
            if sub == '/token':
                return self.reply('eyJ' + 'A' * 120)
            if sub == '/connections' and method == 'DELETE':
                return self.reply(None)
            if not sub and method == 'GET':
                return self.reply({'id': tid, 'status': 'healthy', 'connections': [{}, {}]})
            if not sub and method == 'DELETE':
                del CF['tunnels'][tid]
                return self.reply({'id': tid})
        m = re.match(r'^/zones/%s/dns_records(?:/([\w-]+))?(?:\?name=(.*))?$' % ZONE, path)
        if m:
            rid, name = m.groups()
            if method == 'GET':
                return self.reply([r for r in CF['dns'].values() if r['name'] == name])
            if method == 'POST':
                r = dict(body, id='rec-%d' % (len(CF['dns']) + 1))
                CF['dns'][r['id']] = r
                return self.reply(r)
            if method == 'PUT' and rid in CF['dns']:
                CF['dns'][rid] = dict(body, id=rid)
                return self.reply(CF['dns'][rid])
            if method == 'DELETE' and rid in CF['dns']:
                del CF['dns'][rid]
                return self.reply({'id': rid})
        return self.reply(None, 404)

    def do_GET(self):
        self.handle_any('GET')

    def do_POST(self):
        self.handle_any('POST')

    def do_PUT(self):
        self.handle_any('PUT')

    def do_DELETE(self):
        self.handle_any('DELETE')


def req(url, body=None, headers=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method or ('POST' if data else 'GET'),
                               headers=dict({'Content-Type': 'application/json'}, **(headers or {})))
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b'{}')
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b'{}')


def check(cond, msg):
    print(('✓ ' if cond else '✗ ') + msg, flush=True)
    if not cond:
        sys.exit(1)


def main():
    cf_port, port, pub = free_port(), free_port(), free_port()
    cf = http.server.ThreadingHTTPServer(('127.0.0.1', cf_port), FakeCF)
    threading.Thread(target=cf.serve_forever, daemon=True).start()
    data = tempfile.mkdtemp(prefix='hata-domain-')
    env = dict(os.environ, HATA_DEMO='1', HATA_PORT=str(port), HATA_PUBLIC_PORT=str(pub), HATA_DATA=data,
               HATA_CF_API='http://127.0.0.1:%d' % cf_port)
    proc = subprocess.Popen([sys.executable, os.path.join(ROOT, 'core', 'hata.py')], env=env)
    try:
        base, door = 'http://127.0.0.1:%d' % port, 'http://127.0.0.1:%d' % pub
        for _ in range(100):
            try:
                req(base + '/api/ping')
                req(door + '/api/ping')
                break
            except OSError:
                time.sleep(0.1)

        code, r = req(base + '/api/domain', {'op': 'connect', 'token': 'bad token!', 'sub': 'api'})
        check(r.get('ok') is False and 'токен' in r.get('error', ''), 'неправильний токен — зрозуміла помилка')
        code, r = req(base + '/api/domain', {'op': 'connect', 'token': 'x' * 30, 'sub': 'api'})
        check(r.get('ok') is False and 'Потрібні дозволи' in r.get('error', ''), 'чужий токен (403) — підказка про дозволи')

        code, r = req(base + '/api/domain', {'op': 'connect', 'token': TOKEN, 'sub': 'api'})
        check(r.get('ok') is True and r.get('host') == 'api.example.com', 'підключено: api.example.com')
        check(list(CF['tunnels']) == ['tun-1'], 'у Cloudflare створено тунель «hata»')
        ing = CF['config']['tun-1']['config']['ingress']
        check(ing[0] == {'hostname': 'api.example.com', 'service': 'http://127.0.0.1:%d' % pub}
              and ing[-1] == {'service': 'http_status:404'}, 'тунель веде лише на публічні двері, решта — 404')
        recs = list(CF['dns'].values())
        check(len(recs) == 1 and recs[0]['type'] == 'CNAME' and recs[0]['content'] == 'tun-1.cfargotunnel.com'
              and recs[0]['proxied'] is True, 'DNS: CNAME api.example.com → тунель')
        check(r.get('remote', {}).get('status') == 'healthy' and r.get('local', {}).get('ready'), 'стан: тунель працює')

        code, r = req(base + '/api/domain', {'op': 'connect', 'token': TOKEN, 'sub': 'api'})
        check(r.get('ok') and len(CF['tunnels']) == 1 and len(CF['dns']) == 1, 'повторне підключення не плодить тунелі й записи')

        code, r = req(base + '/api/status')
        check(r.get('domain', {}).get('host') == 'api.example.com', 'панель показує домен на огляді')

        code, r = req(base + '/api/organism/key')
        check(r.get('url') == 'https://api.example.com', '«Організм» дає телефону адресу домену')

        # публічні двері
        code, r = req(door + '/api/ping', headers={'Cf-Connecting-IP': '203.0.113.5'})
        check(code == 200 and r.get('ok'), 'двері: /api/ping відповідає')
        for path in ('/', '/index.html', '/api/status', '/api/state', '/api/domain', '/api/files?path=/', '/api/house/now'):
            code, _ = req(door + path)
            check(code == 404, 'двері: GET %s → 404' % path)
        code, _ = req(door + '/api/login', {'password': 'x'})
        check(code == 404, 'двері: вхід у панель → 404')
        code, _ = req(door + '/api/house/ingest', {'device': 'x'})
        check(code == 404, 'двері: прийом ESP (не публічний) → 404')
        code, _ = req(door + '/api/files/upload?dir=/tmp&name=x', {'a': 1}, method='PUT')
        check(code == 404, 'двері: завантаження файлів → 404')
        code, r = req(door + '/api/organism/ingest', {'from': 0}, {'X-Hata-Key': 'wrong'})
        check(code == 401, 'двері: прийом «Організму» з чужим ключем → 401')
        _, k = req(base + '/api/organism/key')
        code, r = req(door + '/api/organism/ingest', {'from': 0, 'to': 0, 'kinds': [], 'records': []},
                      {'X-Hata-Key': k['key'], 'Cf-Connecting-IP': '203.0.113.5'})
        check(code in (200, 400) and r.get('error') != 'key', 'двері: прийом «Організму» з його ключем доходить до модуля (%d)' % code)

        # панель не пускає запити з Cloudflare
        for path in ('/', '/api/status', '/api/state'):
            code, _ = req(base + path, headers={'Cf-Connecting-IP': '203.0.113.5'})
            check(code == 403, 'панель: GET %s через Cloudflare → 403' % path)
        code, _ = req(base + '/api/login', {'password': 'x'}, {'Cf-Ray': 'abc'})
        check(code == 403, 'панель: вхід через Cloudflare → 403')
        code, r = req(base + '/api/ping', headers={'Cf-Connecting-IP': '203.0.113.5'})
        check(code == 200, 'панель: /api/ping через Cloudflare лишається')

        code, r = req(base + '/api/domain', {'op': 'disconnect'})
        check(r.get('ok') and not CF['tunnels'] and not CF['dns'], 'від’єднано: тунель і DNS-запис прибрано')
        code, r = req(base + '/api/domain')
        check(r.get('configured') is False and not r.get('local', {}).get('active'), 'після від’єднання — не налаштовано')
        code, r = req(base + '/api/organism/key')
        check(r.get('url', '').startswith('http') and 'example.com' not in r.get('url', ''), '«Організм» повернувся на звичайну адресу')
        with open(os.path.join(data, 'hata.json')) as f:
            check(TOKEN not in f.read(), 'після від’єднання токен API не лишається в конфігу')
    finally:
        proc.terminate()
        proc.wait(5)
        cf.shutdown()
    print('Усе гаразд.')


if __name__ == '__main__':
    main()
