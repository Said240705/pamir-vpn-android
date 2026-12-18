#!/usr/bin/env python3
"""«Снежинки Могну»: адреса лавки и игры «Сугроб» в боте и на сайте (логика — bot/services/mognu_season.py).

Нужен уже применённый patch_mognu_newyear.py (адреса календаря). Добавляет:
  • бот, bot/services/mini_app_api.py: POST /mini-app-api/mognu/shop/buy {telegram_id, item}
    и POST /mini-app-api/mognu/game/score {telegram_id, score};
  • сайт, routers/topup_router.py: POST /api/topup/mognu/shop/buy {item} и /api/topup/mognu/game/score {score}
    пересылают боту Telegram ID вошедшего человека.
Баланс, лавка и таблицы приходят в уже существующем GET …/mognu/advent.

    python3 patch_mognu_snow.py          показать, что изменится (ничего не меняет)
    python3 patch_mognu_snow.py --apply  применить (копии рядом, .bak-snow); при ошибке всё вернётся
    python3 patch_mognu_snow.py --undo   вернуть файлы из копий
Потом: systemctl restart yadreno-vpn pamir-backend
"""
import os
import py_compile
import shutil
import sys

ROOT = os.environ.get('MOGNU_ROOT', '')
API = ROOT + '/root/YadrenoVPN/bot/services/mini_app_api.py'
SITE = ROOT + '/root/pamir-vpn-miniapp/backend/routers/topup_router.py'
BAK = '.bak-snow'
MARK = '# Mognu: snowflakes'

API_ROUTE_ANCHOR = "    app.router.add_post('/mini-app-api/mognu/wrapped/gift', _mognu_gift_handler)"
API_ROUTES = (
    "    app.router.add_post('/mini-app-api/mognu/shop/buy', _mognu_shop_handler)  " + MARK + "\n"
    "    app.router.add_post('/mini-app-api/mognu/game/score', _mognu_game_handler)\n"
)
API_FUNC_ANCHOR = 'async def _tariffs_handler(request: web.Request) -> web.Response:\n'
API_FUNCS = '''async def _mognu_snow_payload(request):
    """''' + MARK + ''' — checks the secret and reads {telegram_id, ...}; (payload, None) or (None, error response)."""
    if not _check_secret(request):
        return None, web.json_response({'ok': False, 'reason': 'forbidden'}, status=403)
    try:
        payload = await request.json()
    except Exception:
        return None, web.json_response({'ok': False, 'reason': 'invalid_json'}, status=400)
    telegram_id = payload.get('telegram_id')
    if not isinstance(telegram_id, int) or telegram_id == 0:
        return None, web.json_response({'ok': False, 'reason': 'telegram_id_required'}, status=400)
    return payload, None


async def _mognu_shop_handler(request: web.Request) -> web.Response:
    payload, error = await _mognu_snow_payload(request)
    if error:
        return error
    try:
        from bot.services.mognu_season import shop_buy
        result = await shop_buy(payload['telegram_id'], str(payload.get('item') or ''))
        return web.json_response(result, status=200 if result.get('ok') else 400)
    except Exception as exc:
        logger.exception('Mognu shop error: %s', exc)
        return web.json_response({'ok': False, 'reason': 'internal_error'}, status=500)


async def _mognu_game_handler(request: web.Request) -> web.Response:
    payload, error = await _mognu_snow_payload(request)
    if error:
        return error
    try:
        from bot.services.mognu_season import game_score
        result = await game_score(payload['telegram_id'], payload.get('score'))
        return web.json_response(result, status=200 if result.get('ok') else 400)
    except Exception as exc:
        logger.exception('Mognu game error: %s', exc)
        return web.json_response({'ok': False, 'reason': 'internal_error'}, status=500)


'''

SITE_ANCHOR = '@router.get("/notifications")\n'
SITE_ROUTES = '''async def _mognu_snow_bot(path: str, payload: dict) -> dict:
    """''' + MARK + ''' — POST to the bot's /mini-app-api/mognu/* with extra fields."""
    url = os.getenv("BOT_MINI_APP_BASE_URL", "http://127.0.0.1:8088/mini-app-api") + path
    async with aiohttp.ClientSession() as session:
        try:
            async with session.post(url, json=payload, headers={"X-Pamir-MiniApp-Secret": MINI_APP_API_SECRET},
                                    timeout=aiohttp.ClientTimeout(total=40)) as resp:
                return await resp.json()
        except Exception:
            return {"ok": False, "reason": "bot_unreachable"}


@router.post("/mognu/shop/buy")
async def mognu_shop_buy(request: Request, user=Depends(auth.current_user)):
    telegram_id = user.get("telegram_id")
    if not telegram_id:
        raise HTTPException(400, "У пользователя нет привязанного Telegram ID")
    enforce_rate_limit(request, "mognu_shop_buy", max_requests=20, window_seconds=60)
    try:
        body = await request.json()
    except Exception:
        body = {}
    item = str((body or {}).get("item") or "")[:32]
    data = await _mognu_snow_bot("/mognu/shop/buy", {"telegram_id": int(telegram_id), "item": item})
    return data if data.get("ok") else {"ok": False, "reason": data.get("reason") or "failed",
                                        "balance": data.get("balance")}


@router.post("/mognu/game/score")
async def mognu_game_score(request: Request, user=Depends(auth.current_user)):
    telegram_id = user.get("telegram_id")
    if not telegram_id:
        raise HTTPException(400, "У пользователя нет привязанного Telegram ID")
    enforce_rate_limit(request, "mognu_game_score", max_requests=30, window_seconds=60)
    try:
        body = await request.json()
    except Exception:
        body = {}
    try:
        score = int((body or {}).get("score") or 0)
    except (TypeError, ValueError):
        score = 0
    data = await _mognu_snow_bot("/mognu/game/score", {"telegram_id": int(telegram_id), "score": score})
    return data if data.get("ok") else {"ok": False, "reason": data.get("reason") or "failed"}


'''


def edits():
    out = []
    api = open(API, encoding='utf-8').read()
    if MARK not in api:
        line_start = api.find(API_ROUTE_ANCHOR)
        if line_start < 0 or api.count(API_ROUTE_ANCHOR) != 1:
            sys.exit('Бот: не нашёл адрес подарка итогов года — сначала patch_mognu_newyear.py, или пришли файл Claude.')
        line_end = api.index('\n', line_start) + 1
        if api.count(API_FUNC_ANCHOR) != 1 or '_check_secret' not in api:
            sys.exit('Бот (mini_app_api.py): не нашёл место для обработчиков — пришли файл Claude.')
        new = api[:line_end] + API_ROUTES + api[line_end:]
        new = new.replace(API_FUNC_ANCHOR, API_FUNCS + API_FUNC_ANCHOR)
        out.append((API, api, new))
    site = open(SITE, encoding='utf-8').read()
    if MARK not in site:
        if site.count(SITE_ANCHOR) != 1:
            sys.exit('Сайт (topup_router.py): не нашёл место для адресов — пришли файл Claude.')
        for need in ('_mognu_bot(', 'enforce_rate_limit', 'aiohttp', 'MINI_APP_API_SECRET'):
            if need not in site:
                sys.exit(f'Сайт (topup_router.py): нет «{need}» — сначала patch_mognu_newyear.py, или пришли файл Claude.')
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
