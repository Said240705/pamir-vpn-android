#!/usr/bin/env python3
"""Звуки к рилсу «Могну раздаёт подарки» (mognu-giveaway-reel.html): сани, парашют, кнопка «Участвовать», билеты, барабан, финал.

    python3 mognu-giveaway-reel-audio.py <out.wav>
Сводка (голос + музыка «Сугроба» под голосом тише + эти звуки) — ffmpeg, команда в сообщении Claude.
"""
import sys
import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt

SR = 48000
DUR = 25.5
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
# сани пролетают, заголовок
place(sparkle(.8, 8, 100) * .12, .05)
place(whoosh(1.2) * .22, .1)
place(boom() * .5, .25); place(chord(84, (0, 4, 7), .8, .3) * .22, .3)
for j in range(10):
    place(tone(hz(96 + (j % 3) * 4), 3000, .04) * .12, .4 + j * .2)  # колокольчики
# парашют и «месяц бесплатно»
place(sweep(900, 400, 1.2) * .1, 2.0)
place(pop(700) * .3, 2.2); place(sparkle(.7, 12, 98) * .2, 2.25)
place(pop(1000, .12) * .2, 4.0)
place(click() * .4, 4.6)                                         # подарок приземлился
# телефон, «подпишись», «участвовать»
place(whoosh(.45) * .22, 6.7)
place(pop(800) * .28, 7.9)
place(pop(950) * .28, 9.5)
place(click() * .8, 9.9); place(sweep(300, 1200, .35) * .14, 9.92)
place(chord(86, (0, 4, 7), .7, .3) * .26, 10.7)
place(pop(1200) * .3, 11.0); place(sparkle(.6, 10) * .16, 11.05)
# друзья и шансы
place(whoosh(.35) * .18, 11.45)
for j in range(4):
    place(pop(700 + j * 140) * .26, 11.7 + j * .28)
place(pop(500, .25) * .24, 12.0)
for j, n in enumerate((79, 83, 86, 91)):
    place(tone(hz(n), int(.4 * SR), .2) * .22, 13.2 + j * .15)
# дата и барабан
place(whoosh(.4) * .2, 14.6)
place(boom() * .55, 14.95)
tt, gap = 16.7, .05
while tt < 19.1:
    place(click() * .45, tt); tt += gap; gap *= 1.09                  # барабан замедляется
place(sweep(400, 900, .6) * .1, 18.5)
# «может, это будешь ты?»
place(boom() * .6, 19.5); place(chord(84, (0, 4, 7, 12), 1.4, .6) * .28, 19.55)
place(sparkle(1.4, 22) * .2, 19.6)
for j in range(14):
    place(click() * .12, 19.7 + j * .09)
# финал
place(whoosh(.4) * .2, 21.3)
place(pop(800) * .3, 21.6); place(pop(1100) * .28, 22.3)
place(chord(84, (0, 4, 7, 12), 2.0, .9) * .22, 21.65); place(sparkle(1.4, 18) * .15, 22.4)

out = out / max(1e-9, np.max(np.abs(out))) * .9
wavfile.write(sys.argv[1] if len(sys.argv) > 1 else 'sfx.wav', SR, (out * 32767).astype(np.int16))
