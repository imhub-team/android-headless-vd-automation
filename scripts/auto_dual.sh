#!/data/data/com.termux/files/usr/bin/bash
# 双 App 互斥调度 v3：主屏优先 + 防劫持 + 音频跟随
export PATH=/data/data/com.termux/files/usr/bin:$PATH
H=/data/data/com.termux/files/home
RISH=$H/rish
LOG=$H/sched.log
SHOTS=$H/shots
CFG=$H/.feishu_webhook
PKG_A=${PKG_A:-com.ss.android.ugc.aweme}
PKG_B=${PKG_B:-tv.danmaku.bili}   # ← 替换位：默认 B 站（已验证副屏可用，需运行时权限已授予）
TICK=${TICK:-5}
TOTAL=${TOTAL:-240}
SHOT_EVERY=${SHOT_EVERY:-10}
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

act_of() { R "cmd package resolve-activity --brief $1" 2>/dev/null | tail -1; }

main_pkg() {
  if [ -n "$FAKE_MAIN" ]; then echo "$FAKE_MAIN"; return; fi
  R "dumpsys activity activities" > "$H/_a.txt" 2>/dev/null
  awk '
    BEGIN { d = "0" }
    /^Display #[0-9]+/ { d = $2; sub("#", "", d); next }
    /topResumedActivity=/ {
      if (match($0, / u[0-9]+ [^\/]+\//)) {
        s = substr($0, RSTART, RLENGTH)
        sub(/^ u[0-9]+ /, "", s); sub(/\/$/, "", s)
        if (d == "0") { print s; exit }
      }
    }
  ' "$H/_a.txt"
}

set_audio_for_vd() {
  local vd="$1" p
  for p in "$PKG_A" "$PKG_B"; do
    [ -z "$p" ] && continue
    if [ "$p" = "$vd" ]; then
      R "cmd appops set $p PLAY_AUDIO ignore" >/dev/null 2>&1
    else
      R "cmd appops set $p PLAY_AUDIO allow" >/dev/null 2>&1
    fi
  done
}

# 幂等：确保副屏目标 App 的运行时权限已授予（防止权限弹窗顶到主屏）
PERMS_DONE=""
ensure_perms() {
  local pkg="$1" s
  case " $PERMS_DONE " in *" $pkg "*) return 0 ;; esac
  case "$pkg" in
    "$PKG_B")
      for s in POST_NOTIFICATIONS READ_MEDIA_VIDEO READ_MEDIA_IMAGES READ_MEDIA_AUDIO \
               READ_MEDIA_VISUAL_USER_SELECTED READ_EXTERNAL_STORAGE CAMERA RECORD_AUDIO \
               ACCESS_FINE_LOCATION ACCESS_COARSE_LOCATION READ_CALENDAR READ_CONTACTS \
               READ_PHONE_STATE ACTIVITY_RECOGNITION BLUETOOTH_CONNECT; do
        R "pm grant $pkg android.permission.$s" >/dev/null 2>&1 || true
      done
      R "cmd appops set $pkg SYSTEM_ALERT_WINDOW allow" >/dev/null 2>&1 || true
      say "PERMS: $pkg 运行时权限已确保"
      ;;
  esac
  PERMS_DONE="$PERMS_DONE $pkg"
  return 0
}

restore_audio() {
  R "cmd appops set $PKG_A PLAY_AUDIO default" >/dev/null 2>&1
  R "cmd appops set $PKG_B PLAY_AUDIO default" >/dev/null 2>&1
  say "AUDIO-RESTORED"
}

shot() {
  local out="$1" n=0
  R "rm -f /data/local/tmp/vd_shot.jpg" >/dev/null
  R "touch /data/local/tmp/vd_capture.req" >/dev/null
  while [ $n -lt 12 ]; do
    sleep 1
    [ -s /data/local/tmp/vd_shot.jpg ] && break
    n=$((n+1))
  done
  if [ -s /data/local/tmp/vd_shot.jpg ] && cp /data/local/tmp/vd_shot.jpg "$out" 2>/dev/null; then
    say "SHOT: $out ($(stat -c%s "$out" 2>/dev/null) bytes)"
  else
    say "SHOT: FAILED"
  fi
}

swipe_vd() {
  humanize_next "feed" "${1:-0}"
}

send_feishu() {
  local BODY="$1" URL CLEAN JSON RESP
  [ -f "$CFG" ] || { say "feishu: no config"; return; }
  URL=$(head -1 "$CFG" | tr -d '\r')
  case "$URL" in *你的实际*|*YOUR_*|"") say "feishu: placeholder, skipped"; return ;; esac
  CLEAN=$(printf '%s' "$BODY" | tr -d '"\\' | tr '\n' ' ')
  JSON="{\"msg_type\":\"text\",\"content\":{\"text\":\"$CLEAN\"}}"
  RESP=$(curl -s -m 15 -X POST -H 'Content-Type: application/json' -d "$JSON" "$URL" 2>&1)
  say "feishu-resp: $RESP"
}

cleanup() {
  R "touch /data/local/tmp/vd_stop.req" >/dev/null 2>&1
  sleep 2
  R "pkill -f com.example.headless.HeadlessVD" >/dev/null 2>&1
  restore_audio
}
trap cleanup EXIT

