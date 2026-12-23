#!/usr/bin/env python3
"""Привязка Telegram к аккаунту, созданному по почте.

Человек в кабинете (вошёл по почте) жмёт «Привязать Telegram» → бэкенд выдаёт одноразовую ссылку
t.me/pamirlink_bot?start=tglink_<токен> (10 минут) → бот записывает Telegram ID в этот аккаунт → кабинет,
опрашивая бэкенд, получает новый вход уже с Telegram. Дальше в аккаунт можно входить и по почте, и через Telegram,
и становится доступно то, что требует Telegram (новогодний сезон, уведомления в боте).

Если у этого Telegram уже есть свой аккаунт в боте:
  • без почты, без оплат и без денег на балансе (пустой, в т.ч. только пробный) — Telegram переносится на почтовый
    аккаунт, пустой остаётся без Telegram (его ключи на нём и остаются); флаг «пробный использован» и пригласивший
    переносятся, чтобы пробный период нельзя было взять второй раз;
  • с почтой, оплатами или балансом — привязка не делается, бот предлагает написать в поддержку
    (два аккаунта с деньгами автоматически не сливаются).

Меняет:
  • бэкенд, routers/auth_router.py: POST /auth/telegram/link/start и GET /auth/telegram/link/poll?token=…;
  • бот, handlers/user/start.py: ссылка tglink_… (перед обработчиком weblogin_).
Токены — таблица tg_link_tokens в базе бота.

    python3 patch_tg_link.py          показать, что изменится (ничего не меняет)
    python3 patch_tg_link.py --apply  применить (копии *.bak-tglink); при ошибке всё вернётся
    python3 patch_tg_link.py --undo   вернуть файлы из копий
Потом: systemctl restart yadreno-vpn pamir-backend
"""
import os
import py_compile
import shutil
import sys

ROOT = os.environ.get('MOGNU_ROOT', '')
SITE = ROOT + '/root/pamir-vpn-miniapp/backend/routers/auth_router.py'
BOT = ROOT + '/root/YadrenoVPN/bot/handlers/user/start.py'
BAK = '.bak-tglink'
MARK = '# Mognu: link Telegram'

TABLE = ("CREATE TABLE IF NOT EXISTS tg_link_tokens (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, "
         "status TEXT NOT NULL DEFAULT 'pending', telegram_id INTEGER, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")

SITE_ANCHOR = '@router.post("/telegram", response_model=TokenOut)\n'
SITE_CODE = '''# ''' + MARK[2:] + ''' to an email account (patch_tg_link.py)
_TG_LINK_TABLE = "''' + TABLE + '''"


@router.post("/telegram/link/start")
async def telegram_link_start(request: Request, user=Depends(auth.current_user)):
    """Одноразовая ссылка в бота, чтобы привязать Telegram к аккаунту, в который вошли по почте."""
    enforce_rate_limit(request, "telegram_link_start", max_requests=10, window_seconds=3600)
    if (user.get("telegram_id") or 0) > 0:   # у почтовых аккаунтов здесь отрицательная заглушка
        raise HTTPException(400, "Telegram уже привязан")
    import secrets as _secrets
    token = _secrets.token_hex(16)
    conn = await db.get_db()
    try:
        await conn.execute(_TG_LINK_TABLE)
        await conn.execute("DELETE FROM tg_link_tokens WHERE created_at < datetime('now', '-1 day')")
        await conn.execute("INSERT INTO tg_link_tokens (token, user_id) VALUES (?, ?)", (token, user["id"]))
        await conn.commit()
    finally:
        await conn.close()
    return {"token": token, "deep_link": f"https://t.me/{BOT_USERNAME}?start=tglink_{token}"}


@router.get("/telegram/link/poll")
async def telegram_link_poll(token: str, user=Depends(auth.current_user)):
    """pending — ждём бота; linked — привязано (новый вход с Telegram); conflict / taken — не привязано; expired."""
    conn = await db.get_db()
    try:
        await conn.execute(_TG_LINK_TABLE)
        cur = await conn.execute(
            "SELECT status, telegram_id, created_at > datetime('now', '-10 minutes') FROM tg_link_tokens "
            "WHERE token = ? AND user_id = ?", (token, user["id"]))
        row = await cur.fetchone()
    finally:
        await conn.close()
    if not row:
        return {"status": "expired"}
    status, telegram_id, fresh = row[0], row[1], row[2]
    if status == "linked" and telegram_id:
        return {"status": "linked", "access_token": auth.issue_app_token(user["id"], int(telegram_id))}
    if status == "pending" and not fresh:
        return {"status": "expired"}
    return {"status": status}


'''

