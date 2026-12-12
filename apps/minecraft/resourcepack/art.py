"""Новорічні картини Хати — піксель-арт, 16 пікселів на блок, як у ванільних картин. Малюється кодом, тож усе наше.
Картини гра не анімує (стрічка кадрів показалась би стиснутою) — build.py бере перший кадр; анімація лише в предметів (бенгальський вогник).
python3 art.py <тека> → <тека>/<назва>.png (+ .png.mcmeta)."""
import json
import math
import os
import random
import sys

from PIL import Image

PX = 16
NAVY = [(10, 20, 48), (14, 28, 62), (20, 38, 78)]
SNOW = (236, 244, 255)
SNOW2 = (196, 214, 238)
GOLD = (255, 204, 64)
GOLD2 = (255, 238, 150)
RED = (214, 36, 44)
RED2 = (255, 110, 100)
GREEN = (28, 110, 52)
GREEN2 = (54, 150, 74)
GREEN3 = (18, 74, 38)
BLUE = (60, 140, 255)
BLUE2 = (150, 200, 255)
BULBS = [(RED, RED2), (GOLD, GOLD2), ((40, 190, 80), (150, 255, 160)), (BLUE, BLUE2), ((220, 80, 220), (255, 170, 255))]


class Pic:
    def __init__(self, w, h, frames=1):
        self.w, self.h, self.n = w * PX, h * PX, frames
        self.fr = [Image.new('RGB', (self.w, self.h)) for _ in range(frames)]

    def px(self, x, y, c, f=None):
        if 0 <= x < self.w and 0 <= y < self.h:
            for i in (range(self.n) if f is None else [f]):
                self.fr[i].putpixel((int(x), int(y)), c)

    def rect(self, x0, y0, x1, y1, c, f=None):
        for y in range(int(y0), int(y1) + 1):
            for x in range(int(x0), int(x1) + 1):
                self.px(x, y, c, f)

    def get(self, x, y, f=0):
        return self.fr[f].getpixel((int(x), int(y)))

    def sky(self, seed=1, stars=True, grad=True):
        r = random.Random(seed)
        for y in range(self.h):
            c = NAVY[min(2, y * 3 // self.h)] if grad else NAVY[0]
            for x in range(self.w):
                self.px(x, y, c)
        if stars:
            for _ in range(self.w * self.h // 60):
                x, y = r.randrange(self.w), r.randrange(self.h)
                for f in range(self.n):
                    tw = r.random()
                    self.px(x, y, SNOW if tw > 0.4 else SNOW2 if tw > 0.15 else NAVY[1], f)

    def snowfall(self, seed=2, dens=40):
        r = random.Random(seed)
        flakes = [(r.randrange(self.w), r.randrange(self.h)) for _ in range(self.w * self.h // dens)]
        for f in range(self.n):
            for x, y in flakes:
                yy = (y + f * self.h // max(self.n, 1) // 2) % self.h
                xx = (x + (f % 2)) % self.w
                self.px(xx, yy, SNOW if (x + y) % 3 else SNOW2, f)

    def ground(self, top, seed=3):
        r = random.Random(seed)
        for x in range(self.w):
            t = top + (1 if r.random() < 0.3 else 0)
            self.rect(x, t, x, self.h - 1, SNOW)
            self.px(x, t, SNOW2)

    def frame(self, c1=(92, 58, 30), c2=(140, 92, 48)):
        for x in range(self.w):
            self.px(x, 0, c2)
            self.px(x, self.h - 1, c1)
        for y in range(self.h):
            self.px(0, y, c2)
            self.px(self.w - 1, y, c1)

    def bulb(self, x, y, k, lit, f):
        c, hi = BULBS[k % len(BULBS)]
        if lit:
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 2), (-1, 1), (1, 1)):   # ореол
                bx, by = x + dx, y + dy
                if 0 <= bx < self.w and 0 <= by < self.h:
                    b = self.get(bx, by, f)
                    self.px(bx, by, tuple(min(255, (a + 2 * cc) // 3) for a, cc in zip(b, c)), f)
        self.px(x, y - 1, (70, 70, 70), f)
        self.px(x, y, hi if lit else c, f)
        self.px(x, y + 1, c if lit else tuple(v * 2 // 3 for v in c), f)

    def save(self, out, name, frametime=10):
        if self.n == 1:
            self.fr[0].save(os.path.join(out, name + '.png'))
            return
        strip = Image.new('RGB', (self.w, self.h * self.n))
        for i, im in enumerate(self.fr):
            strip.paste(im, (0, i * self.h))
        strip.save(os.path.join(out, name + '.png'))
        with open(os.path.join(out, name + '.png.mcmeta'), 'w') as f:
            json.dump({'animation': {'frametime': frametime, 'interpolate': False}}, f)


FONT = {  # 5×7, лише потрібні літери
    'З': ['01110', '10001', '00001', '00110', '00001', '10001', '01110'],
    'Н': ['10001', '10001', '10001', '11111', '10001', '10001', '10001'],
    'О': ['01110', '10001', '10001', '10001', '10001', '10001', '01110'],
    'В': ['11110', '10001', '10001', '11110', '10001', '10001', '11110'],
    'И': ['10001', '10001', '10011', '10101', '11001', '10001', '10001'],
    'М': ['10001', '11011', '10101', '10101', '10001', '10001', '10001'],
    'Р': ['11110', '10001', '10001', '11110', '10000', '10000', '10000'],
    'К': ['10001', '10010', '10100', '11000', '10100', '10010', '10001'],
    '!': ['1', '1', '1', '1', '1', '0', '1'],
    '2': ['01110', '10001', '00001', '00010', '00100', '01000', '11111'],
    '0': ['01110', '10001', '10011', '10101', '11001', '10001', '01110'],
    '7': ['11111', '00001', '00010', '00100', '01000', '01000', '01000'],
    ' ': ['000', '000', '000', '000', '000', '000', '000'],
}


def text(p, s, y, c, shadow=(6, 12, 30)):
    w = sum(len(FONT[ch][0]) + 1 for ch in s) - 1
    x = (p.w - w) // 2
    for ch in s:
        g = FONT[ch]
        for gy, row in enumerate(g):
            for gx, b in enumerate(row):
                if b == '1':
                    p.px(x + gx + 1, y + gy + 1, shadow)
                    p.px(x + gx, y + gy, c)
        x += len(g[0]) + 1


def garland(w):
    """Гірлянда на всю ширину: дріт провисає між блоками, лампочки мерехтять хвилею."""
    p = Pic(w, 1, 4)
    p.sky(seed=w)
    p.snowfall(seed=w + 7, dens=55)
    pts = []
    for x in range(p.w):
        seg = x % PX
        y = 3 + round(6 * math.sin(math.pi * seg / PX))           # провис між «цвяхами»
        pts.append((x, y))
        p.px(x, y, GREEN3)
        p.px(x, y + 1, (12, 50, 26))
    for b in range(PX, p.w, PX):                                   # цвяхи-кріплення
        p.px(b, 2, (150, 150, 160))
    k = 0
    for x in range(3, p.w - 2, 4):
        y = pts[x][1] + 2
        for f in range(4):
            p.bulb(x, y, k, (k + f) % 4 in (0, 1), f)
        k += 1
    return p


def wreath():
    p = Pic(2, 2, 3)
    p.sky(seed=5)
    cx, cy = 15.5, 14.5
    r = random.Random(4)
    for y in range(p.h):
        for x in range(p.w):
            d = math.hypot(x - cx, y - cy)
            if 6.5 <= d <= 12:
                c = GREEN2 if r.random() < 0.35 else GREEN if r.random() < 0.8 else GREEN3
                p.px(x, y, c)
    spots = [(cx + 9 * math.cos(a), cy + 9 * math.sin(a)) for a in [i * 2 * math.pi / 14 for i in range(14)]]
    for i, (x, y) in enumerate(spots):
        if y > cy + 6:
            continue
        for f in range(3):
            if i % 2:
                p.px(x, y, RED, f)
                p.px(x + 1, y, RED2, f)
            else:
                p.bulb(int(x), int(y), i // 2, (i // 2 + f) % 3 != 0, f)
    # бант
    p.rect(12, 23, 19, 26, RED)
    p.rect(9, 22, 12, 27, RED)
    p.rect(19, 22, 22, 27, RED)
    p.rect(14, 23, 17, 26, RED2)
    p.rect(12, 27, 13, 30, RED)
    p.rect(18, 27, 19, 30, RED)
    return p


def tree():
    p = Pic(2, 3, 4)
    p.sky(seed=11)
    p.ground(40)
    cx = 16
    layers = [(8, 15, 5), (14, 23, 8), (21, 32, 11), (29, 40, 13)]
    r = random.Random(9)
    for top, bot, half in layers:
        for y in range(top, bot):
            hw = 1 + (y - top) * half // (bot - top)
            for x in range(cx - hw, cx + hw):
                c = GREEN if r.random() < 0.7 else GREEN2
                if x == cx - hw or y == bot - 1:
                    c = GREEN3
                if (y == bot - 1 or x == cx - hw) and r.random() < 0.5:
                    c = SNOW                                         # сніг на лапах
                p.px(x, y, c)
    p.rect(cx - 2, 40, cx + 1, 43, (96, 60, 30))
    # зірка
    for f in range(4):
        c = GOLD2 if f % 2 else GOLD
        p.rect(cx - 1, 4, cx, 7, c, f)
        p.px(cx - 2, 5, c, f)
        p.px(cx + 1, 5, c, f)
        p.px(cx - 1, 3, c, f)
        p.px(cx, 3, c, f)
        if f % 2:
            for d in (-3, 2):
                p.px(cx + d, 5, GOLD2, f)
    # гірлянда спіраллю
    k = 0
    for top, bot, half in layers:
        for y in range(top + 2, bot - 1, 3):
            hw = 1 + (y - top) * half // (bot - top)
            x = cx - hw + 2 + (k * 5) % max(1, 2 * hw - 3)
            for f in range(4):
                p.bulb(x, y, k, (k + f) % 4 < 2, f)
            k += 1
    # подарунки
    for x0, c, rib in ((5, RED, GOLD), (23, BLUE, SNOW), (19, (40, 170, 80), RED)):
        p.rect(x0, 39, x0 + 4, 43, c)
        p.rect(x0 + 2, 39, x0 + 2, 43, rib)
        p.rect(x0, 41, x0 + 4, 41, rib)
        p.px(x0 + 1, 38, rib)
        p.px(x0 + 3, 38, rib)
    return p


def happy():
    p = Pic(4, 2, 3)
    p.sky(seed=21, stars=False)
    r0 = random.Random(5)
    for _ in range(40):                                              # зірки лише по краях, не за написом
        x, y = r0.randrange(p.w), r0.randrange(p.h)
        if x < 14 or x > 50:
            p.px(x, y, SNOW if r0.random() < 0.6 else SNOW2)
    text(p, 'З НОВИМ', 4, SNOW)
    text(p, 'РОКОМ!', 13, GOLD)
    text(p, '2027', 22, RED2)
    r = random.Random(3)
    bursts = [(8, 8, RED2), (56, 7, BLUE2), (10, 25, GOLD2), (55, 25, (150, 255, 160))]
    for f in range(3):
        for i, (x, y, c) in enumerate(bursts):
            rad = (f + i) % 3 + 1
            for a in range(8):
                ang = a * math.pi / 4
                p.px(x + round(rad * math.cos(ang)), y + round(rad * math.sin(ang)), c, f)
            p.px(x, y, SNOW, f)
    return p


def snowman():
    p = Pic(1, 2, 2)
    p.sky(seed=31)
    p.snowfall(seed=32, dens=30)
    p.ground(28)
    for cy, rad in ((23, 5.2), (15, 4.0), (8, 3.0)):
        for y in range(p.h):
            for x in range(p.w):
                d = math.hypot(x - 7.5, y - cy)
                if d <= rad:
                    p.px(x, y, SNOW if x < 9 or d < rad - 1.2 else SNOW2)
    p.px(6, 7, (20, 20, 20))
    p.px(9, 7, (20, 20, 20))
    p.rect(8, 9, 10, 9, (255, 130, 20))                              # морква
    p.rect(4, 11, 11, 12, RED)                                       # шарф
    p.rect(9, 13, 10, 15, RED)
    for y in (14, 16, 18):
        p.px(7, y, (30, 30, 30))
    p.rect(4, 5, 11, 5, (30, 30, 40))                                # капелюх
    p.rect(5, 1, 10, 4, (30, 30, 40))
    p.rect(5, 4, 10, 4, RED)
    return p


def line(p, x0, y0, x1, y1, c, f=None):
    n = max(abs(x1 - x0), abs(y1 - y0), 1)
    for i in range(n + 1):
        p.px(round(x0 + (x1 - x0) * i / n), round(y0 + (y1 - y0) * i / n), c, f)


def swallow():
    """«Щедрик, щедрик, щедрівочка, прилетіла ластівочка» — ластівка летить на світанку, навколо ноти."""
    p = Pic(2, 1)
    for y in range(p.h):
        for x in range(p.w):
            p.px(x, y, (70 + y * 6, 110 + y * 6, 190 - y * 2) if y < 11 else (250, 190 - (y - 11) * 8, 140))
    ink, belly = (18, 22, 52), (240, 236, 226)
    for y in range(p.h):                                             # тіло — витягнутий овал
        for x in range(p.w):
            if ((x - 15.5) / 5.5) ** 2 + ((y - 8.5) / 2.2) ** 2 <= 1:
                p.px(x, y, belly if y >= 9 else ink)
    for y in range(p.h):                                             # голова
        for x in range(p.w):
            if math.hypot(x - 21, y - 7.5) <= 2.1:
                p.px(x, y, ink)
    p.px(21, 9, RED)
    p.px(22, 9, RED)
    p.px(20, 9, RED)
    p.px(22, 7, SNOW)
    p.px(24, 8, (60, 50, 40))                                        # дзьоб
    for d in range(3):                                               # крила, відведені назад
        line(p, 16, 7 + d // 2, 8 - d, 1 + d, ink)
        line(p, 15, 9, 9 - d, 14 - d // 2, ink)
    line(p, 10, 8, 2, 5, ink)                                        # роздвоєний хвіст
    line(p, 10, 9, 2, 12, ink)
    line(p, 10, 8, 4, 6, ink)
    line(p, 10, 9, 4, 11, ink)
    for nx, ny in ((26, 3), (28, 8), (3, 1)):                        # ноти
        p.rect(nx, ny + 3, nx + 1, ny + 4, GOLD)
        p.rect(nx + 1, ny, nx + 1, ny + 3, GOLD)
        p.px(nx + 2, ny, GOLD)
        p.px(nx + 2, ny + 1, GOLD)
    return p


def gingerbread():
    p = Pic(1, 1)
    p.rect(0, 0, 15, 15, (150, 30, 36))
    for i in range(0, 16, 4):
        p.px(i, i % 8, RED2)
    br, ic = (168, 100, 46), SNOW
    p.rect(6, 1, 9, 4, br)
    p.rect(5, 5, 10, 10, br)
    p.rect(2, 6, 13, 7, br)
    p.rect(5, 11, 6, 14, br)
    p.rect(9, 11, 10, 14, br)
    for x, y in ((7, 2), (8, 2), (7, 4), (8, 4), (7, 6), (7, 8), (2, 6), (13, 6), (5, 14), (10, 14)):
        p.px(x, y, ic)
    p.px(6, 3, ic)
    p.px(9, 3, ic)
    return p


def ornament():
    p = Pic(1, 1)
    p.rect(0, 0, 15, 15, GREEN3)
    for y in range(16):
        for x in range(16):
            d = math.hypot(x - 7.5, y - 9)
            if d <= 5.5:
                p.px(x, y, RED if d > 2 else RED2)
    p.px(5, 7, SNOW)
    p.px(6, 6, SNOW)
    p.rect(6, 9, 9, 9, GOLD)
    p.rect(7, 2, 8, 3, GOLD)
    p.px(7, 1, (150, 150, 160))
    p.px(8, 0, (150, 150, 160))
    return p


def fireworks():
    p = Pic(2, 2, 4)
    p.sky(seed=41)
    r = random.Random(2)
    for x in range(p.w):                                             # дахи міста
        hgt = [8, 8, 11, 11, 11, 6, 6, 9, 9, 13, 13, 7][x * 12 // p.w]
        p.rect(x, p.h - hgt, x, p.h - 1, (6, 10, 22))
    for _ in range(10):
        x, y = r.randrange(2, 30), r.randrange(22, 30)
        if p.get(x, y) == (6, 10, 22):
            p.px(x, y, GOLD)
    shells = [(8, 8, RED2), (22, 6, GOLD2), (16, 13, BLUE2), (27, 14, (255, 170, 255)), (4, 15, GOLD2), (14, 4, (150, 255, 160))]
    for f in range(4):
        for i, (x, y, c) in enumerate(shells):
            st = (f + i * 3) % 4
            if st == 0:
                p.rect(x, y + 3, x, y + 5, SNOW2, f)
                continue
            rad = st * 2
            for a in range(12):
                ang = a * math.pi / 6
                p.px(x + round(rad * math.cos(ang)), y + round(rad * math.sin(ang)), c if st < 3 else SNOW2, f)
    return p


def mykolai():
    """Святий Миколай: червоні шати, біла борода, митра з хрестиком."""
    p = Pic(1, 2)
    p.sky(seed=51)
    p.ground(29)
    p.rect(5, 1, 10, 6, (230, 200, 60))                              # митра
    p.rect(6, 0, 9, 0, (230, 200, 60))
    p.rect(7, 2, 8, 5, RED)
    p.rect(6, 3, 9, 3, RED)
    p.rect(5, 7, 10, 10, (240, 200, 170))                            # обличчя
    p.px(6, 8, (40, 30, 30))
    p.px(9, 8, (40, 30, 30))
    p.rect(4, 10, 11, 15, SNOW)                                      # борода
    p.rect(5, 16, 10, 17, SNOW2)
    p.rect(3, 13, 12, 28, RED)                                       # шати
    p.rect(7, 14, 8, 28, GOLD)
    p.rect(3, 13, 3, 28, (160, 20, 30))
    p.rect(4, 10, 11, 15, SNOW)
    p.rect(12, 6, 12, 28, (180, 140, 60))                            # посох
    p.rect(12, 5, 14, 5, (180, 140, 60))
    p.px(14, 6, (180, 140, 60))
    p.rect(1, 20, 2, 24, (150, 30, 36))                              # мішок
    p.rect(0, 22, 3, 27, (150, 30, 36))
    return p


def didukh():
    """Дідух — сніп пшениці, різдвяний оберіг, на тлі вишиванки."""
    p = Pic(1, 2)
    p.rect(0, 0, 15, 31, (245, 238, 225))
    for y in range(32):                                              # червоно-чорний орнамент по краях
        for x in (0, 1, 14, 15):
            p.px(x, y, RED if (x + y) % 4 < 2 else (25, 20, 20))
    wheat, dark = (230, 180, 60), (180, 130, 40)
    for i, x in enumerate(range(4, 12)):
        top = 3 + abs(7.5 - x) // 2
        p.rect(x, top + 6, x, 24, dark if i % 2 else wheat)
        for y in range(int(top), int(top) + 6):
            p.px(x + (1 if y % 2 else 0) * (1 if x < 8 else -1), y, wheat)
    p.rect(4, 17, 11, 18, RED)                                       # перев'язь
    p.rect(5, 24, 10, 29, dark)
    p.rect(6, 25, 9, 28, wheat)
    return p


# назва: (функція, ширина, висота, назва українською, як скрафтити: інгредієнти до картини)
PAINTINGS = {
    'garland_small': (lambda: garland(2), 2, 1, 'Гірлянда', ['minecraft:glowstone_dust', 'minecraft:string']),
    'garland': (lambda: garland(3), 3, 1, 'Гірлянда', ['minecraft:glowstone_dust', 'minecraft:glowstone_dust', 'minecraft:string']),
    'garland_long': (lambda: garland(4), 4, 1, 'Довга гірлянда',
                     ['minecraft:glowstone_dust', 'minecraft:glowstone_dust', 'minecraft:glowstone_dust', 'minecraft:string']),
    'wreath': (wreath, 2, 2, 'Різдвяний вінок', ['minecraft:spruce_leaves', 'minecraft:red_dye']),
    'tree': (tree, 2, 3, 'Ялинка', ['minecraft:spruce_sapling', 'minecraft:glowstone_dust']),
    'happy_new_year': (happy, 4, 2, 'З Новим роком!', ['minecraft:firework_rocket']),
    'snowman': (snowman, 1, 2, 'Сніговик', ['minecraft:snow_block', 'minecraft:carrot']),
    'shchedryk': (swallow, 2, 1, 'Щедрик', ['minecraft:feather', 'minecraft:note_block']),
    'gingerbread': (gingerbread, 1, 1, 'Пряничок', ['minecraft:cookie']),
    'ornament': (ornament, 1, 1, 'Ялинкова кулька', ['minecraft:glass', 'minecraft:red_dye']),
    'fireworks': (fireworks, 2, 2, 'Новорічна ніч', ['minecraft:gunpowder', 'minecraft:glowstone_dust']),
    'mykolai': (mykolai, 1, 2, 'Святий Миколай', ['minecraft:emerald']),
    'didukh': (didukh, 1, 2, 'Дідух', ['minecraft:wheat', 'minecraft:red_dye']),
}

if __name__ == '__main__':
    out = sys.argv[1] if len(sys.argv) > 1 else '.'
    os.makedirs(out, exist_ok=True)
    for k, (fn, w, h, *_rest) in PAINTINGS.items():
        pic = fn()
        assert (pic.w, pic.h) == (w * PX, h * PX), k
        pic.save(out, k, frametime=8)
        print(k, w, 'x', h, pic.n, 'кадр.')


def disc(label, accent):
    """Платівка 16×16 з прозорим тлом: чорний вініл, кольорова наліпка, сніжинка."""
    im = Image.new('RGBA', (16, 16), (0, 0, 0, 0))
    for y in range(16):
        for x in range(16):
            d = math.hypot(x - 7.5, y - 7.5)
            if d <= 7.2:
                c = (28, 28, 34) if int(d * 2) % 3 else (48, 48, 58)
                if d <= 3.3:
                    c = label
                if d <= 1.0:
                    c = (12, 12, 14)
                im.putpixel((x, y), c + (255,))
    for x, y in ((7, 5), (8, 5), (5, 7), (5, 8), (10, 7), (10, 8), (7, 10), (8, 10)):
        im.putpixel((x, y), accent + (255,))
    for x, y in ((3, 3), (4, 3), (3, 4)):                             # відблиск
        im.putpixel((x, y), (110, 110, 130, 255))
    return im


DISCS = {   # назва: (опис для підказки, наліпка, акцент, рецепт: нотний блок + …)
    'shchedryk': ('М. Леонтович — Щедрик', (40, 110, 220), GOLD, 'minecraft:feather'),
    'jingle_bells': ('Jingle Bells', RED, SNOW, 'minecraft:gold_nugget'),
    'deck_the_halls': ('Deck the Halls', (40, 160, 80), RED2, 'minecraft:sweet_berries'),
    'we_wish_you': ('We Wish You a Merry Christmas', GOLD, RED, 'minecraft:cookie'),
}


def _icon(draw):
    im = Image.new('RGBA', (16, 16), (0, 0, 0, 0))

    def px(x, y, c):
        if 0 <= x < 16 and 0 <= y < 16:
            im.putpixel((int(x), int(y)), tuple(c) + (255,))
    draw(px)
    return im


def _disk(px, cx, cy, r, c, c2=None, hl=None):
    for y in range(16):
        for x in range(16):
            d = math.hypot(x - cx, y - cy)
            if d <= r:
                px(x, y, c2 if c2 and (x - cx) + (y - cy) > r * 0.6 else c)
    if hl:
        px(cx - r * 0.45, cy - r * 0.45, hl)


def _bowl(px, food):
    for x in range(2, 14):
        px(x, 9, (120, 80, 40))
    for y, (a, b) in enumerate(((2, 13), (3, 12), (4, 11), (5, 10)), 10):
        for x in range(a, b + 1):
            px(x, y, (140, 94, 50) if y < 12 else (110, 72, 36))
    for x in range(3, 13):
        px(x, 8, food[x % len(food)])
    for x in range(5, 11):
        px(x, 7, food[(x + 2) % len(food)])


def mandarin():
    return _icon(lambda px: (_disk(px, 7.5, 9, 5.5, (255, 140, 20), (225, 105, 10), (255, 200, 120)),
                             [px(x, y, (40, 140, 50)) for x, y in ((8, 3), (9, 2), (10, 2), (9, 3), (7, 4))],
                             px(7, 3, (90, 60, 30))))


def kutia():   # пшениця, мак, мед
    return _icon(lambda px: (_bowl(px, [(230, 200, 120), (40, 30, 40), (240, 210, 140), (200, 160, 70)]),
                             px(7, 6, (250, 190, 40)), px(8, 6, (250, 190, 40))))


def olivie():
    return _icon(lambda px: _bowl(px, [(250, 240, 200), (230, 120, 40), (90, 170, 60), (250, 230, 120), (240, 235, 220)]))


def uzvar():   # сушені фрукти в пляшці
    def d(px):
        for y in range(4, 15):
            w = 1 if y < 7 else 3 if y in (7, 14) else 4
            for x in range(8 - w, 8 + w):
                px(x, y, (170, 90, 30) if y > 7 else (200, 220, 230))
        for y in range(2, 4):
            px(7, y, (120, 80, 40))
            px(8, y, (120, 80, 40))
        for x, y in ((6, 10), (9, 12), (7, 13), (9, 9)):
            px(x, y, (110, 40, 30))
        px(5, 8, (230, 230, 240))
    return _icon(d)


def cocoa():   # горнятко з маршмелоу
    def d(px):
        for y in range(6, 14):
            for x in range(3, 11):
                px(x, y, RED if y not in (8, 9) else SNOW)
        for x in range(4, 10):
            px(x, 6, (100, 55, 25))
        px(5, 5, SNOW)
        px(8, 5, SNOW)
        px(6, 5, (240, 220, 230))
        for y in range(8, 12):
            px(11, y, RED)
            px(12, y, RED)
        px(11, 9, (0, 0, 0))
        for x, y in ((5, 3), (6, 2), (8, 3), (9, 1)):
            px(x, y, (220, 220, 230))
    return _icon(d)


def gift_box():
    def d(px):
        for y in range(5, 15):
            for x in range(2, 14):
                px(x, y, RED if y > 6 else (240, 60, 60))
        for y in range(5, 15):
            px(7, y, GOLD)
            px(8, y, GOLD)
        for x in range(2, 14):
            px(x, 9, GOLD)
        for x, y in ((5, 3), (6, 4), (4, 4), (10, 3), (9, 4), (11, 4), (7, 4), (8, 4)):
            px(x, y, GOLD2)
    return _icon(d)


def adv_bg():
    """Тло вкладки досягнень: сніг з блискітками."""
    r = random.Random(7)
    im = Image.new('RGB', (16, 16), SNOW)
    for _ in range(18):
        im.putpixel((r.randrange(16), r.randrange(16)), SNOW2 if r.random() < 0.8 else (210, 230, 255))
    return im


# Святкова їжа: (назва, база, текстура, ситість, насичення, тривалість, анімація, ефекти, рецепт)
FOODS = {
    'mandarin': ('Мандаринка', 'minecraft:apple', mandarin, 4, 2.4, 1.0, 'eat', [], ['minecraft:apple', 'minecraft:orange_dye']),
    'kutia': ('Кутя', 'minecraft:mushroom_stew', kutia, 10, 12.0, 2.0, 'eat',
              [{'type': 'minecraft:apply_effects', 'effects': [{'id': 'minecraft:regeneration', 'duration': 200, 'amplifier': 0}]}],
              ['minecraft:wheat', 'minecraft:wheat', 'minecraft:honey_bottle', 'minecraft:poppy', 'minecraft:bowl']),
    'olivie': ("Олів'є", 'minecraft:mushroom_stew', olivie, 10, 10.0, 2.0, 'eat',
               [{'type': 'minecraft:apply_effects', 'effects': [{'id': 'minecraft:absorption', 'duration': 1200, 'amplifier': 0}]}],
               ['minecraft:potato', 'minecraft:carrot', 'minecraft:egg', 'minecraft:bowl']),
    'uzvar': ('Узвар', 'minecraft:honey_bottle', uzvar, 4, 4.0, 1.6, 'drink',
              [{'type': 'minecraft:apply_effects', 'effects': [{'id': 'minecraft:speed', 'duration': 2400, 'amplifier': 0}]}],
              ['minecraft:apple', 'minecraft:sweet_berries', 'minecraft:glass_bottle']),
    'cocoa': ('Гаряче какао', 'minecraft:mushroom_stew', cocoa, 6, 6.0, 1.6, 'drink',
              [{'type': 'minecraft:remove_effects', 'effects': 'minecraft:freezing'},
               {'type': 'minecraft:apply_effects', 'effects': [{'id': 'minecraft:regeneration', 'duration': 100, 'amplifier': 0}]}],
              ['minecraft:cocoa_beans', 'minecraft:milk_bucket', 'minecraft:sugar', 'minecraft:bowl']),
}


def sparkler():
    """Бенгальський вогник: дротина й іскри, що мерехтять (3 кадри — вертикальна стрічка)."""
    frames = []
    for f in range(3):
        r = random.Random(f * 13 + 5)
        im = Image.new('RGBA', (16, 16), (0, 0, 0, 0))
        for i in range(9):                                            # дротина по діагоналі
            im.putpixel((2 + i, 13 - i), (120, 120, 130, 255) if i < 5 else (60, 60, 60, 255))
        cx, cy = 11, 4
        im.putpixel((cx, cy), (255, 255, 230, 255))
        for _ in range(14):
            a, d = r.random() * 2 * math.pi, r.uniform(1, 4.5)
            x, y = round(cx + d * math.cos(a)), round(cy + d * math.sin(a))
            if 0 <= x < 16 and 0 <= y < 16:
                im.putpixel((x, y), (GOLD2 if d < 2.5 else GOLD if r.random() < 0.6 else (255, 150, 60)) + (255,))
        frames.append(im)
    strip = Image.new('RGBA', (16, 48), (0, 0, 0, 0))
    for i, im in enumerate(frames):
        strip.paste(im, (0, i * 16))
    return strip


def sleigh():
    """Сани Святого Миколая з оленем — 32×32, летять праворуч."""
    im = Image.new('RGBA', (32, 32), (0, 0, 0, 0))

    def px(x, y, c):
        if 0 <= x < 32 and 0 <= y < 32:
            im.putpixel((int(x), int(y)), tuple(c) + (255,))
    br, br2, wood = (130, 80, 40), (100, 60, 30), (90, 50, 20)
    # олень (праворуч)
    for x in range(21, 28):
        for y in range(14, 18):
            px(x, y, br)
    for x, y in ((27, 13), (28, 12), (29, 12), (28, 11), (29, 11), (30, 12)):    # голова
        px(x, y, br)
    px(29, 11, (20, 20, 20))
    for x, y in ((27, 10), (27, 9), (26, 8), (28, 9), (29, 8), (28, 7), (26, 9), (30, 9)):   # роги
        px(x, y, (200, 170, 120))
    for x in (21, 22, 26, 27):                                        # ноги в стрибку
        for d in range(3):
            px(x + (d if x > 24 else -d), 18 + d, br2)
    px(20, 14, (240, 240, 240))
    # упряж
    for x in range(14, 21):
        px(x, 17 + (x % 2), GOLD)
    # сани
    for x in range(3, 16):
        px(x, 22, wood)
        px(x + 1, 23, GOLD)
    px(16, 22, GOLD)
    px(17, 21, GOLD)
    for x in range(4, 15):
        for y in range(16, 22):
            px(x, y, RED if y > 16 else (240, 80, 80))
    for y in range(17, 22):
        px(4, y, GOLD)
    # Миколай: червоні шати, біла борода, золота митра
    for x in range(10, 14):
        for y in range(11, 16):
            px(x, y, RED)
    for x, y in ((11, 9), (12, 9), (11, 10), (12, 10)):
        px(x, y, (240, 200, 170))
    for x, y in ((10, 11), (11, 11), (12, 11), (13, 11), (11, 12), (12, 12)):
        px(x, y, SNOW)
    for x, y in ((11, 7), (12, 7), (11, 8), (12, 8), (11, 6)):
        px(x, y, (230, 200, 60))
    # мішок з подарунками
    for x in range(5, 9):
        for y in range(12, 16):
            px(x, y, (150, 30, 36))
    px(6, 11, GOLD)
    px(7, 11, (40, 160, 80))
    # іскри позаду
    r = random.Random(3)
    for _ in range(10):
        px(r.randrange(0, 4), r.randrange(14, 24), GOLD2 if r.random() < 0.5 else SNOW)
    return im
