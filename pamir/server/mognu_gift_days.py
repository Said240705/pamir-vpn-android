#!/usr/bin/env python3
"""Подарок дней всем, у кого есть действующий ключ (компенсация за сбои), и уведомление об этом.

Запускать Python'ом бота:
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_gift_days.py                   проверка: кому и сколько
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_gift_days.py --test            уведомление только админам
                                                                                    (дни не начисляются)
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_gift_days.py --apply           начислить и уведомить
  cd /root/YadrenoVPN && venv/bin/python /root/mognu_gift_days.py --notify          дослать уведомления, если
                                                                                    --apply прервался между
                                                                                    начислением и сообщением
  … --paid-only                                                                     только тем, кто хоть раз платил

Дни идут на первый действующий ключ человека через bot.services.rewards.grant_days_to_first_active_key —
ту же функцию, что начисляет реферальные дни (продлевает ключ и в панели). Один человек получает подарок
одной кампании один раз: перед начислением запись в mognu_gifts (UNIQUE campaign + user_id), поэтому
повторный запуск с --apply идёт только по тем, кого ещё не трогали, и никому не даёт дважды.
Кому не начислилось (нет действующего ключа к моменту начисления, ошибка) — печатается, разбираем вручную.

Уведомление: сообщение в Telegram от бота и колокольчик в кабинете сайта (app_notifications) — так его увидят
и те, кто входит только по почте. Отметка notified в mognu_gifts: второй раз никому не пишет.
Токен и ADMIN_IDS — из /root/YadrenoVPN/config.py, в вывод не попадают.
"""
import asyncio
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.getenv("PAMIR_BOT_ROOT", "/root/YadrenoVPN")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from database.connection import get_db  # noqa: E402

DAYS = 3
CAMPAIGN = "sorry-2026-12"
REASON = "Подарок за терпение: +3 дня"
CONFIG_PY = os.path.join(ROOT, "config.py")
APPLY = "--apply" in sys.argv
NOTIFY = "--notify" in sys.argv
TEST = "--test" in sys.argv
PAID_ONLY = "--paid-only" in sys.argv

TITLE = "Всё снова работает 💚"
TEXT = ("<b>Всё снова работает 💚</b>\n\n"
        "Последние дни у мобильных операторов были перебои со связью — мы перестроили серверы, "
        "и теперь всё работает быстро.\n\n"
        "Спасибо за терпение! За ожидание мы начислили вам <b>+3 дня</b> подписки — "
        "они уже на вашем ключе 🎁\n\n"
        "Если что-то не подключается — нажмите «Обновить» в приложении и выберите другой сервер.")
BELL = ("У мобильных операторов были перебои со связью — мы перестроили серверы, всё работает быстро. "
        "За ожидание начислили вам +3 дня подписки 🎁 Если что-то не подключается — нажмите «Обновить» в приложении.")


def ensure_table(conn):
    conn.execute(
        """CREATE TABLE IF NOT EXISTS mognu_gifts (
               campaign TEXT NOT NULL, user_id INTEGER NOT NULL, days INTEGER NOT NULL,
               note TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
               UNIQUE (campaign, user_id))"""
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(mognu_gifts)")}
    if "notified" not in cols:
        conn.execute("ALTER TABLE mognu_gifts ADD COLUMN notified INTEGER DEFAULT 0")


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


# ---------- уведомления ----------

def bot_token():
    for line in open(CONFIG_PY, encoding="utf-8"):
        m = re.match(r'\s*(BOT_TOKEN|TELEGRAM_BOT_TOKEN|TOKEN)\s*=\s*["\']([0-9]+:[A-Za-z0-9_-]+)', line)
        if m:
            return m.group(2)
    sys.exit("нет токена бота в config.py")


def admin_tg_ids():
    m = re.search(r"ADMIN_IDS\s*=\s*\[([^\]]*)\]", open(CONFIG_PY, encoding="utf-8").read(), re.S)
    return {int(x) for x in re.findall(r"-?\d{5,}", m.group(1))} if m else set()


def telegram(token, chat_id):
    """True — доставлено; иначе текст причины. При 429 ждёт сколько скажет Telegram и пробует ещё раз."""
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": TEXT, "parse_mode": "HTML"}).encode()
    for _ in range(3):
        try:
            urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data, timeout=20).read()
            return True
        except urllib.error.HTTPError as e:
            if e.code == 429:
                try:
                    wait = json.loads(e.read().decode()).get("parameters", {}).get("retry_after", 5)
                except Exception:  # noqa: BLE001
                    wait = 5
                time.sleep(int(wait) + 1)
                continue
            return f"HTTP {e.code}" + (" (заблокировал бота)" if e.code == 403 else "")
        except Exception as e:  # noqa: BLE001
            return type(e).__name__
    return "HTTP 429"


