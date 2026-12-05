#!/data/data/com.termux/files/usr/bin/bash
# 可扩展任务池调度器：主屏优先 + 动态选品 + 配额/冷却 + 音频跟随
export PATH=/data/data/com.termux/files/usr/bin:$PATH
H=/data/data/com.termux/files/home
RISH=$H/rish
LOG=${LOG:-$H/sched.log}
SHOTS=$H/shots
CFG=$H/.feishu_webhook
VDLOG=/data/local/tmp/hlvd.log
FARM_ROOT=${FARM_ROOT:-$H/android-headless-vd-automation}
HUMANIZE_STATE=${HUMANIZE_STATE:-$H/.farm-humanize.json}
HUMANIZE_JSONL=${HUMANIZE_JSONL:-$H/shots/humanize-actions.jsonl}
SCREEN_H=${SCREEN_H:-1610}
HUMANIZE_MAX_WAIT=${HUMANIZE_MAX_WAIT:-120}

TOTAL=${TOTAL:-240}
SHOT_EVERY=${SHOT_EVERY:-10}
STANDBY=${STANDBY:-8}

# ===== 任务池 =====
# 每行: 包名|优先级(小=高)|单轮步数配额|冷却秒数|权限保障(1/0)
TASK_POOL=(
  "${PKG_A:-com.ss.android.ugc.aweme}|${PRIO_A:-10}|${QUOTA_A:-40}|${COOL_A:-120}|0"
  "${PKG_B:-tv.danmaku.bili}|${PRIO_B:-20}|${QUOTA_B:-30}|${COOL_B:-180}|1"
)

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

