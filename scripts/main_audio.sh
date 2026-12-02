#!/data/data/com.termux/files/usr/bin/bash
# 判断主屏是否在用媒体声音（排除抖音自己）
# 可选：AUDIO_SNAPSHOT=<file> 用固定快照做测试
export PATH=/data/data/com.termux/files/usr/bin:$PATH
H=/data/data/com.termux/files/home
RISH=$H/rish
TMP=${AUDIO_SNAPSHOT:-$H/_audio_snapshot.txt}
if [ -z "$AUDIO_SNAPSHOT" ]; then
  "$RISH" -c "dumpsys audio" > "$TMP" 2>/dev/null
fi
[ -s "$TMP" ] || { echo "UNKNOWN"; exit 2; }
BUSY=$(awk '/Audio Focus stack entries/{f=1;next} f&&/^$/{f=0} f&&/pack: /{print}' "$TMP" \
  | grep -v 'com\.ss\.android\.ugc\.aweme' \
  | grep -v 'pack: android' \
  | grep -v 'com\.android\.' \
  | grep -c 'usage=USAGE_MEDIA')
[ -z "$AUDIO_SNAPSHOT" ] && rm -f "$TMP"
if [ "$BUSY" -gt 0 ]; then echo "BUSY"; else echo "IDLE"; fi