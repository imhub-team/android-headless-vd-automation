#!/data/data/com.termux/files/usr/bin/bash
# 体检脚本：上线前后跑一遍，快速定位「不工作了」的原因
#   bash health_check.sh      # 有任何 FAIL 时退出码为 1
export PATH=/data/data/com.termux/files/usr/bin:$PATH
H=/data/data/com.termux/files/home
RISH=$H/rish
TMP=/data/local/tmp
PKGS="com.ss.android.ugc.aweme tv.danmaku.bili"

FAILS=0
R() { "$RISH" -c "$1" 2>&1; }
ok()   { echo "  [ OK ] $*"; }
bad()  { echo "  [FAIL] $*"; FAILS=$((FAILS + 1)); }
warn() { echo "  [WARN] $*"; }

RISH_OK=0

echo "== 1. Shizuku / rish =="
ID=$(R "id")
case "$ID" in
  *uid=2000*) ok "rish 可用：${ID%% *}"; RISH_OK=1 ;;
  *) bad "rish 不可用：$(echo "$ID" | head -1)"; echo "        → 用 adb 重新拉起 Shizuku native starter" ;;
esac

echo "== 2. crond =="
if pgrep -x crond >/dev/null 2>&1; then
  ok "crond 运行中 (pid $(pgrep -x crond | head -1))"
else
  bad "crond 未运行 → sv up crond"
fi
CT=$(crontab -l 2>/dev/null)
if [ -n "$CT" ]; then
  echo "   crontab:"
  printf '%s\n' "$CT" | sed 's/^/     /'
else
  warn "无 crontab（定时任务未配置）"
fi

echo "== 3. 虚拟屏组件 =="
# 部署分两步：make push -> /data/local/tmp；再在 Termux 里拷进 $HOME
if [ -f "$TMP/headless.dex" ]; then
  ok "headless.dex 已推送到 $TMP"
else
  bad "缺 $TMP/headless.dex → make push"
fi
for f in vd_start.sh shot.sh auto_pool.sh; do
  if [ -x "$H/$f" ]; then
    ok "$f 可执行"
  elif [ -f "$TMP/$f" ]; then
    bad "$f 只在 $TMP，尚未拷入 \$HOME → 在 Termux 里执行 cp $TMP/*.sh ~/"
  else
    bad "$f 缺失（$TMP 和 \$HOME 都没有）→ make push 后在 Termux 里拷贝"
  fi
done

if [ "$RISH_OK" = "1" ]; then
  echo "== 4. 当前显示器 =="
  DISPS=$(R "dumpsys display | grep -oE 'mDisplayId=[0-9]+' | sort -n -u | tr '\n' ' '")
  echo "   $DISPS"
  if ! printf '%s' "$DISPS" | grep -q 'mDisplayId='; then
    warn "无法读取显示器列表（dumpsys 无输出）"
  elif printf '%s' "$DISPS" | tr ' ' '\n' | grep -qvE '^mDisplayId=0$|^$'; then
    warn "存在残留虚拟屏（不影响运行，重启即清）"
  else
    ok "只有主屏，无残留虚拟屏"
  fi

  echo "== 5. 目标 App 音频权限 =="
  for p in $PKGS; do
    v=$(R "cmd appops get $p PLAY_AUDIO" | head -1)
    case "$v" in
      PLAY_AUDIO:*) echo "   $p => $v" ;;
      *) warn "$p appops 读取异常：$v" ;;
    esac
  done
else
  echo "== 4. 当前显示器 =="
  warn "rish 不可用，跳过"
  echo "== 5. 目标 App 音频权限 =="
  warn "rish 不可用，跳过"
fi

echo "== 6. 磁盘 =="
df -h "$H" 2>/dev/null | tail -1 | awk '{print "   "$4" 可用 ("$5" 已用)"}'

echo "== 7. 最近日志 =="
for f in "$H/sched.log" "$H/pool_cron.log"; do
  if [ -f "$f" ]; then
    echo "   $(basename "$f"): $(wc -l < "$f") 行，最后修改 $(date -r "$f" '+%m-%d %H:%M' 2>/dev/null)"
  fi
done

echo
if [ "$FAILS" -gt 0 ]; then
  echo "结果：$FAILS 项 FAIL"
  exit 1
fi
echo "结果：全部通过"
exit 0