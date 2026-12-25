#!/usr/bin/env python3
"""Напоминания новогоднего сезона в Telegram (логика сезона — bot/services/mognu_season.py).

Запускается таймером каждые 5 минут Python'ом бота и пишет участникам сезона:
  • в 19:00–22:59 МСК — «Коробка дня ещё не открыта» (раз в день, если сегодня не открывал);
  • «Твой рекорд Могну побит» — прошлому рекордсмену «Сугроба», когда рекорд перешёл к другому;
  • «Тебя выбили из топ-3» — кто выпал из топ-3 по снежинкам;
  • «Снежный час начался» — когда его включили в админке («Новый год» → «Снежный час»);
  • 31 декабря с 18:00 МСК — «Финальная ночь»: место и сколько не хватает до топ-3.
Обгоны — не чаще раза в 3 часа на человека и вид. Участник — у кого есть Telegram и кто в сезоне открывал коробку
или играл; не пишем исключённым из сезона и тем, кто выключил напоминания в кабинете (тестовые «видят заранее» получают всё)
(вкладка «Рейтинг» → «Напоминания в Telegram»). Журнал — таблица mognu_notify_log: второй раз то же не уходит.

    cd /root/YadrenoVPN && venv/bin/python /root/mognu_season_notify.py status     что ушло бы сейчас (ничего не шлёт)
    cd /root/YadrenoVPN && venv/bin/python /root/mognu_season_notify.py test       все виды сообщений — только админам
    cd /root/YadrenoVPN && venv/bin/python /root/mognu_season_notify.py run        разослать (это делает таймер)
    cd /root/YadrenoVPN && venv/bin/python /root/mognu_season_notify.py install    поставить таймер (каждые 5 минут)
    systemctl disable --now mognu-season-notify.timer                               выключить
Токен и ADMIN_IDS — из /root/YadrenoVPN/config.py, в вывод не попадают.
"""
import datetime
import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.getenv("PAMIR_BOT_ROOT", "/root/YadrenoVPN")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from bot.services import mognu_season as ms  # noqa: E402
from database.connection import get_db  # noqa: E402

if not ms.load_settings_standalone():
    sys.exit("Не нашёл настройки сезона (custom_extensions/mognu_newyear.py) — без них не знаю даты и тестовые аккаунты.")

CONFIG_PY = os.path.join(ROOT, "config.py")
# кнопки открывают кабинет мини-приложением прямо в Telegram, через CDN Яндекса (работает и при «белых списках»)
CABINET = (os.getenv("MOGNU_CABINET_URL") or "https://yacdn.pamirlink.ru").rstrip("/")
REMIND_FROM, REMIND_TO = 19, 23          # окно напоминания о коробке, часы МСК
FINAL_FROM = 18                          # 31 декабря с этого часа — «финальная ночь»
OVERTAKE_GAP = 3 * 3600                  # обгоны — не чаще раза в 3 часа на человека и вид
LOG_SQL = ("CREATE TABLE IF NOT EXISTS mognu_notify_log (user_id INTEGER NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, "
           "at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (user_id, kind, key))")
STATE_SQL = "CREATE TABLE IF NOT EXISTS mognu_notify_state (k TEXT PRIMARY KEY, v TEXT)"


def bot_token():
    for line in open(CONFIG_PY, encoding="utf-8"):
        m = re.match(r'\s*(BOT_TOKEN|TELEGRAM_BOT_TOKEN|TOKEN)\s*=\s*["\']([0-9]+:[A-Za-z0-9_-]+)', line)
        if m:
            return m.group(2)
    sys.exit("нет токена бота в config.py")


def admin_ids():
    m = re.search(r"ADMIN_IDS\s*=\s*\[([^\]]*)\]", open(CONFIG_PY, encoding="utf-8").read(), re.S)
    return {int(x) for x in re.findall(r"-?\d{5,}", m.group(1))} if m else set()


def buttons(*rows):
    """rows: (текст, экран кабинета) — экран уходит в ?screen= (advent, advent-game, advent-rate, advent-notify)."""
    return json.dumps({"inline_keyboard": [[{"text": t, "web_app": {"url": f"{CABINET}/index.html?screen={s}"}}] for t, s in rows]},
                      ensure_ascii=False)



def send(token, chat_id, text, markup):
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                                   "disable_web_page_preview": "true", "reply_markup": markup}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data, timeout=20).read()
        return "ok"
    except urllib.error.HTTPError as error:
        return f"http {error.code}"       # 403 — человек остановил бота; в журнал всё равно пишем, второй раз не шлём
    except Exception as error:  # noqa: BLE001
        return f"error {type(error).__name__}"


