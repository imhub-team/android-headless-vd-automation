#!/data/data/com.termux/files/usr/bin/bash
# 启动离屏虚拟屏；成功时在最后一行打印 displayId（供调用方捕获）
VD_HOME="${VD_HOME:-$HOME/vd-auto}"
. "$VD_HOME/lib/common.sh"
load_config

[ -x "$RISH" ] || die "找不到 rish（$RISH），请先完成 Shizuku 配置"
[ -f "$DEX" ] || die "找不到 $DEX，请重新运行 bootstrap.sh"

mkdir -p "$VD_LOGS" 2>/dev/null
LOG="$VD_LOGS/vd_headless.log"   # Termux 无法在 /data/local/tmp 建文件，日志放这里

# 控制文件属主是 shell，Termux 删不掉 —— 必须走 rish
R "pkill -f com.example.headless.HeadlessVD" >/dev/null 2>&1
sleep 1
R "rm -f $VD_TMP/vd_stop.req $VD_TMP/vd_capture.req $VD_TMP/vd_shot.jpg" >/dev/null 2>&1

setsid nohup "$RISH" -c "CLASSPATH=$DEX app_process /system/bin com.example.headless.HeadlessVD --width $VD_WIDTH --height $VD_HEIGHT --dpi $VD_DPI --out $VD_TMP/vd_shot.jpg" \
  > "$LOG" 2>&1 < /dev/null &

vid=""
k=0
while [ $k -lt 20 ]; do
  sleep 1
  vid=$(sed -n 's/.*HEADLESS_VD_READY id=\([0-9][0-9]*\).*/\1/p' "$LOG" 2>/dev/null | tail -1)
  [ -n "$vid" ] && break
  k=$((k + 1))
done

[ -z "$vid" ] && { tail -3 "$LOG" >&2; exit 4; }
echo "$vid"