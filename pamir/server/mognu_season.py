"""Новогодний сезон Mognu на стороне бота: цена со скидкой в списках тарифов, адвент-календарь и «Твой год с Mognu».

Ставится в /root/YadrenoVPN/bot/services/mognu_season.py (patch_mognu_newyear.py), вызывается из mini_app_api.py
и page_button_items.py. Даты и «видят заранее» берутся из настроек расширения mognu_newyear (админка → Расширения),
так что скидка, календарь и итоги года включаются и выключаются в одном месте.

  • Скидка: сама цена при оплате считается политикой расширения; здесь — только показ «было → стало» в списках.
  • Адвент-календарь 20–31 декабря: одна коробка в день, подарок выдаёт сервер и запоминает (повторно не выдаётся).
    Три скидки, 50 ₽ на баланс (только тем, кто хоть раз платил, остальным — промокод), открытка и пожелания;
    27 — код другу −50% (и до конца сезона за приглашённого друга +REF_DAYS_SEASON дней обоим), 28 — +1 устройство
    до конца сезона (потом снимается: season_cleanup), 29 — золотая шапка Могну, 30 и 31 — билеты в розыгрыш,
    за все 12 коробок без пропусков — ещё билет. Розыгрыш 1 января: mognu_raffle.py.
  • Итоги года: трафик за год по ежедневным снимкам, лучший месяц и день, место среди всех пользователей,
    приглашённые друзья, чаты с поддержкой, вращения колеса, оплаты, подарок от Могну в конце (один за сезон); плюс общая карточка всех пользователей —
    любимая страна по суммарному трафику серверов (панель не делит трафик человека по серверам, и мы этого не пишем).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import logging
import secrets
import sqlite3
import string
import time
from typing import Any

logger = logging.getLogger(__name__)

MSK = datetime.timezone(datetime.timedelta(hours=3))
EXT_ID = 'mognu_newyear'
POLICY_NAME = 'ext_mognu_newyear'

# Подарки календаря по дням декабря: (вид, значение). promo — скидка %, balance — рубли на баланс,
# card — открытка, days — дни к подписке (без оплаты или без ключа — промокод ADVENT_DAYS_FALLBACK_PROMO),
# friend — промокод −value% для друга (сам не применяется); slot — +1 устройство к действующему ключу до конца сезона;
# outfit — золотая шапка Могну (только вид); ticket — билет в розыгрыш. 31-го к скидке — ещё билет, за все 12 — ещё один.
# wish (пожелание) в расписании больше нет, но уже открытые такие коробки показываются как раньше.
# В каждой коробке ещё и снежинки (SNOW_BOX) — валюта сезона, см. «Снежинки Могну» ниже.
ADVENT = {
    20: ('ticket', 1), 21: ('promo', 10), 22: ('days', 2), 23: ('balance', 50),
    24: ('card', 0), 25: ('ticket', 1), 26: ('days', 3), 27: ('friend', 50),
    28: ('slot', 1), 29: ('outfit', 0), 30: ('ticket', 1), 31: ('promo', 30),
}
SLOT_FALLBACK_PROMO = 15      # нет действующего ключа — вместо устройства промокод
SLOT_MAX = 10                 # выше этого лимита устройств подарок не поднимает
REF_DAYS_SEASON = 14          # «Приведи друга» в сезон: дней обоим вместо обычных (billing.py, patch_ref_days_season.py)
# Призы 1 января (с 26.12; было: топ-3 и 3 по билетам — по году): рекордсмен «Сугроба» — год (GAME_PRIZE_DAYS),
# топ-3 по снежинкам — SEASON_PLACE_PRIZES (полгода, 2 месяца, промокод −50%), по билетам — 3 победителя по месяцу.
# Один приз на человека.
RAFFLE_WINNERS = 3
RAFFLE_PRIZE_DAYS = 30
# Розыгрыш по билетам — только для тех, у кого есть ключ (хоть пробный, хоть уже истёкший), созданный до конца сезона
# (31.12 23:59 МСК). Объявлено 26.12: приз — подписка, и аккаунты, заведённые ради одних билетов, её не забирают.
RAFFLE_NEED_KEY = True
ADVENT_FIRST, ADVENT_LAST = 20, 31
# Кому дни не положены (ни одной оплаты или нет действующего ключа) — промокод вместо дней.
ADVENT_DAYS_FALLBACK_PROMO = 15
ADVENT_DAYS_FALLBACK_PROMO_BIG = 30   # вместо главного подарка 31 декабря
ADVENT_BALANCE_FALLBACK_PROMO = 10    # вместо рублей на баланс тем, кто ещё ни разу не платил
# Подарок в конце итогов года: дни тем, кто платил и у кого есть действующий ключ, остальным — промокод.
GIFT_DAYS = 14
GIFT_PROMO = 30


# ── настройки и даты ──────────────────────────────────────────────────────────

def _config() -> dict[str, Any]:
    try:
        from bot.utils.extension_settings import get_extension_config
        return dict(get_extension_config(EXT_ID) or {})
    except Exception as error:
        logger.warning('mognu_season: extension config unavailable: %s', error)
        return {}


def load_settings_standalone() -> bool:
    """Для скриптов вне бота (mognu_raffle.py, mognu_season_notify.py): поля настроек регистрирует сам бот, когда
    загружает расширение custom_extensions/mognu_newyear.py, — без этого _config() пуст (выключено, нет «Видят
    заранее»). Читаем список полей из файла расширения как данные (ast, код не выполняется) и регистрируем;
    сохранённые в админке значения бот хранит отдельно — они подхватываются как есть."""
    import ast
    import os
    from bot.utils import extension_settings as es
    if es.EXTENSION_SETTINGS.get(es.normalize_extension_id(EXT_ID)):
        return True
    path = os.path.join(os.getcwd(), 'custom_extensions', f'{EXT_ID}.py')
    try:
        tree = ast.parse(open(path, encoding='utf-8').read())
    except OSError as error:
        logger.warning('mognu_season: no extension file %s: %s', path, error)
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, 'id', None) == 'register_extension_settings':
            arg = next((k.value for k in node.keywords if k.arg == 'fields'), node.args[0] if node.args else None)
            if arg is not None:
                es.register_extension_settings(EXT_ID, ast.literal_eval(arg))
                return True
    return False


def _date(value: Any, fallback: datetime.date) -> datetime.date:
    try:
        return datetime.date.fromisoformat(str(value).strip())
    except Exception:
        return fallback


def _window(config: dict[str, Any]) -> tuple[datetime.date, datetime.date]:
    return (_date(config.get('start'), datetime.date(2026, 12, 20)),
            _date(config.get('end'), datetime.date(2027, 1, 10)))


def _today() -> datetime.date:
    return datetime.datetime.now(MSK).date()


def _preview_telegram_ids(config: dict[str, Any]) -> set[int]:
    raw = str(config.get('preview_telegram_ids') or '')
    return {int(p) for p in raw.replace(';', ',').split(',') if p.strip().isdigit()}


def season(telegram_id: int | None) -> str | None:
    """'on' during the New Year window, 'preview' for preview Telegram IDs before it, None otherwise."""
    config = _config()
    if not config.get('enabled'):
        return None
    start, end = _window(config)
    today = _today()
    if start <= today <= end:
        return 'on'
    if today < start and telegram_id and int(telegram_id) in _preview_telegram_ids(config):
        return 'preview'
    return None


def _user(conn, telegram_id: int):
    return conn.execute("SELECT id, created_at FROM users WHERE telegram_id = ?", (telegram_id,)).fetchone()


# ── скидка в списках тарифов ──────────────────────────────────────────────────

def sale_for(tariff: dict[str, Any], user_id: int | None) -> dict[str, Any] | None:
    """The New Year price for a tariff list, from the same pricing policy that charges it; None — no sale."""
    try:
        from bot.utils.policy_registry import PRICING_POLICIES
        policy = PRICING_POLICIES.get(POLICY_NAME)
        price = int(tariff.get('price_minor') or 0)
        if policy is None or price <= 0:
            return None
        decision = policy({
            'tariff': dict(tariff), 'user_id': user_id, 'purpose': 'display', 'payment_type': 'display',
            'quote': {'original_amount': price, 'final_amount': price},
        })
    except Exception as error:
        logger.warning('mognu_season: sale preview failed tariff=%s: %s', tariff.get('id'), error)
        return None
    if not decision or 'final_amount' not in decision:
        return None
    final = int(decision['final_amount'])
    if final >= price:
        return None
    meta = dict(decision.get('metadata') or {})
    return {
        'sale_price_minor': final,
        'sale_percent': meta.get('percent'),
        'sale_until': meta.get('until'),
        'sale_label': decision.get('label'),
    }


def user_id_for_telegram(telegram_id: Any) -> int | None:
    try:
        tid = int(telegram_id)
    except (TypeError, ValueError):
        return None
    from database.connection import get_db
    with get_db() as conn:
        row = conn.execute("SELECT id FROM users WHERE telegram_id = ?", (tid,)).fetchone()
    return int(row['id']) if row else None


# ── адвент-календарь ──────────────────────────────────────────────────────────

def _ensure_advent_table(conn) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mognu_advent ("
        "user_id INTEGER NOT NULL, season INTEGER NOT NULL, day INTEGER NOT NULL, "
        "prize TEXT NOT NULL, value INTEGER NOT NULL DEFAULT 0, code TEXT, note TEXT, "
        "opened_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (user_id, season, day))"
    )


def _ensure_extra_tables(conn) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mognu_tickets (user_id INTEGER NOT NULL, season INTEGER NOT NULL, reason TEXT NOT NULL, "
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (user_id, season, reason))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mognu_slot_grants (user_id INTEGER NOT NULL, season INTEGER NOT NULL, key_id INTEGER NOT NULL, "
        "prev_slots INTEGER, granted_limit INTEGER NOT NULL, granted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
        "reverted_at TIMESTAMP, revert_note TEXT, PRIMARY KEY (user_id, season))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mognu_raffle (season INTEGER NOT NULL, place INTEGER NOT NULL, user_id INTEGER NOT NULL, "
        "tickets INTEGER NOT NULL, prize_days INTEGER NOT NULL, note TEXT, drawn_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
        "PRIMARY KEY (season, place))"
    )


# ── билеты: у каждого свой код из 6 букв (THDHSG), розыгрыш по числу drand ─────────────────────────────────────
TICKET_ABC = "ABCDEFGHJKLMNPQRSTUVWXYZ"          # без I и O — их путают с 1 и 0, когда код переписывают
TICKET_BAD = ("XUY", "HUY", "HUI", "HUJ", "XYU", "PZD", "PIZD", "BLY", "BLJ", "SUK", "EBA", "EBL", "EBU", "YEB", "GAY", "SEX",
              "FUC", "FCK", "ASS", "DIC", "COCK", "CUM", "NAH", "ZHOP", "JOP", "MUD", "PID", "PDR", "XER", "HER", "NUD", "NIG",
              "SUC", "GAND", "DERM", "SRA", "SRAK", "PUT", "ZAD", "TRAH", "KAK", "GOV")
DRAND_API = "https://api.drand.sh"                # default chain League of Entropy: /info, /public/<раунд>
DRAW_WINNER_SALT = "{randomness}:{k}"             # победитель k: SHA-256 этой строки mod число оставшихся билетов


def _ticket_code(conn) -> str:
    while True:
        code = ''.join(secrets.choice(TICKET_ABC) for _ in range(6))
        if any(bad in code for bad in TICKET_BAD):
            continue
        if conn.execute("SELECT 1 FROM mognu_tickets WHERE code = ?", (code,)).fetchone() is None:
            return code


def _ensure_ticket_codes(conn, commit: bool = True) -> None:
    """Столбец code и коды для всех билетов без кода (выданные до 26.12 получают их задним числом, по порядку)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(mognu_tickets)")}
    if 'code' not in cols:
        conn.execute("ALTER TABLE mognu_tickets ADD COLUMN code TEXT")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS mognu_tickets_code ON mognu_tickets (code)")
    rows = conn.execute("SELECT rowid FROM mognu_tickets WHERE code IS NULL ORDER BY created_at, rowid").fetchall()
    for (rid,) in rows:
        conn.execute("UPDATE mognu_tickets SET code = ? WHERE rowid = ?", (_ticket_code(conn), rid))
    if rows and commit:
        conn.commit()


def _add_ticket(conn, user_id: int, season_year: int, reason: str) -> None:
    conn.execute("INSERT OR IGNORE INTO mognu_tickets (user_id, season, reason) VALUES (?, ?, ?)",
                 (user_id, season_year, reason))
    _ensure_ticket_codes(conn, commit=False)     # код — в той же записи, сохранится вместе с остальным


def draw_at_utc(season_year: int) -> datetime.datetime:
    """Розыгрыш по билетам — 1 января в 12:00 МСК: берётся раунд drand, вышедший в эту минуту."""
    return datetime.datetime(season_year + 1, 1, 1, 12, 0, tzinfo=MSK).astimezone(datetime.timezone.utc)


