#!/data/data/com.termux/files/usr/bin/bash
# 停止离屏虚拟屏（优雅释放 display）
VD_HOME="${VD_HOME:-$HOME/vd-auto}"
. "$VD_HOME/lib/common.sh"
load_config

R "touch $VD_TMP/vd_stop.req" >/dev/null 2>&1
sleep 2
R "pkill -f com.example.headless.HeadlessVD" >/dev/null 2>&1
echo "虚拟屏已停止"