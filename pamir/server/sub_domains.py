#!/usr/bin/env python3
"""Подписки по именам вместо IP: у каждого входа своё имя в pamirlink.ru (Cloudflare, «DNS only», TTL 1 мин).

Если IP входа закроют, меняется только DNS-запись — ключи и подписки у людей те же, клиенты сами пойдут на новый
адрес через минуту-другую. Свои имена у каждого входа, даже если IP пока общий: так вход можно увести на другой
сервер, не трогая остальные.

Что меняет в панели x-ui (/etc/x-ui/x-ui.db):
  • External proxy входа (inbounds.stream_settings → externalProxy): адрес IP → имя (порт тот же);
  • адрес для подписки в hosts (если вход ведёт оттуда): IP → имя;
  • у входа без того и другого (вход на ноде: External proxy панель стирает при синхронизации с нодой) —
    добавляет запись в hosts с именем и портом входа (как у Германии); --undo её удаляет.
Перед записью проверяет, что каждое имя уже указывает на тот IP, который сейчас в подписке (иначе ничего не меняет).
Копия базы — /etc/x-ui/x-ui.db.bak-names-<время>. Панель останавливается на время записи и запускается снова
(подключения прервутся на несколько секунд).

    python3 sub_domains.py                                         показать, что изменится
    nohup python3 sub_domains.py --apply > /root/subnames.log 2>&1 &   применить (лог — /root/subnames.log)
    nohup python3 sub_domains.py --undo > /root/subnames.log 2>&1 &    вернуть IP вместо имён
"""
import datetime
import json
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import time

DB = "/etc/x-ui/x-ui.db"
# вход (inbounds.id) → (имя, IP, который сейчас в подписке); hosts — записи таблицы hosts (id) этого входа
NAMES = {
    # 25.12: Beget (85.198.100.161) закрыт у части операторов — Испании и Германия через RU-сервер
    # (185.198.152.202 → Финляндия → основной / Германия); Германия на порту 4445 под именем de2.
    1: ("es1.pamirlink.ru", "185.198.152.202"),    # Испания-1
    7: ("es2.pamirlink.ru", "185.198.152.202"),    # Испания-2
    25: ("de2.pamirlink.ru", "185.198.152.202"),   # Германия-1 (адрес в hosts, порт 4445)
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
        hosts = conn.execute("SELECT id, address, COALESCE(group_id, '') FROM hosts WHERE inbound_id = ? "
                             "AND COALESCE(is_disabled, 0) = 0", (inbound_id,)).fetchall()
        for hid, addr, group in hosts:
            if addr == old and not (UNDO and group.startswith("names")):   # свою запись --undo просто удалит
                out.append((f"{remark}: адрес в hosts #{hid} {old} → {new}", "hosts", hid, "address", new))
        ext = stream.get("externalProxy") or []
        changed = False
        for e in ext:
            if e.get("dest") == old:
                e["dest"] = new
                changed = True
        if not ext and not hosts and not UNDO:
            out.append((f"{remark}: новая запись в hosts {name}:{port}", "insert", inbound_id, port, name))
        if UNDO:
            for (hid,) in conn.execute("SELECT id FROM hosts WHERE inbound_id = ? AND address = ? AND group_id LIKE 'names%'",
                                       (inbound_id, name)):
                out.append((f"{remark}: убрать запись hosts #{hid} ({name})", "delete", hid, None, None))
        if changed:
            out.append((f"{remark}: External proxy → {new}", "inbounds", inbound_id, "stream_settings",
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
            now_ms = int(time.time() * 1000)
            for _, table, rid, col, value in todo:
                if table == "insert":      # rid — вход, col — порт, value — имя; group_id «names…» — пометка скрипта
                    conn.execute("INSERT INTO hosts (group_id, inbound_id, sort_order, remark, server_description, "
                                 "is_disabled, is_hidden, tags, address, port, security, pinned_peer_cert_sha256, "
                                 "exclude_from_sub_types, node_guids, created_at, updated_at) "
                                 "SELECT ?, id, 0, trim(remark), '', 0, 0, '[]', ?, ?, 'same', '[]', '[]', '[]', ?, ? "
                                 "FROM inbounds WHERE id = ?",
                                 ("names" + secrets.token_hex(6), value, col, now_ms, now_ms, rid))
                elif table == "delete":
                    conn.execute("DELETE FROM hosts WHERE id = ?", (rid,))
                else:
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
