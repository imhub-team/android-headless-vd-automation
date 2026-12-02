#!/data/data/com.termux/files/usr/bin/bash
H=/data/data/com.termux/files/home
LOG=/data/local/tmp/hlvd.log
"$H/rish" -c "pkill -f com.example.headless.HeadlessVD" >/dev/null 2>&1
sleep 1
# 关键：/data/local/tmp 里的控制文件属主是 shell，Termux 直接 rm 会失败，必须用 rish 删
"$H/rish" -c "rm -f /data/local/tmp/vd_stop.req /data/local/tmp/vd_capture.req /data/local/tmp/vd_shot.jpg" >/dev/null 2>&1
setsid nohup "$H/rish" -c "CLASSPATH=/data/local/tmp/headless.dex app_process /system/bin com.example.headless.HeadlessVD" > "$LOG" 2>&1 < /dev/null &
sleep 4
"$H/rish" -c "pidof app_process" >/dev/null 2>&1
echo "log:"; tail -2 "$LOG" 2>/dev/null