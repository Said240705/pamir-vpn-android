#!/usr/bin/env python3
"""Новогодний подарок: по одному билету в розыгрыш 3 × 30 дней каждому, у кого сейчас есть действующий ключ.

Билет обычный (запись в mognu_tickets с кодом, причина «gift-nye»): виден во вкладке «Розыгрыш», участвует в жеребьёвке
1 января (mognu_raffle.py). Тестовые и исключённые из сезона билет не получают. Повторный запуск ничего не дублирует.
Выдавать — до 1 января 00:00 МСК: билеты позже в розыгрыш не попадают.

    cd /root/YadrenoVPN && venv/bin/python /root/mognu_gift_tickets.py           кому выдаст (ничего не меняет)
    cd /root/YadrenoVPN && venv/bin/python /root/mognu_gift_tickets.py --apply   выдать
"""
import os
import sys

ROOT = os.getenv("PAMIR_BOT_ROOT", "/root/YadrenoVPN")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from bot.services import mognu_season as ms  # noqa: E402
from database.connection import get_db  # noqa: E402

REASON = "gift-nye"

if not ms.load_settings_standalone():
    sys.exit("Не нашёл настройки сезона (custom_extensions/mognu_newyear.py).")

start, _ = ms._window(ms._config())
year = start.year
apply = "--apply" in sys.argv
with get_db() as conn:
    ms._ensure_extra_tables(conn)
    hidden = ms._hidden_user_ids(conn)
    users = [int(r[0]) for r in conn.execute(
        "SELECT DISTINCT user_id FROM vpn_keys WHERE expires_at > datetime('now') ORDER BY user_id")]
    users = [u for u in users if u not in hidden]
    had = {int(r[0]) for r in conn.execute("SELECT user_id FROM mognu_tickets WHERE season = ? AND reason = ?", (year, REASON))}
    new = [u for u in users if u not in had]
    print(f"С действующим ключом (без тестовых и исключённых): {len(users)}; уже получили подарок: {len(had)}; выдам: {len(new)}")
    if not apply:
        print("Это проверка. Выдать: ... mognu_gift_tickets.py --apply")
        sys.exit(0)
    for u in new:
        ms._add_ticket(conn, u, year, REASON)
    conn.commit()
    print(f"Готово: выдано билетов {len(new)}.")
