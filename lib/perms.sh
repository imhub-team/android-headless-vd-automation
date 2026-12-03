#!/data/data/com.termux/files/usr/bin/bash
# 运行时权限补齐：单条失败只记 WARN，绝不中断主流程。
# 依赖 common.sh 的 say()

VD_PERMS="
POST_NOTIFICATIONS
READ_MEDIA_VIDEO
READ_MEDIA_IMAGES
READ_MEDIA_AUDIO
READ_MEDIA_VISUAL_USER_SELECTED
READ_EXTERNAL_STORAGE
CAMERA
RECORD_AUDIO
ACCESS_FINE_LOCATION
ACCESS_COARSE_LOCATION
READ_CALENDAR
READ_CONTACTS
READ_PHONE_STATE
ACTIVITY_RECOGNITION
BLUETOOTH_CONNECT
"

ensure_perms() {
  local pkg="$1" p failed=0 total=0

  if [ -z "$pkg" ]; then
    return 0
  fi

  for p in $VD_PERMS; do
    total=$((total + 1))
    # pm grant 对「已授予」「非运行时权限」「不存在」都是静默成功或返回非零，
    # 两种都不影响主流程；这里只统计失败次数用于日志。
    if ! R "pm grant $pkg android.permission.$p" >/dev/null 2>&1; then
      failed=$((failed + 1))
    fi
  done

  # appops 里常见的两个
  R "cmd appops set $pkg SYSTEM_ALERT_WINDOW allow" >/dev/null 2>&1 || true

  if [ "$failed" -gt 0 ]; then
    say "PERMS: $pkg 已尝试 $total 项，$failed 项未生效（多为不可授予/已声明不需要，可忽略）"
  else
    say "PERMS: $pkg 运行时权限已确保"
  fi
  return 0
}