BOT_ANCHOR = "    if args and args.startswith(('weblogin_', 'applogin_')):  # android-app login\n"
BOT_BRANCH = '''    if args and args.startswith('tglink_'):  ''' + MARK + ''' to an email account
        await message.answer(_mognu_tg_link(args[len('tglink_'):], message.from_user))
        return
'''
BOT_FUNC = '''

def _mognu_tg_link(token, tg_user):
    """''' + MARK + ''' to an email account (patch_tg_link.py): returns the reply text."""
    from database.connection import get_db
    tid = int(tg_user.id)
    fail = ("⚠️ Ссылка для привязки устарела или уже использована.\\n\\n"
            "Открой кабинет и нажми «Привязать Telegram» ещё раз.")
    try:
        with get_db() as conn:
            conn.execute("''' + TABLE + '''")
            row = conn.execute("SELECT user_id, status FROM tg_link_tokens WHERE token = ? "
                               "AND created_at > datetime('now', '-10 minutes')", (token,)).fetchone()
            if not row or row[1] != 'pending':
                return fail
            uid = int(row[0])
            target = conn.execute("SELECT id, telegram_id, email FROM users WHERE id = ?", (uid,)).fetchone()
            if not target:
                return fail
            email = target[2] or ''
            name, _, domain = email.partition('@')
            masked = (name[:2] + '•••@' + domain) if domain else 'по почте'

            def done(status):
                conn.execute("UPDATE tg_link_tokens SET status = ?, telegram_id = ? WHERE token = ?", (status, tid, token))
                conn.commit()

            if target[1] and int(target[1]) > 0:   # email accounts keep a negative placeholder id
                if int(target[1]) == tid:
                    done('linked')
                    return f"✅ Этот Telegram уже привязан к аккаунту {masked}. Вернись в кабинет."
                done('taken')
                return ("⚠️ К этому аккаунту уже привязан другой Telegram.\\n\\n"
                        "Если нужно его сменить — напиши в поддержку, поможем.")
            own = conn.execute("SELECT id, email, personal_balance, used_trial, referred_by, username, first_name, last_name "
                               "FROM users WHERE telegram_id = ? AND id != ?", (tid, uid)).fetchone()
            if own:
                oid = int(own[0])
                paid = conn.execute("SELECT 1 FROM payments WHERE user_id = ? AND status = 'paid' LIMIT 1", (oid,)).fetchone()
                if own[1] or (own[2] or 0) > 0 or paid:
                    done('conflict')
                    return ("⚠️ Этот Telegram уже связан с другим аккаунтом Mognu — на нём есть оплаты, баланс или почта.\\n\\n"
                            "Объединить два таких аккаунта автоматически нельзя, чтобы ничего не потерялось. "
                            "Напиши в поддержку — поможем перенести.")
                # пустой аккаунт этого Telegram: Telegram переходит на почтовый, пробный и пригласивший — тоже
                conn.execute("UPDATE users SET telegram_id = NULL WHERE id = ?", (oid,))
                conn.execute("UPDATE users SET used_trial = MAX(COALESCE(used_trial, 0), ?), "
                             "referred_by = COALESCE(referred_by, NULLIF(?, id)), username = COALESCE(username, ?), "
                             "first_name = COALESCE(first_name, ?), last_name = COALESCE(last_name, ?) WHERE id = ?",
                             (int(own[3] or 0), own[4], own[5], own[6], own[7], uid))
            conn.execute("UPDATE users SET telegram_id = ?, username = COALESCE(username, ?), "
                         "first_name = COALESCE(first_name, ?), last_name = COALESCE(last_name, ?) WHERE id = ?",
                         (tid, tg_user.username, tg_user.first_name, tg_user.last_name, uid))
            done('linked')
        return (f"✅ Telegram привязан к аккаунту {masked}!\\n\\n"
                "Вернись в кабинет — он обновится сам. Теперь входить можно и по почте, и через Telegram.")
    except Exception as error:  # noqa: BLE001
        logger.exception('Mognu tg link failed: %s', error)
        return "Не удалось привязать Telegram, попробуй ещё раз чуть позже."
'''


