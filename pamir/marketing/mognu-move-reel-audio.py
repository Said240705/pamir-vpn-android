#!/usr/bin/env python3
"""Звуки к рилсу «Новогодний переезд к Могну» (mognu-move-reel.html).

    python3 mognu-move-reel-audio.py <out.wav>
Сводка (голос + музыка «Сугроба» под голосом тише + эти звуки) — ffmpeg, команда в сообщении Claude.
"""
import sys
import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt

SR = 48000
DUR = 27.5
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


def pen(d=.3):
    """маркер по бумаге: шуршащий шум"""
    m = int(d * SR); tt = np.arange(m) / SR
    return lp(hp(rng.standard_normal(m), 1800), 6000) * np.sin(np.pi * tt / d) ** .6 * .5


def shutter():
    m = int(.18 * SR); tt = np.arange(m) / SR
    a = hp(rng.standard_normal(m), 2500) * np.exp(-tt * 60)
    b = np.zeros(m); w = hp(rng.standard_normal(m // 2), 2500) * np.exp(-np.arange(m // 2) / SR * 80); i = int(.07 * SR); b[i:i + len(w)] = w[:m - i]
    return (a + b) * .8


def bells(d=1.2):
    m = int(d * SR); s = np.zeros(m)
    for j in range(10):
        f = hz(91 + (j * 5) % 12); i = int(j * .1 * SR)
        x = tone(f, int(.4 * SR), .12) * .5 + tone(f * 2, int(.4 * SR), .08) * .2
        s[i:i + len(x)] += x[:m - i]
    return s


place(sparkle(.7, 10, 98) * .14, .05); place(whoosh(.5) * .2, .0); place(pop(700) * .25, .35)
for at in (1.0, 1.7, 2.4):
    place(pen(.3) * .35, at); place(pop(500, .12) * .15, at + .25)
place(pen(.8) * .4, 3.4); place(boom() * .4, 3.5); place(pop(900) * .25, 3.7)
place(whoosh(.45) * .22, 5.2); place(sweep(500, 150, .6) * .14, 5.4)
for j in range(6):
    place(tone(hz(55), int(.08 * SR), .03) * .15, 6.5 + j * .11)
place(sweep(700, 250, .5) * .12, 6.6)
place(pop(600, .25) * .3, 9.0); place(chord(79, (0, 3, 7), .5, .25) * .15, 9.05)
for q in range(3):
    place(pop(900 + q * 150, .12) * .18, 9.2 + q * .18)
place(whoosh(.4) * .22, 11.2); place(boom() * .45, 11.4); place(pop(800) * .28, 11.6)
place(sweep(300, 900, .35) * .15, 11.9); place(pop(1000) * .25, 12.2)
place(shutter() * .5, 12.9); place(pop(1200, .1) * .18, 13.1)
place(bells(1.4) * .25, 14.6); place(whoosh(1.2) * .22, 15.0)
place(boom() * .6, 16.2); place(chord(84, (0, 4, 7, 12), 1.0, .45) * .3, 16.25); place(sparkle(.9, 14) * .18, 16.3)
for j in range(8):
    place(tick() * .3, 16.3 + j * .075)
place(pop(1100) * .28, 16.9)
place(whoosh(.35) * .2, 17.8); place(pop(700) * .25, 17.95)
for j, at in enumerate((18.0, 18.9, 19.8)):
    place(whoosh(.25) * .16, at - .1); place(pop(800 + j * 150) * .3, at + .05)
place(pop(900) * .25, 20.0)
place(boom() * .65, 21.35); place(chord(84, (0, 4, 7, 12), 1.2, .5) * .26, 21.4); place(bells(1.2) * .2, 21.5)
place(boom() * .5, 22.1)
for at in (21.5, 21.8, 22.4, 23.6, 23.9):
    place(sparkle(.6, 10, 96) * .14, at + .3); place(click() * .2, at + .3)
place(boom() * .55, 23.5); place(pop(1000) * .3, 23.55)
place(whoosh(.4) * .2, 24.6); place(chord(84, (0, 4, 7, 12), 2.0, .9) * .26, 24.75); place(sparkle(1.4, 20) * .18, 24.8)
place(pop(800) * .3, 25.0); place(pop(1100) * .28, 25.35)

out = out / max(1e-9, np.max(np.abs(out))) * .9
wavfile.write(sys.argv[1] if len(sys.argv) > 1 else 'sfx.wav', SR, (out * 32767).astype(np.int16))
