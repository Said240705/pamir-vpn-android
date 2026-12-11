#!/usr/bin/env python3
"""Только чтение: как в боте устроены промокоды, слоты устройств и рефералка — для новых подарков календаря.
Запуск: cd /root/YadrenoVPN && venv/bin/python /root/advent_survey.py
Секретов не печатает: только схемы таблиц, имена и сигнатуры функций, счётчики.
"""
import inspect
import re
import sqlite3
import sys

sys.path.insert(0, "/root/YadrenoVPN")
DB = "/root/YadrenoVPN/database/vpn_bot.db"
conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)

print("== таблицы (промо, слоты, рефералка, сезон)")
for (name, sql) in conn.execute("SELECT name, sql FROM sqlite_master WHERE type='table'"):
    if re.search(r"promo|slot|referr|invite|mognu_|trial|gift", name, re.I):
        n = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
        print(f"-- {name} ({n} строк)\n{sql}\n")

print("== виды промокодов (без самих кодов)")
for t in ("promo_codes", "promocodes", "promotions"):
    try:
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({t})")]
        if not cols:
            continue
        kind = [c for c in cols if re.search(r"type|kind|days|discount|percent|new_user|only", c, re.I)]
        if kind:
            q = f"SELECT {', '.join(kind)}, COUNT(*) FROM {t} GROUP BY {', '.join(kind)} LIMIT 15"
            for r in conn.execute(q):
                print(t, r)
    except sqlite3.Error as e:
        print(t, e)

print("\n== key_device_slots: распределение")
try:
    for r in conn.execute("SELECT device_limit, COUNT(*) FROM key_device_slots GROUP BY 1"):
        print(r)
except sqlite3.Error as e:
    print(e)


def funcs(modname, pattern):
    try:
        mod = __import__(modname, fromlist=["x"])
    except Exception as e:  # noqa: BLE001
        print(f"{modname}: не импортируется: {e}")
        return
    for name, obj in inspect.getmembers(mod, inspect.isfunction):
        if obj.__module__ == mod.__name__ and re.search(pattern, name, re.I):
            try:
                print(f"{modname}.{name}{inspect.signature(obj)}")
            except (TypeError, ValueError):
                print(f"{modname}.{name}(?)")


print("\n== функции бота")
funcs("bot.services.promotions", r"promo|code|activate|create|discount|days")
funcs("bot.services.rewards", r".")
for m in ("bot.services.device_slots", "bot.services.key_device_slots", "bot.services.devices", "bot.services.hwid"):
    funcs(m, r".")
funcs("bot.services.mini_app_api", r"slot|device|hwid|limit|referr|invite|promo")
funcs("bot.services.referrals", r".")
funcs("bot.services.referral", r".")

print("\n== где в коде бота меняется лимит устройств")
import subprocess  # noqa: E402
out = subprocess.run(["grep", "-rnoE", r"def [a-z_]*(slot|hwid|device_limit)[a-z_]*", "/root/YadrenoVPN/bot"],
                     capture_output=True, text=True).stdout
print("\n".join(sorted(set(out.splitlines()))[:40]))
out = subprocess.run(["grep", "-rnoE", r"start=[a-z_]*\{|ref_?\{|\?start=ref[^\"']{0,30}", "/root/YadrenoVPN/bot"],
                     capture_output=True, text=True).stdout
print("\n== формат реферальной ссылки")
print("\n".join(sorted(set(out.splitlines()))[:10]))
