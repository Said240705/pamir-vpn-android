#!/usr/bin/env python3
"""Новогодний розыгрыш и уборка после сезона (адвент-календарь Mognu, bot/services/mognu_season.py).

Запускать Python'ом бота:
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_raffle.py show            кто участвует, сколько билетов
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_raffle.py draw            проба: кто бы выиграл (ничего не пишет)
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_raffle.py draw --apply    розыгрыш: победители + дни к ключу
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_raffle.py cleanup         после 10 января: что снимется
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_raffle.py cleanup --apply снять подаренные устройства
Розыгрыш один за сезон: повторный draw --apply ничего не делает. Сначала топ-SEASON_TOP таблицы сезона
(по заработанным снежинкам) получают по SEASON_TOP_DAYS дней — места 1…3 без жребия; потом среди остальных
по билетам разыгрываются RAFFLE_WINNERS призов по RAFFLE_PRIZE_DAYS дней (шанс пропорционален билетам,
один человек выигрывает не больше одного раза). Тестовые аккаунты («видят заранее») не участвуют.
"""
import asyncio
import os
import secrets
import sys

ROOT = os.getenv("PAMIR_BOT_ROOT", "/root/YadrenoVPN")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from bot.services import mognu_season as ms  # noqa: E402
from database.connection import get_db  # noqa: E402

APPLY = "--apply" in sys.argv
CMD = next((a for a in sys.argv[1:] if not a.startswith("--")), "show")


def who(conn, user_id):
    u = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not u:
        return f"user {user_id}"
    u = dict(u)
    name = u.get("username")
    return f"tg {u.get('telegram_id')}" + (f" @{name}" if name else "") + f" (user {user_id})"


def tickets(conn, season_year, exclude=()):
    ms._ensure_extra_tables(conn)
    skip = set(exclude) | ms._hidden_user_ids(conn)
    return [(int(r[0]), int(r[1])) for r in conn.execute(
        "SELECT user_id, COUNT(*) FROM mognu_tickets WHERE season = ? GROUP BY user_id ORDER BY 2 DESC", (season_year,))
        if int(r[0]) not in skip]


def leaders(conn, season_year):
    ms._ensure_snow_tables(conn)
    return [(r['user_id'], r['earned']) for r in ms.season_leaders(conn, season_year, ms.SEASON_TOP)]


def pick(pool, n):
    """Взвешенно по билетам, без повторов."""
    pool, won = list(pool), []
    rnd = secrets.SystemRandom()
    while pool and len(won) < n:
        total = sum(t for _, t in pool)
        x, acc = rnd.uniform(0, total), 0
        for i, (uid, t) in enumerate(pool):
            acc += t
            if x <= acc:
                won.append((uid, t))
                pool.pop(i)
                break
    return won


async def main():
    start, end = ms._window(ms._config())
    year = start.year
    if CMD == "cleanup":
        for line in await ms.season_cleanup(dry=not APPLY):
            print(line)
        if not APPLY:
            print("Это проверка. Снять: ... mognu_raffle.py cleanup --apply")
        return
    with get_db() as conn:
        top = leaders(conn, year)
        pool = tickets(conn, year, exclude=[u for u, _ in top])
        drawn = conn.execute("SELECT place, user_id, tickets, prize_days, note FROM mognu_raffle WHERE season = ? ORDER BY place",
                             (year,)).fetchall()
        print(f"Сезон {year}: топ таблицы снежинок (по {ms.SEASON_TOP_DAYS} дн. без жребия):")
        for place, (uid, earned) in enumerate(top, 1):
            print(f"  {place}. {who(conn, uid)} — {earned} ❄")
        print(f"Розыгрыш по билетам (кроме топа): участников {len(pool)}, билетов {sum(t for _, t in pool)}")
        if CMD == "show":
            for uid, t in pool[:30]:
                print(f"  {t} бил. — {who(conn, uid)}")
            if drawn:
                print("Уже разыграно:")
                for r in drawn:
                    print(f"  {r['place']}. {who(conn, r['user_id'])} — {r['tickets']} бил., +{r['prize_days']} дн., {r['note']}")
            return
        if CMD != "draw":
            sys.exit(__doc__)
        if drawn:
            print("Розыгрыш уже был — ничего не меняю:")
            for r in drawn:
                print(f"  {r['place']}. {who(conn, r['user_id'])} — {r['note']}")
            return
        drawn_pool = pick(pool, ms.RAFFLE_WINNERS)
        # места 1…N — топ таблицы снежинок, дальше — выигравшие по билетам; (user, билеты, дней, как получил)
        winners = [(uid, 0, ms.SEASON_TOP_DAYS, "top") for uid, _ in top] + \
                  [(uid, t, ms.RAFFLE_PRIZE_DAYS, "tickets") for uid, t in drawn_pool]
        if not winners:
            print("Ни снежинок, ни билетов — разыгрывать нечего.")
            return
        print("Победители:")
        for place, (uid, t, days, how) in enumerate(winners, 1):
            print(f"  {place}. {who(conn, uid)} — " + ("топ таблицы" if how == "top" else f"{t} бил.") + f", +{days} дн.")
        if not APPLY:
            print("Это проба (жребий каждый запуск новый). По-настоящему: ... mognu_raffle.py draw --apply")
            return
        for place, (uid, t, days, how) in enumerate(winners, 1):
            conn.execute("INSERT INTO mognu_raffle (season, place, user_id, tickets, prize_days, note) VALUES (?, ?, ?, ?, ?, ?)",
                         (year, place, uid, t, days, "pending"))
        conn.commit()
    from bot.services.rewards import grant_days_to_first_active_key
    for place, (uid, t, days, how) in enumerate(winners, 1):
        try:
            res = await grant_days_to_first_active_key(
                uid, days, source="mognu_raffle",
                reason=f"Новый год {year}: " + ("топ снежинок" if how == "top" else "розыгрыш") + f", {place} место",
                reference_type="mognu_raffle", reference_id=f"{year}:{place}")
            note = "applied" if res.get("ok") else f"not_granted: {res.get('reason') or res.get('status')}"
        except Exception as error:  # noqa: BLE001
            note = f"error: {error}"[:120]
        with get_db() as conn:
            conn.execute("UPDATE mognu_raffle SET note = ? WHERE season = ? AND place = ?", (note, year, place))
        print(f"  {place} место: {note}" + ("" if note == "applied" else " — начисли вручную (нет действующего ключа?)"))


asyncio.run(main())
