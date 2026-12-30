#!/usr/bin/env python3
"""Звуки к рилсам последнего дня сезона: mognu-lastday-record.html (record) и mognu-lastday-tickets.html (tickets).

    python3 mognu-lastday-audio.py record|tickets <out.wav>
Сводка (голос + музыка «Сугроба» под голосом тише + эти звуки) — ffmpeg, команда в сообщении Claude.
"""
import sys
import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt

SR = 48000
MODE = sys.argv[1] if len(sys.argv) > 1 else "record"
DUR = 21.5 if MODE == "record" else 22.0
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
def tick():
    return click() * .5 + tone(2400, int(.05 * SR), .01) * .3


def countdown(at, n=6, step=.18):
    for j in range(n):
        place(tick() * .5, at + j * step)


if MODE == "record":
    # счётчик рекорда крутится, удар на 43 713
    for j in range(20):
        place(tick() * .25, .15 + j * .095)
    place(boom() * .6, 2.15); place(chord(84, (0, 4, 7, 12), 1.0, .5) * .25, 2.2); place(sparkle(.8, 12) * .15, 2.25)
    place(pop(700) * .3, 2.3); place(pop(900) * .3, 2.5)                  # кубок и Могну
    place(pop(600) * .25, 3.6)
    place(whoosh(.4) * .2, 5.0); place(sweep(300, 900, .5) * .15, 5.15)   # «Побьёшь до полуночи?»
    place(whoosh(.4) * .2, 6.95)
    place(click() * .6, 7.75); place(pop(500, .2) * .2, 7.75)             # фигура встала
    place(boom() * .45, 8.2); place(chord(86, (0, 4, 7), .7, .3) * .25, 8.25)   # ряды сгорели
    place(sparkle(.6, 10) * .16, 8.3)
    place(chord(84, (0, 4, 7, 12), 1.0, .4) * .28, 9.1)                   # новый рекорд
    place(pop(800) * .3, 7.45)                                            # «365 дней»
    place(whoosh(.35) * .18, 10.15)
    for j in range(3):
        place(pop(800 + j * 200) * .28, 10.6 + j * .18)
    place(pop(500, .25) * .25, 11.4); place(sparkle(.8, 14) * .18, 11.5)
    for j in range(3):
        place(pop(1100 + j * 150, .12) * .22, 12.0 + j * .15)
    place(whoosh(.35) * .2, 13.9); place(boom() * .5, 14.05)
    countdown(14.4, 7, .2)
    place(whoosh(.4) * .2, 15.75); place(pop(700) * .3, 15.85); place(sparkle(.6, 10) * .15, 16.0)
    place(boom() * .55, 18.3); place(chord(84, (0, 4, 7, 12), 2.0, .9) * .26, 18.4); place(sparkle(1.6, 22) * .18, 18.45)
    for j in range(16):
        place(click() * .12, 18.5 + j * .08)
    place(pop(800) * .3, 18.7); place(pop(1100) * .28, 19.2)
else:
    place(sweep(900, 600, .5) * .06, .05)                                # «Тсс…»
    place(pop(700) * .25, .1)
    place(whoosh(1.0) * .22, 1.5); place(pop(1200, .12) * .2, 2.4)        # билет в камеру
    place(whoosh(.35) * .18, 2.65)
    for j in range(3):
        place(pop(700 + j * 150) * .28, 3.4 + j * .35)
        place(chord(84 + j * 2, (0, 4, 7), .6, .25) * .2, 3.9 + j * .35)
    place(sparkle(.8, 14) * .16, 4.6)
    place(whoosh(.35) * .18, 6.5)
    for j in range(7):
        place(pop(600 + j * 90, .12) * .16, 7.1 + j * .08)
    place(chord(86, (0, 4, 7, 12), .8, .35) * .25, 8.2)                   # «ТВОЙ»
    place(sweep(300, 1400, 1.2) * .14, 8.5)                               # шкала шансов
    place(pop(1000) * .3, 9.4); place(sparkle(.6, 10) * .16, 9.45)
    place(whoosh(.35) * .18, 10.45)
    place(pop(700) * .28, 11.3); place(pop(900) * .28, 12.3)
    place(ding(91) * .25, 13.95)                                          # ключ
    place(whoosh(.4) * .2, 15.75); place(boom() * .5, 15.95)
    countdown(16.3, 9, .2)
    place(boom() * .55, 18.6); place(chord(84, (0, 4, 7, 12), 2.0, .9) * .26, 18.7); place(sparkle(1.6, 22) * .18, 18.75)
    for j in range(16):
        place(click() * .12, 18.8 + j * .08)
    place(pop(800) * .3, 19.0); place(pop(1100) * .28, 19.5)

out = out / max(1e-9, np.max(np.abs(out))) * .9
wavfile.write(sys.argv[2] if len(sys.argv) > 2 else 'sfx.wav', SR, (out * 32767).astype(np.int16))
