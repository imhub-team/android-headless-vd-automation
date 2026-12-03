#!/data/data/com.termux/files/usr/bin/bash
# 任务池调度器：主屏优先 + 配额/冷却 + 音频跟随
# 由 vd-auto run 调用；依赖 common.sh / perms.sh

sched_run() {
  local pool_file="${1:-$VD_CONFIG/tasks.conf}"
  local deadline=$(( $(date +%s) + ROUND_SECONDS ))

  # ── 环境前置检查（失败即安全退出，不半途崩）──
  if ! rish_ok; then
    say "PULSE: SHIZUKU_DOWN，本轮放弃"
    echo "rish 不可用：请先启动 Shizuku 并授权 Termux（见 docs/TROUBLESHOOTING.md）" >&2
    return 2
  fi

  local missing
  missing=$(check_cmds dumpsys input pm 2>/dev/null) || {
    say "ENV: 缺少命令$missing"
    echo "缺少命令：$missing" >&2
    return 2
  }

  [ -f "$DEX" ] || { say "ENV: 缺 $DEX"; echo "缺少 $DEX，请重新运行 bootstrap.sh" >&2; return 2; }

  # ── 读任务池，过滤未安装的包 ──
  local -a PKG=() PRIO=() QUOTA=() COOL=() PERM=() ACT=()
  local line pkg prio quota cool perm act n=0 skipped=0
  while IFS= read -r line; do
    [ -z "$line" ] && continue
    IFS='|' read -r pkg prio quota cool perm act <<< "$line"
    pkg=$(echo "$pkg" | tr -d '[:space:]')
    [ -z "$pkg" ] && continue
    if ! pkg_installed "$pkg"; then
      say "TASK-SKIP: $pkg 未安装"
      skipped=$((skipped + 1))
      continue
    fi
    PKG[$n]="$pkg"
    PRIO[$n]=$(printf %s "${prio:-100}" | tr -d "[:space:]")
    QUOTA[$n]=$(printf %s "${quota:-30}" | tr -d "[:space:]")
    COOL[$n]=$(printf %s "${cool:-180}" | tr -d "[:space:]")
    PERM[$n]=$(printf %s "${perm:-0}" | tr -d "[:space:]")
    ACT[$n]="$(echo "${act:-}" | tr -d '[:space:]')"
    say "TASK[$n] pkg=$pkg prio=${PRIO[$n]} quota=${QUOTA[$n]} cool=${COOL[$n]} perm=${PERM[$n]}"
    n=$((n + 1))
  done < <(parse_tasks "$pool_file")

  if [ "$n" -eq 0 ]; then
    say "POOL-EMPTY: 没有可用任务（未安装 $skipped 个）"
    echo "任务池里没有已安装的 App，请编辑 $VD_CONFIG/tasks.conf" >&2
    return 3
  fi

  # ── 起虚拟屏 ──
  local vid=""
  vid=$("$VD_HOME/bin/vd-start.sh" 2>/dev/null | tail -1)
  case "$vid" in
    ''|*[!0-9]*) say "VD-FAIL: 无法创建离屏虚拟屏"; echo "虚拟屏创建失败，请运行 vd-auto check" >&2; return 4 ;;
  esac
  say "VD=Display $vid"

  local -a STEP=() LAST=() UNTIL=()
  local i=0
  while [ $i -lt "$n" ]; do STEP[$i]=0; LAST[$i]=0; UNTIL[$i]=0; i=$((i + 1)); done

  local vd_idx=-1 steps=0 switches=0 now best main pkg_now target act_now m2 before
  trap '"$VD_HOME/bin/vd-stop.sh" >/dev/null 2>&1; restore_audio_all' RETURN

  while : ; do
    now=$(date +%s)
    [ "$now" -ge "$deadline" ] && break

    main=$(R "dumpsys activity activities" 2>/dev/null | awk '
      BEGIN { d = "0" }
      /^Display #[0-9]+/ { d = $2; sub("#", "", d); next }
      /topResumedActivity=/ {
        if (match($0, / u[0-9]+ [^\/]+\//)) {
          s = substr($0, RSTART, RLENGTH); sub(/^ u[0-9]+ /, "", s); sub(/\/$/, "", s)
          if (d == "0") { print s; exit }
        }
      }')
    [ -z "$main" ] && main="unknown"

    case "$main" in
      com.android.permissioncontroller*|com.google.android.permissioncontroller*|com.android.systemui*|com.android.packageinstaller|android)
        say "SYS-UI: 主屏为系统界面（$main），等 4s"
        sleep 4
        continue
        ;;
    esac

    # 配额内不抢占
    if [ "$vd_idx" -ge 0 ]; then
      pkg_now="${PKG[$vd_idx]}"
      if [ "$pkg_now" != "$main" ] && [ "${STEP[$vd_idx]}" -lt "${QUOTA[$vd_idx]}" ]; then
        swipe_vd "$vid"
        STEP[$vd_idx]=$((STEP[$vd_idx] + 1)); steps=$((steps + 1))
        [ "$SHOT_EVERY" -gt 0 ] && [ $((steps % SHOT_EVERY)) -eq 0 ] && shot "$pkg_now"
        sleep $((TICK + RANDOM % 3))
        continue
      fi
    fi

    # 选品
    best=-1; i=0
    while [ $i -lt "$n" ]; do
      if [ "${PKG[$i]}" = "$main" ] || [ "$now" -lt "${UNTIL[$i]}" ]; then i=$((i + 1)); continue; fi
      if [ "$vd_idx" -eq "$i" ] && [ "${STEP[$i]}" -ge "${QUOTA[$i]}" ]; then
        UNTIL[$i]=$((now + ${COOL[$i]})); STEP[$i]=0
        say "QUOTA-FULL: ${PKG[$i]} 冷却 ${COOL[$i]}s"
        i=$((i + 1)); continue
      fi
      if [ "$best" -lt 0 ] || [ "${PRIO[$i]}" -lt "${PRIO[$best]}" ] || \
         { [ "${PRIO[$i]}" -eq "${PRIO[$best]}" ] && [ "${LAST[$i]}" -lt "${LAST[$best]}" ]; }; then
        best=$i
      fi
      i=$((i + 1))
    done

    if [ "$best" -lt 0 ]; then
      say "STANDBY: 池内任务暂不可用，待机 ${STANDBY}s"
      sleep "$STANDBY"
      continue
    fi

    target="${PKG[$best]}"
    if [ "$vd_idx" -ne "$best" ]; then
      say "SWITCH: main=$main vd=${vd_idx} -> $target"
      if [ "$vd_idx" -ge 0 ]; then
        pkg_now="${PKG[$vd_idx]}"
        if [ "$pkg_now" = "$main" ]; then
          say "SKIP-STOP: $pkg_now 在主屏使用，不强杀"
        else
          R "am force-stop $pkg_now" >/dev/null 2>&1
          say "STOPPED-OLD-VD: $pkg_now"
        fi
      fi
      [ "${PERM[$best]}" = "1" ] && ensure_perms "$target"
      act_now="${ACT[$best]}"
      [ -z "$act_now" ] && act_now=$(R "cmd package resolve-activity --brief $target" 2>/dev/null | tail -1)
      case "$act_now" in
        */*) : ;;
        *) act_now="$target" ;;
      esac
      before="$main"
      R "am start --display $vid -n $act_now" >/dev/null 2>&1
      sleep 8
      m2=$(R "dumpsys activity activities" 2>/dev/null | awk '
        BEGIN { d = "0" }
        /^Display #[0-9]+/ { d = $2; sub("#", "", d); next }
        /topResumedActivity=/ { if (match($0, / u[0-9]+ [^\/]+\//)) { s = substr($0, RSTART, RLENGTH); sub(/^ u[0-9]+ /, "", s); sub(/\/$/, "", s); if (d == "0") { print s; exit } } }')
      if [ "$m2" != "$before" ]; then
        say "HIJACK: $target 启动后主屏 [$before] -> [$m2]，转长冷却"
        UNTIL[$best]=$(( $(date +%s) + 1800 ))
        vd_idx=-1
        R "am force-stop $target" >/dev/null 2>&1
        continue
      fi
      vd_idx=$best
      STEP[$best]=0
      LAST[$best]=$(date +%s)
      audio_follow "$target"
      say "LAUNCHED: $target on Display $vid"
      switches=$((switches + 1))
      continue
    fi

    swipe_vd "$vid"
    STEP[$vd_idx]=$((STEP[$vd_idx] + 1)); steps=$((steps + 1))
    [ "$SHOT_EVERY" -gt 0 ] && [ $((steps % SHOT_EVERY)) -eq 0 ] && shot "${PKG[$vd_idx]}"
    sleep $((TICK + RANDOM % 3))
  done

  local cur=""
  [ "$vd_idx" -ge 0 ] && cur="${PKG[$vd_idx]}"
  say "FINAL: main=$main vd=$cur switches=$switches actions=$steps skipped=$skipped"
  notify "vd-auto: 本轮完成 | 切换=${switches} 动作=${steps} 主屏=${main} 副屏=${cur}"
  return 0
}

swipe_vd() {
  local x=$((VD_WIDTH / 2 - 60 + RANDOM % 120))
  local y1=$((VD_HEIGHT * 85 / 100 - RANDOM % 60))
  local y2=$((VD_HEIGHT * 20 / 100 + RANDOM % 80))
  R "input -d $1 swipe $x $y1 $x $y2 $((110 + RANDOM % 110))" >/dev/null
}

shot() {
  local out="$VD_HOME/shots/${1##*.}_$(date +%Y%m%d_%H%M%S).jpg"
  mkdir -p "$VD_HOME/shots" 2>/dev/null
  R "rm -f $VD_TMP/vd_shot.jpg" >/dev/null 2>&1
  R "touch $VD_TMP/vd_capture.req" >/dev/null 2>&1
  local k=0
  while [ $k -lt 12 ]; do
    sleep 1
    [ -s "$VD_TMP/vd_shot.jpg" ] && break
    k=$((k + 1))
  done
  if [ -s "$VD_TMP/vd_shot.jpg" ] && cp "$VD_TMP/vd_shot.jpg" "$out" 2>/dev/null; then
    say "SHOT: $out"
  else
    say "SHOT: FAILED"
  fi
}

audio_follow() {
  [ "$AUDIO_FOLLOW" = "1" ] || return 0
  local vd="$1" line p
  while IFS= read -r line; do
    [ -z "$line" ] && continue
    p=$(echo "$line" | cut -d'|' -f1 | tr -d '[:space:]')
    [ -z "$p" ] && continue
    if [ "$p" = "$vd" ]; then
      R "cmd appops set $p PLAY_AUDIO ignore" >/dev/null 2>&1
    else
      R "cmd appops set $p PLAY_AUDIO allow" >/dev/null 2>&1
    fi
  done < <(parse_tasks)
  say "AUDIO: vd=[$vd]"
}

restore_audio_all() {
  [ "$AUDIO_FOLLOW" = "1" ] || return 0
  local line p
  while IFS= read -r line; do
    [ -z "$line" ] && continue
    p=$(echo "$line" | cut -d'|' -f1 | tr -d '[:space:]')
    [ -n "$p" ] && R "cmd appops set $p PLAY_AUDIO default" >/dev/null 2>&1
  done < <(parse_tasks)
  say "AUDIO-RESTORED"
}

notify() {
  [ "$NOTIFY_ENABLED" = "1" ] || return 0
  [ -n "$NOTIFY_WEBHOOK" ] || return 0
  local body="$1" clean json
  clean=$(printf '%s' "$body" | tr -d '"\\' | tr '\n' ' ')
  if [ -n "$NOTIFY_SECRET" ] && have openssl; then
    local t s
    t=$(date +%s)
    s=$(printf '%s\n%s' "$t" "$NOTIFY_SECRET" | openssl dgst -sha256 -hmac "$NOTIFY_SECRET" -binary | base64)
    json="{\"timestamp\":\"$t\",\"sign\":\"$s\",\"msg_type\":\"text\",\"content\":{\"text\":\"$clean\"}}"
  else
    json="{\"msg_type\":\"text\",\"content\":{\"text\":\"$clean\"}}"
  fi
  local resp
  resp=$(curl -s -m 15 -X POST -H 'Content-Type: application/json' -d "$json" "$NOTIFY_WEBHOOK" 2>&1)
  say "notify-resp: $resp"
}