def draw_pick(randomness: str, entries: list[tuple[str, int]], n: int) -> list[tuple[str, int]]:
    """Победители по билетам. entries — (код, user_id) всех билетов в розыгрыше. Порядок проверяемый: билеты по
    алфавиту кодов; k-й победитель (k = 0, 1, 2) — билет № SHA-256("<число drand>:k") mod <сколько билетов осталось>;
    после победы все билеты этого игрока выбывают (один приз на человека)."""
    remaining, out = sorted(entries), []
    for k in range(n):
        if not remaining:
            break
        h = int(hashlib.sha256(DRAW_WINNER_SALT.format(randomness=randomness, k=k).encode()).hexdigest(), 16)
        code, uid = remaining[h % len(remaining)]
        out.append((code, uid))
        remaining = [e for e in remaining if e[1] != uid]
    return out


def _ensure_draw_table(conn) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mognu_draw (season INTEGER PRIMARY KEY, round INTEGER NOT NULL, randomness TEXT NOT NULL, "
        "tickets TEXT NOT NULL, winners TEXT NOT NULL, drawn_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
    )


def prize_winner_ids(conn, season_year: int) -> set[int]:
    """Кто по текущим таблицам получает приз без жребия: рекордсмен «Сугроба» и топ-SEASON_TOP по снежинкам
    (рекордсмена в таблице снежинок пропускают) — их билеты в розыгрыш не идут. Так же считает mognu_raffle.py."""
    champ = game_champions(conn, season_year, 1)
    out = {champ[0]['user_id']} if champ else set()
    leaders = [int(r['user_id']) for r in season_leaders(conn, season_year, SEASON_TOP + 1) if int(r['user_id']) not in out]
    return out | set(leaders[:SEASON_TOP])


def _draw_state(conn, user_id: int | None, season_year: int) -> dict[str, Any]:
    """Вкладка «Розыгрыш»: мои билеты, сколько всего, список кодов; после розыгрыша — раунд, число и победители."""
    _ensure_ticket_codes(conn)
    _ensure_draw_table(conn)
    deadline = raffle_key_deadline_utc(season_year)
    winners_now = prize_winner_ids(conn, season_year)
    hidden = _hidden_user_ids(conn) | winners_now   # и те, кто уже получает приз без жребия
    rows = conn.execute("SELECT code, user_id FROM mognu_tickets WHERE season = ? AND created_at <= ? AND code IS NOT NULL "
                        "ORDER BY code", (season_year, deadline)).fetchall()
    keyed = {}
    entries = []
    for code, uid in rows:
        uid = int(uid)
        if uid in hidden:
            continue
        if RAFFLE_NEED_KEY:
            if uid not in keyed:
                keyed[uid] = has_key(conn, uid, deadline)
            if not keyed[uid]:
                continue
        entries.append((code, uid))
    mine = [r[0] for r in conn.execute("SELECT code FROM mognu_tickets WHERE season = ? AND user_id = ? AND code IS NOT NULL "
                                       "AND created_at <= ? ORDER BY created_at, rowid", (season_year, user_id, deadline))] if user_id else []
    out: dict[str, Any] = {'at': draw_at_utc(season_year).strftime('%Y-%m-%dT%H:%M:%SZ'), 'mine': mine,
                           'total': len(entries), 'players': len({u for _, u in entries}),
                           'prize_already': bool(user_id and user_id in winners_now),
                           'codes': [c for c, _ in entries], 'winners_n': RAFFLE_WINNERS, 'days': RAFFLE_PRIZE_DAYS,
                           'formula': 'билеты по алфавиту; k-й победитель (k = 0, 1, 2) — билет № SHA-256("<число>:k") '
                                      'mod <сколько билетов осталось>; после победы все билеты игрока выбывают'}
    row = conn.execute("SELECT round, randomness, tickets, winners FROM mognu_draw WHERE season = ?", (season_year,)).fetchone()
    if row:
        tickets, winners = json.loads(row[2]), json.loads(row[3])
        names = _names(conn, [int(w['user_id']) for w in winners])
        out['result'] = {'round': int(row[0]), 'randomness': row[1], 'total': len(tickets), 'codes': [t[0] for t in tickets],
                         'verify': f'{DRAND_API}/public/{int(row[0])}',
                         'winners': [{'code': w['code'], 'days': w.get('days', RAFFLE_PRIZE_DAYS),
                                      'me': bool(user_id and int(w['user_id']) == user_id),
                                      'name': names.get(int(w['user_id']), f"Игрок #{w['user_id']}")} for w in winners]}
    return out


def ref_days(default: int) -> int:
    """«Приведи друга»: в новогодний сезон (с начала окна до его конца, для всех) — REF_DAYS_SEASON дней."""
    try:
        start, end = _window(_config())
        if start <= _today() <= end:
            return max(int(default), REF_DAYS_SEASON)
    except Exception as error:  # noqa: BLE001
        logger.warning('mognu_season: ref_days failed: %s', error)
    return int(default)


def _slot_key(conn, user_id: int):
    """Действующий ключ, настроенный в панели, — тот, что дольше действует (бессрочный первым)."""
    return conn.execute(
        "SELECT id, server_id, panel_email FROM vpn_keys WHERE user_id = ? AND panel_email IS NOT NULL AND server_id IS NOT NULL "
        "AND (expires_at IS NULL OR expires_at > datetime('now')) ORDER BY expires_at IS NULL DESC, expires_at DESC LIMIT 1",
        (user_id,),
    ).fetchone()


def _key_limits(conn, key_id: int) -> tuple[int | None, int]:
    """(докупленные слоты или None, текущий лимит устройств) — как считает бот (_device_slots_handler)."""
    slot = conn.execute("SELECT device_limit FROM key_device_slots WHERE key_id = ?", (key_id,)).fetchone()
    base = conn.execute(
        "SELECT COALESCE(vk.max_ips_override, (SELECT t.max_ips FROM tariffs t WHERE t.id = vk.tariff_id), 1) "
        "FROM vpn_keys vk WHERE vk.id = ?", (key_id,)).fetchone()
    prev = int(slot[0]) if slot else None
    return prev, max(int(prev or 1), int(base[0] or 1) if base else 1)


async def _panel_limit(conn, key_id: int, limit: int) -> bool:
    """Лимит устройств в панели — тем же вызовом, что покупка устройства в боте."""
    from bot.services.vpn_api import get_client_from_server_data
    key = conn.execute("SELECT server_id, panel_email FROM vpn_keys WHERE id = ?", (key_id,)).fetchone()
    server = conn.execute("SELECT * FROM servers WHERE id = ?", (key['server_id'],)).fetchone() if key else None
    if not key or not server:
        return False
    client = get_client_from_server_data(dict(server))
    return bool(await client.update_client_full(email=key['panel_email'], limit_ip=int(limit)))


def _advent_today(state: str, opened: dict[int, dict], start: datetime.date) -> int | None:
    """Which box can be opened now: the date's box in December; in preview — the next unopened one, straight away."""
    today = _today()
    if state == 'on':
        if today.month == 12 and ADVENT_FIRST <= today.day <= ADVENT_LAST and today.year == start.year:
            return today.day
        return None
    # preview (owner testing before Dec 20): boxes in order, the next one right after the previous — no waiting a day
    for day in range(ADVENT_FIRST, ADVENT_LAST + 1):
        if day not in opened:
            return day
    return None


def advent_status(telegram_id: int) -> dict[str, Any]:
    state = season(telegram_id)
    if not state:
        return {'available': False}
    start, _ = _window(_config())
    from database.connection import get_db
    with get_db() as conn:
        _ensure_advent_table(conn)
        user = _user(conn, telegram_id)
        rows = [] if not user else conn.execute(
            "SELECT day, prize, value, code, note, opened_at FROM mognu_advent WHERE user_id = ? AND season = ?",
            (user['id'], start.year),
        ).fetchall()
    opened = {int(r['day']): dict(r) for r in rows}
    today = _advent_today(state, opened, start)
    days = []
    for day in range(ADVENT_FIRST, ADVENT_LAST + 1):
        if day in opened:
            r = opened[day]
            days.append({'day': day, 'state': 'opened', 'prize': r['prize'], 'value': r['value'],
                         'code': r['code'], 'note': r['note']})
        elif day == today:
            days.append({'day': day, 'state': 'today'})
        elif state == 'on' and _today().month == 12 and day < _today().day:
            days.append({'day': day, 'state': 'missed'})
        else:
            days.append({'day': day, 'state': 'locked'})
    extra = _season_extras(telegram_id, start.year)
    try:
        with get_db() as conn:
            extra.update(_snow_extras(conn, int(user['id']) if user else None, start, state))
            if user:
                got = {r['ref']: int(r['delta']) for r in conn.execute(
                    "SELECT ref, delta FROM mognu_snow WHERE user_id = ? AND season = ? AND (ref LIKE 'box:%' OR ref LIKE 'streak:%' OR ref LIKE 'x2:box:%' OR ref LIKE 'x2:streak:%')",
                    (user['id'], start.year))}
                for d in days:
                    if d['state'] == 'opened':
                        d['snow'] = sum(got.get(p + f"{k}:{d['day']}", 0) for p in ('', 'x2:') for k in ('box', 'streak'))
    except Exception as error:  # noqa: BLE001 — снежинки не должны ломать календарь
        logger.warning('mognu_season: snow extras failed: %s', error)
    return {'available': True, 'state': state, 'today': today, 'days': days, **extra}


def _season_extras(telegram_id: int, season_year: int) -> dict[str, Any]:
    """Билеты, золотая шапка и итоги розыгрыша — для кабинета."""
    from database.connection import get_db
    out: dict[str, Any] = {'tickets': 0, 'outfit': False, 'raffle': None,
                           'raffle_winners': RAFFLE_WINNERS, 'raffle_days': RAFFLE_PRIZE_DAYS, 'ref_days': REF_DAYS_SEASON,
                           'game_prize_days': GAME_PRIZE_DAYS, 'raffle_need_key': RAFFLE_NEED_KEY,
                           'place_prizes': [list(p) for p in SEASON_PLACE_PRIZES]}
    try:
        with get_db() as conn:
            _ensure_advent_table(conn)
            _ensure_extra_tables(conn)
            user = _user(conn, telegram_id)
            uid = int(user['id']) if user else None
            if uid:
                out['tickets'] = int(conn.execute("SELECT COUNT(*) FROM mognu_tickets WHERE user_id = ? AND season = ?",
                                                  (uid, season_year)).fetchone()[0])
                _ensure_snow_tables(conn)
                out['outfit'] = _has_outfit(conn, uid, season_year)
                out['banned'] = _banned(conn, uid, season_year)   # исключён в админке — кабинет покажет окно
                out['has_key'] = has_key(conn, uid)
            rows = conn.execute("SELECT place, user_id FROM mognu_raffle WHERE season = ? ORDER BY place", (season_year,)).fetchall()
            if rows:
                out['raffle'] = {'drawn': True, 'winners': len(rows), 'won': any(uid and int(r['user_id']) == uid for r in rows)}
    except Exception as error:  # noqa: BLE001
        logger.warning('mognu_season: extras failed: %s', error)
    return out


def raffle_key_deadline_utc(season_year: int) -> str:
    """Ключ для розыгрыша по билетам должен появиться до 1 января 00:00 МСК (в UTC — как vpn_keys.created_at)."""
    return _utc(datetime.date(season_year + 1, 1, 1))


def has_key(conn, user_id: int, before: str | None = None) -> bool:
    """Есть ли у человека хоть один ключ (пробный и истёкший тоже считаются); before — создан не позже (UTC)."""
    sql, args = "SELECT 1 FROM vpn_keys WHERE user_id = ?", [user_id]
    if before:
        sql += " AND created_at <= ?"
        args.append(before)
    return conn.execute(sql + " LIMIT 1", args).fetchone() is not None


