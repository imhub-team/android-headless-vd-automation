#!/data/data/com.termux/files/usr/bin/bash
# 离屏虚拟屏刷抖音：静音 + 主屏用声避让（检测到占用先让抖音交出焦点）
export PATH=/data/data/com.termux/files/usr/bin:$PATH
H=/data/data/com.termux/files/home
RISH=$H/rish
LOG=$H/task.log
SHOTS=$H/shots
CFG=$H/.feishu_webhook
PKG=com.ss.android.ugc.aweme
ACT=$PKG/.splash.SplashActivity
CYCLES=${1:-33}
# 兼容旧调用：第 2/3 个参数（GAPMIN/GAPMAX）已废弃，节奏由拟人引擎统一控制。
POLL=${POLL:-30}
MAX_WAIT=${MAX_WAIT:-600}
CHECK_EVERY=${CHECK_EVERY:-5}
VDLOG=/data/local/tmp/hlvd.log
FARM_ROOT=${FARM_ROOT:-$H/android-headless-vd-automation}
HUMANIZE_STATE=${HUMANIZE_STATE:-$H/.farm-humanize.json}
HUMANIZE_JSONL=${HUMANIZE_JSONL:-$H/shots/humanize-actions.jsonl}
SCREEN_H=${SCREEN_H:-1610}
HUMANIZE_MAX_WAIT=${HUMANIZE_MAX_WAIT:-120}

mkdir -p "$SHOTS"
ts() { date '+%Y-%m-%d %H:%M:%S'; }
say() { echo "[$(ts)] $*" >> "$LOG"; }
R() { "$RISH" -c "$1" 2>&1; }

# 所有触摸必须走拟人引擎 CLI：先按引擎给的时间等待，再执行引擎给的 input 命令。
humanize_next() {
  local page="${1:-feed}" display="${2:-0}" out rc cmd wait
  if [ ! -f "$FARM_ROOT/farm/cli.py" ]; then
    say "HUMANIZE-ERROR: engine missing at $FARM_ROOT; 拒绝固定节奏触摸"
    return 2
  fi
  out=$(cd "$FARM_ROOT" && PYTHONPATH="$FARM_ROOT" python3 -m farm.cli humanize \
      --next --state "$HUMANIZE_STATE" --jsonl "$HUMANIZE_JSONL" \
      --screen-height "$SCREEN_H" --page "$page" --display "$display" --format shell 2>&1)
  rc=$?
  if [ "$rc" -ne 0 ]; then
    say "HUMANIZE-ERROR: $out"
    return 3
  fi
  case "$out" in
    *"HALT "*) say "RISK-HALT: $out"; return 4 ;;
  esac
  cmd=$(printf '%s\n' "$out" | sed -n 's/^\(SWIPE\|TAP\) //p')
  wait=$(printf '%s\n' "$out" | sed -n 's/^WAIT //p')
  wait=${wait:-10}
  if awk "BEGIN{exit !($wait > $HUMANIZE_MAX_WAIT)}"; then
    say "HUMANIZE: wait ${wait}s 超过上限 -> ${HUMANIZE_MAX_WAIT}s（保持健康检查）"
    wait="$HUMANIZE_MAX_WAIT"
  fi
  say "HUMANIZE: wait=${wait}s cmd=${cmd:-<rest>}"
  sleep "$wait"
  if [ -n "$cmd" ]; then
    R "$cmd" >/dev/null 2>&1 || { say "HUMANIZE-ERROR: input failed"; return 5; }
  fi
  HUMANIZE_WAIT="$wait"
}

audio_state() { bash "$H/main_audio.sh" 2>/dev/null | tail -1; }