def notify(token, user_ids, mark=True):
    """Telegram + колокольчик. mark=False — для --test (ничего не отмечать)."""
    tg_ok = 0
    for uid in user_ids:
        with get_db() as conn:
            row = conn.execute("SELECT telegram_id FROM users WHERE id = ?", (uid,)).fetchone()
            tg = row[0] if row else None
            try:
                conn.execute("INSERT INTO app_notifications (user_id, title, body, url) VALUES (?, ?, ?, ?)",
                             (uid, TITLE, BELL, "/login.html"))
                bell = True
            except Exception:  # noqa: BLE001 — нет таблицы колокольчика: Telegram всё равно уходит
                bell = False
            if mark:
                conn.execute("UPDATE mognu_gifts SET notified = 1 WHERE campaign = ? AND user_id = ?", (CAMPAIGN, uid))
            conn.commit()
        res = telegram(token, tg) if tg and int(tg) > 0 else "нет Telegram"
        tg_ok += res is True
        if res is not True or TEST:
            print(f"  user {uid}: Telegram {'✓' if res is True else '✗ ' + res}, колокольчик {'✓' if bell else '✗'}")
        time.sleep(0.05)  # ~20 сообщений в секунду — ниже лимита Telegram
    return tg_ok


# ---------- запуск ----------

async def main():
    with get_db() as conn:
        ensure_table(conn)
        conn.commit()
        users = eligible(conn)
        done = conn.execute("SELECT COUNT(*) FROM mognu_gifts WHERE campaign = ? AND note = 'applied'",
                            (CAMPAIGN,)).fetchone()[0]
        unnotified = [r[0] for r in conn.execute(
            "SELECT user_id FROM mognu_gifts WHERE campaign = ? AND note = 'applied' AND COALESCE(notified, 0) = 0",
            (CAMPAIGN,))]
    paid = sum(1 for _, p in users if p)
    print(f"Кампания {CAMPAIGN}: +{DAYS} дн. Уже получили: {done} (без уведомления: {len(unnotified)}). "
          f"Осталось начислить: {len(users)} "
          f"(платили: {paid}, без оплат — пробные и подарочные: {len(users) - paid})"
          + (" — только платившие" if PAID_ONLY else ""))

    if TEST:
        tg_ids = sorted(admin_tg_ids())
        with get_db() as conn:
            admins = [r[0] for r in conn.execute(
                f"SELECT id FROM users WHERE telegram_id IN ({','.join('?' * len(tg_ids))})", tg_ids)] if tg_ids else []
        print(f"Тест: уведомление {len(admins)} админам, дни не начисляются")
        notify(bot_token(), admins, mark=False)
        return
    if NOTIFY:
        print(f"Досылаю уведомления: {len(unnotified)}")
        ok = notify(bot_token(), unnotified)
        print(f"Telegram доставлено: {ok} из {len(unnotified)}")
        return
    if not APPLY:
        print("Это проверка, ничего не изменено. Посмотреть уведомление на себе: --test. Начислить: --apply")
        return

    token = bot_token()
    from bot.services.rewards import grant_days_to_first_active_key
    ok = fail = tg_ok = 0
    for user_id, _ in users:
        with get_db() as conn:
            row = conn.execute("SELECT note FROM mognu_gifts WHERE campaign = ? AND user_id = ?",
                               (CAMPAIGN, user_id)).fetchone()
            if row:
                continue
            # сначала запись «в работе»: если скрипт упадёт посреди начисления, повтор не даст дважды
            conn.execute("INSERT INTO mognu_gifts (campaign, user_id, days, note) VALUES (?, ?, ?, 'pending')",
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
            tg_ok += notify(token, [user_id])
        else:
            fail += 1
            print(f"  user {user_id}: {note}")
    print(f"Готово: начислено {ok}, не получилось {fail}. Telegram доставлено: {tg_ok} из {ok}.")
    if fail:
        print("Этим людям повтор ничего не начислит (они уже в mognu_gifts) — пришлите вывод, разберём.")


asyncio.run(main())
