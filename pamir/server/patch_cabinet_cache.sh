#!/bin/bash
# Кабинет открывается быстрее: сжатие и кэш статики на обоих адресах — yacdn.pamirlink.ru (CDN Яндекса) и mognu.app.
#
# Было: весь сайт отдавался с «no-store» и без сжатия — телефон при каждом открытии мини-приложения заново качал
# ~650 КБ скриптов и стилей (cabinet-newyear.js, cabinet.js, cabinet.css…).
# Стало:
#   • файлы с версией в адресе (?v=…, её ставит tools/stamp.py) телефон держит у себя год и не спрашивает снова —
#     новая версия = новый адрес, так что старое не застревает;
#   • файлы без версии (картинки, шрифты) — «спроси, не изменился ли» (ответ 304 без тела);
#   • «private»: кэширует только телефон, CDN Яндекса не хранит — как бы ни был настроен ресурс CDN;
#   • HTML-страницы по-прежнему всегда свежие (no-store), но сжимаются, как и скрипты со стилями.
# API, VPN-путь /api/sync/ и /download/ не трогаются.
#
#     bash patch_cabinet_cache.sh          применить (копии рядом: /root/nginx-cache-<время>.tgz); при ошибке всё вернётся
#     bash patch_cabinet_cache.sh --undo   вернуть как было (из последней копии)
set -euo pipefail
WEB=/var/www/mognu/frontend
MAP=/etc/nginx/sites-enabled/00-mognu-cache.conf
MARK="Mognu static cache (patch_cabinet_cache.sh)"
FILES=()
for f in /etc/nginx/sites-enabled/yacdn.pamirlink.ru /etc/nginx/sites-available/mognu.app; do
  [ -L "$f" ] && f=$(readlink -f "$f")
  [ -f "$f" ] && FILES+=("$f")
done

if [ "${1:-}" = "--undo" ]; then
  BK=$(ls -t /root/nginx-cache-*.tgz 2>/dev/null | head -1 || true)
  [ -n "$BK" ] || { echo "Нет копии /root/nginx-cache-*.tgz"; exit 1; }
  rm -f "$MAP"; tar -xzf "$BK" -C /
  nginx -t && systemctl reload nginx && echo "Вернул из $BK"
  exit 0
fi
[ ${#FILES[@]} -gt 0 ] || { echo "Не нашёл файлы сайтов кабинета — ничего не меняю."; exit 1; }
TODO=0
for f in "${FILES[@]}"; do grep -q "$MARK" "$f" || TODO=1; done
[ -f "$MAP" ] || TODO=1
if [ $TODO = 0 ]; then echo "Уже настроено — ничего не меняю (копию для отката не трогаю)."; exit 0; fi

BK=/root/nginx-cache-$(date +%Y%m%d-%H%M%S).tgz
tar -czf "$BK" -C / etc/nginx
echo "Копия настроек nginx: $BK"
restore() { echo "!! Ошибка — возвращаю как было"; rm -f "$MAP"; tar -xzf "$BK" -C /; nginx -t && systemctl reload nginx || true; exit 1; }

# сколько телефон держит файл: с ?v= — год без вопросов, без версии — каждый раз спрашивает (304)
cat > "$MAP" <<'EOF'
# Mognu static cache (patch_cabinet_cache.sh): with ?v= the phone keeps the file a year, without — revalidates
map $arg_v $mognu_asset_cache {
    ""      "private, no-cache";
    default "private, max-age=31536000, immutable";
}
EOF

for f in "${FILES[@]}"; do
  if grep -q "$MARK" "$f"; then echo "   $f — уже настроено"; continue; fi
  python3 - "$f" "$WEB" "$MARK" <<'PY' || restore
import re, sys
path, web, mark = sys.argv[1:4]
src = open(path, encoding='utf-8').read()
# блок кабинета: «location / {» с root на файлы кабинета (в mognu.app их два сервера — правим каждый)
pat = re.compile(r"\n(    location / \{\n        root " + re.escape(web) + r";\n)")
if not pat.search(src):
    sys.exit(f"{path}: не нашёл «location /» с root {web} — файл менялся, пришли его Claude.")
gz = ("        gzip on;\n        gzip_vary on;\n        gzip_comp_level 5;\n        gzip_min_length 1024;\n"
      "        gzip_types text/css application/javascript application/json image/svg+xml text/plain;\n")
static = ("\n    # " + mark + "\n"
          "    location ~* ^/(assets/|admin/js/|admin/css/|app\\.js$) {\n"
          "        root " + web + ";\n        try_files $uri =404;\n" + gz +
          "        add_header Cache-Control $mognu_asset_cache always;\n"
          "        add_header X-Robots-Tag \"noindex, nofollow\" always;\n    }\n")
out = pat.sub(lambda m: static + "\n" + m.group(1) + gz, src)
open(path, 'w', encoding='utf-8').write(out)
print(f"   {path} — добавлено")
PY
done
nginx -t || restore
systemctl reload nginx

echo "== проверка (в обход CDN)"
for host in yacdn.pamirlink.ru mognu.app; do
  for p in "/assets/cabinet.js?v=check" "/assets/logo.webp" "/index.html"; do
    h=$(curl -sk --noproxy '*' --max-time 10 --resolve $host:443:127.0.0.1 -H "Accept-Encoding: gzip" -o /dev/null -D - "https://$host$p" || true)
    code=$(echo "$h" | head -1 | awk '{print $2}')
    cc=$(echo "$h" | grep -i "^cache-control" | head -1 | cut -d: -f2- | tr -d '\r')
    ce=$(echo "$h" | grep -i "^content-encoding" | head -1 | cut -d: -f2- | tr -d '\r')
    echo "   $host$p → ${code:-?} |${cc} |${ce:- без сжатия}"
  done
done
echo "Готово. Откат: bash $0 --undo"
