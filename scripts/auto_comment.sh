#!/data/data/com.termux/files/usr/bin/bash
# 抖音自动评论总控：扫视频 -> OCR 评论数 -> 达标则评论 -> 留证 -> 节流
# 用法: auto_comment.sh [最多扫描条数] [评论数阈值]
export PATH=/data/data/com.termux/files/usr/bin:$PATH
H=/data/data/com.termux/files/home
RISH=$H/rish
LOG=$H/comment.log
SHOTS=$H/shots
PKG=com.ss.android.ugc.aweme
ACT=$PKG/.splash.SplashActivity
VDLOG=/data/local/tmp/hlvd.log
MAX_SCAN=${1:-8}
MIN_COUNT=${2:-300}
TEXT="Claude，GPT，Antigravity，Grok专业人士，解决疑难杂症"

mkdir -p "$SHOTS/evidence"
ts() { date '+%Y-%m-%d %H:%M:%S'; }
say() { echo "[$(ts)] $*" >> "$LOG"; }
R() { "$RISH" -c "$1" 2>&1; }

cleanup() {
  R "am force-stop $PKG" >/dev/null 2>&1
  R "touch /data/local/tmp/vd_stop.req" >/dev/null 2>&1
  sleep 2
  R "pkill -f com.example.headless.HeadlessVD" >/dev/null 2>&1
  R "ime set com.sohu.inputmethod.sogou.honor/.SogouIME" >/dev/null 2>&1
}
trap cleanup EXIT

say "===== auto-comment start (scan<=$MAX_SCAN, threshold=$MIN_COUNT) ====="

if command -v flock >/dev/null 2>&1; then
  exec 2011>"$H/.comment.lock"
  flock -n 2011 || { say "SKIP: another comment round running"; exit 0; }
fi

HB=$(R "id" 2>&1)
case "$HB" in
  *uid=2000*) say "PULSE: rish OK" ;;
  *) say "PULSE: SHIZUKU_DOWN -> $(printf '%s' "$HB" | head -1)"; exit 2 ;;
esac

rm -f "$VDLOG" 2>/dev/null
"$H/vd_start.sh" >/dev/null 2>&1
VID=""
i=0
while [ $i -lt 20 ]; do
  VID=$(grep -o 'HEADLESS_VD_READY id=[0-9]*' "$VDLOG" 2>/dev/null | tail -1 | sed 's/.*=//')
  [ -n "$VID" ] && break
  sleep 1
  i=$((i+1))
done
[ -z "$VID" ] && { say "ERROR: headless VD failed"; exit 3; }
say "VD=Display $VID"

R "am force-stop $PKG" >/dev/null
sleep 1
R "am start --display $VID -n $ACT" >/dev/null
sleep 11

shot() {
  OUT="$1"
  R "rm -f /data/local/tmp/vd_shot.jpg" >/dev/null
  R "touch /data/local/tmp/vd_capture.req" >/dev/null
  n=0
  while [ $n -lt 15 ]; do
    sleep 1
    [ -s /data/local/tmp/vd_shot.jpg ] && break
    n=$((n+1))
  done
  cp /data/local/tmp/vd_shot.jpg "$OUT" 2>/dev/null
  [ -s "$OUT" ]
}

R "ime enable com.android.adbkeyboard/.AdbIME" >/dev/null 2>&1
R "ime set com.android.adbkeyboard/.AdbIME" >/dev/null 2>&1

n=0
posted=0
while [ $n -lt "$MAX_SCAN" ]; do
  n=$((n+1))
  R "input -d $VID tap 660 828" >/dev/null
  sleep 4
  TMP="$SHOTS/_probe.jpg"
  if ! shot "$TMP"; then say "video#$n: shot failed"; break; fi
  CNT=$(bash "$H/ocr_panel.sh" "$TMP" 2>/dev/null | tail -1)
  case "$CNT" in ''|*[!0-9]*) CNT=0 ;; esac
  say "video#$n: comments=$CNT"

  if [ "$CNT" -ge "$MIN_COUNT" ]; then
    KEY="c$CNT"
    G=$(MIN_INTERVAL_SEC=${MIN_INTERVAL_SEC:-1800} MAX_PER_DAY=${MAX_PER_DAY:-5} bash "$H/comment_guard.sh" check "$KEY" 2>&1)
    echo "$G"
    say "guard: $G"
    case "$G" in
      ALLOW*)
        R "input -d $VID tap 360 1234" >/dev/null
        sleep 2
        R "am broadcast -a ADB_INPUT_TEXT --es msg '$TEXT'" >/dev/null 2>&1
        sleep 2
        R "input -d $VID tap 665 1179" >/dev/null
        sleep 4
        EV="$SHOTS/evidence/comment_$(date +%Y%m%d_%H%M%S)_c$CNT.jpg"
        if shot "$EV"; then
          say "POSTED: comments=$CNT evidence=$EV ($(stat -c%s "$EV") bytes)"
          MIN_INTERVAL_SEC=${MIN_INTERVAL_SEC:-1800} MAX_PER_DAY=${MAX_PER_DAY:-5} bash "$H/comment_guard.sh" record "$KEY" "$CNT" >/dev/null 2>&1
          posted=1
        else
          say "POST: comment sent but evidence shot failed"
          posted=1
        fi
        ;;
      *) say "skip: throttled" ;;
    esac
    R "input -d $VID keyevent 4" >/dev/null
    [ "$posted" -eq 1 ] && break
  else
    R "input -d $VID keyevent 4" >/dev/null
    sleep 1
    R "input -d $VID swipe 360 1100 360 300 200" >/dev/null
    sleep 4
  fi
done

say "scanned=$n posted=$posted"
say "===== auto-comment end ====="