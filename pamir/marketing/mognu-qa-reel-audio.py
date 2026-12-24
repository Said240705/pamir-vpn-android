#!/usr/bin/env python3
"""Звуки к рилсу «Могну отвечает на комментарии» (mognu-qa-reel.html): всплывающие комментарии, «ДА», касса, штамп, финал.

    python3 mognu-qa-reel-audio.py <out.wav>
Сводка (голос + музыка «Сугроба» под голосом тише + эти звуки) — ffmpeg, команда в сообщении Claude.
"""
import sys
import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt

SR = 48000
DUR = 60.0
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



def ding(f=88):
    """уведомление о комментарии: два коротких тона"""
    m = int(.5 * SR)
    return (tone(hz(f), m, .12) + np.pad(tone(hz(f + 5), m - 2400, .18), (2400, 0))) * .5


# крючок: шесть комментариев вылетают один за другим, Могну удивлён
place(sparkle(.8, 8, 100) * .12, .05)
for j in range(6):
    place(pop(700 + j * 120) * .28, .25 + j * .32)
place(whoosh(.4) * .2, 3.95)
place(pop(600) * .3, 4.98); place(sweep(500, 180, .6) * .12, 5.05)   # «самый странный» — загадочно вниз
# переходы между вопросами
for at in (6.45, 14.45, 22.1, 31.85, 38.55, 47.35, 56.2):
    place(whoosh(.35) * .2, at - .1)
# комментарии
for at in (7.3, 15.35, 24.05, 32.8, 39.35, 48.6):
    place(ding() * .32, at)
# 1 — «ДА», сайты оживают
place(boom() * .55, 9.2); place(chord(84, (0, 4, 7), .8, .3) * .25, 9.25)
place(whoosh(.4) * .14, 9.85)
place(click() * .6, 12.55); place(sweep(300, 1200, .4) * .14, 12.55)
for j in range(5):
    place(pop(900 + j * 150, .12) * .2, 12.6 + j * .18)
place(sparkle(.8, 12) * .16, 13.5)
# 2 — цена, кофе против Mognu
place(pop(500) * .3, 16.45); place(sparkle(.7, 12, 98) * .22, 16.5)
place(pop(700) * .25, 19.1); place(pop(1000) * .28, 19.6); place(chord(86, (0, 4, 7), .6, .25) * .18, 19.65)
place(pop(1200, .12) * .22, 20.2)
# 3 — банк закрыт → «Домой» → открыт
place(sweep(400, 200, .4) * .14, 22.4)
place(pop(400, .25) * .2, 24.6)
place(click() * .6, 26.95); place(sweep(300, 1400, .35) * .15, 26.97)
place(chord(84, (0, 4, 7, 12), 1.0, .4) * .26, 30.2); place(sparkle(.9, 14) * .18, 30.25)
# 4 — ночь, Могну отвечает
place(tone(hz(57), int(1.2 * SR), .6) * .18, 32.0)
place(pop(800) * .3, 34.8); place(pop(1100) * .3, 35.45)
place(pop(900, .12) * .22, 36.15); place(pop(1300, .12) * .24, 36.9); place(ding(91) * .24, 37.4)
# 5 — штамп «ПРАВДА!», игра, кубок
place(boom() * .7, 41.65); place(click() * .8, 41.66)
place(pop(800) * .26, 42.3)
for j in range(5):
    place(click() * .3, 42.6 + j * .2)                       # блоки игры
for j, n in enumerate((72, 76, 79, 84)):
    place(tone(hz(n), int(.5 * SR), .25) * .22, 44.1 + j * .11)
place(chord(84, (0, 4, 7, 12), 1.3, .6) * .26, 44.55); place(sparkle(1.1, 18) * .18, 44.6)
# 6 — «настоящий?» — пауза, подмигивание, «самый настоящий»
place(sweep(600, 250, .8) * .12, 48.7)
place(pop(700) * .3, 50.7); place(sparkle(.6, 8) * .18, 50.75)
place(boom() * .4, 53.6)
for j in range(4):
    place(pop(900 + j * 160, .12) * .24, 54.1 + j * .22)
# финал
place(boom() * .55, 56.3)
place(chord(84, (0, 4, 7, 12), 2.0, .9) * .28, 56.4)
place(sparkle(1.6, 22) * .18, 56.45)
for j in range(16):
    place(click() * .14, 56.5 + j * .08)

out = out / max(1e-9, np.max(np.abs(out))) * .9
wavfile.write(sys.argv[1] if len(sys.argv) > 1 else 'sfx.wav', SR, (out * 32767).astype(np.int16))
