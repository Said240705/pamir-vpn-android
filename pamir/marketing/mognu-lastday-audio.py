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


def sq(f, d, r=.08):
    """аркадный «пиксельный» звук: прямоугольная волна"""
    m = int(d * SR); tt = np.arange(m) / SR
    return np.sign(np.sin(2 * np.pi * f * tt)) * env(m, .002, r) * .5


def blip_up(base=72, n=4, step=.05):
    m = int((n * step + .2) * SR); s = np.zeros(m)
    for j in range(n):
        x = sq(hz(base + j * 4), .12, .05); i = int(j * step * SR); s[i:i + len(x)] += x
    return s


def ease(x):
    x = min(1.0, max(0.0, x)); return 1 - (1 - x) ** 3


if MODE == "record":
    place(boom() * .7, .35); place(sq(hz(48), .3, .15) * .35, .35)            # «43»
    place(boom() * .7, 1.47); place(sq(hz(52), .3, .15) * .35, 1.47)          # «713»
    place(blip_up(76) * .3, 2.5)                                             # «очков»
    place(sq(hz(84), .12) * .2, 3.4); place(sq(hz(84), .12) * .2, 3.5)        # мигание HIGH SCORE
    place(pop(700) * .3, 3.35); place(pop(900) * .28, 3.55)
    place(whoosh(.35) * .2, 5.0); place(boom() * .4, 5.25)
    place(pop(1000) * .25, 6.3)
    place(whoosh(.35) * .22, 7.0)
    TM = [7.35, 7.8, 8.25, 8.7]
    for j, x in enumerate(TM):
        place(click() * .7, x); place(sq(hz(60 + j * 3), .08) * .2, x)
        place(blip_up(72 + j * 3, 3 + j) * .28, x + .12)                         # ряд сгорел, комбо растёт
        place(sparkle(.4, 6, 96) * .14, x + .3)
    place(boom() * .5, 8.84); place(chord(88, (0, 4, 7, 12), .8, .35) * .28, 8.86)   # новый рекорд
    place(boom() * .75, 9.35); place(chord(84, (0, 4, 7, 12), 1.2, .5) * .3, 9.4); place(sparkle(1.0, 16) * .18, 9.4)
    place(whoosh(.35) * .2, 10.1); place(sq(hz(60), .2) * .25, 10.2)
    for j, x in enumerate((11.1, 11.4, 11.7)):
        place(whoosh(.25) * .15, x - .1); place(sq(hz(67 + j * 5), .15) * .3, x)
    place(pop(600) * .28, 12.6); place(pop(800) * .28, 12.75); place(blip_up(79) * .25, 12.7)
    for j in range(12):                                                    # тревога
        place(sq(hz(81 if j % 2 else 76), .14, .1) * .22, 14.0 + j * .15)
    place(boom() * .7, 14.0)
    for j in range(16):
        place(tick() * .45, 14.1 + j * .11)                                # секунды бегут
    place(whoosh(.4) * .22, 15.75); place(boom() * .45, 15.85)
    place(blip_up(72, 6, .06) * .3, 16.7)
    for j in range(5):
        place(sq(hz(84), .06) * .12, 17.0 + j * .33)                       # PRESS START
    place(boom() * .7, 18.6); place(chord(84, (0, 4, 7, 12), 2.0, .9) * .28, 18.65); place(sparkle(1.6, 22) * .18, 18.7)
    place(blip_up(76, 5) * .25, 19.0); place(pop(800) * .3, 19.35)
else:
    place(sweep(900, 600, .5) * .06, .05)                                  # «тсс»
    place(ding(88) * .3, .35); place(ding(91) * .3, 1.3)                   # сообщения
    for j in range(5):
        place(click() * .15, .9 + j * .08)                                 # печатает
    place(pop(1100) * .3, 1.9); place(sparkle(.5, 8) * .15, 1.95)          # билет
    place(whoosh(.4) * .22, 2.6); place(boom() * .45, 2.75)
    STOP = [4.3, 5.0, 5.7]
    for i, stop in enumerate(STOP):                                         # трещотка ленты, замедляется
        W, gold = 220, 34
        last = 0
        for f in range(int(1.7 * 300)):
            tt = stop - 1.7 + f / 300
            p = ease(max(0, min(1, (tt - (stop - 1.7)) / 1.7)) ** .85)
            idx = int(p * gold * W / W)
            if idx != last:
                place(tick() * (.22 if i else .3), tt); last = idx
        place(chord(84 + i * 2, (0, 4, 7, 12), .9, .4) * .3, stop); place(sparkle(.7, 12) * .18, stop)
        place(boom() * .35, stop)
    place(pop(700) * .3, 5.75); place(pop(900) * .3, 5.85)
    place(whoosh(.35) * .2, 6.6); place(boom() * .4, 6.75); place(pop(800) * .28, 7.0); place(pop(1200, .12) * .2, 7.2)
    place(sweep(250, 1300, 1.0) * .18, 8.4)                                 # стрелка шансов
    place(boom() * .6, 9.6); place(chord(86, (0, 4, 7, 12), 1.0, .45) * .3, 9.62); place(sparkle(.8, 14) * .16, 9.7)
    place(whoosh(.35) * .2, 10.6); place(pop(600) * .3, 10.75)
    place(whoosh(.3) * .2, 11.4); place(pop(800) * .3, 11.5)
    place(whoosh(.3) * .2, 12.5); place(pop(1000) * .3, 12.6)
    place(ding(93) * .3, 14.35); place(boom() * .35, 14.35)                 # ключ
    place(whoosh(.4) * .22, 15.85); place(boom() * .6, 16.1); place(sweep(400, 120, .35) * .15, 16.1)   # листок календаря
    place(pop(700) * .25, 16.4); place(pop(900) * .25, 16.55)
    for j in range(8):
        place(tick() * .35, 17.2 + j * .2)
    place(boom() * .7, 19.0); place(chord(84, (0, 4, 7, 12), 2.0, .9) * .28, 19.05); place(sparkle(1.6, 22) * .18, 19.1)
    for j in range(16):
        place(click() * .12, 19.1 + j * .08)
    place(pop(800) * .3, 19.35); place(pop(1100) * .28, 19.7)

out = out / max(1e-9, np.max(np.abs(out))) * .9
wavfile.write(sys.argv[2] if len(sys.argv) > 2 else 'sfx.wav', SR, (out * 32767).astype(np.int16))
