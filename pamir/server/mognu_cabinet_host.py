#!/usr/bin/env python3
"""Мини-приложение бота — через CDN Яндекса: https://mognu.app/{tg,index}.html → https://yacdn.pamirlink.ru/….

Зачем: при «белых списках» у мобильных операторов mognu.app закрыт (и с VPN тоже — российские адреса приложение
отправляет напрямую), а CDN Яндекса открыт. На yacdn.pamirlink.ru тот же кабинет, вход, оплата и админка
(setup_cdn_cabinet.sh). Меняется только адрес кабинета (tg.html — вход мини-приложения, index.html) в строках кода
бота и бэкенда — кнопки «Кабинет», web_app-кнопки. Лендинг, страницы установки, письма и ссылки «Веб-версия» остаются на mognu.app.

    python3 mognu_cabinet_host.py           показать замены (файл:строка, было → стало) и прочие упоминания
                                            mognu.app для сведения; ничего не меняет
    python3 mognu_cabinet_host.py apply     применить; копии *.bak-cdnhost, проверка синтаксиса, при ошибке — откат
    python3 mognu_cabinet_host.py rollback  вернуть файлы из *.bak-cdnhost
После apply: systemctl restart yadreno-vpn pamir-backend
Кнопку меню и «главное мини-приложение» (по нему открываются ссылки t.me/pamirlink_bot?startapp=…) меняет
@BotFather — это делается руками, см. сообщение в конце.
"""
import io
import py_compile
import shutil
import sys
import tokenize
from pathlib import Path

ROOTS = [Path('/root/YadrenoVPN/bot'), Path('/root/pamir-vpn-miniapp/backend')]
PAIRS = [('https://mognu.app/tg.html', 'https://yacdn.pamirlink.ru/tg.html'),
         ('https://mognu.app/index.html', 'https://yacdn.pamirlink.ru/index.html')]
BAK = '.bak-cdnhost'


def strings(src: str):
    try:
        return [t for t in tokenize.generate_tokens(io.StringIO(src).readline)
                if t.type == tokenize.STRING or getattr(tokenize, 'FSTRING_MIDDLE', -1) == t.type]
    except (tokenize.TokenError, SyntaxError):
        return []


def swap(text: str) -> str:
    for a, b in PAIRS:
        text = text.replace(a, b)
    return text


def files():
    for root in ROOTS:
        if root.exists():
            for p in sorted(root.rglob('*.py')):
                if '.bak' not in p.name and '__pycache__' not in p.parts:
                    yield p


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else 'show'
    if mode == 'rollback':
        n = 0
        for root in ROOTS:
            for bak in root.rglob('*.py' + BAK):
                shutil.copy2(bak, str(bak)[:-len(BAK)])
                print('вернул', str(bak)[:-len(BAK)])
                n += 1
        print('Готово.' if n else 'Копий нет — возвращать нечего.')
        return
    todo, other = [], []
    for p in files():
        src = p.read_text(encoding='utf-8')
        hits = [t for t in strings(src) if swap(t.string) != t.string]
        if hits:
            todo.append(p)
            for t in hits:
                print(f'{p}:{t.start[0]}\n   было:  {t.string[:140]}\n   стало: {swap(t.string)[:140]}')
        for t in strings(src):
            if 'mognu.app' in t.string and swap(t.string) == t.string:
                other.append(f'{p}:{t.start[0]}  {t.string[:110]}')
    if other:
        print('\nДругие упоминания mognu.app (не меняются, для сведения):')
        print('\n'.join(other[:60]) + ('\n   …' if len(other) > 60 else ''))
    if not todo:
        print('\nЗаменять нечего: адресов кабинета (tg.html, index.html) на mognu.app в коде нет.')
        return
    if mode != 'apply':
        print(f'\nЭто проверка, файлов к замене: {len(todo)}. Применить: python3 {sys.argv[0]} apply')
        return
    for p in todo:
        src = p.read_text(encoding='utf-8')
        shutil.copy2(p, str(p) + BAK)
        p.write_text(swap(src), encoding='utf-8')
        try:
            py_compile.compile(str(p), doraise=True)
        except py_compile.PyCompileError as error:
            shutil.copy2(str(p) + BAK, p)
            sys.exit(f'Ошибка синтаксиса в {p}, файл вернул: {error}')
        print('изменён', p)
    print('\nГотово. Перезапусти: systemctl restart yadreno-vpn pamir-backend')


if __name__ == '__main__':
    main()
