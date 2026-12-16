#!/usr/bin/env python3
"""Новый IP одного из наших серверов (нода, ретранслятор): переписать его на основном сервере везде.

Что меняет (старый адрес → новый):
  • панель x-ui (/etc/x-ui/x-ui.db): все текстовые поля всех таблиц, где встречается адрес — адрес ноды
    (nodes), адреса для подписок (hosts), External proxy входов, шаблон Xray и прочие настройки;
  • ufw: каждое правило «порт ALLOW IN старый адрес» — такое же для нового, старое убирается;
  • /root/mognu_backup.sh — если копии отправляются на этот сервер.
Перед изменением — копия базы панели (/etc/x-ui/x-ui.db.bak-ip-<время>). Панель останавливается на время
записи и запускается снова (подключения людей прервутся на несколько секунд).
DNS, настройки на других серверах и Termius скрипт не трогает — он печатает, что осталось сделать вручную.

    python3 ip_switch.py <старый IP> <новый IP>            показать, что изменится
    python3 ip_switch.py <старый IP> <новый IP> --apply    применить
Откат: тот же запуск с адресами наоборот.
"""
import datetime
import ipaddress
import os
import re
import shutil
import sqlite3
import subprocess
import sys

DB = "/etc/x-ui/x-ui.db"
BACKUP_SH = "/root/mognu_backup.sh"
args = [a for a in sys.argv[1:] if not a.startswith("--")]
APPLY = "--apply" in sys.argv
if len(args) != 2:
    sys.exit(__doc__)
OLD, NEW = args
for ip in (OLD, NEW):
    try:
        ipaddress.IPv4Address(ip)
    except ValueError:
        sys.exit(f"Не похоже на IPv4: {ip}")
if OLD == NEW:
    sys.exit("Адреса совпадают — нечего менять.")
LIKE = f"%{OLD}%"


def text_columns(conn):
    out = []
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        if table.endswith("client_ips"):   # журнал адресов клиентов (лимит IP), не настройки — не трогаем
            continue
        for col in conn.execute(f'PRAGMA table_info("{table}")'):
            if (col[2] or "").upper() in ("TEXT", "") or "CHAR" in (col[2] or "").upper():
                out.append((table, col[1]))
    return out


ro = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
found = []
for table, col in text_columns(ro):
    try:
        n = ro.execute(f'SELECT COUNT(*) FROM "{table}" WHERE "{col}" LIKE ?', (LIKE,)).fetchone()[0]
    except sqlite3.Error:
        continue
    if n:
        found.append((table, col, n))
labels = []
for table in ("nodes", "inbounds", "hosts"):
    try:
        cols = [c[1] for c in ro.execute(f'PRAGMA table_info("{table}")')]
        name = "remark" if "remark" in cols else ("name" if "name" in cols else None)
        if not name:
            continue
        conds = " OR ".join(f'"{c}" LIKE ?' for c in cols)
        for (label,) in ro.execute(f'SELECT "{name}" FROM "{table}" WHERE {conds}', [LIKE] * len(cols)):
            labels.append(f"{table}: {str(label).strip()}")
    except sqlite3.Error:
        pass
ro.close()

ufw = subprocess.run(["ufw", "status"], capture_output=True, text=True).stdout
rules = []
for line in ufw.splitlines():
    m = re.match(rf"^(\d+)(?:/(tcp|udp))?\s+ALLOW(?: IN)?\s+{re.escape(OLD)}\s*(#.*)?$", line.strip())
    if m:
        rules.append((m.group(1), m.group(2)))
bsh = open(BACKUP_SH, encoding="utf-8").read() if os.path.exists(BACKUP_SH) else ""

print(f"{OLD} → {NEW}")
for table, col, n in found:
    print(f"  панель: {table}.{col} — {n} строк")
for label in labels:
    print(f"    · {label}")
for port, proto in rules:
    print(f"  ufw: порт {port}/{proto or 'любой'} для старого адреса → для нового")
print(f"  {BACKUP_SH}: {bsh.count(OLD)} упоминаний")
if not (found or rules or bsh.count(OLD)):
    sys.exit("Старый адрес нигде не найден — нечего менять.")
if not APPLY:
    sys.exit("Это проверка. Применить: добавьте --apply")

stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
subprocess.run(["systemctl", "stop", "x-ui"], check=True)
try:
    shutil.copy2(DB, f"{DB}.bak-ip-{stamp}")
    c = sqlite3.connect(DB)
    for table, col, _ in found:
        c.execute(f'UPDATE "{table}" SET "{col}" = replace("{col}", ?, ?) WHERE "{col}" LIKE ?', (OLD, NEW, LIKE))
    c.commit()
    c.close()
finally:
    subprocess.run(["systemctl", "start", "x-ui"], check=True)
print(f"панель: готово (копия {DB}.bak-ip-{stamp})")

for port, proto in rules:
    tail = ["proto", proto] if proto else []
    subprocess.run(["ufw", "allow", "from", NEW, "to", "any", "port", port, *tail], check=False)
    subprocess.run(["ufw", "delete", "allow", "from", OLD, "to", "any", "port", port, *tail], check=False)
if rules:
    print("ufw: готово")

if bsh.count(OLD):
    shutil.copy2(BACKUP_SH, f"{BACKUP_SH}.bak-ip-{stamp}")
    with open(BACKUP_SH, "w", encoding="utf-8") as f:
        f.write(bsh.replace(OLD, NEW))
    print(f"{BACKUP_SH}: готово")
print("Осталось вручную: записи DNS со старым адресом, правила на других серверах, Termius.")