say "===== dual scheduler v3 start (A=$PKG_A B=$PKG_B humanize=on total=${TOTAL}s) ====="

if command -v flock >/dev/null 2>&1; then
  exec 2021>"$H/.dual.lock"
  if ! flock -n 2021; then say "SKIP: another scheduler running"; exit 0; fi
fi

HB=$(R "id" 2>&1)
case "$HB" in
  *uid=2000*) say "PULSE: rish OK" ;;
  *) say "PULSE: SHIZUKU_DOWN"; exit 2 ;;
esac

rm -f "$VDLOG" 2>/dev/null
"$H/vd_start.sh" >/dev/null 2>&1
VID=""
i=0
while [ $i -lt 20 ]; do
  VID=$(grep -o 'HEADLESS_VD_READY id=[0-9]*' "$VDLOG" 2>/dev/null | tail -1 | sed 's/.*=//')
  [ -n "$VID" ] && break
  sleep 1; i=$((i+1))
done
[ -z "$VID" ] && { say "ERROR: VD start failed"; exit 3; }
say "VD=Display $VID"
PHYS=$(R "wm size" 2>/dev/null | sed -n 's/.*Physical size: [0-9]*x\([0-9]*\).*/\1/p' | head -1)
[ -n "$PHYS" ] && SCREEN_H="$PHYS"
say "HUMANIZE: on screen_h=$SCREEN_H state=$HUMANIZE_STATE"

ACT_A=$(act_of "$PKG_A"); say "ACT_A=$ACT_A"
ACT_B=$(act_of "$PKG_B"); say "ACT_B=$ACT_B"

UNSUPPORTED=""
VD_APP=""
START=$(date +%s)
switches=0
steps=0

launch_vd() {
  local pkg="$1" act="$2" m2 before
  ensure_perms "$pkg"
  before=$(main_pkg)
  R "am start --display $VID -n $act" >/dev/null 2>&1
  sleep 8
  m2=$(main_pkg)
  if [ "$m2" != "$before" ]; then
    say "HIJACK: $pkg 启动后主屏从 [$before] 变成了 [$m2]，判定未进副屏，标记不支持"
    UNSUPPORTED="$UNSUPPORTED $pkg"
    VD_APP=""
    return 1
  fi
  VD_APP="$pkg"
  set_audio_for_vd "$pkg"
  say "LAUNCHED: $pkg on Display $VID"
  return 0
}

while : ; do
  NOW=$(date +%s)
  [ $((NOW - START)) -ge "$TOTAL" ] && break

  MAIN=$(main_pkg); [ -z "$MAIN" ] && MAIN="unknown"

  # 系统弹窗/系统界面：不作为任务判断依据，暂停 3~5 秒再看
  case "$MAIN" in
    com.android.permissioncontroller|com.android.permissioncontroller.*|\
    com.google.android.permissioncontroller|com.google.android.permissioncontroller.*|\
    com.android.systemui|com.android.systemui.*|com.android.packageinstaller|\
    android|com.android.settings.intelligence|com.hihonor.android.securitypolicy)
      say "SYS-UI: 主屏被系统界面占用（$MAIN），暂停本轮判断，等 4s"
      sleep 4
      continue
      ;;
  esac

  case "$MAIN" in
    "$PKG_A") WANT="$PKG_B" ;;
    "$PKG_B") WANT="$PKG_A" ;;
    *) WANT="$PKG_A" ;;
  esac
  case " $UNSUPPORTED " in
    *" $WANT "*) WANT="" ;;
  esac

  if [ -z "$WANT" ]; then
    if [ "$VD_APP" != "" ]; then
      say "IDLE: 冲突 App 无法上副屏，清空副屏（不动主屏）"
      R "am force-stop $VD_APP" >/dev/null 2>&1
      VD_APP=""
      set_audio_for_vd ""
    fi
    sleep "$TICK"
    continue
  fi

  if [ "$VD_APP" != "$WANT" ]; then
    say "SWITCH: main=$MAIN vd=$VD_APP -> target=$WANT"
    if [ -n "$VD_APP" ] && [ "$VD_APP" != "$MAIN" ]; then
      R "am force-stop $VD_APP" >/dev/null 2>&1
      say "STOPPED-OLD-VD: $VD_APP"
    elif [ "$VD_APP" = "$MAIN" ]; then
      say "SKIP-STOP: $VD_APP 正在主屏使用，不强杀"
    fi
    case "$WANT" in
      "$PKG_A") ACT="$ACT_A" ;;
      "$PKG_B") ACT="$ACT_B" ;;
    esac
    launch_vd "$WANT" "$ACT"
    switches=$((switches+1))
    continue
  fi

  swipe_vd "$VID" || break
  steps=$((steps+1))
  if [ $((steps % SHOT_EVERY)) -eq 0 ]; then
    shot "$SHOTS/vd_$(date +%Y%m%d_%H%M%S).jpg"
  fi
done

MAIN=$(main_pkg)
say "FINAL: main=$MAIN vd=$VD_APP switches=$switches steps=$steps unsupported=[$UNSUPPORTED]"
send_feishu "双App调度战报 | 时间=$(ts) | VD=$VID | 切换=${switches} | 动作=${steps} | 主屏=$MAIN 副屏=$VD_APP | 不支持副屏=[$UNSUPPORTED]"
say "===== dual scheduler v3 end ====="