send_feishu() {
  BODY="$1"
  [ -f "$CFG" ] || { say "feishu: no config at $CFG"; return; }
  URL=$(head -1 "$CFG" | tr -d '\r')
  SECRET=$(sed -n 2p "$CFG" 2>/dev/null | tr -d '\r')
  case "$URL" in http*) ;; *) say "feishu: invalid url"; return ;; esac
  case "$URL" in *你的实际*|*YOUR_*) say "feishu: placeholder url, skipped"; return ;; esac
  CLEAN=$(printf '%s' "$BODY" | tr -d '"\\' | tr '\n' ' ')
  if [ -n "$SECRET" ] && command -v openssl >/dev/null 2>&1; then
    TSN=$(date +%s)
    SIGN=$(printf '%s\n%s' "$TSN" "$SECRET" | openssl dgst -sha256 -hmac "$SECRET" -binary | base64 | tr -d '\n')
    JSON="{\"timestamp\":\"$TSN\",\"sign\":\"$SIGN\",\"msg_type\":\"text\",\"content\":{\"text\":\"$CLEAN\"}}"
  else
    JSON="{\"msg_type\":\"text\",\"content\":{\"text\":\"$CLEAN\"}}"
  fi
  RESP=$(curl -s -m 15 -X POST -H 'Content-Type: application/json' -d "$JSON" "$URL" 2>&1)
  say "feishu-resp: $RESP"
}

cleanup() {
  R "am force-stop $PKG" >/dev/null 2>&1
  R "touch /data/local/tmp/vd_stop.req" >/dev/null 2>&1
  sleep 2
  R "pkill -f com.example.headless.HeadlessVD" >/dev/null 2>&1
  R "cmd appops set $PKG PLAY_AUDIO default" >/dev/null 2>&1
  R "cmd appops set $PKG TAKE_AUDIO_FOCUS default" >/dev/null 2>&1
  sleep 1
  say "AUDIO-RESTORED: appops 已还原"
}

# 等主屏释放声音；调用前会把抖音停掉（关键：先交还焦点）
wait_audio_free() {
  local waited=0 st
  while : ; do
    st=$(audio_state)
    case "$st" in
      BUSY)
        [ "$waited" -eq 0 ] && say "AUDIO-BUSY: 主屏在用媒体声音，已停止抖音，开始等待（每 ${POLL}s 复查）"
        sleep "$POLL"
        waited=$((waited + POLL))
        if [ "$waited" -ge "$MAX_WAIT" ]; then
          say "AUDIO-TIMEOUT: 等待 ${waited}s 主屏仍占用声音，放弃本轮"
          return 1
        fi
        ;;
      *)
        [ "$waited" -gt 0 ] && say "AUDIO-FREE: 主屏释放声音（等待了 ${waited}s）"
        return 0
        ;;
    esac
  done
}

start_douyin() {
  R "am start --display $1 -n $ACT" >/dev/null 2>&1
  sleep 10
}

say "===== douyin-hvd start (cycles=$CYCLES, humanize=on) ====="

if command -v flock >/dev/null 2>&1; then
  exec 2015>"$H/.douyin.lock"
  if ! flock -n 2015; then
    say "SKIP: previous round still running"
    exit 0
  fi
fi

HB=$(R "id" 2>&1)
case "$HB" in
  *uid=2000*) say "PULSE: rish OK @$(date '+%H:%M:%S')" ;;
  *)
    say "PULSE: SHIZUKU_DOWN -> $(printf '%s' "$HB" | head -1)"
    say "===== douyin-hvd aborted (shizuku down) ====="
    exit 2
    ;;
esac

# 静音（每次确保生效，防止系统重置）
R "cmd appops set $PKG PLAY_AUDIO ignore" >/dev/null 2>&1
R "cmd appops set $PKG TAKE_AUDIO_FOCUS deny" >/dev/null 2>&1
say "AUDIO-MUTED: PLAY_AUDIO=ignore"
trap cleanup EXIT

# 首轮检查：还没拉抖音、没建虚拟屏，先看主屏是否在放声音
if [ "$(audio_state)" = "BUSY" ]; then
  say "PRECHECK: 主屏正在播放音频，本轮先等待"
  wait_audio_free || { say "===== douyin-hvd end (precheck busy) ====="; exit 4; }
