#!/usr/bin/env python3
"""Подписки по именам вместо IP: у каждого входа своё имя в pamirlink.ru (Cloudflare, «DNS only», TTL 1 мин).

Если IP входа закроют, меняется только DNS-запись — ключи и подписки у людей те же, клиенты сами пойдут на новый
адрес через минуту-другую. Свои имена у каждого входа, даже если IP пока общий: так вход можно увести на другой
сервер, не трогая остальные.

Что меняет в панели x-ui (/etc/x-ui/x-ui.db):
  • External proxy входа (inbounds.stream_settings → externalProxy): адрес IP → имя (порт тот же);
    у входа без External proxy — добавляет его с портом входа;
  • адрес для подписки в hosts (если вход ведёт оттуда): IP → имя.
Перед записью проверяет, что каждое имя уже указывает на тот IP, который сейчас в подписке (иначе ничего не меняет).
Копия базы — /etc/x-ui/x-ui.db.bak-names-<время>. Панель останавливается на время записи и запускается снова
(подключения прервутся на несколько секунд).

    python3 sub_domains.py                                         показать, что изменится
    nohup python3 sub_domains.py --apply > /root/subnames.log 2>&1 &   применить (лог — /root/subnames.log)
    nohup python3 sub_domains.py --undo > /root/subnames.log 2>&1 &    вернуть IP вместо имён
"""
import datetime
import json
import shutil
import socket
import sqlite3
import subprocess
import sys
import time

DB = "/etc/x-ui/x-ui.db"
# вход (inbounds.id) → (имя, IP, который сейчас в подписке); hosts — записи таблицы hosts (id) этого входа
NAMES = {
    1: ("es1.pamirlink.ru", "85.198.100.161"),     # Испания-1
    7: ("es2.pamirlink.ru", "85.198.100.161"),     # Испания-2
    25: ("de1.pamirlink.ru", "85.198.100.161"),    # Германия-1 (адрес в hosts)
    32: ("home.pamirlink.ru", "13.143.166.130"),   # Домой · российский IP
    34: ("pl1.pamirlink.ru", "130.78.31.223"),     # Польша (без External proxy — адрес ноды)
}
APPLY, UNDO = "--apply" in sys.argv, "--undo" in sys.argv


def resolves(name):
    """Адреса имени. Локальный резолвер сервера может ещё помнить «нет такого имени» (спрашивали до создания
    записи) — тогда спрашиваем напрямую DNS-серверы Cloudflare, где записи и живут."""
    try:
        got = sorted(set(socket.gethostbyname_ex(name)[2]))
        if got:
            return got
    except OSError:
        pass
    for ns in ("harvey.ns.cloudflare.com", "hadlee.ns.cloudflare.com"):
        try:
            out = subprocess.run(["dig", "+short", "+time=3", "+tries=2", f"@{ns}", name, "A"],
                                 capture_output=True, text=True, timeout=15).stdout.split()
        except (OSError, subprocess.TimeoutExpired):
            continue
        got = sorted({x for x in out if x.count(".") == 3 and x.replace(".", "").isdigit()})
        if got:
            return got
    return []


def plan(conn):
    """[(описание, таблица, id, колонка, новое значение)]"""
    out, problems = [], []
    for inbound_id, (name, ip) in NAMES.items():
        old, new = (name, ip) if UNDO else (ip, name)
        row = conn.execute("SELECT remark, port, stream_settings FROM inbounds WHERE id = ?", (inbound_id,)).fetchone()
        if not row:
            problems.append(f"вход {inbound_id} не найден")
            continue
        remark, port, stream = row[0].strip(), row[1], json.loads(row[2] or "{}")
        if not UNDO:
            got = resolves(name)
            if got != [ip]:
                problems.append(f"{name} указывает на {got or 'ничего'}, а нужно {ip} — проверь запись в Cloudflare")
        hosts = conn.execute("SELECT id, address FROM hosts WHERE inbound_id = ? AND COALESCE(is_disabled, 0) = 0",
                             (inbound_id,)).fetchall()
        for hid, addr in hosts:
            if addr == old:
                out.append((f"{remark}: адрес в hosts #{hid} {old} → {new}", "hosts", hid, "address", new))
        ext = stream.get("externalProxy") or []
        changed = False
        for e in ext:
            if e.get("dest") == old:
                e["dest"] = new
                changed = True
        if not ext and not hosts and not UNDO:
            ext = [{"forceTls": "same", "dest": name, "port": port, "remark": ""}]
            stream["externalProxy"] = ext
            changed = True
        if UNDO and inbound_id == 34 and ext == [{"forceTls": "same", "dest": ip, "port": port, "remark": ""}]:
            stream.pop("externalProxy", None)     # у Польши External proxy добавлял этот скрипт — убрать совсем
            changed = True
        if changed:
            out.append((f"{remark}: External proxy → {new}:{port}" if not (UNDO and inbound_id == 34)
                        else f"{remark}: убрать External proxy", "inbounds", inbound_id, "stream_settings",
                        json.dumps(stream, ensure_ascii=False)))
    return out, problems


def xui(action):
    subprocess.run(["systemctl", action, "x-ui"], check=True)


def main():
    ro = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    todo, problems = plan(ro)
    ro.close()
    for what, *_ in todo:
        print(" •", what)
    if problems:
        print("Не готово, ничего не меняю:")
        for p in problems:
            print("  ✗", p)
        sys.exit(1)
    if not todo:
        print("Менять нечего — подписки уже на " + ("IP." if UNDO else "именах."))
        return
    if not (APPLY or UNDO):
        print("Это проверка. Применить: nohup python3 sub_domains.py --apply > /root/subnames.log 2>&1 &")
        return
    bak = f"{DB}.bak-names-{datetime.datetime.now():%Y%m%d-%H%M%S}"
    xui("stop")
    try:
        shutil.copy2(DB, bak)
        conn = sqlite3.connect(DB)
        with conn:
            for _, table, rid, col, value in todo:
                conn.execute(f'UPDATE "{table}" SET "{col}" = ? WHERE id = ?', (value, rid))
        conn.close()
        print("Записал. Копия базы:", bak)
    finally:
        time.sleep(1)
        xui("start")
    time.sleep(3)
    state = subprocess.run(["systemctl", "is-active", "x-ui"], capture_output=True, text=True).stdout.strip()
    print("x-ui:", state)
    if state != "active":
        print("Панель не поднялась — верни копию: systemctl stop x-ui; cp", bak, DB, "; systemctl start x-ui")


if __name__ == "__main__":
    main()
