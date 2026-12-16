#!/usr/bin/env python3
"""«Приведи друга» в новогодний сезон: за первую оплату приглашённого обоим +14 дней вместо +7.

Меняет bot/services/billing.py, функцию _pamir_ref_days (её ставит patch_ref_days.py): число дней берётся из
bot/services/mognu_season.ref_days — в окне сезона (настройки расширения mognu_newyear, по умолчанию 20.12–10.01)
REF_DAYS_SEASON, вне его — обычные PAMIR_REF_DAYS. Если mognu_season не загрузится — обычные дни.
Копия перед изменением: billing.py.bak-refseason. Повторный запуск ничего не меняет.
    python3 /root/patch_ref_days_season.py        применить
Откат: cp /root/YadrenoVPN/bot/services/billing.py.bak-refseason /root/YadrenoVPN/bot/services/billing.py
Потом: перезапуск бота.
"""
import py_compile
import shutil
import sys
from pathlib import Path

PATH = Path(sys.argv[1] if len(sys.argv) > 1 else "/root/YadrenoVPN/bot/services/billing.py")
src = PATH.read_text(encoding="utf-8")
if "_pamir_ref_days_now" in src:
    sys.exit("Правка уже применена — ничего не меняю.")

EDITS = [
    ("    referrer_id = get_user_referrer(payer_id)\n    if not referrer_id:\n        return []\n",
     "    referrer_id = get_user_referrer(payer_id)\n    if not referrer_id:\n        return []\n"
     "    _ref_days = _pamir_ref_days_now()\n"),
    ("                PAMIR_REF_DAYS,\n                source='referral_reward',",
     "                _ref_days,\n                source='referral_reward',"),
    ("    reward_days = PAMIR_REF_DAYS if granted.get(referrer_id) else 0",
     "    reward_days = _ref_days if granted.get(referrer_id) else 0"),
    ("PAMIR_REF_DAYS = 7\n",
     "PAMIR_REF_DAYS = 7\n\n\n"
     "def _pamir_ref_days_now() -> int:\n"
     "    \"\"\"Mognu: в новогодний сезон дней больше (mognu_season.ref_days), иначе PAMIR_REF_DAYS.\"\"\"\n"
     "    try:\n"
     "        from bot.services.mognu_season import ref_days\n"
     "        return int(ref_days(PAMIR_REF_DAYS))\n"
     "    except Exception:\n"
     "        return PAMIR_REF_DAYS\n"),
]
for old, _ in EDITS:
    if src.count(old) != 1:
        sys.exit(f"Не нашёл место в billing.py ({old.strip()[:50]!r}) — ничего не меняю.")
for old, new in EDITS:
    src = src.replace(old, new)

tmp = PATH.with_suffix(".py.new")
tmp.write_text(src, encoding="utf-8")
try:
    py_compile.compile(str(tmp), cfile="/tmp/billing_check.pyc", doraise=True)
except py_compile.PyCompileError as error:
    tmp.unlink()
    sys.exit(f"Ошибка в новом файле — ничего не меняю: {error}")
shutil.copy2(PATH, str(PATH) + ".bak-refseason")
shutil.move(str(tmp), PATH)
print(f"Готово. Копия: {PATH}.bak-refseason. Перезапусти бота.")