else
  say "PRECHECK: 主屏安静，正常开始"
fi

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
if [ -z "$VID" ]; then
  say "ERROR: headless VD start failed"
  tail -3 "$VDLOG" 2>/dev/null >> "$LOG"
  exit 3
fi
say "VD=Display $VID (headless, no overlay)"
PHYS=$(R "wm size" 2>/dev/null | sed -n 's/.*Physical size: [0-9]*x\([0-9]*\).*/\1/p' | head -1)
[ -n "$PHYS" ] && SCREEN_H="$PHYS"
say "HUMANIZE: on screen_h=$SCREEN_H state=$HUMANIZE_STATE"

R "am force-stop $PKG" >/dev/null
sleep 1
start_douyin "$VID"
A=$(R "dumpsys activity activities | grep -A3 'Display #$VID' | tr -s ' ' | tr '\n' ';'")
say "ACTIVITY@D$VID: $A"

shot() {
  OUT="$1"
  R "rm -f /data/local/tmp/vd_shot.jpg" >/dev/null
  R "touch /data/local/tmp/vd_capture.req" >/dev/null
  n=0
  while [ $n -lt 20 ]; do
    sleep 1
    [ -s /data/local/tmp/vd_shot.jpg ] && break
    n=$((n+1))
  done
  if [ -s /data/local/tmp/vd_shot.jpg ] && cp /data/local/tmp/vd_shot.jpg "$OUT" 2>/dev/null; then
    say "SHOT: $OUT ($(stat -c%s "$OUT" 2>/dev/null) bytes)"
    return 0
  fi
  say "SHOT: FAILED"
  return 1
}

shot "$SHOTS/dy_$(date +%Y%m%d_%H%M%S).jpg"

S0=$(date +%s)
i=0
STOPPED_EARLY=0
while [ $i -lt "$CYCLES" ]; do
  if [ "$i" -gt 0 ] && [ $((i % CHECK_EVERY)) -eq 0 ]; then
    if [ "$(audio_state)" = "BUSY" ]; then
      say "AUDIO-BUSY: 先让抖音交出焦点（force-stop）"
      R "am force-stop $PKG" >/dev/null 2>&1
      sleep 2
      if ! wait_audio_free; then
        say "stopped early: 主屏长期占用声音"
        STOPPED_EARLY=1
        break
      fi
      say "AUDIO-FREE: 重新拉起抖音继续"
      start_douyin "$VID"
      shot "$SHOTS/dy_$(date +%Y%m%d_%H%M%S).jpg"
    fi
  fi
  humanize_next "feed" "$VID" || { say "HUMANIZE-HALT: stop loop"; break; }
  i=$((i+1))
  if [ $((i % 15)) -eq 0 ]; then shot "$SHOTS/dy_$(date +%Y%m%d_%H%M%S).jpg"; fi
done
S1=$(date +%s)
DUR=$((S1 - S0))
say "scrolled $i/$CYCLES times in ${DUR}s (randomized, audio-aware)"

W0=$(R "dumpsys window displays | grep -E 'Display: mDisplayId=|mCurrentFocus=' | tr -s ' ' | tr '\n' ';'")
say "WINDOWS: $W0"

if [ "$STOPPED_EARLY" != "1" ]; then shot "$SHOTS/dy_$(date +%Y%m%d_%H%M%S).jpg"; fi
ls -t "$SHOTS"/dy_*.jpg 2>/dev/null | tail -n +49 | xargs -r rm -f

MSG="抖音离屏战报 | 时间=$(ts) | 虚拟屏=Display $VID(headless) | 滑动=$i/$CYCLES 用时 ${DUR}s | 静音=PLAY_AUDIO:ignore | 避让=开启 | 截图目录=$SHOTS"
send_feishu "$MSG"

say "===== douyin-hvd end ====="