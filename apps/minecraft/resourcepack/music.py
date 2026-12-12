"""Новорічні платівки Хати: мелодії суспільного надбання (Щедрик — М. Леонтович, 1916; Jingle Bells — Дж. Пірпонт, 1857;
Deck the Halls і We Wish You a Merry Christmas — народні), синтезовані тут же: музична скринька + дзвіночки + бас.
Запис — наш власний, тож і він вільний. python3 music.py <тека> → <тека>/*.ogg (моно, щоб програвач звучав з місця)."""
import os
import subprocess
import sys

import numpy as np

SR = 44100
NOTE = {n: i for i, n in enumerate(['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B'])}
NOTE.update({'Db': 1, 'Eb': 3, 'Gb': 6, 'Ab': 8, 'Bb': 10})


def hz(n):
    """'A4' → 440, 'Bb3' → …"""
    name, octv = n[:-1], int(n[-1])
    return 440.0 * 2 ** ((NOTE[name] + 12 * (octv + 1) - 69) / 12)


def tone(f, dur, kind='box', vel=1.0):
    t = np.arange(int(SR * dur)) / SR
    if kind == 'box':          # музична скринька: металеві обертони, швидке згасання
        w = (np.sin(2 * np.pi * f * t) + 0.45 * np.sin(2 * np.pi * f * 2.0 * t) * np.exp(-t * 6)
             + 0.25 * np.sin(2 * np.pi * f * 3.01 * t) * np.exp(-t * 9) + 0.12 * np.sin(2 * np.pi * f * 5.4 * t) * np.exp(-t * 14))
        env = np.exp(-t * 3.2) * np.minimum(1, t * 400)
    elif kind == 'bell':       # дзвін: негармонічні обертони, довгий хвіст
        w = sum(a * np.sin(2 * np.pi * f * r * t) * np.exp(-t * d) for r, a, d in
                ((1, 1, 1.6), (2.0, .6, 2.4), (2.76, .4, 3.2), (5.4, .25, 5), (8.93, .12, 7)))
        env = np.minimum(1, t * 300)
    elif kind == 'bass':       # м'який бас
        w = np.sin(2 * np.pi * f * t) + 0.3 * np.sin(2 * np.pi * f * 2 * t)
        env = np.exp(-t * 1.8) * np.minimum(1, t * 80)
    else:                      # pad — тихі тягучі акорди
        w = sum(np.sin(2 * np.pi * f * d * t + p) for d, p in ((1, 0), (1.003, 1), (0.997, 2))) / 3
        env = np.minimum(1, t * 3) * np.minimum(1, (dur - t) * 3)
    return w * env * vel


def sleigh(dur, vel=0.25, seed=0):
    """Бубонці: короткі сплески шуму, відфільтровані вгору."""
    rng = np.random.default_rng(seed)
    n = int(SR * dur)
    x = rng.standard_normal(n)
    x = np.diff(np.concatenate([[0], x]))               # проста висока частота
    t = np.arange(n) / SR
    return x * np.exp(-t * 18) * vel


class Song:
    def __init__(self, bpm, beats):
        self.spb = 60 / bpm
        self.buf = np.zeros(int(SR * (beats * self.spb + 4)))

    def add(self, at, sig):
        i = int(SR * at * self.spb)
        j = min(len(self.buf), i + len(sig))
        self.buf[i:j] += sig[:j - i]

    def line(self, notes, start=0, kind='box', vel=1.0, legato=1.6):
        """notes: [('E5', 1), ('R', 0.5), ...] — нота й тривалість у долях."""
        t = start
        for n, d in notes:
            if n != 'R':
                for nn in n.split('+'):
                    self.add(t, tone(hz(nn), max(d * self.spb * legato, 0.25), kind, vel))
            t += d
        return t

    def save(self, path):
        x = self.buf
        # проста «кімната»: кілька відлунь
        out = x.copy()
        for dl, g in ((0.031, .35), (0.047, .28), (0.073, .2), (0.11, .14), (0.17, .08)):
            k = int(SR * dl)
            out[k:] += x[:-k] * g
        out = out[:int(np.nonzero(np.abs(out) > 1e-4)[0][-1]) + SR // 2] if np.any(np.abs(out) > 1e-4) else out
        out = out / np.max(np.abs(out)) * 0.85
        fade = np.minimum(1, (len(out) - np.arange(len(out))) / (SR * 1.5))
        pcm = (out * fade * 32767).astype('<i2').tobytes()
        subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 's16le', '-ar', str(SR), '-ac', '1', '-i', '-',
                        '-c:a', 'libvorbis', '-q:a', '4', path], input=pcm, check=True)
        return len(out) / SR


