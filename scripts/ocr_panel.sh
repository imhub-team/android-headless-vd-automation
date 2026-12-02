#!/data/data/com.termux/files/usr/bin/bash
# 从评论区面板截图里读出评论数
# 用法: ocr_panel.sh <jpg>   -> 输出数字（万已换算成整数）
export PATH=/data/data/com.termux/files/usr/bin:$PATH
IMG="$1"
[ -f "$IMG" ] || { echo "NO_IMAGE"; exit 2; }
TXT=$(tesseract "$IMG" stdout -l chi_sim+eng --psm 6 2>/dev/null)
LINE=$(printf '%s\n' "$TXT" | grep -m1 -E '评论' )
[ -z "$LINE" ] && { echo "NO_HEADER"; exit 3; }
NUM=$(printf '%s' "$LINE" | grep -oE '[0-9]+(\.[0-9]+)?万?' | head -1)
[ -z "$NUM" ] && { echo "NO_NUMBER"; exit 4; }
case "$NUM" in
  *万) echo "${NUM%万}0000" | awk '{printf "%d\n", $1 * 1}' | sed 's/\.[0-9]*//' ;;
  *) echo "$NUM" ;;
esac