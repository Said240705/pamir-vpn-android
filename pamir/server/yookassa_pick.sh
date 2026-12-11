#!/bin/bash
# ЮKassa с основного сервера: из двух адресов api.yookassa.ru то один, то другой перестаёт отвечать (декабрь 2026).
# Раз в минуту (cron): закреплённый в /etc/hosts адрес отвечает — ничего не делаем; нет — переключаемся на первый
# отвечающий и пишем в /root/yookassa_pick.log. Не отвечает ни один — ничего не меняем (сообщит мониторинг).
# Установка: cp yookassa_pick.sh /root/ && echo '* * * * * root bash /root/yookassa_pick.sh' > /etc/cron.d/mognu-yookassa-pick
# Убрать:    rm /etc/cron.d/mognu-yookassa-pick   (строку api.yookassa.ru из /etc/hosts — по желанию)
HOST=api.yookassa.ru
HOSTS=/etc/hosts
LOG=/root/yookassa_pick.log
CANDIDATES="109.235.165.99 185.71.78.133"
if command -v dig >/dev/null; then
  fresh=$(dig +short +time=3 +tries=1 A "$HOST" @1.1.1.1 | grep -E '^[0-9.]+$' | tr '\n' ' ')
  [ -n "$fresh" ] && CANDIDATES="$fresh"
fi

ok() {  # 2 попытки: ЮKassa без ключа отвечает 401 — значит, жива
  for _ in 1 2; do
    [ "$(curl -s -o /dev/null -m 6 --resolve "$HOST:443:$1" -w '%{http_code}' "https://$HOST/v3/payments")" = 401 ] && return 0
  done
  return 1
}

cur=$(awk -v h="$HOST" '$2==h && $1 !~ /^#/ {print $1; exit}' "$HOSTS")
[ -n "$cur" ] && ok "$cur" && exit 0

for ip in $CANDIDATES; do
  [ "$ip" = "$cur" ] && continue
  if ok "$ip"; then
    tmp=$(mktemp)
    grep -vE "^[0-9.]+[[:space:]]+$HOST([[:space:]]|$)" "$HOSTS" > "$tmp"
    [ -n "$(tail -c1 "$tmp")" ] && echo >> "$tmp"   # без перевода строки запись приклеилась бы к последней
    echo "$ip $HOST" >> "$tmp"
    cat "$tmp" > "$HOSTS" && rm -f "$tmp"
    echo "$(TZ=Europe/Moscow date '+%d.%m %H:%M:%S') ${cur:-нет} не отвечает → $ip" >> "$LOG"
    exit 0
  fi
done
echo "$(TZ=Europe/Moscow date '+%d.%m %H:%M:%S') не отвечает ни один: ${cur:-нет} $CANDIDATES" >> "$LOG"
