#!/usr/bin/env python3
"""Новогодний розыгрыш и уборка после сезона (адвент-календарь Mognu, bot/services/mognu_season.py).

Запускать Python'ом бота:
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_raffle.py show            кто участвует, сколько билетов
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_raffle.py draw            проба: кто бы выиграл (ничего не пишет)
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_raffle.py draw --apply    розыгрыш: победители + дни к ключу
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_raffle.py cleanup         после 10 января: что снимется
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_raffle.py cleanup --apply снять подаренные устройства
Розыгрыш один за сезон: повторный draw --apply ничего не делает. Призы (с 26.12): 1 место — лучшему игроку «Сугроба»
за сезон (GAME_PRIZE_DAYS дней, год); перед --apply проверь его в админке «Новый год» (флаги читов), не засчитать:
--skip-game=<user_id>[,<user_id>…] — приз уйдёт следующему по рекорду. Дальше топ-SEASON_TOP по заработанным
снежинкам — SEASON_PLACE_PRIZES (полгода, 2 месяца, промокод −50%), без жребия; рекордсмена «Сугроба» пропускаем.
Потом среди остальных
по билетам разыгрываются RAFFLE_WINNERS призов по RAFFLE_PRIZE_DAYS дней — по числу drand (League of Entropy), раунд на
1 января 12:00 МСК (ms.draw_at_utc), формула — ms.draw_pick: проверить может любой. До этого времени draw (проба) берёт
последний раунд, а draw --apply отказывается. Итог (раунд, число, билеты, победители) — в mognu_draw, его показывает
вкладка «Розыгрыш» в кабинете. Тестовые аккаунты («видят заранее») не участвуют. По билетам — только
у кого есть ключ (хоть пробный), созданный до 1 января 00:00 МСК (RAFFLE_NEED_KEY, объявлено 26.12).
"""
import asyncio
import datetime
import json
import os
import sys
import urllib.request

ROOT = os.getenv("PAMIR_BOT_ROOT", "/root/YadrenoVPN")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from bot.services import mognu_season as ms  # noqa: E402
from database.connection import get_db  # noqa: E402

if not ms.load_settings_standalone():
    sys.exit("Не нашёл настройки сезона (custom_extensions/mognu_newyear.py) — без них не знаю даты и тестовые аккаунты.")

APPLY = "--apply" in sys.argv
CMD = next((a for a in sys.argv[1:] if not a.startswith("--")), "show")
SKIP_GAME = {int(x) for a in sys.argv[1:] if a.startswith("--skip-game=") for x in a.split("=", 1)[1].split(",") if x.strip()}


def who(conn, user_id):
    u = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not u:
        return f"user {user_id}"
    u = dict(u)
    name = u.get("username")
    return f"tg {u.get('telegram_id')}" + (f" @{name}" if name else "") + f" (user {user_id})"


def tickets(conn, season_year, exclude=(), no_key=None):
    """Участники розыгрыша по билетам; no_key — список, куда сложить тех, кого не пустили без ключа."""
    ms._ensure_extra_tables(conn)
    skip = set(exclude) | ms._hidden_user_ids(conn)
    need = getattr(ms, "RAFFLE_NEED_KEY", False)
    before = ms.raffle_key_deadline_utc(season_year) if need else None
    out = []
    for r in conn.execute("SELECT user_id, COUNT(*) FROM mognu_tickets WHERE season = ? AND created_at <= ? GROUP BY user_id "
                          "ORDER BY 2 DESC", (season_year, ms.raffle_key_deadline_utc(season_year))):
        uid, n = int(r[0]), int(r[1])
        if uid in skip:
            continue
        if need and not ms.has_key(conn, uid, before):
            if no_key is not None:
                no_key.append((uid, n))
            continue
        out.append((uid, n))
    return out


def leaders(conn, season_year, skip=()):
    ms._ensure_snow_tables(conn)
    rows = ms.season_leaders(conn, season_year, ms.SEASON_TOP + len(skip))
    return [(r['user_id'], r['earned']) for r in rows if r['user_id'] not in set(skip)][:ms.SEASON_TOP]


