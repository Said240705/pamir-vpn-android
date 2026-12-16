#!/bin/bash
# Диагностика сбоев «ЮKassa» и «Нода Германия» с основного сервера: каждые 5 с одна строка в /root/netprobe2.log.
# Показывает, на каком шаге рвётся: DNS (dns), подключение (con), TLS (tls) или ответ (all), плюс контроль 1.1.1.1,
# нагрузку и свободную память — видно, сеть это или сам сервер. Сам останавливается через 24 ч.
# Запуск: nohup bash /root/netprobe2.sh >/dev/null 2>&1 &     Остановить: pkill -f netprobe2.sh
LOG=/root/netprobe2.log
END=$(( $(date +%s) + 86400 ))
W='%{http_code} dns=%{time_namelookup} con=%{time_connect} tls=%{time_appconnect} all=%{time_total}'
while [ "$(date +%s)" -lt "$END" ]; do
  t=$(TZ=Europe/Moscow date '+%d.%m %H:%M:%S')
  y=$(curl -s -o /dev/null -m 10 -w "$W" https://api.yookassa.ru/v3/payments)
  g=$(curl -sk -o /dev/null -m 10 -w '%{time_connect}' https://78.17.103.44)
  c=$(curl -s -o /dev/null -m 10 -w '%{time_connect}' https://1.1.1.1)
  la=$(cut -d' ' -f1 /proc/loadavg)
  mem=$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo)
  echo "$t ykassa=[$y] de=$g cf=$c load=$la memMB=$mem" >> "$LOG"
  sleep 5
done