main_pkg() {
  if [ -n "$FAKE_MAIN" ]; then echo "$FAKE_MAIN"; return; fi
  R "dumpsys activity activities" > "$H/_a.txt" 2>/dev/null
  awk '
    BEGIN { d = "0" }
    /^Display #[0-9]+/ { d = $2; sub("#", "", d); next }
    /topResumedActivity=/ {
      if (match($0, / u[0-9]+ [^\/]+\//)) {
        s = substr($0, RSTART, RLENGTH); sub(/^ u[0-9]+ /, "", s); sub(/\/$/, "", s)
        if (d == "0") { print s; exit }
      }
    }
  ' "$H/_a.txt"
}

act_of() { R "cmd package resolve-activity --brief $1" 2>/dev/null | tail -1; }

ensure_perms() {
  local pkg="$1" s
  for s in POST_NOTIFICATIONS READ_MEDIA_VIDEO READ_MEDIA_IMAGES READ_MEDIA_AUDIO \
           READ_MEDIA_VISUAL_USER_SELECTED READ_EXTERNAL_STORAGE CAMERA RECORD_AUDIO \
           ACCESS_FINE_LOCATION ACCESS_COARSE_LOCATION READ_CALENDAR READ_CONTACTS \
           READ_PHONE_STATE ACTIVITY_RECOGNITION BLUETOOTH_CONNECT; do
    R "pm grant $pkg android.permission.$s" >/dev/null 2>&1 || true
  done
  R "cmd appops set $pkg SYSTEM_ALERT_WINDOW allow" >/dev/null 2>&1 || true
  say "PERMS: $pkg 运行时权限已确保"
}

audio_follow() {
  local vd="$1" line pkg
  for line in "${TASK_POOL[@]}"; do
    pkg="${line%%|*}"
    if [ "$pkg" = "$vd" ]; then
      R "cmd appops set $pkg PLAY_AUDIO ignore" >/dev/null 2>&1
    else
      R "cmd appops set $pkg PLAY_AUDIO allow" >/dev/null 2>&1
    fi
  done
  say "AUDIO: vd=[$vd] -> ignore; others -> allow"
}

restore_audio() {
  local line
  for line in "${TASK_POOL[@]}"; do
    R "cmd appops set ${line%%|*} PLAY_AUDIO default" >/dev/null 2>&1
  done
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

say "===== task-pool scheduler start (${#TASK_POOL[@]} tasks, humanize=on total=${TOTAL}s) ====="

if command -v flock >/dev/null 2>&1; then
  exec 2023>"$H/.pool.lock"
  if ! flock -n 2023; then say "SKIP: another scheduler running"; exit 0; fi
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

# 解析任务池 + 初始化状态
NP=${#TASK_POOL[@]}
P_PKG=(); P_PRIO=(); P_QUOTA=(); P_COOL=(); P_PERM=()
STEP=(); LAST=(); COOLUNTIL=()
idx=0
while [ $idx -lt $NP ]; do
  IFS='|' read -r pkg prio quota cool perm <<< "${TASK_POOL[$idx]}"
  P_PKG[$idx]="$pkg"; P_PRIO[$idx]="$prio"; P_QUOTA[$idx]="$quota"
  P_COOL[$idx]="$cool"; P_PERM[$idx]="$perm"
  STEP[$idx]=0; LAST[$idx]=0; COOLUNTIL[$idx]=0
  say "TASK[$idx] pkg=$pkg prio=$prio quota=$quota cool=$cool perm=$perm"
  idx=$((idx+1))
done

VD_IDX=-1
START=$(date +%s)
switches=0
steps=0

while : ; do
  NOW=$(date +%s)
  [ $((NOW - START)) -ge "$TOTAL" ] && break

  MAIN=$(main_pkg); [ -z "$MAIN" ] && MAIN="unknown"

  case "$MAIN" in
    com.android.permissioncontroller*|com.google.android.permissioncontroller*|\
    com.android.systemui*|com.android.packageinstaller|android|com.android.settings.intelligence|com.hihonor.android.securitypolicy)
      say "SYS-UI: 主屏被系统界面占用（$MAIN），暂停判断，等 4s"
      sleep 4
      continue
      ;;
  esac

  # ---- 配额内不抢占：当前任务未跑满配额且不在主屏，就继续它 ----
  if [ "$VD_IDX" -ge 0 ]; then
    CPKG="${P_PKG[$VD_IDX]}"
    if [ "$CPKG" != "$MAIN" ] && [ "${STEP[$VD_IDX]}" -lt "${P_QUOTA[$VD_IDX]}" ]; then
      swipe_vd "$VID" || break
      STEP[$VD_IDX]=$((STEP[$VD_IDX]+1))
      steps=$((steps+1))
      if [ $((steps % SHOT_EVERY)) -eq 0 ]; then
        shot "$SHOTS/${CPKG##*.}_$(date +%Y%m%d_%H%M%S).jpg"
      fi
      continue
    fi
  fi

  # ---- 选品 ----
  BEST=-1
  idx=0
  while [ $idx -lt $NP ]; do
    pkg="${P_PKG[$idx]}"
    if [ "$pkg" = "$MAIN" ]; then
      idx=$((idx+1)); continue
    fi
    if [ "$NOW" -lt "${COOLUNTIL[$idx]}" ]; then
      idx=$((idx+1)); continue
    fi
    if [ "$VD_IDX" -eq "$idx" ] && [ "${STEP[$idx]}" -ge "${P_QUOTA[$idx]}" ]; then
      COOLUNTIL[$idx]=$((NOW + ${P_COOL[$idx]}))
      say "QUOTA-FULL: $pkg 完成 ${STEP[$idx]} 步，冷却 ${P_COOL[$idx]}s"
      STEP[$idx]=0
      idx=$((idx+1)); continue
    fi
    if [ "$BEST" -lt 0 ]; then
      BEST=$idx
    else
      if [ "${P_PRIO[$idx]}" -lt "${P_PRIO[$BEST]}" ]; then
        BEST=$idx
      elif [ "${P_PRIO[$idx]}" -eq "${P_PRIO[$BEST]}" ] && [ "${LAST[$idx]}" -lt "${LAST[$BEST]}" ]; then
        BEST=$idx
      fi
    fi
    idx=$((idx+1))
  done

  if [ "$BEST" -lt 0 ]; then
    say "STANDBY: 池内任务暂不可用（主屏占用/冷却中），安全待机 ${STANDBY}s"
    sleep "$STANDBY"
    continue
  fi

  # ---- 切换 ----
  if [ "$VD_IDX" -ne "$BEST" ]; then
    NPKG="${P_PKG[$BEST]}"
    say "SWITCH: main=$MAIN vd_idx=$VD_IDX -> idx=$BEST pkg=$NPKG"
    if [ "$VD_IDX" -ge 0 ]; then
      OLD="${P_PKG[$VD_IDX]}"
      if [ "$OLD" = "$MAIN" ]; then
        say "SKIP-STOP: $OLD 正在主屏使用，不强杀"
      else
        R "am force-stop $OLD" >/dev/null 2>&1
        say "STOPPED-OLD-VD: $OLD"
      fi
    fi
    [ "${P_PERM[$BEST]}" = "1" ] && ensure_perms "$NPKG"
    ACT=$(act_of "$NPKG")
    BEFORE=$(main_pkg)
    R "am start --display $VID -n $ACT" >/dev/null 2>&1
    sleep 8
    AFTER=$(main_pkg)
    if [ "$AFTER" != "$BEFORE" ]; then
      say "HIJACK: $NPKG 启动后主屏从 [$BEFORE] 变为 [$AFTER]，本任务转入长冷却"
      COOLUNTIL[$BEST]=$(( $(date +%s) + 1800 ))
      VD_IDX=-1
      R "am force-stop $NPKG" >/dev/null 2>&1
      continue
    fi
    VD_IDX=$BEST
    STEP[$BEST]=0
    LAST[$BEST]=$(date +%s)
    audio_follow "$NPKG"
    say "LAUNCHED: $NPKG on Display $VID"
    switches=$((switches+1))
    continue
  fi

  # ---- 执行 ----
  swipe_vd "$VID" || break
  STEP[$VD_IDX]=$((STEP[$VD_IDX]+1))
  steps=$((steps+1))
  if [ $((steps % SHOT_EVERY)) -eq 0 ]; then
    shot "$SHOTS/${P_PKG[$VD_IDX]##*.}_$(date +%Y%m%d_%H%M%S).jpg"
  fi
done

MAIN=$(main_pkg)
CUR=""; [ "$VD_IDX" -ge 0 ] && CUR="${P_PKG[$VD_IDX]}"
LASTCUR=""; [ "$VD_IDX" -ge 0 ] && LASTCUR="${STEP[$VD_IDX]}/${P_QUOTA[$VD_IDX]}"
say "FINAL: main=$MAIN vd=$CUR steps=$LASTCUR switches=$switches actions=$steps"
send_feishu "任务池战报 | 时间=$(ts) | VD=$VID | 任务数=${#TASK_POOL[@]} | 切换=${switches} | 动作=${steps} | 最后 主屏=$MAIN 副屏=$CUR($LASTCUR)"
say "===== task-pool scheduler end ====="