#!/data/data/com.termux/files/usr/bin/bash
# 评论节流守卫（阈值可用环境变量覆盖）
export PATH=/data/data/com.termux/files/usr/bin:$PATH
H=/data/data/com.termux/files/home
STATE=$H/.comment_state
MIN_INTERVAL_SEC=${MIN_INTERVAL_SEC:-1800}
MAX_PER_DAY=${MAX_PER_DAY:-5}
MAX_PER_AUTHOR_PER_DAY=${MAX_PER_AUTHOR_PER_DAY:-1}
touch "$STATE"

cmd="$1"; key="$2"; cnt="$3"
now=$(date +%s)
today=$(date +%Y-%m-%d)

if [ "$cmd" = "check" ]; then
  last=$(tail -1 "$STATE" | cut -d'|' -f1)
  if [ -n "$last" ]; then
    delta=$((now - last))
    if [ "$delta" -lt "$MIN_INTERVAL_SEC" ]; then
      echo "DENY: interval ${delta}s < ${MIN_INTERVAL_SEC}s"
      exit 1
    fi
  fi
  daycount=$(awk -F'|' -v d="$today" 'substr($2,1,10)==d' "$STATE" | wc -l | tr -d ' ')
  if [ "$daycount" -ge "$MAX_PER_DAY" ]; then
    echo "DENY: daily ${daycount}/${MAX_PER_DAY}"
    exit 1
  fi
  if [ -n "$key" ]; then
    acount=$(awk -F'|' -v d="$today" -v a="$key" 'substr($2,1,10)==d && $3==a' "$STATE" | wc -l | tr -d ' ')
    if [ "$acount" -ge "$MAX_PER_AUTHOR_PER_DAY" ]; then
      echo "DENY: key ${key} already commented today"
      exit 1
    fi
  fi
  echo "ALLOW: daily ${daycount}/${MAX_PER_DAY}"
  exit 0
fi

if [ "$cmd" = "record" ]; then
  echo "$now|$(date '+%Y-%m-%dT%H:%M:%S')|$key|$cnt" >> "$STATE"
  echo "RECORDED: $key count=$cnt"
  exit 0
fi

echo "usage: comment_guard.sh check <key> | record <key> <count>"
exit 2