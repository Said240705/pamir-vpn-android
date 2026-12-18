#!/usr/bin/env python3
"""Подарок дней всем, у кого есть действующий ключ (компенсация за сбои).

Запускать Python'ом бота:
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_gift_days.py                   проверка: кому и сколько
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_gift_days.py --apply           начислить
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_gift_days.py --paid-only       только тем, кто хоть раз платил

Дни идут на первый действующий ключ человека через bot.services.rewards.grant_days_to_first_active_key —
ту же функцию, что начисляет реферальные дни (продлевает ключ и в панели). Один человек получает подарок
одной кампании один раз: перед начислением запись в mognu_gifts (UNIQUE campaign + user_id), поэтому
повторный запуск с --apply идёт только по тем, кого ещё не трогали, и никому не даёт дважды.
Кому не начислилось (нет действующего ключа к моменту начисления, ошибка) — печатается, разбираем вручную.
"""
import asyncio
import os
import sys

ROOT = os.getenv("PAMIR_BOT_ROOT", "/root/YadrenoVPN")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from database.connection import get_db  # noqa: E402

DAYS = 3
CAMPAIGN = "sorry-2026-12"
REASON = "Подарок за терпение: +3 дня"
APPLY = "--apply" in sys.argv
PAID_ONLY = "--paid-only" in sys.argv


def ensure_table(conn):
    conn.execute(
        """CREATE TABLE IF NOT EXISTS mognu_gifts (
               campaign TEXT NOT NULL, user_id INTEGER NOT NULL, days INTEGER NOT NULL,
               note TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
               UNIQUE (campaign, user_id))"""
    )


def eligible(conn):
    rows = conn.execute(
        """SELECT DISTINCT k.user_id,
                  EXISTS (SELECT 1 FROM payments p WHERE p.user_id = k.user_id AND p.status = 'paid'
                          AND p.payable_amount_minor > 0) AS paid
             FROM vpn_keys k
            WHERE k.user_id IS NOT NULL AND k.expires_at IS NOT NULL AND k.expires_at > datetime('now')
              AND k.user_id NOT IN (SELECT user_id FROM mognu_gifts WHERE campaign = ?)
            ORDER BY k.user_id""",
        (CAMPAIGN,),
    ).fetchall()
    return [(int(r[0]), bool(r[1])) for r in rows if r[1] or not PAID_ONLY]


async def main():
    with get_db() as conn:
        ensure_table(conn)
        conn.commit()
        users = eligible(conn)
        done = conn.execute("SELECT COUNT(*) FROM mognu_gifts WHERE campaign = ? AND note = 'applied'",
                            (CAMPAIGN,)).fetchone()[0]
    paid = sum(1 for _, p in users if p)
    print(f"Кампания {CAMPAIGN}: +{DAYS} дн. Уже получили: {done}. Осталось начислить: {len(users)} "
          f"(платили: {paid}, без оплат — пробные и подарочные: {len(users) - paid})"
          + (" — только платившие" if PAID_ONLY else ""))
    if not APPLY:
        print("Это проверка, ничего не изменено. Начислить: добавьте --apply")
        return

    from bot.services.rewards import grant_days_to_first_active_key
    ok = fail = 0
    for user_id, _ in users:
        with get_db() as conn:
            row = conn.execute("SELECT note FROM mognu_gifts WHERE campaign = ? AND user_id = ?",
                               (CAMPAIGN, user_id)).fetchone()
            if row:
                continue
            # сначала запись «в работе»: если скрипт упадёт посреди начисления, повтор не даст дважды
            conn.execute("INSERT OR REPLACE INTO mognu_gifts (campaign, user_id, days, note) VALUES (?, ?, ?, 'pending')",
                         (CAMPAIGN, user_id, DAYS))
            conn.commit()
        try:
            res = await grant_days_to_first_active_key(
                user_id, DAYS, source="mognu_gift", reason=REASON,
                reference_type="mognu_gift", reference_id=f"{CAMPAIGN}:{user_id}")
            note = "applied" if res.get("ok") else f"not_granted: {res.get('reason') or res.get('status')}"
        except Exception as error:  # noqa: BLE001
            note = f"error: {error}"[:200]
        with get_db() as conn:
            conn.execute("UPDATE mognu_gifts SET note = ? WHERE campaign = ? AND user_id = ?", (note, CAMPAIGN, user_id))
            conn.commit()
        if note == "applied":
            ok += 1
        else:
            fail += 1
            print(f"  user {user_id}: {note}")
    print(f"Готово: начислено {ok}, не получилось {fail}.")
    if fail:
        print("Этим людям повтор ничего не начислит (они уже в mognu_gifts) — пришлите вывод, разберём.")


asyncio.run(main())
