"""CI: сторінка «майнкрафт» у демо-режимі Хати — без помилок JS, кнопки й форми прив'язані (консоль не перезавантажує
сторінку, Грінч/подарунок/адмін працюють). Ловить зламаний mc.js, якого не видно в перевірках сервера."""
import json, os, subprocess, sys, tempfile, time
from playwright.sync_api import sync_playwright

root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
data = tempfile.mkdtemp()
env = dict(os.environ, HATA_DEMO='1', HATA_PORT='8098', HATA_DATA=data)
srv = subprocess.Popen([sys.executable, os.path.join(root, 'core', 'hata.py')], env=env)
time.sleep(3)
sys.path.insert(0, os.path.join(root, 'core'))
cfg = json.load(open(os.path.join(data, 'hata.json')))
import hashlib, hmac  # noqa: E402,F401
src = open(os.path.join(root, 'core', 'hata.py')).read()
import re  # noqa: E402
ns = {}
exec('import hashlib, hmac, os, secrets\n' + re.search(r'def pw_hash\(.*?\n(?:    .*\n)+', src).group(0), ns)
cfg.update(password_hash=ns['pw_hash']('demo-pass-1', cfg['secret']), setup_done=True)
srv.terminate(); srv.wait(10)                  # конфіг читається при старті — перезапускаємо вже з паролем
json.dump(cfg, open(os.path.join(data, 'hata.json'), 'w'))
srv = subprocess.Popen([sys.executable, os.path.join(root, 'core', 'hata.py')], env=env)
time.sleep(3)
fails = []
try:
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={'width': 1280, 'height': 900})
        errs, navs = [], []
        pg.on('pageerror', lambda e: errs.append(str(e)))
        pg.on('dialog', lambda d: d.accept())
        pg.on('framenavigated', lambda f: navs.append(f.url))
        pg.goto('http://localhost:8098/')
        pg.wait_for_selector('input[type=password]')
        pg.fill('input[type=password]', 'demo-pass-1')
        pg.keyboard.press('Enter')
        pg.wait_for_selector('.top nav a[data-mc]', timeout=20000)
        pg.keyboard.press('7')
        pg.wait_for_selector('#mcGo', timeout=20000)
        pg.check('#mcEula')
        pg.click('#mcGo')
        pg.wait_for_selector('#mcCmd', timeout=20000)
        n0 = len(navs)
        pg.click('#mcCmd'); pg.keyboard.type('datapack list enabled'); pg.keyboard.press('Enter'); pg.wait_for_timeout(1200)
        if len(navs) != n0 or not pg.query_selector('#mcCmd'):
            fails.append('консоль перезавантажила сторінку')
        for sel in ('[data-mcev=grinch]', '[data-mcev=sky_gift]', '[data-mcdo=snow]'):
            pg.click(sel); pg.wait_for_timeout(600)
        pg.fill('#mcOpNick', 'Kent_123'); pg.click('#mcOpF button'); pg.wait_for_timeout(1200)
        if 'Kent_123' not in pg.inner_text('#mcPlayers'):
            fails.append('адмін за ніком не з\'явився')
        pg.wait_for_selector('#mcPgGo', timeout=10000)
        pg.click('#mcPgSize button[data-r="5000"]'); pg.click('#mcPgGo'); pg.wait_for_timeout(1500)
        if not pg.query_selector('[data-mcpg=cancel]'):
            fails.append('генерація світу не запустилась у панелі')
        if os.environ.get('SHOT'):
            pg.locator('#mcWorldW').screenshot(path=os.environ['SHOT'])
        if errs:
            fails.append('помилки JS: %s' % errs)
        b.close()
finally:
    srv.terminate()
print('майнкрафт у панелі:', 'OK' if not fails else fails)
sys.exit(1 if fails else 0)
