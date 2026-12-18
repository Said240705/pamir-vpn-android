#!/usr/bin/env python3
"""Только чтение: кто ушёл — у кого все ключи закончились за последние N дней (по умолчанию 45).

    python3 churn_list.py          ушедшие за 45 дней + сводка
    python3 churn_list.py 90       за 90 дней

По каждому: user id, @username (если есть), когда закончился последний ключ, сколько раз и на сколько платил,
был ли Telegram (кому можно написать) и вход по почте. Ничего не меняет.
"""
import sqlite3
import sys

DB = "/root/YadrenoVPN/database/vpn_bot.db"
DAYS = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 45

db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
db.row_factory = sqlite3.Row
cols = {r[1] for r in db.execute("PRAGMA table_info(users)")}
uname = "u.username" if "username" in cols else "NULL"
email = "u.email" if "email" in cols else "NULL"

active = db.execute("SELECT COUNT(DISTINCT user_id) FROM vpn_keys WHERE expires_at > datetime('now')").fetchone()[0]
rows = db.execute(f"""
    WITH last AS (SELECT user_id, MAX(expires_at) AS ended FROM vpn_keys WHERE expires_at IS NOT NULL GROUP BY user_id)
    SELECT u.id, {uname} AS username, {email} AS email, u.telegram_id, l.ended,
           (SELECT COUNT(*) FROM payments p WHERE p.user_id = u.id AND p.status = 'paid' AND p.payable_amount_minor > 0) AS pays,
           (SELECT COALESCE(SUM(p.payable_amount_minor), 0) FROM payments p
             WHERE p.user_id = u.id AND p.status = 'paid' AND p.payable_amount_minor > 0) AS paid_minor
      FROM last l JOIN users u ON u.id = l.user_id
     WHERE l.ended < datetime('now') AND l.ended > datetime('now', ?)
     ORDER BY l.ended DESC""", (f"-{DAYS} days",)).fetchall()

paid = [r for r in rows if r["pays"]]
print(f"Активных сейчас: {active}. Ушли за {DAYS} дн.: {len(rows)} — платили: {len(paid)}, только пробный: {len(rows) - len(paid)}")
for d in (7, 14, 30):
    n = sum(1 for r in paid if r["ended"] > db.execute("SELECT datetime('now', ?)", (f"-{d} days",)).fetchone()[0])
    print(f"  платившие, ушли за {d} дн.: {n}")
print()
print(f"{'user':>5}  {'закончился':10}  {'оплат':>5}  {'₽':>6}  кто")
for r in rows:
    who = []
    if r["username"]:
        who.append("@" + r["username"])
    if r["telegram_id"] and int(r["telegram_id"]) > 0:
        who.append("tg")
    if r["email"]:
        who.append("почта")
    print(f"{r['id']:>5}  {str(r['ended'])[:10]:10}  {r['pays']:>5}  {r['paid_minor'] // 100:>6}  {' '.join(who) or '—'}")