def prizes_line():
    """«1-е место — полгода, 2-е — 2 месяца, 3-е — промокод −50%» из SEASON_PLACE_PRIZES (старый сезон — «подписку на год»)."""
    pp = getattr(ms, "SEASON_PLACE_PRIZES", None)
    if not pp:
        return f"Топ-{ms.SEASON_TOP} 1 января получат подписку на год."
    dur = {365: "год", 180: "полгода", 90: "3 месяца", 60: "2 месяца", 30: "месяц"}
    parts = [(f"промокод −{v}%" if k == "promo" else dur.get(v, f"{v} дн.")) for k, v in pp]
    return "Призы 1 января: " + ", ".join(f"{i + 1}-е место — {x}" for i, x in enumerate(parts)) + "."


def plural(n, one, few, many):
    n = abs(int(n)) % 100
    if 11 <= n <= 19:
        return many
    return one if n % 10 == 1 else few if 2 <= n % 10 <= 4 else many


def fmt(n):
    return f"{int(n):,}".replace(",", " ")


class Ctx:
    def __init__(self, conn, year, dry, only_admins):
        self.conn, self.year, self.dry, self.only_admins = conn, year, dry, only_admins
        self.out = []      # (user_id, telegram_id, kind, key, text, markup)
        conn.execute(LOG_SQL)
        conn.execute(STATE_SQL)
        ms._ensure_advent_table(conn)
        ms._ensure_snow_tables(conn)
        # пропускаем только исключённых из сезона; тестовые («видят заранее») получают всё — чтобы видеть рассылку
        # своими глазами (в таблицы и розыгрыш они по-прежнему не попадают, так что обгонов у них не будет)
        hidden = ms._banned_ids(conn, year)
        rows = conn.execute(
            "SELECT u.id, u.telegram_id FROM users u WHERE u.telegram_id > 0 AND COALESCE(u.is_banned, 0) = 0 AND ("
            "EXISTS (SELECT 1 FROM mognu_advent a WHERE a.user_id = u.id AND a.season = ?) OR "
            "EXISTS (SELECT 1 FROM mognu_games g WHERE g.user_id = u.id AND g.season = ?))", (year, year)).fetchall()
        self.tg = {int(r[0]): int(r[1]) for r in rows if int(r[0]) not in hidden and ms.notify_on(conn, int(r[0]))}
        self.names = {}

    def name(self, uid):
        if uid not in self.names:
            self.names.update(ms._names(self.conn, [uid]))
        return html.escape(self.names.get(uid) or f"Игрок #{uid}")

    def sent(self, uid, kind, key):
        return self.conn.execute("SELECT 1 FROM mognu_notify_log WHERE user_id = ? AND kind = ? AND key = ?",
                                 (uid, kind, key)).fetchone() is not None

    def recent(self, uid, kind):
        r = self.conn.execute("SELECT MAX(at) FROM mognu_notify_log WHERE user_id = ? AND kind = ?", (uid, kind)).fetchone()[0]
        if not r:
            return False
        at = datetime.datetime.strptime(str(r)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=datetime.timezone.utc)
        return (datetime.datetime.now(datetime.timezone.utc) - at).total_seconds() < OVERTAKE_GAP

    def add(self, uid, kind, key, text, markup):
        if uid in self.tg and not self.sent(uid, kind, key):
            self.out.append((uid, self.tg[uid], kind, key, text, markup))

    def state(self, k, v=None):
        if v is None:
            r = self.conn.execute("SELECT v FROM mognu_notify_state WHERE k = ?", (k,)).fetchone()
            return json.loads(r[0]) if r else None
        if not self.dry:
            self.conn.execute("INSERT OR REPLACE INTO mognu_notify_state (k, v) VALUES (?, ?)", (k, json.dumps(v)))


def balance_line(c, uid, today):
    balance, _ = ms._snow_totals(c.conn, uid, c.year)
    opened = {int(r[0]) for r in c.conn.execute("SELECT day FROM mognu_advent WHERE user_id = ? AND season = ?", (uid, c.year))}
    streak = ms._streak_len(opened, today.day - 1)
    return (f"У тебя <b>{fmt(balance)} ❄</b>" +
            (f" и серия <b>{streak} {plural(streak, 'день', 'дня', 'дней')}</b> подряд." if streak >= 2 else "."), streak)


def daily_box(c, now):
    today = now.date()
    if not (today.month == 12 and ms.ADVENT_FIRST <= today.day <= ms.ADVENT_LAST and REMIND_FROM <= now.hour < REMIND_TO):
        return
    opened_today = {int(r[0]) for r in c.conn.execute("SELECT user_id FROM mognu_advent WHERE season = ? AND day = ?",
                                                      (c.year, today.day))}
    for uid in c.tg:
        if uid in opened_today:      # сегодня уже открыл — не пишем
            continue
        line, streak = balance_line(c, uid, today)
        burn = "В полночь она сгорит" + (" — и серия дней подряд обнулится." if streak >= 2 else ".")
        text = (f"🎁 <b>Коробка {today.day} декабря ещё не открыта</b>\n\n"
                f"Внутри снежинки, а может, и что-то посерьёзнее. {burn}\n\n{line}")
        c.add(uid, "box", today.isoformat(), text, buttons(("🎄 Открыть коробку", "advent")))