def prize_promo(user_id: int, percent: int, season_year: int) -> str:
    """Промокод-приз розыгрыша (3-е место по снежинкам): личный, одноразовый, сам применится к ближайшей оплате."""
    from database.db_promotions import create_promo_code
    from bot.services.promotions import activate_promo_code_for_user, get_active_promo_discount_percent
    until = (datetime.datetime.combine(datetime.date(season_year + 1, 1, 1) + datetime.timedelta(days=PRIZE_PROMO_DAYS - 1),
                                       datetime.time(23, 59, 59), MSK).astimezone(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S'))
    code = _new_code('ITOGI')
    create_promo_code(code=code, discount_percent=int(percent), expires_at=until, activation_limit=1,
                      source=f'mognu_raffle:{season_year}:{user_id}', code_type='promo', issued_to_user_id=user_id)
    if get_active_promo_discount_percent(user_id) < int(percent):
        activate_promo_code_for_user(user_id, code)
    return code


def _new_code(prefix: str) -> str:
    alphabet = string.ascii_uppercase + string.digits
    return prefix + ''.join(secrets.choice(alphabet) for _ in range(6))


def _has_paid(conn, user_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM payments WHERE user_id = ? AND status = 'paid' AND payable_amount_minor > 0 LIMIT 1",
        (user_id,),
    ).fetchone() is not None


def _paid_and_active(conn, user_id: int) -> bool:
    paid = _has_paid(conn, user_id)
    active = conn.execute(
        "SELECT 1 FROM vpn_keys WHERE user_id = ? AND expires_at IS NOT NULL AND expires_at > datetime('now') LIMIT 1",
        (user_id,),
    ).fetchone()
    return bool(paid and active)


async def advent_open(telegram_id: int) -> dict[str, Any]:
    """Opens today's box once: records it first (so a double tap gives nothing twice), then hands out the prize."""
    status = advent_status(telegram_id)
    if not status.get('available'):
        return {'ok': False, 'reason': 'not_available'}
    day = status.get('today')
    if not day:
        return {'ok': False, 'reason': 'no_box_today'}
    config = _config()
    start, end = _window(config)
    # promo codes live until the last day of the New Year window (MSK end of day, stored in UTC)
    promo_until = (datetime.datetime.combine(end, datetime.time(23, 59, 59), MSK)
                   .astimezone(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S'))

    from database.connection import get_db
    from database.db_users import get_or_create_user

    user, _ = get_or_create_user(telegram_id)
    user_id = int(user['id'])
    prize, value = ADVENT[day]
    with get_db() as conn:
        _ensure_advent_table(conn)
        if prize == 'days' and not _paid_and_active(conn, user_id):
            prize, value = 'promo', (ADVENT_DAYS_FALLBACK_PROMO_BIG if day == ADVENT_LAST else ADVENT_DAYS_FALLBACK_PROMO)
        # money only for those who have paid at least once, or fresh accounts would farm it
        if prize == 'balance' and not _has_paid(conn, user_id):
            prize, value = 'promo', ADVENT_BALANCE_FALLBACK_PROMO
        if prize == 'slot' and not _slot_key(conn, user_id):
            prize, value = 'promo', SLOT_FALLBACK_PROMO
        cur = conn.execute(
            "INSERT OR IGNORE INTO mognu_advent (user_id, season, day, prize, value) VALUES (?, ?, ?, ?, ?)",
            (user_id, start.year, day, prize, value),
        )
        if cur.rowcount == 0:
            return {'ok': False, 'reason': 'already_opened'}

    code = None
    note = None
    try:
        if prize == 'promo':
            from database.db_promotions import create_promo_code
            from bot.services.promotions import activate_promo_code_for_user, get_active_promo_discount_percent
            code = _new_code('ELKA')
            create_promo_code(
                code=code, discount_percent=int(value), expires_at=promo_until, activation_limit=1,
                source=f'mognu_advent:{start.year}:{user_id}:{day}', code_type='promo', issued_to_user_id=user_id,
            )
            # apply it to the next payment unless a bigger discount is already waiting
            if get_active_promo_discount_percent(user_id) < int(value):
                activate_promo_code_for_user(user_id, code)
                note = 'applied'
        elif prize == 'friend':
            from database.db_promotions import create_promo_code
            code = _new_code('DRUG')
            # для друга: себе не применяем; одна активация, до конца праздников
            create_promo_code(
                code=code, discount_percent=int(value), expires_at=promo_until, activation_limit=1,
                source=f'mognu_advent_friend:{start.year}:{user_id}', code_type='promo', issued_to_user_id=None,
            )
            note = 'friend'
        elif prize == 'slot':
            note = await _grant_slot(user_id, start.year)
        elif prize == 'outfit':
            note = 'applied'
        elif prize == 'ticket':
            note = 'applied'
        elif prize == 'days':
            from bot.services.rewards import grant_days_to_first_active_key
            result = await grant_days_to_first_active_key(
                user_id, int(value), source='mognu_advent', reason=f'Адвент-календарь, {day} декабря',
                reference_type='mognu_advent', reference_id=f'{start.year}:{user_id}:{day}',
            )
            note = str(result.get('status') or ('applied' if result.get('ok') else 'failed'))
            if not result.get('ok'):
                logger.warning('mognu_season: advent days not granted user=%s day=%s: %s',
                               user_id, day, result.get('reason'))
        elif prize == 'balance':
            from bot.services.balance import credit_user_balance
            result = await credit_user_balance(
                user_id, int(value) * 100, source='mognu_advent', reason=f'Адвент-календарь, {day} декабря',
                reference_type='mognu_advent', reference_id=f'{start.year}:{user_id}:{day}',
            )
            note = 'applied' if result.get('ok') else 'failed'
            if not result.get('ok'):
                logger.warning('mognu_season: advent balance not credited user=%s day=%s: %s',
                               user_id, day, result.get('status'))
    except Exception as error:
        logger.exception('mognu_season: advent prize failed user=%s day=%s: %s', user_id, day, error)
        note = 'failed'

    with get_db() as conn:
        conn.execute(
            "UPDATE mognu_advent SET code = ?, note = ? WHERE user_id = ? AND season = ? AND day = ?",
            (code, note, user_id, start.year, day),
        )
        # билеты в розыгрыш: 30-го и 31-го, и ещё один — за все 12 коробок без пропусков
        _ensure_extra_tables(conn)
        if prize == 'ticket' or day == ADVENT_LAST:
            _add_ticket(conn, user_id, start.year, f'day{day}')
        opened = conn.execute("SELECT COUNT(*) FROM mognu_advent WHERE user_id = ? AND season = ?",
                              (user_id, start.year)).fetchone()[0]
        streak = int(opened) == ADVENT_LAST - ADVENT_FIRST + 1
        if streak:
            _add_ticket(conn, user_id, start.year, 'streak')
        _ensure_snow_tables(conn)
        snow_gain = _snow_box(conn, user_id, start.year, day)
        snow_streak = _streak_len({int(r[0]) for r in conn.execute(
            "SELECT day FROM mognu_advent WHERE user_id = ? AND season = ?", (user_id, start.year))}, day)
    return {'ok': True, 'day': day, 'prize': prize, 'value': value, 'code': code, 'note': note, 'streak': streak,
            'snow_gain': snow_gain, 'snow_streak': snow_streak, **_season_extras(telegram_id, start.year)}


async def _grant_slot(user_id: int, season_year: int) -> str:
    """+1 устройство к действующему ключу до конца сезона. Сначала панель, потом база (как покупка устройства)."""
    from database.connection import get_db
    with get_db() as conn:
        _ensure_extra_tables(conn)
        key = _slot_key(conn, user_id)
        if not key:
            return 'no_key'
        prev, current = _key_limits(conn, int(key['id']))
        if current >= SLOT_MAX:
            return 'max'
        new = current + 1
        if not await _panel_limit(conn, int(key['id']), new):
            logger.warning('mognu_season: slot panel update failed user=%s key=%s', user_id, key['id'])
            return 'failed'
        conn.execute("INSERT INTO key_device_slots (key_id, device_limit) VALUES (?, ?) "
                     "ON CONFLICT(key_id) DO UPDATE SET device_limit = excluded.device_limit", (int(key['id']), new))
        conn.execute("INSERT OR IGNORE INTO mognu_slot_grants (user_id, season, key_id, prev_slots, granted_limit) "
                     "VALUES (?, ?, ?, ?, ?)", (user_id, season_year, int(key['id']), prev, new))
    return 'applied'


async def season_cleanup(dry: bool = False) -> list[str]:
    """После конца сезона снимает подаренные устройства: −1 к лимиту ключа (докупленное за это время остаётся)."""
    start, end = _window(_config())
    out = []
    if _today() <= end:
        return [f'сезон ещё идёт (до {end}) — ничего не снимаю']
    from database.connection import get_db
    with get_db() as conn:
        _ensure_extra_tables(conn)
        rows = conn.execute("SELECT * FROM mognu_slot_grants WHERE season = ? AND reverted_at IS NULL", (start.year,)).fetchall()
        for g in rows:
            key_id = int(g['key_id'])
            slot = conn.execute("SELECT device_limit FROM key_device_slots WHERE key_id = ?", (key_id,)).fetchone()
            cur_slots = int(slot[0]) if slot else 1
            new_slots = max(1, cur_slots - 1)
            base = conn.execute(
                "SELECT COALESCE(vk.max_ips_override, (SELECT t.max_ips FROM tariffs t WHERE t.id = vk.tariff_id), 1), "
                "vk.panel_email FROM vpn_keys vk WHERE vk.id = ?", (key_id,)).fetchone()
            base_limit = int(base[0] or 1) if base else 1
            # строки слотов до подарка не было и докупленного сверх тарифа нет — убираем строку совсем
            if g['prev_slots'] is None and new_slots <= base_limit:
                new_slots = None
            limit = max(int(new_slots or 1), base_limit)
            line = f'ключ {key_id}: слоты {cur_slots} → {new_slots or "нет"}, лимит → {limit}'
            if dry:
                out.append(line + ' (проверка)')
                continue
            note = 'ok'
            if base and base['panel_email']:
                try:
                    if not await _panel_limit(conn, key_id, limit):
                        note = 'panel_failed'
                except Exception as error:  # noqa: BLE001
                    note = f'panel_error: {error}'[:120]
            else:
                note = 'no_panel_key'
            if note == 'panel_failed' or note.startswith('panel_error'):
                out.append(line + f' — панель не ответила ({note}), попробую в следующий раз')
                continue
            if new_slots is None:
                conn.execute("DELETE FROM key_device_slots WHERE key_id = ?", (key_id,))
            else:
                conn.execute("UPDATE key_device_slots SET device_limit = ? WHERE key_id = ?", (new_slots, key_id))
            conn.execute("UPDATE mognu_slot_grants SET reverted_at = CURRENT_TIMESTAMP, revert_note = ? "
                         "WHERE user_id = ? AND season = ?", (note, g['user_id'], g['season']))
            conn.commit()   # не держать базу бота заблокированной, пока ждём панель по следующему ключу
            out.append(line + f' — {note}')
    return out or ['подаренных устройств нет']


def _ensure_gift_table(conn) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mognu_gift ("
        "user_id INTEGER NOT NULL, season INTEGER NOT NULL, prize TEXT NOT NULL, value INTEGER NOT NULL DEFAULT 0, "
        "code TEXT, note TEXT, opened_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (user_id, season))"
    )


def _gift_row(conn, user_id: int, season_year: int) -> dict[str, Any] | None:
    _ensure_gift_table(conn)
    row = conn.execute("SELECT prize, value, code, note FROM mognu_gift WHERE user_id = ? AND season = ?",
                       (user_id, season_year)).fetchone()
    return dict(row) if row else None


async def gift_open(telegram_id: int) -> dict[str, Any]:
    """The gift at the end of the year in review, once per season: recorded first (a double tap gives nothing twice),
    then handed out — days for those who paid and have an active key, a promo code for everyone else."""
    if not season(telegram_id):
        return {'ok': False, 'reason': 'not_available'}
    config = _config()
    start, end = _window(config)
    promo_until = (datetime.datetime.combine(end, datetime.time(23, 59, 59), MSK)
                   .astimezone(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S'))

    from database.connection import get_db
    from database.db_users import get_or_create_user

    user, _ = get_or_create_user(telegram_id)
    user_id = int(user['id'])
    with get_db() as conn:
        _ensure_gift_table(conn)
        prize, value = ('days', GIFT_DAYS) if _paid_and_active(conn, user_id) else ('promo', GIFT_PROMO)
        cur = conn.execute("INSERT OR IGNORE INTO mognu_gift (user_id, season, prize, value) VALUES (?, ?, ?, ?)",
                           (user_id, start.year, prize, value))
        if cur.rowcount == 0:
            return {'ok': False, 'reason': 'already_opened', 'gift': _gift_row(conn, user_id, start.year)}

    code = None
    note = None
    try:
        if prize == 'promo':
            from database.db_promotions import create_promo_code
            from bot.services.promotions import activate_promo_code_for_user, get_active_promo_discount_percent
            code = _new_code('SPASIBO')
            create_promo_code(
                code=code, discount_percent=int(value), expires_at=promo_until, activation_limit=1,
                source=f'mognu_gift:{start.year}:{user_id}', code_type='promo', issued_to_user_id=user_id,
            )
            if get_active_promo_discount_percent(user_id) < int(value):
                activate_promo_code_for_user(user_id, code)
                note = 'applied'
        else:
            from bot.services.rewards import grant_days_to_first_active_key
            result = await grant_days_to_first_active_key(
                user_id, int(value), source='mognu_gift', reason='Подарок от Могну в итогах года',
                reference_type='mognu_gift', reference_id=f'{start.year}:{user_id}',
            )
            note = str(result.get('status') or ('applied' if result.get('ok') else 'failed'))
            if not result.get('ok'):
                logger.warning('mognu_season: gift days not granted user=%s: %s', user_id, result.get('reason'))
    except Exception as error:
        logger.exception('mognu_season: gift failed user=%s: %s', user_id, error)
        note = 'failed'

    with get_db() as conn:
        conn.execute("UPDATE mognu_gift SET code = ?, note = ? WHERE user_id = ? AND season = ?",
                     (code, note, user_id, start.year))
    return {'ok': True, 'gift': {'prize': prize, 'value': value, 'code': code, 'note': note}}


# ── Снежинки Могну: валюта сезона, лавка, таблицы, игра «Сугроб» ─────────────
# Снежинки копятся 20–31 декабря: в коробках календаря (SNOW_BOX), за серию дней подряд, за друга, оплатившего
# подписку в сезон, за оплаты в сезон (1 ❄ за 10 ₽) и в игре «Сугроб» (1 ❄ за каждые 100 очков партии,
# не больше GAME_DAY_CAP в день). Таблица сезона — по заработанным (траты места не снижают); 1 января топ-SEASON_TOP
# получают по году подписки (mognu_raffle.py draw), лучший игрок «Сугроба» — тоже год (GAME_PRIZE_DAYS),
# остальные разыгрывают RAFFLE_WINNERS призов по билетам.
# Журнал mognu_snow: одна строка на начисление/трату, ref — что это было (повтор того же ref ничего не даёт).
SNOW_BOX = {20: 20, 21: 10, 22: 10, 23: 10, 24: 30, 25: 15, 26: 10, 27: 15, 28: 10, 29: 15, 30: 20, 31: 50}
SNOW_STREAK_STEP, SNOW_STREAK_MAX = 5, 25     # 2-й день подряд +5, 3-й +10 … не больше +25
SNOW_FRIEND = 100
SNOW_RUB_PER = 10                             # 1 ❄ за каждые 10 ₽ оплаты в сезон
GAME_DAY_CAP, GAME_POINTS_PER_SNOW = 40, 100    # 1 ❄ за каждые 100 очков партии, не больше 40 ❄ в день
GAME_SCORE_MAX = 200000
# Защита от подделки счёта: game_start выдаёт зерно, от которого зависят все фигуры партии; в конце игра присылает
# ходы, и сервер сам переигрывает партию (_game_replay) — засчитываются только его очки, скорость игры не важна.
# Без ходов (запрос в обход игры или старое приложение из кэша) засчитывается не больше GAME_NO_RUN_MAX —
# снежинки за день набрать можно, на рекорд и призы не хватит.
GAME_NO_RUN_MAX = 5000
GAME_RUN_TTL_HOURS = 3
GAME_MAX_MOVES = 3000
SEASON_TOP, SEASON_TOP_DAYS = 3, 180          # SEASON_TOP_DAYS — приз 1-го места (для текстов кабинета)
SEASON_PLACE_PRIZES = [('days', 180), ('days', 60), ('promo', 50)]   # места 1…3 по снежинкам
PRIZE_PROMO_DAYS = 31                         # промокод за 3-е место действует месяц с 1 января
# Задание дня в «Сугробе»: по кругу, на день одно; выполнил — SNOW_TASK снежинок (ref task:<день>).
# best — очки за одну партию, games — число партий за день, sum — сумма очков всех партий за день.
SNOW_TASK = 15
GAME_TASKS = [('best', 3000), ('games', 3), ('sum', 8000), ('best', 5000), ('games', 5), ('sum', 15000), ('best', 7000)]
# Снежный час: включают в админке; снежинки за коробку, серию, игру и задание дня ×2. Бонус — отдельная строка
# x2:<ref>, поэтому лимит игры в день (_game_credited, ref game:%) считает только обычные снежинки.
SNOW_HOUR_REFS = ('box:', 'streak:', 'game:', 'task:')
GAME_PRIZE_DAYS = 365                         # лучшему игроку «Сугроба» за сезон (рекорд на 31.12 23:59 МСК), mognu_raffle.py
SHOP = {
    # цена, сколько раз за сезон на человека (None — без ограничения); day — в день; stock — всего на всех
    'bag': {'price': 70, 'limit': None, 'day': 3, 'title': 'Мешок Деда Могну'},
    'month': {'price': 600, 'limit': 1, 'stock': 3, 'title': 'Месяц Могну', 'days': 30},
    'ticket': {'price': 50, 'limit': None, 'title': 'Билет в розыгрыш'},
    'days3': {'price': 80, 'limit': 5, 'title': '+3 дня подписки', 'days': 3},
    'friend7': {'price': 120, 'limit': 2, 'title': '+7 дней другу', 'days': 7},
    'slot': {'price': 150, 'limit': 1, 'title': '+1 устройство до 10 января'},
    'goldname': {'price': 100, 'limit': 1, 'title': 'Золотое имя'},
}
# Товар дня: по кругу, −DEAL_OFF% только сегодня (до полуночи МСК). «Месяц Могну» в скидку не попадает.
DEAL_ROTATION = ['days3', 'bag', 'ticket', 'friend7', 'slot', 'goldname']
DEAL_OFF = 30
# Мешок: шанс на 1000, приз, значение, редкость. Месяцев из мешков на всех — не больше BAG_MONTH_MAX,
# дальше легендарный приз заменяется на +7 дней.
BAG_ODDS = [(550, 'days', 0, 'common'), (250, 'tickets', 2, 'common'), (120, 'days', 7, 'rare'),
            (60, 'promo', 50, 'rare'), (20, 'month', 30, 'legendary')]
BAG_MONTH_MAX = 2
GIFT_LINK = 'https://t.me/pamirlink_bot?startapp=gift-'


def _ensure_snow_tables(conn) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mognu_snow (user_id INTEGER NOT NULL, season INTEGER NOT NULL, ref TEXT NOT NULL, "
        "delta INTEGER NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (user_id, season, ref))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mognu_games (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, "
        "season INTEGER NOT NULL, day TEXT NOT NULL, score INTEGER NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS mognu_games_day ON mognu_games (season, day, score)")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(mognu_games)").fetchall()}
    if 'secs' not in cols:
        conn.execute("ALTER TABLE mognu_games ADD COLUMN secs INTEGER")   # длительность партии; NULL — без ходов (до защиты или старое приложение)
    if 'flag' not in cols:
        conn.execute("ALTER TABLE mognu_games ADD COLUMN flag TEXT")      # похоже на бота: причины через «; » (_game_bot_flags)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mognu_game_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, "
        "season INTEGER NOT NULL, seed INTEGER NOT NULL, started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
        "used INTEGER NOT NULL DEFAULT 0)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS mognu_game_runs_user ON mognu_game_runs (user_id, used)")
    # снежный час (время в UTC, как CURRENT_TIMESTAMP) и кто выключил напоминания в Telegram
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mognu_snow_hours (id INTEGER PRIMARY KEY AUTOINCREMENT, season INTEGER NOT NULL, "
        "starts_at TEXT NOT NULL, ends_at TEXT NOT NULL, admin_tg INTEGER, announced INTEGER NOT NULL DEFAULT 0, "
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mognu_notify (user_id INTEGER PRIMARY KEY, off INTEGER NOT NULL DEFAULT 0, "
        "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
    )
    # что выпало из мешков и подарочные коды «+7 дней другу»
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mognu_bag (user_id INTEGER NOT NULL, season INTEGER NOT NULL, ref TEXT NOT NULL, "
        "prize TEXT NOT NULL, value INTEGER NOT NULL, rarity TEXT NOT NULL, code TEXT, note TEXT, "
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (user_id, season, ref))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mognu_deals (user_id INTEGER NOT NULL, season INTEGER NOT NULL, day TEXT NOT NULL, "
        "item TEXT NOT NULL, ref TEXT NOT NULL, PRIMARY KEY (user_id, season, day))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mognu_gift_codes (code TEXT PRIMARY KEY, season INTEGER NOT NULL, "
        "from_user INTEGER NOT NULL, ref TEXT NOT NULL, days INTEGER NOT NULL, redeemed_by INTEGER, redeemed_at TIMESTAMP, "
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
    )


def _snow_add(conn, user_id: int, season_year: int, ref: str, delta: int) -> int:
    """Записывает начисление/трату один раз на ref; возвращает, сколько реально записано (0 — повтор или запрет)."""
    if not delta:
        return False
    if delta > 0 and _banned(conn, user_id, season_year):   # исключён из сезона — новых снежинок нет
        return False
    cur = conn.execute("INSERT OR IGNORE INTO mognu_snow (user_id, season, ref, delta) VALUES (?, ?, ?, ?)",
                       (user_id, season_year, ref, int(delta)))
    if cur.rowcount <= 0:
        return 0
    if delta > 0 and ref.startswith(SNOW_HOUR_REFS) and snow_hour(conn):
        conn.execute("INSERT OR IGNORE INTO mognu_snow (user_id, season, ref, delta) VALUES (?, ?, ?, ?)",
                     (user_id, season_year, 'x2:' + ref, int(delta)))
        return int(delta) * 2
    return int(delta)


def _snow_totals(conn, user_id: int, season_year: int) -> tuple[int, int]:
    """(баланс, заработано за сезон)."""
    row = conn.execute("SELECT COALESCE(SUM(delta), 0), COALESCE(SUM(CASE WHEN delta > 0 THEN delta END), 0) "
                       "FROM mognu_snow WHERE user_id = ? AND season = ?", (user_id, season_year)).fetchone()
    return int(row[0]), int(row[1])


def _earn_window(start: datetime.date) -> tuple[datetime.date, datetime.date]:
    """Копить снежинки и бороться за таблицу можно с начала сезона по 31 декабря включительно."""
    return start, datetime.date(start.year, 12, 31)


def _utc(day: datetime.date) -> str:
    return (datetime.datetime.combine(day, datetime.time(0, 0), MSK)
            .astimezone(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S'))


def _earning(state: str, start: datetime.date) -> bool:
    first, last = _earn_window(start)
    return state == 'preview' or first <= _today() <= last


def _snow_sync(conn, user_id: int, start: datetime.date) -> None:
    """Снежинки за оплаты и друзей в сезон — дозачисляются при каждом взгляде (повтор ничего не даёт)."""
    first, last = _earn_window(start)
    lo, hi = _utc(first), _utc(last + datetime.timedelta(days=1))
    try:
        for pid, amount in conn.execute(
                "SELECT id, payable_amount_minor FROM payments WHERE user_id = ? AND status = 'paid' "
                "AND payable_amount_minor > 0 AND paid_at >= ? AND paid_at < ?", (user_id, lo, hi)).fetchall():
            _snow_add(conn, user_id, start.year, f'pay:{pid}', int(amount) // 100 // SNOW_RUB_PER)
        for (friend_id,) in conn.execute(
                "SELECT DISTINCT p.user_id FROM payments p JOIN users u ON u.id = p.user_id WHERE u.referred_by = ? "
                "AND p.status = 'paid' AND p.payable_amount_minor > 0 AND p.paid_at >= ? AND p.paid_at < ?",
                (user_id, lo, hi)).fetchall():
            _snow_add(conn, user_id, start.year, f'friend:{friend_id}', SNOW_FRIEND)
    except Exception as error:  # noqa: BLE001 — другая схема платежей: просто без этих снежинок
        logger.warning('mognu_season: snow sync failed user=%s: %s', user_id, error)


_SYNC_ALL: dict[str, float] = {'at': 0.0}


def _snow_sync_all(conn, start: datetime.date) -> None:
    """Перед таблицей сезона — дозачесть оплаты и друзей всем платившим в сезон (не чаще раза в 5 минут).
    Двумя общими запросами, а не по человеку: обработчики бота синхронные, и долгий пересчёт останавливал бы весь бот."""
    if time.time() - _SYNC_ALL['at'] < 300:
        return
    _SYNC_ALL['at'] = time.time()
    first, last = _earn_window(start)
    lo, hi = _utc(first), _utc(last + datetime.timedelta(days=1))
    year = start.year
    try:
        pays = [(int(uid), year, f'pay:{pid}', int(amount) // 100 // SNOW_RUB_PER) for pid, uid, amount in conn.execute(
            "SELECT id, user_id, payable_amount_minor FROM payments WHERE status = 'paid' AND payable_amount_minor > 0 "
            "AND paid_at >= ? AND paid_at < ?", (lo, hi))]
        friends = [(int(ref), year, f'friend:{fid}', SNOW_FRIEND) for ref, fid in conn.execute(
            "SELECT DISTINCT u.referred_by, p.user_id FROM payments p JOIN users u ON u.id = p.user_id "
            "WHERE u.referred_by IS NOT NULL AND p.status = 'paid' AND p.payable_amount_minor > 0 "
            "AND p.paid_at >= ? AND p.paid_at < ?", (lo, hi))]
        banned = _banned_ids(conn, year)
        conn.executemany("INSERT OR IGNORE INTO mognu_snow (user_id, season, ref, delta) VALUES (?, ?, ?, ?)",
                         [r for r in pays + friends if r[3] > 0 and r[0] and r[0] not in banned])
    except Exception as error:  # noqa: BLE001
        logger.warning('mognu_season: snow sync all failed: %s', error)


_BANS_SQL = ("CREATE TABLE IF NOT EXISTS mognu_season_bans (user_id INTEGER NOT NULL, season INTEGER NOT NULL, "
             "reason TEXT, admin_tg INTEGER, at TIMESTAMP NOT NULL, PRIMARY KEY (user_id, season))")


def _banned_ids(conn, season_year: int) -> set[int]:
    """Исключённые из сезона в админке (раздел «Новый год»): не в таблицах и розыгрыше, снежинки не начисляются."""
    conn.execute(_BANS_SQL)
    return {int(r[0]) for r in conn.execute("SELECT user_id FROM mognu_season_bans WHERE season = ?", (season_year,))}


def _banned(conn, user_id: int, season_year: int) -> bool:
    return user_id in _banned_ids(conn, season_year)


def _hidden_user_ids(conn) -> set[int]:
    """Тестовые аккаунты («видят заранее») и исключённые из сезона в таблицы и розыгрыш не попадают."""
    hidden = _banned_ids(conn, _window(_config())[0].year)
    ids = _preview_telegram_ids(_config())
    if not ids:
        return hidden
    marks = ','.join('?' * len(ids))
    return hidden | {int(r[0]) for r in conn.execute(f"SELECT id FROM users WHERE telegram_id IN ({marks})", tuple(ids))}


def _display_name(row) -> str:
    name = (row['username'] or '').strip() if 'username' in row.keys() else ''
    return name if name else f'Игрок #{row["id"]}'


def season_leaders(conn, season_year: int, limit: int = 10) -> list[dict[str, Any]]:
    """Таблица сезона: по заработанным снежинкам, при равенстве — кто раньше набрал."""
    hidden = _hidden_user_ids(conn)
    rows = conn.execute(
        "SELECT s.user_id, SUM(CASE WHEN s.delta > 0 THEN s.delta END) AS earned, MAX(s.created_at) AS last_at "
        "FROM mognu_snow s WHERE s.season = ? GROUP BY s.user_id HAVING earned > 0 ORDER BY earned DESC, last_at ASC",
        (season_year,)).fetchall()
    out = []
    for r in rows:
        if int(r['user_id']) in hidden:
            continue
        out.append({'user_id': int(r['user_id']), 'earned': int(r['earned'])})
        if limit and len(out) >= limit:
            break
    return out


def _names(conn, user_ids: list[int]) -> dict[int, str]:
    if not user_ids:
        return {}
    cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    sel = "id, username" if 'username' in cols else "id, NULL AS username"
    marks = ','.join('?' * len(user_ids))
    return {int(r['id']): _display_name(r) for r in conn.execute(f"SELECT {sel} FROM users WHERE id IN ({marks})", user_ids)}


def _board(conn, rows: list[dict[str, Any]], key: str, me: int | None, my_value: int) -> dict[str, Any]:
    names = _names(conn, [r['user_id'] for r in rows])
    top = [{'place': i + 1, 'name': names.get(r['user_id'], f'Игрок #{r["user_id"]}'), 'value': r[key],
            'me': bool(me and r['user_id'] == me)} for i, r in enumerate(rows)]
    return {'top': top, 'me': my_value}


def _season_place(conn, season_year: int, user_id: int, earned: int) -> int | None:
    if earned <= 0 or user_id in _hidden_user_ids(conn):
        return None
    ahead = conn.execute(
        "SELECT COUNT(*) FROM (SELECT user_id, SUM(CASE WHEN delta > 0 THEN delta END) AS e FROM mognu_snow "
        "WHERE season = ? GROUP BY user_id) WHERE e > ?", (season_year, earned)).fetchone()[0]
    return int(ahead) + 1


def _day_key() -> str:
    return _today().isoformat()


def _game_day_board(conn, season_year: int, day: str, me: int | None, limit: int = 10) -> dict[str, Any]:
    hidden = _hidden_user_ids(conn)
    rows = [r for r in conn.execute(
        "SELECT user_id, MAX(score) AS best, MIN(created_at) AS at FROM mognu_games WHERE season = ? AND day = ? "
        "GROUP BY user_id ORDER BY best DESC, at ASC LIMIT ?", (season_year, day, limit + len(hidden))).fetchall()
        if int(r['user_id']) not in hidden][:limit]
    my_best = 0
    place = None
    if me:
        b = conn.execute("SELECT MAX(score) FROM mognu_games WHERE season = ? AND day = ? AND user_id = ?",
                         (season_year, day, me)).fetchone()[0]
        my_best = int(b or 0)
        if my_best and me not in hidden:
            place = 1 + int(conn.execute(
                "SELECT COUNT(*) FROM (SELECT user_id, MAX(score) AS b FROM mognu_games WHERE season = ? AND day = ? "
                "GROUP BY user_id) WHERE b > ?", (season_year, day, my_best)).fetchone()[0])
    board = _board(conn, [{'user_id': int(r['user_id']), 'best': int(r['best'])} for r in rows], 'best', me, my_best)
    board['place'] = place
    return board


def _game_records(conn, season_year: int, user_id: int | None) -> dict[str, Any]:
    """Рекорды «Сугроба» за весь сезон: свой лучший результат и «рекорд Могну» — лучший среди всех игроков."""
    hidden = _hidden_user_ids(conn)
    mine = 0
    if user_id:
        mine = int(conn.execute("SELECT COALESCE(MAX(score), 0) FROM mognu_games WHERE season = ? AND user_id = ?",
                                (season_year, user_id)).fetchone()[0])
    top = None
    for r in conn.execute("SELECT user_id, score FROM mognu_games WHERE season = ? ORDER BY score DESC, id ASC LIMIT ?",
                          (season_year, len(hidden) + 1)).fetchall():
        if int(r['user_id']) not in hidden:
            uid = int(r['user_id'])
            top = {'value': int(r['score']), 'name': _names(conn, [uid]).get(uid, f'Игрок #{uid}'),
                   'me': bool(user_id and uid == user_id)}
            break
    return {'game_best': mine, 'game_record': top}


def game_champions(conn, season_year: int, limit: int | None = 10) -> list[dict[str, Any]]:
    """Лучшие игроки «Сугроба» за сезон: по лучшей партии, при равенстве — кто раньше её сыграл. Партии пишутся
    только 20–31 декабря (_earning), так что после 31.12 23:59 МСК таблица не меняется. Тестовые и исключённые — нет."""
    _ensure_snow_tables(conn)   # колонка secs могла ещё не появиться (её добавляет первая партия после обновления)
    hidden = _hidden_user_ids(conn)
    rows = conn.execute(
        "SELECT g.user_id, g.score AS best, MIN(g.id) AS first_id, g.secs AS secs, g.flag AS flag, "
        "(SELECT COUNT(*) FROM mognu_games c WHERE c.season = g.season AND c.user_id = g.user_id) AS games "
        "FROM mognu_games g WHERE g.season = ? AND g.score = (SELECT MAX(score) FROM mognu_games m "
        "WHERE m.season = g.season AND m.user_id = g.user_id) GROUP BY g.user_id ORDER BY best DESC, first_id ASC",
        (season_year,)).fetchall()
    # secs — длительность рекордной партии (SQLite берёт её из строки с MIN(id)); None — сыграна до защиты счёта
    return [{'user_id': int(r['user_id']), 'best': int(r['best']), 'games': int(r['games']),
             'secs': None if r['secs'] is None else int(r['secs']), 'flag': r['flag'] or ''}
            for r in rows if int(r['user_id']) not in hidden][:limit]


def _game_season_board(conn, season_year: int, me: int | None, limit: int = 10) -> dict[str, Any]:
    """Рейтинг «Сугроба» за сезон (лучшая партия каждого) — тот же порядок, что у приза в mognu_raffle.py."""
    players = game_champions(conn, season_year, None)
    board = _board(conn, players[:limit], 'best', me, 0)
    board['place'] = None
    for i, p in enumerate(players):
        if me and p['user_id'] == me:
            board['me'], board['place'] = p['best'], i + 1
            break
    return board


def _now_utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def snow_hour(conn) -> dict[str, Any] | None:
    """Идущий сейчас снежный час: {'id', 'starts_at', 'ends_at'} (UTC) или None."""
    _ensure_snow_tables(conn)
    now = _now_utc()
    r = conn.execute("SELECT id, starts_at, ends_at, announced FROM mognu_snow_hours WHERE starts_at <= ? AND ends_at > ? "
                     "ORDER BY id DESC LIMIT 1", (now, now)).fetchone()
    return {'id': int(r[0]), 'starts_at': r[1], 'ends_at': r[2], 'announced': int(r[3])} if r else None


def snow_hour_start(conn, minutes: int, admin_tg: int | None = None) -> dict[str, Any]:
    """Включает снежный час с этой минуты (идущий — продлевает до нового конца)."""
    minutes = max(10, min(180, int(minutes)))
    now = datetime.datetime.now(datetime.timezone.utc)
    ends = (now + datetime.timedelta(minutes=minutes)).strftime('%Y-%m-%d %H:%M:%S')
    cur = snow_hour(conn)
    if cur:
        conn.execute("UPDATE mognu_snow_hours SET ends_at = ? WHERE id = ?", (ends, cur['id']))
    else:
        conn.execute("INSERT INTO mognu_snow_hours (season, starts_at, ends_at, admin_tg) VALUES (?, ?, ?, ?)",
                     (_window(_config())[0].year, now.strftime('%Y-%m-%d %H:%M:%S'), ends, admin_tg))
    conn.commit()
    return snow_hour(conn) or {}


def snow_hour_stop(conn) -> None:
    cur = snow_hour(conn)
    if cur:
        conn.execute("UPDATE mognu_snow_hours SET ends_at = ? WHERE id = ?", (_now_utc(), cur['id']))
        conn.commit()


def _hour_out(h: dict[str, Any] | None) -> dict[str, Any] | None:
    """Для кабинета: конец снежного часа в ISO с зоной (браузер считает таймер сам)."""
    return {'ends_at': h['ends_at'].replace(' ', 'T') + 'Z', 'x': 2} if h else None


def game_task(day: str) -> dict[str, Any]:
    kind, goal = GAME_TASKS[datetime.date.fromisoformat(day).toordinal() % len(GAME_TASKS)]
    title = {'best': f'Набери {goal:,} очков за одну партию'.replace(',', ' '),
             'games': f'Сыграй {goal} ' + ('партии' if goal < 5 else 'партий') + ' за день',
             'sum': f'Набери {goal:,} очков за день — все партии вместе'.replace(',', ' ')}[kind]
    return {'kind': kind, 'goal': goal, 'title': title, 'reward': SNOW_TASK}


def _task_state(conn, user_id: int | None, season_year: int, day: str) -> dict[str, Any]:
    task = game_task(day)
    if not user_id:
        return {**task, 'value': 0, 'done': False}
    best, games, total = conn.execute(
        "SELECT COALESCE(MAX(score), 0), COUNT(*), COALESCE(SUM(score), 0) FROM mognu_games WHERE season = ? AND day = ? "
        "AND user_id = ?", (season_year, day, user_id)).fetchone()
    value = {'best': int(best), 'games': int(games), 'sum': int(total)}[task['kind']]
    done = conn.execute("SELECT 1 FROM mognu_snow WHERE user_id = ? AND season = ? AND ref = ?",
                        (user_id, season_year, f'task:{day}')).fetchone() is not None
    return {**task, 'value': min(value, task['goal']) if done else value, 'done': done}


def notify_on(conn, user_id: int) -> bool:
    _ensure_snow_tables(conn)
    r = conn.execute("SELECT off FROM mognu_notify WHERE user_id = ?", (user_id,)).fetchone()
    return not (r and int(r[0]))


async def notify_set(telegram_id: int, on: Any) -> dict[str, Any]:
    """Тумблер «Напоминания в Telegram» в кабинете (коробка дня, обгоны, снежный час, финал)."""
    from database.connection import get_db
    with get_db() as conn:
        user = _user(conn, telegram_id)
        if not user:
            return {'ok': False, 'reason': 'not_found'}
        _ensure_snow_tables(conn)
        conn.execute("INSERT INTO mognu_notify (user_id, off, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP) "
                     "ON CONFLICT(user_id) DO UPDATE SET off = excluded.off, updated_at = CURRENT_TIMESTAMP",
                     (int(user['id']), 0 if on else 1))
        conn.commit()
    return {'ok': True, 'notify': bool(on)}


def _game_day_snow(conn, user_id: int, season_year: int, day: str) -> int:
    """Сколько снежинок игра уже дала за этот день."""
    return _game_credited(conn, user_id, season_year, day)


def _game_credited(conn, user_id: int, season_year: int, day: str) -> int:
    return int(conn.execute("SELECT COALESCE(SUM(delta), 0) FROM mognu_snow WHERE user_id = ? AND season = ? "
                            "AND ref LIKE ?", (user_id, season_year, f'game:{day}:%')).fetchone()[0])


def _streak_len(opened_days: set[int], day: int) -> int:
    n = 0
    while day - n in opened_days:
        n += 1
    return n


def _snow_box(conn, user_id: int, season_year: int, day: int) -> int:
    """Снежинки из коробки дня и бонус за серию — в момент открытия."""
    gain = _snow_add(conn, user_id, season_year, f'box:{day}', SNOW_BOX.get(day, 10))
    opened = {int(r[0]) for r in conn.execute("SELECT day FROM mognu_advent WHERE user_id = ? AND season = ?",
                                              (user_id, season_year))}
    streak = _streak_len(opened, day)
    if streak >= 2:
        bonus = min(SNOW_STREAK_MAX, SNOW_STREAK_STEP * (streak - 1))
        gain += _snow_add(conn, user_id, season_year, f'streak:{day}', bonus)
    return gain


def _shop_count(conn, user_id: int, season_year: int, item: str) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM mognu_snow WHERE user_id = ? AND season = ? AND ref LIKE ?",
                            (user_id, season_year, f'buy:{item}:%')).fetchone()[0])


def _has_outfit(conn, user_id: int, season_year: int) -> bool:
    return (conn.execute("SELECT 1 FROM mognu_advent WHERE user_id = ? AND season = ? AND prize = 'outfit'",
                         (user_id, season_year)).fetchone() is not None
            or _shop_count(conn, user_id, season_year, 'outfit') > 0)


def _raffle_drawn(conn, season_year: int) -> bool:
    return conn.execute("SELECT 1 FROM mognu_raffle WHERE season = ? LIMIT 1", (season_year,)).fetchone() is not None


def _deal_item(start: datetime.date) -> str:
    return DEAL_ROTATION[(_today() - start).days % len(DEAL_ROTATION)]


def _deal_ends() -> str:
    """Полночь МСК после сегодняшнего дня — до неё действует товар дня (ISO с часовым поясом)."""
    return datetime.datetime.combine(_today() + datetime.timedelta(days=1), datetime.time(0, 0), MSK).isoformat()


def _price(item: str, start: datetime.date) -> int:
    base = SHOP[item]['price']
    return round(base * (100 - DEAL_OFF) / 100) if item == _deal_item(start) else base


def _bag_today(conn, user_id: int, season_year: int) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM mognu_snow WHERE user_id = ? AND season = ? AND ref LIKE ?",
                            (user_id, season_year, f'buy:bag:{_day_key()}:%')).fetchone()[0])


def _sold(conn, season_year: int, item: str) -> int:
    """Сколько штук продано всем (тестовые аккаунты не считаются)."""
    hidden = _hidden_user_ids(conn)
    return sum(1 for (uid,) in conn.execute("SELECT user_id FROM mognu_snow WHERE season = ? AND ref LIKE ?",
                                            (season_year, f'buy:{item}:%')) if int(uid) not in hidden)


def _has_active_key(conn, user_id: int) -> bool:
    return conn.execute("SELECT 1 FROM vpn_keys WHERE user_id = ? AND expires_at IS NOT NULL AND expires_at > datetime('now')",
                        (user_id,)).fetchone() is not None


def _gold_ids(conn, season_year: int) -> set[int]:
    return {int(r[0]) for r in conn.execute("SELECT DISTINCT user_id FROM mognu_snow WHERE season = ? AND ref LIKE 'buy:goldname:%'",
                                            (season_year,))}


def _shop_state(conn, user_id: int | None, start: datetime.date) -> list[dict[str, Any]]:
    season_year = start.year
    out = []
    drawn = _raffle_drawn(conn, season_year)
    deal = _deal_item(start)
    for item, cfg in SHOP.items():
        bought = _shop_count(conn, user_id, season_year, item) if user_id else 0
        left = None if cfg['limit'] is None else max(0, cfg['limit'] - bought)
        reason = None
        row: dict[str, Any] = {}
        if left == 0:
            reason = 'limit'
        if cfg.get('stock'):
            stock_left = max(0, cfg['stock'] - _sold(conn, season_year, item))
            row.update(stock=cfg['stock'], stock_left=stock_left)
            if stock_left == 0 and not reason:
                reason = 'sold_out'
        if cfg.get('day'):
            day_left = max(0, cfg['day'] - (_bag_today(conn, user_id, season_year) if user_id else 0))
            row.update(day_limit=cfg['day'], day_left=day_left)
            if day_left == 0 and not reason:
                reason = 'day_limit'
        if reason:
            pass
        elif item == 'ticket' and drawn:
            reason = 'drawn'
        elif item == 'ticket' and _today() > _earn_window(start)[1]:
            reason = 'closed'                    # билеты в розыгрыш — до 31 декабря, потом список заморожен
        elif item == 'slot' and user_id and conn.execute(
                "SELECT 1 FROM mognu_slot_grants WHERE user_id = ? AND season = ?", (user_id, season_year)).fetchone():
            reason = 'owned'
        price = _price(item, start)
        row.update({'id': item, 'title': cfg['title'], 'price': price, 'limit': cfg['limit'],
                    'bought': bought, 'left': left, 'blocked': reason})
        if item == deal:
            row.update(deal=True, old_price=cfg['price'], deal_off=DEAL_OFF)
            if user_id and conn.execute("SELECT 1 FROM mognu_deals WHERE user_id = ? AND season = ? AND day = ?",
                                        (user_id, season_year, _day_key())).fetchone():
                row.update(blocked='deal_taken', deal_taken=True)
        out.append(row)
    return out


def _purchases(conn, user_id: int, season_year: int) -> list[dict[str, Any]]:
    """«Мои покупки»: что куплено в лавке и что выпало из мешков, новые сверху."""
    out: list[dict[str, Any]] = []
    codes = {r['ref']: dict(r) for r in conn.execute(
        "SELECT * FROM mognu_gift_codes WHERE from_user = ? AND season = ?", (user_id, season_year))}
    for r in conn.execute("SELECT ref, created_at FROM mognu_snow WHERE user_id = ? AND season = ? AND ref LIKE 'buy:%' "
                          "ORDER BY rowid DESC", (user_id, season_year)):
        ref = r['ref']
        item = ref.split(':')[1]
        row: dict[str, Any] = {'item': item, 'at': r['created_at']}
        if item == 'bag':
            bag = conn.execute("SELECT prize, value, rarity, code FROM mognu_bag WHERE user_id = ? AND season = ? AND ref = ?",
                               (user_id, season_year, ref)).fetchone()
            if not bag:
                continue
            row.update(prize=bag['prize'], value=bag['value'], rarity=bag['rarity'], code=bag['code'])
        elif item == 'friend7':
            c = codes.get(ref)
            if not c:
                continue
            row.update(code=c['code'], link=GIFT_LINK + c['code'], redeemed=bool(c['redeemed_by']))
        elif item not in SHOP:
            continue
        out.append(row)
    return out


def _snow_extras(conn, user_id: int | None, start: datetime.date, state: str) -> dict[str, Any]:
    _ensure_advent_table(conn)
    _ensure_extra_tables(conn)   # лавка смотрит на розыгрыш и подаренные устройства
    _ensure_snow_tables(conn)
    year = start.year
    if user_id:
        _snow_sync(conn, user_id, start)
    _snow_sync_all(conn, start)
    balance, earned = _snow_totals(conn, user_id, year) if user_id else (0, 0)
    leaders = season_leaders(conn, year, 10)
    board = _board(conn, leaders, 'earned', user_id, earned)
    gold = _gold_ids(conn, year)
    for r, lead in zip(board['top'], leaders):
        r['gold'] = lead['user_id'] in gold
    board['gold'] = bool(user_id and user_id in gold)
    board['place'] = _season_place(conn, year, user_id, earned) if user_id else None
    day = _day_key()
    game_today = _game_day_snow(conn, user_id, year, day) if user_id else 0
    return {'snow': {'balance': balance, 'earned': earned, 'open': _earning(state, start),
                     'game_today': game_today, 'game_cap': GAME_DAY_CAP, 'game_per': GAME_POINTS_PER_SNOW},
            'shop': _shop_state(conn, user_id, start), 'deal_ends': _deal_ends(),
            'purchases': _purchases(conn, user_id, year) if user_id else [],
            'season_board': board, 'season_top': SEASON_TOP, 'season_top_days': SEASON_TOP_DAYS,
            'game_board': _game_day_board(conn, year, day, user_id), 'game_season_board': _game_season_board(conn, year, user_id),
            'game_task': _task_state(conn, user_id, year, day), 'snow_hour': _hour_out(snow_hour(conn)),
            'draw': _draw_state(conn, user_id, year),
            'notify': notify_on(conn, user_id) if user_id else True,
            'season_close': _utc(_earn_window(start)[1] + datetime.timedelta(days=1)).replace(' ', 'T') + 'Z',
            **_game_records(conn, year, user_id)}


def _bag_roll(conn, season_year: int) -> tuple[str, int, str]:
    n = secrets.randbelow(1000)
    for weight, prize, value, rarity in BAG_ODDS:
        if n < weight:
            break
        n -= weight
    if prize == 'days' and not value:
        value = 1 + secrets.randbelow(3)
    if prize == 'month':
        hidden = _hidden_user_ids(conn)
        given = sum(1 for (uid,) in conn.execute("SELECT user_id FROM mognu_bag WHERE season = ? AND prize = 'month'",
                                                 (season_year,)) if int(uid) not in hidden)
        if given >= BAG_MONTH_MAX:
            prize, value, rarity = 'days', 7, 'rare'
    return prize, value, rarity


async def _grant_days(uid: int, days: int, year: int, ref: str, reason: str) -> str:
    from bot.services.rewards import grant_days_to_first_active_key
    res = await grant_days_to_first_active_key(uid, int(days), source='mognu_shop', reason=reason,
                                               reference_type='mognu_shop', reference_id=f'{year}:{uid}:{ref}')
    return 'applied' if res.get('ok') else 'failed'


async def shop_buy(telegram_id: int, item: str) -> dict[str, Any]:
    """Покупка в лавке: сначала списание (строка журнала), потом выдача; не выдалось — списание убирается."""
    state = season(telegram_id)
    if not state:
        return {'ok': False, 'reason': 'not_available'}
    cfg = SHOP.get(str(item))
    if not cfg:
        return {'ok': False, 'reason': 'unknown_item'}
    start, end = _window(_config())
    year = start.year
    from database.connection import get_db
    with get_db() as conn:
        _ensure_advent_table(conn)
        _ensure_extra_tables(conn)
        _ensure_snow_tables(conn)
        user = _user(conn, telegram_id)
        if not user:
            return {'ok': False, 'reason': 'no_user'}
        uid = int(user['id'])
        if _banned(conn, uid, year):
            return {'ok': False, 'reason': 'banned'}
        _snow_sync(conn, uid, start)
        blocked = next((s['blocked'] for s in _shop_state(conn, uid, start) if s['id'] == item), None)
        if blocked:
            return {'ok': False, 'reason': blocked}
        if item in ('days3', 'bag', 'month') and not _has_active_key(conn, uid):
            return {'ok': False, 'reason': 'no_key'}
        if item == 'slot' and not _slot_key(conn, uid):
            return {'ok': False, 'reason': 'no_key'}
        price = _price(item, start)
        balance, _ = _snow_totals(conn, uid, year)
        if balance < price:
            return {'ok': False, 'reason': 'not_enough', 'balance': balance}
        n = _shop_count(conn, uid, year, item) + 1
        ref = f'buy:bag:{_day_key()}:{n}' if item == 'bag' else f'buy:{item}:{n}'
        if not _snow_add(conn, uid, year, ref, -price):
            return {'ok': False, 'reason': 'busy'}
        if item == _deal_item(start):   # товар дня — один раз в день по скидке, дальше до полуночи недоступен
            conn.execute("INSERT OR IGNORE INTO mognu_deals (user_id, season, day, item, ref) VALUES (?, ?, ?, ?, ?)",
                         (uid, year, _day_key(), item, ref))
        bag = None
        if item == 'bag':
            prize, value, rarity = _bag_roll(conn, year)
            conn.execute("INSERT INTO mognu_bag (user_id, season, ref, prize, value, rarity) VALUES (?, ?, ?, ?, ?, ?)",
                         (uid, year, ref, prize, value, rarity))
            bag = {'prize': prize, 'value': value, 'rarity': rarity}
        conn.commit()

    code, note = None, 'applied'
    promo_until = (datetime.datetime.combine(end, datetime.time(23, 59, 59), MSK)
                   .astimezone(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S'))
    try:
        if item == 'ticket':
            with get_db() as conn:
                _add_ticket(conn, uid, year, f'shop{n}')
        elif item in ('days3', 'month'):
            note = await _grant_days(uid, cfg['days'], year, ref, f'Лавка Могну: {cfg["title"]}')
        elif item == 'friend7':
            code = _new_code('PODAROK')
            with get_db() as conn:
                conn.execute("INSERT INTO mognu_gift_codes (code, season, from_user, ref, days) VALUES (?, ?, ?, ?, ?)",
                             (code, year, uid, ref, cfg['days']))
        elif item == 'slot':
            note = await _grant_slot(uid, year)
        elif item == 'goldname':
            note = 'applied'
        elif item == 'bag':
            if bag['prize'] in ('days', 'month'):
                note = await _grant_days(uid, bag['value'], year, ref, 'Лавка Могну: мешок Деда Могну')
            elif bag['prize'] == 'tickets':
                with get_db() as conn:
                    for i in range(int(bag['value'])):
                        _add_ticket(conn, uid, year, f'{ref}:{i + 1}')
            elif bag['prize'] == 'promo':
                from database.db_promotions import create_promo_code
                from bot.services.promotions import activate_promo_code_for_user, get_active_promo_discount_percent
                code = _new_code('MESHOK')
                create_promo_code(code=code, discount_percent=int(bag['value']), expires_at=promo_until, activation_limit=1,
                                  source=f'mognu_bag:{year}:{uid}:{ref}', code_type='promo', issued_to_user_id=uid)
                if get_active_promo_discount_percent(uid) < int(bag['value']):
                    activate_promo_code_for_user(uid, code)
            with get_db() as conn:
                conn.execute("UPDATE mognu_bag SET code = ?, note = ? WHERE user_id = ? AND season = ? AND ref = ?",
                             (code, note, uid, year, ref))
    except Exception as error:  # noqa: BLE001
        logger.exception('mognu_season: shop item failed user=%s item=%s: %s', uid, item, error)
        note = 'failed'
    if note != 'applied':
        with get_db() as conn:   # не выдалось — снежинки возвращаются
            conn.execute("DELETE FROM mognu_snow WHERE user_id = ? AND season = ? AND ref = ?", (uid, year, ref))
            conn.execute("DELETE FROM mognu_bag WHERE user_id = ? AND season = ? AND ref = ?", (uid, year, ref))
            conn.execute("DELETE FROM mognu_gift_codes WHERE from_user = ? AND season = ? AND ref = ?", (uid, year, ref))
            conn.execute("DELETE FROM mognu_deals WHERE user_id = ? AND season = ? AND ref = ?", (uid, year, ref))
        return {'ok': False, 'reason': 'failed' if note == 'failed' else note}
    with get_db() as conn:
        extras = _snow_extras(conn, uid, start, state)
    out = {'ok': True, 'item': item, 'code': code, **extras, **_season_extras(telegram_id, year)}
    if bag:
        out['bag'] = {**bag, 'code': code}
    if item == 'friend7':
        out['link'] = GIFT_LINK + code
    return out


async def gift_redeem(telegram_id: int, code: str) -> dict[str, Any]:
    """Друг открыл подарочную ссылку «+7 дней»: код одноразовый, себе нельзя, один подарок на человека за сезон.
    Без действующего ключа дни некуда добавить — код остаётся целым, человек подключается и открывает ссылку снова."""
    code = str(code or '').strip().upper()[:32]
    if not code:
        return {'ok': False, 'reason': 'bad_code'}
    start, end = _window(_config())
    year = start.year
    if _today() > end:
        return {'ok': False, 'reason': 'expired'}
    from database.connection import get_db
    from database.db_users import get_or_create_user
    user, _ = get_or_create_user(telegram_id)
    uid = int(user['id'])
    with get_db() as conn:
        _ensure_snow_tables(conn)
        row = conn.execute("SELECT * FROM mognu_gift_codes WHERE code = ? AND season = ?", (code, year)).fetchone()
        if not row:
            return {'ok': False, 'reason': 'bad_code'}
        if row['redeemed_by']:
            return {'ok': False, 'reason': 'mine' if int(row['redeemed_by']) == uid else 'used'}
        if int(row['from_user']) == uid:
            return {'ok': False, 'reason': 'own'}
        if conn.execute("SELECT 1 FROM mognu_gift_codes WHERE season = ? AND redeemed_by = ?", (year, uid)).fetchone():
            return {'ok': False, 'reason': 'already_has'}
        if not _has_active_key(conn, uid):
            return {'ok': False, 'reason': 'no_key'}
        cur = conn.execute("UPDATE mognu_gift_codes SET redeemed_by = ?, redeemed_at = CURRENT_TIMESTAMP "
                           "WHERE code = ? AND redeemed_by IS NULL", (uid, code))
        if cur.rowcount == 0:
            return {'ok': False, 'reason': 'used'}
        conn.commit()
        days = int(row['days'])
        from_name = _names(conn, [int(row['from_user'])]).get(int(row['from_user']))
    from bot.services.rewards import grant_days_to_first_active_key
    try:
        res = await grant_days_to_first_active_key(uid, days, source='mognu_gift_code', reason='Подарок друга: +7 дней',
                                                   reference_type='mognu_gift_code', reference_id=code)
        ok = bool(res.get('ok'))
    except Exception as error:  # noqa: BLE001
        logger.exception('mognu_season: gift code failed user=%s code=%s: %s', uid, code, error)
        ok = False
    if not ok:
        with get_db() as conn:
            conn.execute("UPDATE mognu_gift_codes SET redeemed_by = NULL, redeemed_at = NULL WHERE code = ?", (code,))
        return {'ok': False, 'reason': 'failed'}
    return {'ok': True, 'days': days, 'from': from_name}


async def game_start(telegram_id: int) -> dict[str, Any]:
    """Начало партии «Сугроба»: сервер запоминает время, чтобы потом проверить, что счёт можно было набрать."""
    state = season(telegram_id)
    if not state:
        return {'ok': False, 'reason': 'not_available'}
    start, _ = _window(_config())
    from database.connection import get_db
    from database.db_users import get_or_create_user
    user, _ = get_or_create_user(telegram_id)
    with get_db() as conn:
        _ensure_snow_tables(conn)
        conn.execute("DELETE FROM mognu_game_runs WHERE started_at < datetime('now', ?)", (f'-{GAME_RUN_TTL_HOURS} hours',))
        seed = secrets.randbelow(2 ** 32)
        conn.execute("INSERT INTO mognu_game_runs (user_id, season, seed) VALUES (?, ?, ?)", (int(user['id']), start.year, seed))
        conn.commit()
    return {'ok': True, 'seed': seed}


def _game_run(conn, uid: int, season_year: int) -> tuple[int, int] | None:
    """(зерно, длительность в секундах) последней незакрытой партии — и закрывает её; None — партию не начинали."""
    row = conn.execute(
        "SELECT id, seed, CAST((julianday('now') - julianday(started_at)) * 86400 AS INTEGER) FROM mognu_game_runs "
        "WHERE user_id = ? AND season = ? AND used = 0 AND started_at >= datetime('now', ?) ORDER BY id DESC LIMIT 1",
        (uid, season_year, f'-{GAME_RUN_TTL_HOURS} hours')).fetchone()
    if not row:
        return None
    conn.execute("UPDATE mognu_game_runs SET used = 1 WHERE id = ?", (row[0],))
    return int(row[1]), max(0, int(row[2]))


# Правила «Сугроба» — точная копия assets/mognu-sugrob.js (сайт): поле 8×8, фигуры с весами, раздача по три,
# очки = клетки фигуры + 80 × ряды² × комбо. Меняешь правила в игре — меняй и здесь, иначе честные партии не сойдутся.
GAME_N = 8
GAME_COLORS = 6
GAME_SHAPES = [
    ([(0, 0)], 3),
    ([(0, 0), (0, 1)], 4), ([(0, 0), (1, 0)], 4),
    ([(0, 0), (0, 1), (0, 2)], 4), ([(0, 0), (1, 0), (2, 0)], 4),
    ([(0, 0), (0, 1), (0, 2), (0, 3)], 3), ([(0, 0), (1, 0), (2, 0), (3, 0)], 3),
    ([(0, 0), (0, 1), (0, 2), (0, 3), (0, 4)], 1), ([(0, 0), (1, 0), (2, 0), (3, 0), (4, 0)], 1),
    ([(0, 0), (0, 1), (1, 0), (1, 1)], 4),
    ([(0, 0), (0, 1), (0, 2), (1, 0), (1, 1), (1, 2), (2, 0), (2, 1), (2, 2)], 1),
    ([(0, 0), (1, 0), (1, 1)], 3), ([(0, 0), (0, 1), (1, 0)], 3), ([(0, 0), (0, 1), (1, 1)], 3), ([(0, 1), (1, 0), (1, 1)], 3),
    ([(0, 0), (1, 0), (2, 0), (2, 1)], 2), ([(0, 1), (1, 1), (2, 1), (2, 0)], 2), ([(0, 0), (0, 1), (1, 0), (2, 0)], 2),
    ([(0, 0), (0, 1), (1, 1), (2, 1)], 2),
    ([(0, 0), (0, 1), (0, 2), (1, 1)], 2), ([(1, 0), (1, 1), (1, 2), (0, 1)], 2), ([(0, 0), (1, 0), (2, 0), (1, 1)], 2),
    ([(0, 1), (1, 1), (2, 1), (1, 0)], 2),
    ([(0, 1), (0, 2), (1, 0), (1, 1)], 2), ([(0, 0), (0, 1), (1, 1), (1, 2)], 2), ([(0, 0), (1, 0), (1, 1), (2, 1)], 2),
    ([(0, 1), (1, 1), (1, 0), (2, 0)], 2),
    ([(0, 0), (0, 1), (0, 2), (1, 0), (2, 0)], 1), ([(0, 0), (0, 1), (0, 2), (1, 2), (2, 2)], 1),
    ([(0, 0), (1, 0), (2, 0), (2, 1), (2, 2)], 1), ([(0, 2), (1, 2), (2, 0), (2, 1), (2, 2)], 1),
]
GAME_TOTAL_W = sum(w for _, w in GAME_SHAPES)


def _mulberry32(seed: int):
    """Генератор фигур — тот же mulberry32, что в игре (одинаковое зерно → одинаковые фигуры)."""
    m = 0xFFFFFFFF
    state = [seed & m]

    def imul(a, b):
        return (a * b) & m

    def nxt() -> float:
        state[0] = (state[0] + 0x6D2B79F5) & m
        a = state[0]
        t = imul(a ^ (a >> 15), 1 | a)
        t = ((t + imul(t ^ (t >> 7), 61 | t)) & m) ^ t
        return ((t ^ (t >> 14)) & m) / 4294967296
    return nxt


def _game_replay(seed: int, moves: Any) -> int | None:
    """Переигрывает партию по ходам [[фигура 0–2, ряд, столбец], …]; очки или None, если ход невозможен."""
    if not isinstance(moves, list) or len(moves) > GAME_MAX_MOVES:
        return None
    n = GAME_N
    rnd = _mulberry32(seed)
    grid = [-1] * (n * n)
    tray: list[Any] = [None, None, None]

    def pick():
        r = rnd() * GAME_TOTAL_W
        for cells, w in GAME_SHAPES:
            r -= w
            if r <= 0:
                return cells
        return GAME_SHAPES[0][0]

    def fits(cells, r0, c0):
        for dr, dc in cells:
            r, c = r0 + dr, c0 + dc
            if r < 0 or c < 0 or r >= n or c >= n or grid[r * n + c] >= 0:
                return False
        return True

    def can_place(cells):
        return any(fits(cells, r, c) for r in range(n) for c in range(n))

    def deal():
        for i in range(3):
            cells = pick()
            tray[i] = (cells, int(rnd() * GAME_COLORS))
        tries = 0
        while not any(can_place(p[0]) for p in tray) and tries < 20:
            tries += 1
            tray[0] = (GAME_SHAPES[tries % 3][0], tray[0][1])

    deal()
    score = combo = 0
    for mv in moves:
        if not (isinstance(mv, list) and len(mv) in (3, 7) and all(isinstance(x, int) and not isinstance(x, bool) for x in mv)):
            return None
        i, r0, c0 = mv[:3]
        if i not in (0, 1, 2) or tray[i] is None or not fits(tray[i][0], r0, c0):
            return None
        cells, color = tray[i]
        tray[i] = None
        for dr, dc in cells:
            grid[(r0 + dr) * n + c0 + dc] = color
        pts = len(cells)
        rows = [r for r in range(n) if all(grid[r * n + c] >= 0 for c in range(n))]
        cols = [c for c in range(n) if all(grid[r * n + c] >= 0 for r in range(n))]
        lines = len(rows) + len(cols)
        if lines:
            combo += 1
            for r in rows:
                for c in range(n):
                    grid[r * n + c] = -1
            for c in cols:
                for r in range(n):
                    grid[r * n + c] = -1
            pts += 80 * lines * lines * combo
        else:
            combo = 0
        score += pts
        if all(p is None for p in tray):
            deal()
    return score


GAME_BOT_MIN_MOVES = 25


def _game_bot_flags(moves: Any) -> str:
    """Похожа ли партия на игру бота — по замерам ходов [.., раздумье мс, перетаскивание мс, прямота ×1000, точек пути].
    Ничего не блокирует: причины пишутся в mognu_games.flag, чтобы проверить лидеров перед призами. Помечаем, только
    если сошлись хотя бы два признака: у человека паузы и движения неровные, у бота — одинаковые."""
    rows = [m for m in moves or [] if isinstance(m, list) and len(m) == 7]
    if len(rows) < GAME_BOT_MIN_MOVES:
        return ''
    think = sorted(m[3] for m in rows[1:])          # первый ход — с открытия игры (правила, раздумья), не считаем
    drag = [m[4] for m in rows]

    def cv(xs):
        mean = sum(xs) / len(xs)
        return (sum((x - mean) ** 2 for x in xs) / len(xs)) ** 0.5 / mean if mean > 0 else 0.0
    reasons = []
    if think[len(think) // 2] < 250:
        reasons.append(f'ходит без раздумий (медиана {think[len(think) // 2]} мс)')
    if cv(think) < 0.2:
        reasons.append(f'одинаковые паузы между ходами (разброс {cv(think):.2f})')
    if cv(drag) < 0.1:
        reasons.append(f'одинаковая длительность движений (разброс {cv(drag):.2f})')
    straight = sum(1 for m in rows if m[5] >= 995) / len(rows)
    if straight >= 0.85:
        reasons.append(f'идеально прямые движения в {straight:.0%} ходов')
    return '; '.join(reasons) if len(reasons) >= 2 else ''


async def game_score(telegram_id: int, score: Any, moves: Any = None) -> dict[str, Any]:
    """Итог партии «Сугроба»: запоминает очки, дозачисляет снежинки за день и отдаёт таблицу дня."""
    state = season(telegram_id)
    if not state:
        return {'ok': False, 'reason': 'not_available'}
    try:
        score = max(0, min(GAME_SCORE_MAX, int(score)))
    except (TypeError, ValueError):
        return {'ok': False, 'reason': 'bad_score'}
    start, _ = _window(_config())
    year = start.year
    day = _day_key()
    from database.connection import get_db
    from database.db_users import get_or_create_user
    user, _ = get_or_create_user(telegram_id)
    uid = int(user['id'])
    with get_db() as conn:
        _ensure_snow_tables(conn)
        prev_best = int(conn.execute("SELECT COALESCE(MAX(score), 0) FROM mognu_games WHERE user_id = ? AND season = ? "
                                     "AND day = ?", (uid, year, day)).fetchone()[0])
        run = _game_run(conn, uid, year)
        secs, flag = None, ''
        if run and moves is not None:
            replayed = _game_replay(run[0], moves)
            if replayed is None:
                conn.commit()
                logger.warning('Сугроб: ходы не сходятся с правилами (user %s, заявлено %s)', uid, score)
                return {'ok': False, 'reason': 'score_rejected'}
            if replayed != score:
                logger.warning('Сугроб: заявлено %s, по ходам %s (user %s) — засчитываю по ходам', score, replayed, uid)
            score, secs = min(GAME_SCORE_MAX, replayed), run[1]
            flag = _game_bot_flags(moves)
            if flag:
                logger.warning('Сугроб: партия похожа на бота (user %s, %s очков): %s', uid, score, flag)
        elif score > GAME_NO_RUN_MAX:
            conn.commit()
            logger.warning('Сугроб: счёт %s без ходов отклонён (user %s)', score, uid)
            return {'ok': False, 'reason': 'score_rejected'}
        before = _game_records(conn, year, uid)
        gained = task_gained = 0
        if _earning(state, start):
            conn.execute("INSERT INTO mognu_games (user_id, season, day, score, secs, flag) VALUES (?, ?, ?, ?, ?, ?)",
                         (uid, year, day, score, secs, flag or None))
            due = min(GAME_DAY_CAP - _game_credited(conn, uid, year, day), score // GAME_POINTS_PER_SNOW)
            if due > 0:
                n = int(conn.execute("SELECT COUNT(*) FROM mognu_snow WHERE user_id = ? AND season = ? AND ref LIKE ?",
                                     (uid, year, f'game:{day}:%')).fetchone()[0])
                gained = _snow_add(conn, uid, year, f'game:{day}:{n + 1}', due)
            task = _task_state(conn, uid, year, day)
            if not task['done'] and task['value'] >= task['goal']:
                task_gained = _snow_add(conn, uid, year, f'task:{day}', SNOW_TASK)
        conn.commit()
        extras = _snow_extras(conn, uid, start, state)
    prev_season = before['game_best']
    prev_top = (before['game_record'] or {}).get('value', 0)
    return {'ok': True, 'score': score, 'gained': gained, 'task_gained': task_gained,
            'record': score > prev_best, 'prev_best': prev_best,                     # лучшая партия сегодня
            'season_record': prev_season > 0 and score > prev_season, 'prev_season_best': prev_season,
            # «рекорд Могну» теперь у этого человека (тестовые аккаунты в рекорд не попадают)
            'mognu_record': bool((extras.get('game_record') or {}).get('me') and score > prev_top),
            **extras}


# ── итоги года ────────────────────────────────────────────────────────────────

_RANK_CACHE: dict[str, Any] = {'at': 0.0, 'year': None, 'totals': []}
_COMMUNITY_CACHE: dict[str, Any] = {'at': 0.0, 'data': None}
XUI_DB = '/etc/x-ui/x-ui.db'


def _place(remark: str) -> str:
    """'ES', 'DE', … from the flag in an inbound name; 'LTE' for the mobile-mode servers; '' when unknown."""
    if 'LTE' in remark.upper():
        return 'LTE'
    letters = [chr(ord(c) - 0x1F1E6 + ord('A')) for c in remark if 0x1F1E6 <= ord(c) <= 0x1F1FF]
    return ''.join(letters[:2]) if len(letters) >= 2 else ''


def _community() -> dict[str, Any] | None:
    """Everyone together: all-time traffic of every server summed by country, cached for 6 hours.
    Aggregate only — the panel keeps one counter per server for all users, nothing per person."""
    if _COMMUNITY_CACHE['data'] is not None and time.time() - _COMMUNITY_CACHE['at'] < 6 * 3600:
        return _COMMUNITY_CACHE['data']
    try:
        with sqlite3.connect(f'file:{XUI_DB}?mode=ro', uri=True, timeout=5) as x:
            rows = x.execute("SELECT remark, up, down FROM inbounds").fetchall()
    except Exception as e:
        logger.warning('mognu wrapped: community stats unavailable (%s)', e)
        return None
    places: dict[str, int] = {}
    for remark, up, down in rows:
        key = _place(str(remark or ''))
        if key:
            places[key] = places.get(key, 0) + int(up or 0) + int(down or 0)
    total = sum(places.values())
    if not total:
        return None
    top = max(places, key=places.get)
    data = {'total_bytes': total, 'top_place': top, 'top_share': int(round(100 * places[top] / total))}
    _COMMUNITY_CACHE.update(at=time.time(), data=data)
    return data


def _history_start(conn) -> str:
    """The first day the bot recorded traffic snapshots (it started on 2026-09-06)."""
    row = conn.execute("SELECT MIN(snapshot_date) FROM traffic_history").fetchone()
    return str(row[0] or '')[:10] if row else ''


def _key_year_traffic(rows, year: int, history_start: str = '') -> tuple[int, dict[int, int], dict[str, int]]:
    """Traffic of one key in a year from its daily snapshots of a cumulative counter that may reset.
    A key that existed before snapshots began carries everything it used so far in its first snapshot: that goes to
    the year total only, not to that day or month, or the first recorded day would win «best day» for everyone."""
    total, months, days = 0, {}, {}
    prev = None
    for row in rows:
        date = str(row['snapshot_date'])[:10]
        used = int(row['traffic_used'] or 0)
        carried = prev is None and date == history_start
        delta = used if prev is None or used < prev else used - prev
        prev = used
        if not date.startswith(str(year)) or delta <= 0:
            continue
        total += delta
        if carried:
            continue
        months[int(date[5:7])] = months.get(int(date[5:7]), 0) + delta
        days[date] = days.get(date, 0) + delta
    return total, months, days


def _rhythm(days: dict[str, int]) -> dict[str, Any]:
    """Favourite weekday (0 = Monday) by traffic and the longest run of days in a row with traffic.
    The weekday needs two full weeks of data, or one lucky evening decides it."""
    dates = sorted(datetime.date.fromisoformat(d) for d, v in days.items() if v > 0)
    weekday, share = None, 0
    if len(dates) >= 14:
        per = [0] * 7
        for d, v in days.items():
            per[datetime.date.fromisoformat(d).weekday()] += v
        weekday = max(range(7), key=lambda i: per[i])
        share = int(round(100 * per[weekday] / (sum(per) or 1)))
    streak = run = 0
    for i, d in enumerate(dates):
        run = run + 1 if i and (d - dates[i - 1]).days == 1 else 1
        streak = max(streak, run)
    return {'weekday': weekday, 'weekday_share': share, 'streak_days': streak, 'active_days': len(dates)}


def _all_totals(conn, year: int) -> list[int]:
    """Every user's traffic for the year (sorted), cached for 6 hours — for the «more than N% of users» line."""
    if _RANK_CACHE['year'] == year and time.time() - _RANK_CACHE['at'] < 6 * 3600:
        return _RANK_CACHE['totals']
    per_user: dict[int, int] = {}
    start = _history_start(conn)
    keys = conn.execute("SELECT id, user_id FROM vpn_keys").fetchall()
    for key in keys:
        rows = conn.execute(
            "SELECT snapshot_date, traffic_used FROM traffic_history WHERE key_id = ? ORDER BY snapshot_date",
            (key['id'],),
        ).fetchall()
        total, _, _ = _key_year_traffic(rows, year, start)
        if total:
            per_user[int(key['user_id'])] = per_user.get(int(key['user_id']), 0) + total
    totals = sorted(per_user.values())
    _RANK_CACHE.update(at=time.time(), year=year, totals=totals)
    return totals


def wrapped(telegram_id: int) -> dict[str, Any]:
    state = season(telegram_id)
    if not state:
        return {'available': False}
    start, _ = _window(_config())
    year = start.year
    from database.connection import get_db
    with get_db() as conn:
        user = _user(conn, telegram_id)
        if not user:
            return {'available': False}
        uid = int(user['id'])
        joined = str(user['created_at'] or '')[:10]
        try:
            days_with_us = max(1, (_today() - datetime.date.fromisoformat(joined)).days)
        except ValueError:
            days_with_us = None

        total, months, days = 0, {}, {}
        start = _history_start(conn)
        for key in conn.execute("SELECT id FROM vpn_keys WHERE user_id = ?", (uid,)).fetchall():
            rows = conn.execute(
                "SELECT snapshot_date, traffic_used FROM traffic_history WHERE key_id = ? ORDER BY snapshot_date",
                (key['id'],),
            ).fetchall()
            t, m, d = _key_year_traffic(rows, year, start)
            total += t
            for k, v in m.items():
                months[k] = months.get(k, 0) + v
            for k, v in d.items():
                days[k] = days.get(k, 0) + v

        totals = _all_totals(conn, year)
        beat = None
        if total and totals:
            below = sum(1 for v in totals if v < total)
            beat = int(round(100 * below / len(totals)))

        def count(sql: str, *args) -> int:
            try:
                row = conn.execute(sql, args).fetchone()
                return int(row[0] or 0) if row else 0
            except Exception:
                return 0

        y0, y1 = f'{year}-01-01', f'{year + 1}-01-01'
        referrals = count("SELECT COUNT(*) FROM referral_stats WHERE referrer_id = ? AND level = 1", uid)
        chats = count("SELECT COUNT(*) FROM support_threads WHERE user_id = ? AND created_at >= ? AND created_at < ?",
                      uid, y0, y1)
        spins = count("SELECT total_spins FROM wheel_spins WHERE user_id = ?", uid)
        payments = count("SELECT COUNT(*) FROM payments WHERE user_id = ? AND status = 'paid' "
                         "AND paid_at >= ? AND paid_at < ?", uid, y0, y1)
        try:
            gift = _gift_row(conn, uid, year)
        except Exception:
            gift = None
        try:
            _ensure_advent_table(conn)
            advent = count("SELECT COUNT(*) FROM mognu_advent WHERE user_id = ? AND season = ?", uid, year)
        except Exception:
            advent = 0

    top_month = max(months, key=months.get) if months else None
    best_day = max(days, key=days.get) if days else None
    rhythm = _rhythm(days)
    return {
        'available': True,
        'state': state,
        'year': year,
        'joined': joined,
        'days_with_us': days_with_us,
        'traffic_bytes': total,
        'top_month': top_month,
        'top_month_bytes': months.get(top_month, 0) if top_month else 0,
        'months': [months.get(m, 0) for m in range(1, 13)],   # график по месяцам на слайде «Самый могучий месяц»
        'best_day': best_day,
        'best_day_bytes': days.get(best_day, 0) if best_day else 0,
        'beat_percent': beat,
        'referrals': referrals,
        'support_chats': chats,
        'wheel_spins': spins,
        'payments': payments,
        'advent_opened': advent,
        **rhythm,
        'community': _community(),
        'gift': gift,
    }