def P(s):
    """'E5:1 E5:1 E5:2' → [('E5',1.0), …]"""
    return [(x.split(':')[0], float(x.split(':')[1])) for x in s.split()]


def shchedryk():
    s = Song(150, 3 * 40)
    ost = P('Bb4:1 A4:0.5 Bb4:0.5 G4:1')                       # знаменитий мотив «Щедрик, щедрик, щедрівочка»
    hi = P('D5:1 C5:0.5 D5:0.5 Bb4:1')
    bass = ['G3', 'F3', 'Eb3', 'D3']
    t = 0
    for i in range(8):                                           # мотив сам
        s.line(ost, t, vel=0.9)
        t += 3
    for i in range(8):                                           # + бас, що спускається
        s.line(ost, t, vel=0.8)
        s.line([(bass[(i // 2) % 4], 3)], t, 'bass', 0.6)
        t += 3
    for i in range(8):                                           # + верхній голос
        s.line(ost, t, vel=0.7)
        s.line(hi, t, 'box', 0.75)
        s.line([(bass[(i // 2) % 4], 3)], t, 'bass', 0.6)
        t += 3
    run = P('G5:1 F5:0.5 Eb5:0.5 D5:1 C5:1 Bb4:0.5 A4:0.5 G4:1 ') * 1   # «дзінь-дзінь» донизу
    for i in range(4):
        s.line(run, t, 'bell', 0.5)
        s.line(ost, t, vel=0.7)
        s.line(ost, t + 3, vel=0.7)
        s.line([(bass[i % 4], 6)], t, 'bass', 0.6)
        t += 6
    for i in range(6):                                           # затихаємо
        s.line(ost, t, vel=0.8 - i * 0.12)
        t += 3
    s.line([('G4+Bb4+D5', 3)], t, 'bell', 0.6)
    s.line([('G2', 3)], t, 'bass', 0.7)
    return s


def jingle():
    ch = P('E5:1 E5:1 E5:2 E5:1 E5:1 E5:2 E5:1 G5:1 C5:1.5 D5:0.5 E5:4 F5:1 F5:1 F5:1.5 F5:0.5 F5:1 E5:1 E5:1 E5:0.5 E5:0.5 '
           'E5:1 D5:1 D5:1 E5:1 D5:2 G5:2 E5:1 E5:1 E5:2 E5:1 E5:1 E5:2 E5:1 G5:1 C5:1.5 D5:0.5 E5:4 F5:1 F5:1 F5:1.5 F5:0.5 '
           'F5:1 E5:1 E5:1 E5:0.5 E5:0.5 G5:1 G5:1 F5:1 D5:1 C5:4')
    beats = sum(d for _, d in ch)
    s = Song(168, beats * 2 + 8)
    chords = ['C3', 'C3', 'C3', 'C3', 'F3', 'C3', 'D3', 'G3', 'C3', 'C3', 'C3', 'C3', 'F3', 'C3', 'G3', 'C3']
    for rep in range(2):
        t0 = rep * beats
        s.line(ch, t0, 'box' if rep == 0 else 'bell', 0.9 if rep == 0 else 0.55)
        if rep:
            s.line(ch, t0, 'box', 0.6)
        for i, c in enumerate(chords):
            s.line([(c, 2), (c[0] + '2', 2)], t0 + i * 4, 'bass', 0.55)
        for b in range(int(beats * 2)):                          # бубонці на кожну пів-долю
            s.add(t0 + b / 2, sleigh(0.2, 0.22 if b % 2 == 0 else 0.12, b + rep * 1000))
    s.line([('C5+E5+G5', 4)], beats * 2, 'bell', 0.6)
    s.line([('C3', 4)], beats * 2, 'bass', 0.7)
    return s


def deck():
    a = P('G5:1.5 F5:0.5 E5:1 D5:1 C5:1 D5:1 E5:1 C5:1 D5:0.5 E5:0.5 F5:0.5 D5:0.5 E5:1.5 D5:0.5 C5:1 B4:1 C5:2')
    b = P('D5:1.5 E5:0.5 F5:1 D5:1 E5:1.5 F5:0.5 G5:1 D5:1 E5:0.5 F#5:0.5 G5:1 A5:0.5 B5:0.5 C6:1 B5:1 A5:1 G5:2')
    c = P('G5:1.5 F5:0.5 E5:1 D5:1 C5:1 D5:1 E5:1 C5:1 A5:0.5 A5:0.5 A5:0.5 A5:0.5 G5:1.5 F5:0.5 E5:1 D5:1 C5:2')
    song = a + a + b + c
    beats = sum(d for _, d in song)
    s = Song(132, beats * 2 + 6)
    bassl = P('C3:4 G2:4 C3:4 G2:2 C3:2') * 2 + P('G2:4 C3:4 D3:4 G2:4') + P('C3:4 G2:4 F2:4 G2:2 C3:2')
    for rep in range(2):
        t0 = rep * beats
        s.line(song, t0, 'box', 0.9)
        if rep:
            s.line([(n[:-1] + str(int(n[-1]) - 1), d) if n != 'R' else (n, d) for n, d in song], t0, 'bell', 0.35)
        s.line(bassl, t0, 'bass', 0.55)
    s.line([('C5+E5+G5+C6', 4)], beats * 2, 'bell', 0.6)
    return s


def wish():
    m = P('D4:1 G4:1 G4:0.5 A4:0.5 G4:0.5 F#4:0.5 E4:1 E4:1 E4:1 A4:1 A4:0.5 B4:0.5 A4:0.5 G4:0.5 F#4:1 D4:1 D4:1 '
          'B4:1 B4:0.5 C5:0.5 B4:0.5 A4:0.5 G4:1 E4:1 D4:0.5 D4:0.5 E4:1 A4:1 F#4:1 G4:2')
    m = [(n[:-1] + str(int(n[-1]) + 1), d) for n, d in m]      # на октаву вище — дзвінкіше
    beats = sum(d for _, d in m) + 1
    s = Song(126, beats * 3 + 6)
    bassl = P('R:1 G2:3 C3:3 A2:3 D3:3 B2:3 E3:3 C3:2 D3:1 G2:3')
    for rep in range(3):
        t0 = rep * beats
        s.line(m, t0, 'bell' if rep == 1 else 'box', 0.6 if rep == 1 else 0.9)
        s.line(bassl, t0, 'bass', 0.5)
        if rep == 2:
            s.line([(n[:-1] + str(int(n[-1]) + 1), d) if n != 'R' else (n, d) for n, d in m], t0, 'box', 0.35)
    s.line([('G4+B4+D5+G5', 4)], beats * 3, 'bell', 0.6)
    return s


SONGS = {'shchedryk': shchedryk, 'jingle_bells': jingle, 'deck_the_halls': deck, 'we_wish_you': wish}

if __name__ == '__main__':
    out = sys.argv[1] if len(sys.argv) > 1 else '.'
    os.makedirs(out, exist_ok=True)
    for k, fn in SONGS.items():
        print(k, '%.1f с' % fn().save(os.path.join(out, k + '.ogg')))
