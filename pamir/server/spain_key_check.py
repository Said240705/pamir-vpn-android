#!/usr/bin/env python3
"""Только чтение: почему ключ не пускает на «Испанию». Для ключей админа (или Telegram ID из аргумента) — в каких
входах панели есть клиент с этим email, включён ли, до какого числа; плюс все действующие ключи бота, которых нет
или которые выключены во входах «Испаний» (порты 65535 и 4443).
    python3 /root/spain_key_check.py [telegram_id]
"""
import datetime
import sqlite3
import sys

BOT_DB = "/root/YadrenoVPN/database/vpn_bot.db"
XUI_DB = "/etc/x-ui/x-ui.db"
SPAIN_PORTS = (65535, 4443)

tg_ids = [int(a) for a in sys.argv[1:] if a.isdigit()]
if not tg_ids:
    try:
        sys.path.insert(0, "/root")
        import pamir_monitor  # noqa: E402
        tg_ids = [int(x) for x in pamir_monitor.admin_ids()]
    except Exception as error:  # noqa: BLE001
        sys.exit(f"Не нашёл Telegram ID админа ({error}). Укажи его: python3 /root/spain_key_check.py <telegram_id>")

bot = sqlite3.connect(f"file:{BOT_DB}?mode=ro", uri=True)
bot.row_factory = sqlite3.Row
xui = sqlite3.connect(f"file:{XUI_DB}?mode=ro", uri=True)


def ts(ms):
    if not ms:
        return "бессрочно"
    return datetime.datetime.utcfromtimestamp(int(ms) / 1000).strftime("%Y-%m-%d %H:%M")


clients = {}   # email -> [(port, remark, enable, expiry, subId)]
ports = {}
for iid, port, remark, settings in xui.execute("SELECT id, port, remark, settings FROM inbounds"):
    ports[port] = remark
    for row in xui.execute("SELECT json_extract(value,'$.email'), json_extract(value,'$.enable'), "
                           "json_extract(value,'$.expiryTime'), json_extract(value,'$.subId') "
                           "FROM json_each(json_extract(?, '$.clients'))", (settings,)):
        clients.setdefault(row[0], []).append((port, remark, row[1], row[2], row[3]))

print("Входы «Испаний»:", ", ".join(f"{p} ({ports.get(p, '?')})" for p in SPAIN_PORTS))
for tg in tg_ids:
    keys = bot.execute("SELECT k.id, k.panel_email, k.expires_at, k.server_id FROM vpn_keys k JOIN users u ON u.id = k.user_id "
                       "WHERE u.telegram_id = ? ORDER BY k.id", (tg,)).fetchall()
    print(f"\n== Telegram {tg}: ключей {len(keys)}")
    for k in keys:
        print(f"ключ {k['id']} ({k['panel_email'] or 'без клиента'}), до {k['expires_at'] or 'бессрочно'}, сервер {k['server_id']}")
        for port, remark, enable, exp, _ in sorted(clients.get(k["panel_email"], [])):
            mark = "Испания  " if port in SPAIN_PORTS else ""
            print(f"    {mark}{port} {remark}: {'вкл' if enable in (1, True, 'true') else 'ВЫКЛ'}, до {ts(exp)}")
        if k["panel_email"] and not any(p in SPAIN_PORTS for p, *_ in clients.get(k["panel_email"], [])):
            print("    !!! в «Испаниях» этого клиента нет")

print("\n== Действующие ключи бота, которых нет или которые выключены в «Испаниях»")
bad = 0
for k in bot.execute("SELECT id, panel_email FROM vpn_keys WHERE panel_email IS NOT NULL "
                     "AND (expires_at IS NULL OR expires_at > datetime('now'))"):
    spain = [c for c in clients.get(k["panel_email"], []) if c[0] in SPAIN_PORTS]
    other = [c for c in clients.get(k["panel_email"], []) if c[0] not in SPAIN_PORTS]
    if not other:
        continue   # ключ вообще не на этой панели (другой сервер) — не наш случай
    if len(spain) < len(SPAIN_PORTS) or any(c[2] not in (1, True, "true") for c in spain):
        bad += 1
        if bad <= 15:
            print(f"ключ {k['id']} ({k['panel_email']}): в «Испаниях» " +
                  (", ".join(f"{c[0]} {'вкл' if c[2] in (1, True, 'true') else 'ВЫКЛ'}" for c in spain) or "нет"))
print(f"всего таких: {bad}")