def game_overtake(c, earning):
    if not earning:
        return
    top = ms.game_champions(c.conn, c.year, 1)
    cur = {"user_id": top[0]["user_id"], "best": top[0]["best"]} if top else None
    prev = c.state("game_holder")
    if cur and prev and prev.get("user_id") != cur["user_id"]:
        uid = int(prev["user_id"])
        if not c.recent(uid, "game_over"):
            gap = cur["best"] - int(prev.get("best") or 0)
            prize = (" У кого рекорд в 23:59 31 декабря, тот получит год подписки." if getattr(ms, "GAME_PRIZE_DAYS", 0) else "")
            text = (f"😱 <b>Твой рекорд Могну побит</b>\n\n{c.name(cur['user_id'])} — <b>{fmt(cur['best'])}</b> в «Сугробе»"
                    + (f", на {fmt(gap)} больше тебя." if gap > 0 else ".") + prize + "\n\nОтыграешься?")
            c.add(uid, "game_over", f"{cur['user_id']}:{cur['best']}", text, buttons(("🎮 Играть в Сугроб", "advent-game")))
    if cur:
        c.state("game_holder", cur)


def snow_top_out(c, earning):
    if not earning:
        return
    n = ms.SEASON_TOP
    leaders = ms.season_leaders(c.conn, c.year, n + 10)
    now_top = [int(r["user_id"]) for r in leaders[:n]]
    prev = c.state("snow_top")
    if prev is not None and len(leaders) > n:
        for uid in set(prev) - set(now_top):
            place = next((i + 1 for i, r in enumerate(leaders) if int(r["user_id"]) == uid), None)
            if not place or c.recent(uid, "top_out"):
                continue
            mine = next(int(r["earned"]) for r in leaders if int(r["user_id"]) == uid)
            need = int(leaders[n - 1]["earned"]) - mine + 1
            text = (f"📉 <b>Тебя выбили из топ-{n}</b>\n\nТеперь ты <b>№{place}</b> по снежинкам, до {n}-го места "
                    f"<b>{fmt(need)} ❄</b>. " + prizes_line())
            c.add(uid, "top_out", f"{now_top[-1]}:{leaders[n - 1]['earned']}", text,
                  buttons(("❄️ Вернуть место", "advent")))
    c.state("snow_top", now_top)


