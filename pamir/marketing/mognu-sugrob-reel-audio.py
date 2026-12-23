#!/usr/bin/env python3
"""Звуки к рилсу «Выиграй год VPN, играя в Сугроб» (mognu-sugrob-reel.html): удары, щелчки блоков, комбо, фанфары.

    python3 mognu-sugrob-reel-audio.py <out.wav>
Сводка (голос + музыка «Сугроба» под голосом тише + эти звуки) — ffmpeg, команда в сообщении Claude.
"""
import sys
import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt

SR = 48000
DUR = 30.6
N = int(SR * DUR)
rng = np.random.default_rng(27)


def lp(x, f): return sosfilt(butter(2, f / (SR / 2), 'low', output='sos'), x)
def hp(x, f): return sosfilt(butter(2, f / (SR / 2), 'high', output='sos'), x)
def hz(m): return 440 * 2 ** ((m - 69) / 12)


def env(n, a=.005, r=.2):
    t = np.arange(n) / SR
    return np.minimum(1, t / max(a, 1e-4)) * np.exp(-t / r)


def tone(f, n, r=.3, a=.005):
    t = np.arange(n) / SR
    return np.sin(2 * np.pi * f * t) * env(n, a, r)


out = np.zeros(N)


def place(x, t, g=1.0):
    i = int(t * SR)
    j = min(N, i + len(x))
    if 0 <= i < N:
        out[i:j] += x[:j - i] * g


def boom():
    m = int(.6 * SR); tt = np.arange(m) / SR
    return (np.sin(2 * np.pi * np.cumsum(45 + 150 * np.exp(-tt * 22)) / SR) * np.exp(-tt * 5)
            + lp(rng.standard_normal(m), 2500) * np.exp(-tt * 10) * .4)


def whoosh(d=.45):
    m = int(d * SR); tt = np.arange(m) / SR
    return hp(rng.standard_normal(m), 1200) * np.sin(np.pi * tt / d) ** 2


def pop(f=900, d=.18):
    m = int(d * SR); tt = np.arange(m) / SR
    return np.sin(2 * np.pi * np.cumsum(f + 600 * tt / d) / SR) * env(m, .002, .05)


def click():
    m = int(.05 * SR)
    return lp(rng.standard_normal(m), 3000) * env(m, .0005, .012)


def chord(base, notes=(0, 4, 7), d=.9, r=.35):
    m = int(d * SR)
    return sum(tone(hz(base + x), m, r) for x in notes) / len(notes)


def sparkle(d=.6, n=10, base=96):
    m = int(d * SR); s = np.zeros(m)
    for j in range(n):
        f = hz(base + rng.integers(0, 12)); i = int(rng.random() * (m - 4000))
        s[i:i + 4000] += tone(f, 4000, .05) * .5
    return s


def sweep(f0, f1, d):
    m = int(d * SR); tt = np.arange(m) / SR
    f = f0 + (f1 - f0) * (tt / d) ** 1.5
    return np.sin(2 * np.pi * np.cumsum(f) / SR) * np.sin(np.pi * tt / d) ** .5


# 0–3.1 шёпот: тихий блеск и два «поп» на надписях
place(sparkle(.8, 8, 100) * .12, .1)
place(pop(1100) * .25, 1.0)
place(pop(1300) * .28, 1.45)
# «Тогда играй!» — удар, поле падает
place(boom() * .7, 3.12)
place(whoosh(.35) * .25, 3.15)
place(boom() * .35, 3.55)
# «Это Сугроб»
place(whoosh() * .2, 4.05)
place(pop(800) * .25, 4.25)
for j in range(6):
    place(click() * .35, 5.0 + j * .45)
# игра: блоки падают, комбо
place(whoosh(.3) * .15, 8.3)
place(click() * .5, 9.55); place(click() * .4, 9.6)
place(chord(84) * .3, 9.86); place(sparkle() * .2, 9.9)
place(whoosh(.3) * .15, 10.0)
place(click() * .5, 10.68); place(click() * .4, 10.73)
place(chord(88, (0, 4, 7, 12)) * .34, 10.86); place(sparkle(.9, 16) * .22, 10.9)
for j in range(14):
    place(click() * .18, 10.95 + j * .09)                   # конфетти
# кубок — фанфары
place(whoosh() * .2, 12.3)
for j, n in enumerate((72, 76, 79, 84)):
    place(tone(hz(n), int(.5 * SR), .25) * .22, 12.5 + j * .11)
place(chord(84, (0, 4, 7, 12), 1.4, .6) * .28, 12.95)
place(sparkle(1.2, 18) * .18, 13.0)
# «А сам Mognu?»
place(pop(700) * .3, 17.0); place(pop(1000) * .28, 17.15)
# телефон: щелчок кнопки и включение
place(whoosh() * .18, 17.9)
place(click() * .6, 19.0); place(sweep(300, 1200, .4) * .14, 19.0)
place(chord(84, (0, 7, 12), .7, .3) * .22, 19.15)
# спидометр, белые списки, «работает»
place(sweep(200, 1500, .85) * .16, 20.05)
place(pop(900) * .26, 21.45)
place(boom() * .45, 22.3); place(chord(86, (0, 4, 7), .7, .3) * .2, 22.35)
# подарок
place(whoosh() * .18, 23.8)
for j in range(6):
    place(click() * .25, 23.95 + j * .04)                   # коробка трясётся
place(pop(600) * .35, 24.2); place(sparkle(1.0, 18) * .22, 24.22)
# финал
place(whoosh() * .22, 26.65)
place(boom() * .55, 26.85)
place(chord(84, (0, 4, 7, 12), 1.8, .8) * .26, 27.0)
place(sparkle(1.4, 20) * .16, 27.1)

out = out / max(1e-9, np.max(np.abs(out))) * .9
wavfile.write(sys.argv[1] if len(sys.argv) > 1 else 'sfx.wav', SR, (out * 32767).astype(np.int16))
