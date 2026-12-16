#!/usr/bin/env python3
"""Бэкенд кабинета: запросы с данными через CDN Яндекса, который пропускает только GET/HEAD/OPTIONS.

Кабинет (app.js, Api.request), получив от CDN 405/413/501 на POST/PUT/PATCH/DELETE, повторяет запрос как GET
с заголовками X-Mognu-Method (настоящий метод) и X-Mognu-Body (тело JSON в base64url). Здесь, в main.py бэкенда,
добавляется ASGI-прослойка: такой GET превращается обратно в исходный запрос с телом — роутеры ничего не замечают.
Обычные запросы не меняются. Чужой сайт так не сделает: свои заголовки браузер без разрешения CORS не отправит.

Копия перед изменением: main.py.bak-cdntunnel. Повторный запуск ничего не меняет.
    python3 /root/patch_cdn_tunnel.py                    применить к /root/pamir-vpn-miniapp/backend/main.py
    python3 /root/patch_cdn_tunnel.py <путь к main.py>   к другому файлу
Потом: systemctl restart pamir-backend
"""
import py_compile
import re
import shutil
import sys
from pathlib import Path

PATH = Path(sys.argv[1] if len(sys.argv) > 1 else "/root/pamir-vpn-miniapp/backend/main.py")
src = PATH.read_text(encoding="utf-8")
MARK = "# Mognu: CDN tunnel"
if MARK in src:
    sys.exit("Правка уже применена — ничего не меняю.")
if not re.search(r"^app\s*=\s*FastAPI\(", src, re.M):
    sys.exit("Не нашёл «app = FastAPI(» в main.py — ничего не меняю.")

BLOCK = f'''
{MARK}: GET с X-Mognu-Method/X-Mognu-Body от кабинета через CDN без POST → исходный запрос (patch_cdn_tunnel.py)
import base64 as _mognu_b64


class _MognuCdnTunnel:
    _METHODS = {{b"POST", b"PUT", b"PATCH", b"DELETE"}}

    def __init__(self, app):  # Starlette передаёт его по имени app
        self.inner = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and scope.get("method") == "GET":
            hdrs = dict(scope.get("headers") or [])
            method = (hdrs.get(b"x-mognu-method") or b"").upper()
            if method in self._METHODS:
                raw = hdrs.get(b"x-mognu-body") or b""
                try:
                    body = _mognu_b64.urlsafe_b64decode(raw + b"=" * (-len(raw) % 4)) if raw else b""
                except Exception:
                    body = b""
                headers = [(k, v) for k, v in scope["headers"]
                           if k not in (b"x-mognu-method", b"x-mognu-body", b"content-length", b"content-type")]
                headers.append((b"content-length", str(len(body)).encode()))
                if body:
                    headers.append((b"content-type", b"application/json"))
                scope = dict(scope, method=method.decode(), headers=headers)
                done = False

                async def receive_body():
                    nonlocal done
                    if not done:
                        done = True
                        return {{"type": "http.request", "body": body, "more_body": False}}
                    return await receive()

                return await self.inner(scope, receive_body, send)
        return await self.inner(scope, receive, send)


app.add_middleware(_MognuCdnTunnel)
'''

m = re.search(r"^if __name__ == [\"']__main__[\"']:", src, re.M)
out = src[:m.start()] + BLOCK.lstrip("\n") + "\n\n" + src[m.start():] if m else src.rstrip("\n") + "\n\n" + BLOCK
tmp = PATH.with_suffix(".py.new")
tmp.write_text(out, encoding="utf-8")
try:
    py_compile.compile(str(tmp), cfile="/tmp/main_check.pyc", doraise=True)
except py_compile.PyCompileError as error:
    tmp.unlink()
    sys.exit(f"Ошибка в новом файле — ничего не меняю: {error}")
shutil.copy2(PATH, str(PATH) + ".bak-cdntunnel")
shutil.move(str(tmp), PATH)
print(f"Готово. Копия: {PATH}.bak-cdntunnel. Перезапусти: systemctl restart pamir-backend")