def drand(at=None):
    """(раунд, число) drand: раунд, вышедший в момент at (UTC), или последний; None — раунд ещё не вышел."""
    def get(path):
        req = urllib.request.Request(ms.DRAND_API + path, headers={"User-Agent": "mognu-raffle"})
        return json.loads(urllib.request.urlopen(req, timeout=20).read().decode())
    if at is None:
        r = get("/public/latest")
        return int(r["round"]), r["randomness"]
    info = get("/info")
    rnd = int((at.timestamp() - int(info["genesis_time"])) // int(info["period"])) + 1
    try:
        r = get(f"/public/{rnd}")
    except Exception:  # noqa: BLE001 — раунд ещё не вышел (drand отвечает ошибкой)
        return None
    return int(r["round"]), r["randomness"]


def entries_for(conn, season_year, users):
    """(код, user_id) билетов этих людей, выданных до конца сезона."""
    users = set(users)
    deadline = ms.raffle_key_deadline_utc(season_year)
    return [(c, int(u)) for c, u in conn.execute(
        "SELECT code, user_id FROM mognu_tickets WHERE season = ? AND created_at <= ? AND code IS NOT NULL ORDER BY code",
        (season_year, deadline)) if int(u) in users]


def prize_label(prize):
    kind, value = prize
    return f"промокод −{value}%" if kind == "promo" else f"+{value} дн."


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
        players = ms.game_champions(conn, year, 10)
        champ = next((p for p in players if p['user_id'] not in SKIP_GAME), None)
        top = leaders(conn, year, [champ['user_id']] if champ else [])
        top_ids = {u for u, _ in top}
        no_key = []
        pool = tickets(conn, year, exclude=list(top_ids) + ([champ['user_id']] if champ else []), no_key=no_key)
        drawn = conn.execute("SELECT place, user_id, tickets, prize_days, note FROM mognu_raffle WHERE season = ? ORDER BY place",
                             (year,)).fetchall()
        print(f"Сезон {year}. Лучший игрок «Сугроба» (+{ms.GAME_PRIZE_DAYS} дн.; проверь в админке «Новый год»):")
        for i, p in enumerate(players[:5], 1):
            mark = ("  ← приз" if champ and p['user_id'] == champ['user_id'] else
                    "  (не засчитан: --skip-game)" if p['user_id'] in SKIP_GAME else "")
            dur = f", партия {p['secs'] // 60} мин {p['secs'] % 60} с" if p.get('secs') is not None else ""
            print(f"  {i}. {who(conn, p['user_id'])} — рекорд {p['best']}{dur}, партий {p['games']}{mark}")
            if p.get('flag'):
                print(f"     ⚠ похоже на бота: {p['flag']} — проверь, при необходимости --skip-game={p['user_id']}")
        if not players:
            print("  никто не играл")
        print(f"Топ-{ms.SEASON_TOP} по снежинкам (без жребия; рекордсмена «Сугроба» пропускаем):")
        for place, (uid, earned) in enumerate(top, 1):
            print(f"  {place}. {who(conn, uid)} — {earned} ❄ → {prize_label(ms.SEASON_PLACE_PRIZES[place - 1])}")
        print(f"Розыгрыш по билетам, {ms.RAFFLE_WINNERS} × {ms.RAFFLE_PRIZE_DAYS} дн. (кроме победителей выше): участников {len(pool)}, билетов {sum(t for _, t in pool)}")
        if no_key:
            print(f"Без ключа — в розыгрыше по билетам не участвуют: {len(no_key)}")
            for uid, t in no_key[:30]:
                print(f"  {t} бил. — {who(conn, uid)}")
        if CMD == "show":
            print("Участвуют:" if pool else "Участвуют: никто")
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
        ms._ensure_ticket_codes(conn)
        entries = entries_for(conn, year, [u for u, _ in pool])
        at = ms.draw_at_utc(year)
        beacon = drand(at) if datetime.datetime.now(datetime.timezone.utc) >= at else None
        if beacon is None:
            if APPLY:
                sys.exit(f"Розыгрыш по билетам — по числу drand {at:%d.%m %H:%M} UTC (12:00 МСК); оно ещё не вышло. Запусти после.")
            beacon = drand()
            print(f"Проба: раунд drand на 12:00 МСК ещё не вышел — беру последний, № {beacon[0]}")
        print(f"drand: раунд № {beacon[0]}, число {beacon[1][:16]}…; билетов в розыгрыше {len(entries)}")
        counts = dict(pool)
        drawn_pool = [(uid, counts.get(uid, 0)) for _, uid in ms.draw_pick(beacon[1], entries, ms.RAFFLE_WINNERS)]
        codes_won = {uid: code for code, uid in ms.draw_pick(beacon[1], entries, ms.RAFFLE_WINNERS)}
        # место 1 — рекорд «Сугроба», дальше топ снежинок, потом выигравшие по билетам; (user, билеты, дней, как получил)
        # days — дней к ключу; у 3-го места вместо дней промокод (days = 0, how = "promo:<процент>")
        winners = ([(champ['user_id'], 0, ms.GAME_PRIZE_DAYS, "game")] if champ else []) + \
                  [(uid, 0, ms.SEASON_PLACE_PRIZES[i][1], "top") if ms.SEASON_PLACE_PRIZES[i][0] == "days"
                   else (uid, 0, 0, f"promo:{ms.SEASON_PLACE_PRIZES[i][1]}") for i, (uid, _) in enumerate(top)] + \
                  [(uid, t, ms.RAFFLE_PRIZE_DAYS, "tickets") for uid, t in drawn_pool]
        if not winners:
            print("Ни снежинок, ни билетов — разыгрывать нечего.")
            return
        print("Победители:")
        for place, (uid, t, days, how) in enumerate(winners, 1):
            what = {"top": "топ снежинок", "game": "рекорд «Сугроба»"}.get(how) or ("топ снежинок" if how.startswith("promo") else f"{t} бил.")
            print(f"  {place}. {who(conn, uid)} — {what}, " + (f"промокод −{how.split(':')[1]}%" if how.startswith("promo") else f"+{days} дн."))
        if not APPLY:
            print("Это проба. По-настоящему (1 января после 12:00 МСК): ... mognu_raffle.py draw --apply")
            return
        for place, (uid, t, days, how) in enumerate(winners, 1):
            conn.execute("INSERT INTO mognu_raffle (season, place, user_id, tickets, prize_days, note) VALUES (?, ?, ?, ?, ?, ?)",
                         (year, place, uid, t, days, "pending"))
        ms._ensure_draw_table(conn)                # итог розыгрыша по билетам — для вкладки «Розыгрыш» и проверки
        conn.execute("INSERT OR REPLACE INTO mognu_draw (season, round, randomness, tickets, winners) VALUES (?, ?, ?, ?, ?)",
                     (year, beacon[0], beacon[1], json.dumps(sorted(entries)),
                      json.dumps([{"code": codes_won[uid], "user_id": uid, "days": ms.RAFFLE_PRIZE_DAYS} for uid, _ in drawn_pool])))
        conn.commit()
    from bot.services.rewards import grant_days_to_first_active_key
    for place, (uid, t, days, how) in enumerate(winners, 1):
        try:
            if how.startswith("promo"):           # 3-е место — промокод, применится к ближайшей оплате сам
                note = "applied promo " + ms.prize_promo(uid, int(how.split(":")[1]), year)
            else:
                res = await grant_days_to_first_active_key(
                    uid, days, source="mognu_raffle",
                    reason=f"Новый год {year}: " + {"top": "топ снежинок", "game": "рекорд «Сугроба»"}.get(how, "розыгрыш") + f", {place} место",
                    reference_type="mognu_raffle", reference_id=f"{year}:{place}")
                note = "applied" if res.get("ok") else f"not_granted: {res.get('reason') or res.get('status')}"
        except Exception as error:  # noqa: BLE001
            note = f"error: {error}"[:120]
        with get_db() as conn:
            conn.execute("UPDATE mognu_raffle SET note = ? WHERE season = ? AND place = ?", (note, year, place))
        print(f"  {place} место: {note}" + ("" if note.startswith("applied") else " — начисли вручную (нет действующего ключа?)"))


asyncio.run(main())
