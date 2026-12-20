#!/usr/bin/env python3
"""Лавка Могну: подарочная ссылка «+7 дней другу» (логика — bot/services/mognu_season.py, gift_redeem).

Нужен уже применённый patch_mognu_snow.py. Добавляет:
  • бот, bot/services/mini_app_api.py: POST /mini-app-api/mognu/gift/redeem {telegram_id, code};
  • сайт, routers/topup_router.py: POST /api/topup/mognu/gift/redeem {code} — пересылает боту Telegram ID вошедшего.
Мешок, товар дня, «Месяц Могну» и золотое имя идут через уже существующие …/mognu/shop/buy и …/mognu/advent.

    python3 patch_mognu_lavka.py          показать, что изменится (ничего не меняет)
    python3 patch_mognu_lavka.py --apply  применить (копии рядом, .bak-lavka); при ошибке всё вернётся
    python3 patch_mognu_lavka.py --undo   вернуть файлы из копий
Потом: systemctl restart yadreno-vpn pamir-backend
"""
import os
import py_compile
import shutil
import sys

ROOT = os.environ.get('MOGNU_ROOT', '')
API = ROOT + '/root/YadrenoVPN/bot/services/mini_app_api.py'
SITE = ROOT + '/root/pamir-vpn-miniapp/backend/routers/topup_router.py'
BAK = '.bak-lavka'
MARK = '# Mognu: lavka gift'

API_ROUTE_ANCHOR = "    app.router.add_post('/mini-app-api/mognu/game/score', _mognu_game_handler)\n"
API_ROUTES = "    app.router.add_post('/mini-app-api/mognu/gift/redeem', _mognu_gift_redeem_handler)  " + MARK + "\n"
API_FUNC_ANCHOR = 'async def _tariffs_handler(request: web.Request) -> web.Response:\n'
API_FUNCS = '''async def _mognu_gift_redeem_handler(request: web.Request) -> web.Response:
    """''' + MARK + ''' — a friend opened a «+7 days» gift link."""
    payload, error = await _mognu_snow_payload(request)
    if error:
        return error
    try:
        from bot.services.mognu_season import gift_redeem
        result = await gift_redeem(payload['telegram_id'], str(payload.get('code') or ''))
        return web.json_response(result, status=200 if result.get('ok') else 400)
    except Exception as exc:
        logger.exception('Mognu gift redeem error: %s', exc)
        return web.json_response({'ok': False, 'reason': 'internal_error'}, status=500)


'''

SITE_ANCHOR = '@router.get("/notifications")\n'
SITE_ROUTES = '''@router.post("/mognu/gift/redeem")
async def mognu_gift_redeem(request: Request, user=Depends(auth.current_user)):
    """''' + MARK + '''"""
    telegram_id = user.get("telegram_id")
    if not telegram_id:
        raise HTTPException(400, "У пользователя нет привязанного Telegram ID")
    enforce_rate_limit(request, "mognu_gift_redeem", max_requests=10, window_seconds=60)
    try:
        body = await request.json()
    except Exception:
        body = {}
    code = str((body or {}).get("code") or "")[:32]
    data = await _mognu_snow_bot("/mognu/gift/redeem", {"telegram_id": int(telegram_id), "code": code})
    return data if data.get("ok") else {"ok": False, "reason": data.get("reason") or "failed"}


'''


def edits():
    out = []
    api = open(API, encoding='utf-8').read()
    if MARK not in api:
        if api.count(API_ROUTE_ANCHOR) != 1 or api.count(API_FUNC_ANCHOR) != 1 or '_mognu_snow_payload' not in api:
            sys.exit('Бот (mini_app_api.py): не нашёл адреса лавки — сначала patch_mognu_snow.py, или пришли файл Claude.')
        new = api.replace(API_ROUTE_ANCHOR, API_ROUTE_ANCHOR + API_ROUTES).replace(API_FUNC_ANCHOR, API_FUNCS + API_FUNC_ANCHOR)
        out.append((API, api, new))
    site = open(SITE, encoding='utf-8').read()
    if MARK not in site:
        if site.count(SITE_ANCHOR) != 1 or '_mognu_snow_bot(' not in site:
            sys.exit('Сайт (topup_router.py): не нашёл адреса лавки — сначала patch_mognu_snow.py, или пришли файл Claude.')
        out.append((SITE, site, site.replace(SITE_ANCHOR, SITE_ROUTES + SITE_ANCHOR)))
    return out


def main():
    if '--undo' in sys.argv:
        for path in (API, SITE):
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
