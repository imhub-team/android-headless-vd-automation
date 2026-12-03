#!/data/data/com.termux/files/usr/bin/bash
# 公共：路径、配置加载、日志、rish 封装、依赖探测
# 被 vd-auto / lib/scheduler.sh 引用，不要直接执行。

# ── PATH 归一化 ──
# cron 环境里的 PATH 很短，/system/bin 往往不在其中，会导致 dumpsys/input 找不到
for d in /system/bin /system/xbin /data/data/com.termux/files/usr/bin; do
  case ":$PATH:" in
    *":$d:"*) ;;
    *) PATH="$d:$PATH" ;;
  esac
done
export PATH

# ── 路径（全部可用环境变量覆盖，无个人硬编码）──
VD_HOME="${VD_HOME:-$HOME/vd-auto}"
VD_CONFIG="${VD_CONFIG:-$VD_HOME/config}"
VD_LOGS="${VD_LOGS:-$VD_HOME/logs}"
VD_TMP="${VD_TMP:-/data/local/tmp}"
RISH="${RISH:-$HOME/rish}"
DEX="${DEX:-$VD_TMP/headless.dex}"
VD_LOG="$VD_LOGS/sched.log"

# ── 默认配置（config.env 会覆盖）──
TICK=${TICK:-5}
ROUND_SECONDS=${ROUND_SECONDS:-240}
SHOT_EVERY=${SHOT_EVERY:-10}
STANDBY=${STANDBY:-8}
VD_WIDTH=${VD_WIDTH:-540}
VD_HEIGHT=${VD_HEIGHT:-960}
VD_DPI=${VD_DPI:-160}
VD_NAME=${VD_NAME:-headless_vd}
AUDIO_FOLLOW=${AUDIO_FOLLOW:-1}
SWIPE_SLEEP_MIN=${SWIPE_SLEEP_MIN:-8}
SWIPE_SLEEP_MAX=${SWIPE_SLEEP_MAX:-14}
MAIN_POLL_TTL=${MAIN_POLL_TTL:-5}
STATE_SAMPLE_EVERY=${STATE_SAMPLE_EVERY:-4}
TRIM_CACHES=${TRIM_CACHES:-1}
NOTIFY_ENABLED=${NOTIFY_ENABLED:-0}
NOTIFY_WEBHOOK=${NOTIFY_WEBHOOK:-}
NOTIFY_SECRET=${NOTIFY_SECRET:-}

load_config() {
  if [ -f "$VD_CONFIG/config.env" ]; then
    # shellcheck disable=SC1091
    . "$VD_CONFIG/config.env"
  fi
  # config.env 可能改了这些
  DEX="${DEX_PATH:-$DEX}"
  VD_TMP="${VD_TMP:-/data/local/tmp}"
}

ts() { date '+%Y-%m-%d %H:%M:%S'; }

say() {
  mkdir -p "$VD_LOGS" 2>/dev/null
  echo "[$(ts)] $*" >> "$VD_LOG" 2>/dev/null
  [ -n "${VD_VERBOSE:-}" ] && echo "[$(ts)] $*" >&2
  return 0
}

die() { echo "错误：$*" >&2; exit 2; }

# ── rish 封装：所有需要 shell 权限的操作都走这里 ──
R() { "$RISH" -c "$1" 2>&1 </dev/null; }

rish_ok() {
  [ -x "$RISH" ] || return 1
  case "$(R id 2>/dev/null)" in
    *uid=2000*) return 0 ;;
    *) return 1 ;;
  esac
}

# ── 依赖命令探测 ──
have() { command -v "$1" >/dev/null 2>&1; }

check_cmds() {
  local missing=""
  for c in "$@"; do
    have "$c" || missing="$missing $c"
  done
  [ -z "$missing" ] && return 0
  echo "$missing"
  return 1
}

android_sdk() { getprop ro.build.version.sdk 2>/dev/null || R "getprop ro.build.version.sdk" 2>/dev/null; }

is_termux() { [ -n "${TERMUX_VERSION:-}" ] || [ -d /data/data/com.termux ]; }

# ── 任务池解析 ──
# 输出归一化后的行：pkg|prio|quota|cool|perm|activity
parse_tasks() {
  local f="${1:-$VD_CONFIG/tasks.conf}"
  [ -f "$f" ] || { echo ""; return 1; }
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in ''|\#*) continue ;; esac
    printf '%s\n' "$line"
  done < "$f"
}

pkg_installed() {
  local pkg="$1"
  [ -n "$(R "pm list packages $pkg" 2>/dev/null | grep -x "package:$pkg")" ]
}