def snow_hour(c):
    h = ms.snow_hour(c.conn)
    if not h or h["announced"]:
        return
    ends = datetime.datetime.strptime(h["ends_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=datetime.timezone.utc).astimezone(ms.MSK)
    text = (f"⚡ <b>Снежный час начался!</b>\n\nДо {ends:%H:%M} все снежинки ×2 — в коробке, в «Сугробе» и в задании дня.")
    for uid in c.tg:
        c.add(uid, "hour", str(h["id"]), text, buttons(("🎮 Успеть", "advent-game")))
    if not c.dry:
        c.conn.execute("UPDATE mognu_snow_hours SET announced = 1 WHERE id = ?", (h["id"],))


def final_night(c, now):
    if not (now.month == 12 and now.day == 31 and now.hour >= FINAL_FROM):
        return
    n = ms.SEASON_TOP
    leaders = ms.season_leaders(c.conn, c.year, 1000)
    place = {int(r["user_id"]): (i + 1, int(r["earned"])) for i, r in enumerate(leaders)}
    rec = ms.game_champions(c.conn, c.year, 1)
    left = 24 - now.hour
    for uid in c.tg:
        p, mine = place.get(uid, (None, 0))
        if p and p <= n:
            where = f"Сейчас ты <b>№{p}</b> по снежинкам — держи место до полуночи."
        elif p and len(leaders) >= n:
            where = f"Сейчас ты <b>№{p}</b> по снежинкам — до топ-{n} не хватает <b>{fmt(int(leaders[n - 1]['earned']) - mine + 1)} ❄</b>."
        else:
            where = prizes_line()
        game = ""
        if rec:
            who = "твой" if rec[0]["user_id"] == uid else f"<b>{fmt(rec[0]['best'])}</b> ({c.name(rec[0]['user_id'])})"
            game = (f"\n\nРекорд Могну в «Сугробе» — {who}" + (f", {fmt(rec[0]['best'])}" if rec[0]["user_id"] == uid else "") +
                    ". Кто удержит его до полуночи, получит год подписки.")
        text = (f"⏳ <b>Последние {left} {plural(left, 'час', 'часа', 'часов')} сезона</b>\n\nВ 23:59 рейтинг замрёт. {where}{game}")
        c.add(uid, "final", str(c.year), text, buttons(("🎄 Ворваться в топ", "advent-rate")))


def collect(conn, dry):
    config = ms._config()
    if not config.get("enabled"):
        return None
    start, end = ms._window(config)
    now = datetime.datetime.now(ms.MSK)
    if not (start <= now.date() <= end):
        return None
    c = Ctx(conn, start.year, dry, False)
    earning = ms._earning("on", start)
    daily_box(c, now)
    game_overtake(c, earning)
    snow_top_out(c, earning)
    snow_hour(c)
    final_night(c, now)
    return c


def run(dry):
    with get_db() as conn:
        c = collect(conn, dry)
        if c is None:
            print("Сезон не идёт — ничего не шлю.")
            return
        print(f"Участников с напоминаниями: {len(c.tg)}; к отправке: {len(c.out)}")
        if dry:
            for uid, _, kind, key, text, _ in c.out[:20]:
                print(f"  [{kind}] user {uid}: {re.sub('<[^>]+>', '', text).splitlines()[0]}")
            conn.rollback()
            return
        # сначала журнал (повторный запуск не напишет второй раз), потом отправка
        for uid, _, kind, key, _, _ in c.out:
            conn.execute("INSERT OR IGNORE INTO mognu_notify_log (user_id, kind, key) VALUES (?, ?, ?)", (uid, kind, key))
        conn.commit()
    token, res = bot_token(), {}
    for _, chat, kind, _, text, markup in c.out:
        r = send(token, chat, text, markup)
        res[r] = res.get(r, 0) + 1
        time.sleep(0.05)
    if c.out:
        print("Отправлено:", ", ".join(f"{k}: {v}" for k, v in res.items()))


def test():
    """Все виды сообщений на примере — только админам (журнал и состояние не трогаются)."""
    token, admins = bot_token(), sorted(admin_ids())
    if not admins:
        sys.exit("нет ADMIN_IDS в config.py")
    m = lambda *r: buttons(*r)  # noqa: E731
    samples = [
        ("🎁 <b>Коробка 24 декабря ещё не открыта</b>\n\nВнутри снежинки, а может, и что-то посерьёзнее. В полночь она сгорит"
         " — и серия дней подряд обнулится.\n\nУ тебя <b>410 ❄</b> и серия <b>3 дня</b> подряд.", m(("🎄 Открыть коробку", "advent"))),
        ("😱 <b>Твой рекорд Могну побит</b>\n\nalina_k — <b>12 480</b> в «Сугробе», на 1 620 больше тебя. У кого рекорд в 23:59"
         " 31 декабря, тот получит год подписки.\n\nОтыграешься?", m(("🎮 Играть в Сугроб", "advent-game"))),
        ("📉 <b>Тебя выбили из топ-3</b>\n\nТеперь ты <b>№4</b> по снежинкам, до 3-го места <b>24 ❄</b>. " + prizes_line(),
         m(("❄️ Вернуть место", "advent"))),
        ("⚡ <b>Снежный час начался!</b>\n\nДо 21:00 все снежинки ×2 — в коробке, в «Сугробе» и в задании дня.", m(("🎮 Успеть", "advent-game"))),
        ("⏳ <b>Последние 6 часов сезона</b>\n\nВ 23:59 рейтинг замрёт. Сейчас ты <b>№5</b> по снежинкам — до топ-3 не хватает"
         " <b>87 ❄</b>.\n\nРекорд Могну в «Сугробе» — <b>12 480</b> (alina_k). Кто удержит его до полуночи, получит год подписки.",
         m(("🎄 Ворваться в топ", "advent-rate"))),
    ]
    for chat in admins:
        for text, markup in samples:
            print(f"админу: {send(token, chat, text, markup)}")
            time.sleep(0.2)


def install():
    me = os.path.abspath(__file__)
    py = os.path.join(ROOT, "venv/bin/python")
    open("/etc/systemd/system/mognu-season-notify.service", "w").write(
        f"[Unit]\nDescription=Mognu New Year season reminders in Telegram\n\n"
        f"[Service]\nType=oneshot\nWorkingDirectory={ROOT}\nExecStart={py} {me} run\n")
    open("/etc/systemd/system/mognu-season-notify.timer", "w").write(
        "[Unit]\nDescription=Mognu season reminders every 5 minutes\n\n[Timer]\nOnBootSec=3min\nOnUnitActiveSec=5min\n\n"
        "[Install]\nWantedBy=timers.target\n")
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "enable", "--now", "mognu-season-notify.timer"], check=True)
    print("Таймер поставлен: каждые 5 минут. Журнал: journalctl -u mognu-season-notify -n 30")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "status"
    {"status": lambda: run(dry=True), "run": lambda: run(dry=False), "test": test, "install": install}.get(
        mode, lambda: sys.exit(__doc__))()