FIXES = [  # первая версия считала отрицательную заглушку почтовых аккаунтов привязанным Telegram
    (SITE, '''    if user.get("telegram_id"):
        raise HTTPException(400, "Telegram уже привязан")''',
     '''    if (user.get("telegram_id") or 0) > 0:   # у почтовых аккаунтов здесь отрицательная заглушка
        raise HTTPException(400, "Telegram уже привязан")'''),
    (BOT, '''            if target[1]:
                if int(target[1]) == tid:''',
     '''            if target[1] and int(target[1]) > 0:   # email accounts keep a negative placeholder id
                if int(target[1]) == tid:'''),
]


def edits():
    out = []
    site = open(SITE, encoding='utf-8').read()
    bot = open(BOT, encoding='utf-8').read()
    if MARK[2:] in site and MARK in bot:   # уже стоит — только исправления первой версии
        for path, src in ((SITE, site), (BOT, bot)):
            new = src
            for fpath, old, fixed in FIXES:
                if fpath == path:
                    new = new.replace(old, fixed)
            if new != src:
                out.append((path, src, new))
        return out
    if MARK[2:] not in site:
        if site.count(SITE_ANCHOR) != 1:
            sys.exit('Бэкенд (auth_router.py): не нашёл вход через Telegram — пришли файл Claude.')
        for need in ('Depends', 'enforce_rate_limit', 'BOT_USERNAME', 'auth.current_user', 'db.get_db()'):
            if need not in site:
                sys.exit(f'Бэкенд (auth_router.py): нет «{need}» — пришли файл Claude.')
        out.append((SITE, site, site.replace(SITE_ANCHOR, SITE_CODE + SITE_ANCHOR)))
    if MARK not in bot:
        if bot.count(BOT_ANCHOR) != 1:
            sys.exit('Бот (start.py): не нашёл обработчик weblogin_ — пришли файл Claude.')
        if 'logger' not in bot:
            sys.exit('Бот (start.py): нет logger — пришли файл Claude.')
        out.append((BOT, bot, bot.replace(BOT_ANCHOR, BOT_BRANCH + BOT_ANCHOR).rstrip('\n') + '\n' + BOT_FUNC))
    return out


def main():
    if '--undo' in sys.argv:
        for path in (SITE, BOT):
            if os.path.exists(path + BAK):
                shutil.copy2(path + BAK, path)
                print(f'вернул {path}')
        return
    todo = edits()
    if not todo:
        print('Уже применено — ничего не меняю.')
        return
    for path, _, _ in todo:
        print(f'изменится: {path}')
    if '--apply' not in sys.argv:
        print('Это проверка. Применить: --apply')
        return
    done = []
    try:
        for path, old, new in todo:
            shutil.copy2(path, path + BAK)
            with open(path, 'w', encoding='utf-8') as f:
                f.write(new)
            done.append((path, old))
            py_compile.compile(path, doraise=True)
    except Exception as error:
        for path, old in done:
            with open(path, 'w', encoding='utf-8') as f:
                f.write(old)
        sys.exit(f'Ошибка, всё вернул как было: {error}')
    print(f'Готово. Копии: *{BAK}. Перезапусти: systemctl restart yadreno-vpn pamir-backend')


if __name__ == '__main__':
    main()
