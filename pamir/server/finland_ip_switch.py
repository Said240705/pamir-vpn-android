#!/usr/bin/env python3
"""Новый IP Финляндии: переписать его на основном сервере везде, где стоял старый.

Что меняет (старый адрес → новый):
  • панель x-ui: шаблон Xray (выход «Домой» ru-home через Финляндию и правила «сайты на 443/80 — локально»)
    и все входы, где адрес стоит в External proxy («Домой · российский IP» и любые другие);
  • ufw: порт 8444 (сайты для Финляндии) — разрешить новому адресу, старое правило убрать;
  • /root/mognu_backup.sh — куда отправляются резервные копии.
Перед изменением — копия базы панели (/etc/x-ui/x-ui.db.bak-fiip-<время>) и скрипта копий. Панель
останавливается на время записи и запускается снова (подключения людей прервутся на несколько секунд).
DNS (Cloudflare и зона pamirlink.ru) и Termius этот скрипт не трогает — их меняют вручную.

    python3 finland_ip_switch.py 31.77.6.71 <новый IP>            показать, что изменится
    python3 finland_ip_switch.py 31.77.6.71 <новый IP> --apply    применить
Откат: тот же запуск с адресами наоборот.
"""
import datetime
import ipaddress
import os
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

ro = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
settings = [(k, v) for k, v in ro.execute("SELECT key, value FROM settings WHERE value LIKE ?", (f"%{OLD}%",))]
inbounds = [(i, r.strip(), s, st) for i, r, s, st in ro.execute(
    "SELECT id, remark, settings, stream_settings FROM inbounds WHERE settings LIKE ? OR stream_settings LIKE ?",
    (f"%{OLD}%", f"%{OLD}%"))]
ro.close()
ufw = subprocess.run(["ufw", "status"], capture_output=True, text=True).stdout
ufw_old = any(OLD in line and "8444" in line for line in ufw.splitlines())
bsh = open(BACKUP_SH, encoding="utf-8").read() if os.path.exists(BACKUP_SH) else ""

print(f"{OLD} → {NEW}")
for k, v in settings:
    print(f"  панель, настройка {k}: {v.count(OLD)} упоминаний")
for i, r, s, st in inbounds:
    print(f"  панель, вход {i} «{r}»: {(s or '').count(OLD) + (st or '').count(OLD)} упоминаний")
print(f"  ufw 8444 для старого адреса: {'есть' if ufw_old else 'нет'} → разрешить новому")
print(f"  {BACKUP_SH}: {bsh.count(OLD)} упоминаний")
if not APPLY:
    sys.exit("Это проверка. Применить: добавьте --apply")

stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
subprocess.run(["systemctl", "stop", "x-ui"], check=True)
try:
    shutil.copy2(DB, f"{DB}.bak-fiip-{stamp}")
    c = sqlite3.connect(DB)
    c.execute("UPDATE settings SET value = replace(value, ?, ?) WHERE value LIKE ?", (OLD, NEW, f"%{OLD}%"))
    c.execute("UPDATE inbounds SET settings = replace(settings, ?, ?), stream_settings = replace(stream_settings, ?, ?) "
              "WHERE settings LIKE ? OR stream_settings LIKE ?", (OLD, NEW, OLD, NEW, f"%{OLD}%", f"%{OLD}%"))
    c.commit()
    c.close()
finally:
    subprocess.run(["systemctl", "start", "x-ui"], check=True)
print(f"панель: готово (копия {DB}.bak-fiip-{stamp})")

subprocess.run(["ufw", "allow", "from", NEW, "to", "any", "port", "8444", "proto", "tcp"], check=False)
if ufw_old:
    subprocess.run(["ufw", "delete", "allow", "from", OLD, "to", "any", "port", "8444", "proto", "tcp"], check=False)
print("ufw: 8444 разрешён новому адресу")

if bsh.count(OLD):
    shutil.copy2(BACKUP_SH, f"{BACKUP_SH}.bak-fiip-{stamp}")
    with open(BACKUP_SH, "w", encoding="utf-8") as f:
        f.write(bsh.replace(OLD, NEW))
    print(f"{BACKUP_SH}: готово")
print("Осталось вручную: записи DNS со старым адресом (Cloudflare, зона pamirlink.ru) и Termius.")
