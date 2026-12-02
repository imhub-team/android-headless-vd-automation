#!/data/data/com.termux/files/usr/bin/bash
# 体检脚本：上线前后跑一遍，快速定位「不工作了」的原因
#   bash health_check.sh
export PATH=/data/data/com.termux/files/usr/bin:$PATH
H=/data/data/com.termux/files/home
RISH=$H/rish
PKGS="com.ss.android.ugc.aweme tv.danmaku.bili"

R() { "$RISH" -c "$1" 2>&1; }
ok()   { echo "  [ OK ] $*"; }
bad()  { echo "  [FAIL] $*"; }
warn() { echo "  [WARN] $*"; }

echo "== 1. Shizuku / rish =="
ID=$(R "id")
case "$ID" in
  *uid=2000*) ok "rish 可用：${ID%% *}" ;;
  *) bad "rish 不可用：$ID"; echo "        → 用 adb 重新拉起 Shizuku native starter" ;;
esac

echo "== 2. crond =="
if pgrep -x crond >/dev/null 2>&1; then
  ok "crond 运行中 (pid $(pgrep -x crond | head -1))"
else
  bad "crond 未运行 → sv up crond"
fi
echo "   crontab:"
crontab -l 2>/dev/null | sed 's/^/     /' || warn "无 crontab"

echo "== 3. 虚拟屏组件 =="
[ -f /data/local/tmp/headless.dex ] && ok "headless.dex 存在" || bad "缺 /data/local/tmp/headless.dex → make push"
for f in vd_start.sh shot.sh auto_pool.sh; do
  [ -x "$H/$f" ] && ok "$f 可执行" || bad "$f 缺失或无执行权限"
done

echo "== 4. 当前显示器 =="
DISPS=$(R "dumpsys display | grep -oE 'mDisplayId=[0-9]+' | sort -n -u | tr '\n' ' '")
echo "   $DISPS"
echo "$DISPS" | grep -qvE '^ *mDisplayId=0 *$' && warn "存在残留虚拟屏（不影响运行，重启即清）"

echo "== 5. 目标 App 音频权限 =="
for p in $PKGS; do
  v=$(R "cmd appops get $p PLAY_AUDIO" | head -1)
  echo "   $p => ${v:-未设置}"
done

echo "== 6. 磁盘 =="
df -h "$H" | tail -1 | awk '{print "   "$4" 可用 ("$5" 已用)"}'

echo "== 7. 最近日志 =="
for f in "$H/sched.log" "$H/pool_cron.log"; do
  [ -f "$f" ] && echo "   $(basename "$f"): $(wc -l < "$f") 行，最后修改 $(date -r "$f" '+%m-%d %H:%M' 2>/dev/null)"
done