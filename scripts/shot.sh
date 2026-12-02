#!/data/data/com.termux/files/usr/bin/bash
# 抓一帧离屏虚拟屏画面并存成证据图
# 用法: shot.sh <label>
H=/data/data/com.termux/files/home
RISH=$H/rish
LABEL=${1:-shot}
DIR=$H/shots/evidence
mkdir -p "$DIR"
OUT="$DIR/${LABEL}_$(date +%Y%m%d_%H%M%S).jpg"
"$RISH" -c "rm -f /data/local/tmp/vd_shot.jpg; touch /data/local/tmp/vd_capture.req" >/dev/null 2>&1
n=0
while [ $n -lt 20 ]; do
  sleep 1
  [ -s /data/local/tmp/vd_shot.jpg ] && break
  n=$((n+1))
done
if [ -s /data/local/tmp/vd_shot.jpg ] && cp /data/local/tmp/vd_shot.jpg "$OUT" 2>/dev/null; then
  echo "$OUT ($(stat -c%s "$OUT" 2>/dev/null) bytes)"
else
  echo "FAILED: no frame"
  exit 1
fi