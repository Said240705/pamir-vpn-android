#!/usr/bin/env python3
"""Мониторинг (/root/pamir_monitor.py): сбой ноды — только если она не отвечает 3 проверки подряд.

Путь основной сервер → Германия/Польша теряет часть пакетов волнами (декабрь 2026): нода короткими провалами
«падала» на 1 проверку и через минуту «восстанавливалась» — шум в Telegram. Клиенты к нодам ходят напрямую,
им эти провалы не мешают. Остальные проверки (службы, сайт, подписки) по-прежнему сообщают с первого раза.
Запуск: python3 /root/patch_monitor_nodes.py      Откат: cp /root/pamir_monitor.py.bak-nodefails /root/pamir_monitor.py
"""
import py_compile
import shutil
import sys

PATH = "/root/pamir_monitor.py"
BAK = PATH + ".bak-nodefails"
OLD = """        if not ok and not was_bad:
            down.append(name); state['bad'][key] = now
"""
NEW = """        fails = state.setdefault('fails', {})
        fails[key] = 0 if ok else fails.get(key, 0) + 1
        need = NODE_FAILS if key.startswith('node:') else 1   # ноды: короткие провалы сети не в счёт
        if not ok and not was_bad and fails[key] >= need:
            down.append(name); state['bad'][key] = now - 60 * (fails[key] - 1)
"""
CONST = "NODE_FAILS = 3  # нода считается упавшей после стольких проверок подряд (раз в минуту)\n\n\ndef main():"

src = open(PATH, encoding="utf-8").read()
if "NODE_FAILS" in src:
    sys.exit("Уже исправлено — ничего не меняю.")
if src.count(OLD) != 1 or src.count("\ndef main():") != 1:
    sys.exit("Не нашёл нужное место в pamir_monitor.py — ничего не меняю.")
src = src.replace(OLD, NEW).replace("\ndef main():", "\n" + CONST, 1)
src = src.replace("""    for key in [k for k in state['bad'] if k not in res]:
        state['bad'].pop(key)
""", """    for key in [k for k in state['bad'] if k not in res]:
        state['bad'].pop(key)
    for key in [k for k in state.get('fails', {}) if k not in res]:
        state['fails'].pop(key)
""")
tmp = PATH + ".new"
open(tmp, "w", encoding="utf-8").write(src)
try:
    py_compile.compile(tmp, cfile="/tmp/pamir_monitor_check.pyc", doraise=True)
except py_compile.PyCompileError as e:
    sys.exit(f"Ошибка в новом файле — ничего не меняю: {e}")
shutil.copy2(PATH, BAK)
shutil.move(tmp, PATH)
print(f"Готово. Копия: {BAK}")
