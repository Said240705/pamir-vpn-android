#!/bin/bash
# Google Play foreground-service video: open Mognu, tap Connect, show the VPN notification, disconnect.
# The subscription is imported BEFORE recording starts, so no link or key is ever on screen. Output: shots/fgs-demo.mp4
P=ru.pamirlink.vpn
mkdir -p shots; R=shots/report.txt; : > $R
log(){ echo "$*" | tee -a $R; }
dumpui(){ adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1; adb pull /sdcard/ui.xml /tmp/ui.xml >/dev/null 2>&1; }
tap_text(){ dumpui; XY=$(python3 - "$1" <<'PY'
import re,sys
s=open('/tmp/ui.xml',encoding='utf-8',errors='ignore').read()
for m in re.finditer(r'<node[^>]*>',s):
    n=m.group(0); t=re.search(r' text="([^"]*)"',n); d=re.search(r'content-desc="([^"]*)"',n)
    v=(t.group(1) if t else '')+' '+(d.group(1) if d else '')
    if re.search(sys.argv[1],v.strip()):
        b=re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"',n)
        if b:
            x1,y1,x2,y2=map(int,b.groups()); print((x1+x2)//2,(y1+y2)//2); break
PY
); if [ -n "$XY" ]; then log "тап [$1] -> $XY"; adb shell input tap $XY; else log "не нашёл: [$1]"; fi; }
vpn_state(){ log "VPN: $(adb shell dumpsys connectivity | grep -c 'VPN CONNECTED\|type: VPN\[')"; }

log "== подготовка (до записи)"
adb install -r -g app.apk | tail -1 | tee -a $R
adb shell cmd locale set-app-locales $P --locales ru-RU >/dev/null 2>&1
adb shell appops set $P ACTIVATE_VPN allow
adb shell pm grant $P android.permission.POST_NOTIFICATIONS >/dev/null 2>&1
ENC=$(python3 -c "import urllib.parse,os;print(urllib.parse.quote(os.environ.get('SUB_URL',''),safe=''))")
adb shell "am start -W -a android.intent.action.VIEW -d 'pamirvpn://install-sub?url=$ENC'" >/dev/null 2>&1
sleep 15
adb shell am force-stop $P; sleep 1
adb shell input keyevent KEYCODE_HOME; sleep 2

log "== запись"
adb shell "screenrecord --bit-rate 6000000 --time-limit 80 /sdcard/fgs.mp4" &
REC=$!
sleep 2
adb shell monkey -p $P -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1; sleep 8
tap_text '^Не подключено$|Нажми'; sleep 14; vpn_state
adb shell cmd statusbar expand-notifications; sleep 6
adb shell cmd statusbar collapse; sleep 3
tap_text '^Подключено$|могнул'; sleep 6; vpn_state
adb shell cmd statusbar expand-notifications; sleep 4
adb shell cmd statusbar collapse; sleep 3
adb shell pkill -INT screenrecord; sleep 3; wait $REC 2>/dev/null
adb pull /sdcard/fgs.mp4 shots/fgs-demo.mp4 && ls -la shots/fgs-demo.mp4 | tee -a $R
