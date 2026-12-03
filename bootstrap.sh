#!/data/data/com.termux/files/usr/bin/bash
# bootstrap.sh —— 一键部署（幂等）
#
#   ./bootstrap.sh                 安装到 ~/vd-auto
#   ./bootstrap.sh --prefix DIR    自定义安装目录
#   ./bootstrap.sh --no-deps       跳过依赖安装
#   ./bootstrap.sh --with-cron     顺便写入 crontab
#   ./bootstrap.sh --force-config  覆盖已有配置（默认不覆盖）
#   ./bootstrap.sh --check-only    只做环境检查，不落盘
set -u

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
PREFIX="$HOME/vd-auto"
INSTALL_DEPS=1
WITH_CRON=0
FORCE_CONFIG=0
CHECK_ONLY=0
BASH_BIN="/data/data/com.termux/files/usr/bin/bash"

while [ $# -gt 0 ]; do
  case "$1" in
    --prefix) PREFIX="$2"; shift 2 ;;
    --no-deps) INSTALL_DEPS=0; shift ;;
    --with-cron) WITH_CRON=1; shift ;;
    --force-config) FORCE_CONFIG=1; shift ;;
    --check-only) CHECK_ONLY=1; shift ;;
    -h|--help) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

say() { printf '%s\n' "$*"; }
step() { printf '\n== %s ==\n' "$*"; }
die() { printf '错误：%s\n' "$*" >&2; exit 1; }

step "1. 环境检查"
[ -d /data/data/com.termux ] || die "请在 Termux 里运行本脚本（当前不像 Termux 环境）"
command -v bash >/dev/null 2>&1 || die "缺少 bash"
say "  Termux: ok   bash: $(bash --version | head -1)"

PKG_MGR=""
command -v pkg >/dev/null 2>&1 && PKG_MGR="pkg"
command -v apt >/dev/null 2>&1 && [ -z "$PKG_MGR" ] && PKG_MGR="apt"
say "  包管理器: ${PKG_MGR:-未找到}"

if [ "$CHECK_ONLY" = "1" ]; then
  say "  --check-only：到此为止，不做任何写入"
  exit 0
fi

step "2. 安装依赖"
if [ "$INSTALL_DEPS" = "1" ] && [ -n "$PKG_MGR" ]; then
  for p in cronie termux-services curl; do
    if dpkg -s "$p" >/dev/null 2>&1; then
      say "  $p 已安装，跳过"
    else
      say "  安装 $p ..."
      $PKG_MGR install -y "$p" >/dev/null 2>&1 || say "  [WARN] $p 安装失败（可稍后手动 pkg install $p）"
    fi
  done
else
  say "  跳过依赖安装"
fi

step "3. 创建目录 $PREFIX"
mkdir -p "$PREFIX"/{bin,lib,config,logs,shots,docs} || die "创建目录失败"
say "  ok"

step "4. 复制脚本"
for f in vd-auto; do
  cp "$SRC_DIR/$f" "$PREFIX/$f" || die "复制 $f 失败"
  chmod 700 "$PREFIX/$f"
done
for f in "$SRC_DIR"/lib/*.sh "$SRC_DIR"/bin/*.sh; do
  cp "$f" "$PREFIX/$(dirname "${f#$SRC_DIR/}")/" || die "复制 $f 失败"
  chmod 700 "$PREFIX/$(dirname "${f#$SRC_DIR/}")/$(basename "$f")"
done
[ -d "$SRC_DIR/docs" ] && cp "$SRC_DIR"/docs/* "$PREFIX/docs/" 2>/dev/null
say "  已复制 $(find "$PREFIX" -name '*.sh' | wc -l) 个脚本 + vd-auto"

step "5. 初始化配置（不覆盖已有）"
for pair in "config.env:config.env.example" "tasks.conf:tasks.conf.example"; do
  dst="${pair%%:*}"; src="${pair##*:}"
  if [ -f "$PREFIX/config/$dst" ] && [ "$FORCE_CONFIG" != "1" ]; then
    say "  $dst 已存在，保留（--force-config 可覆盖）"
  else
    cp "$SRC_DIR/config/$src" "$PREFIX/config/$dst"
    say "  生成 $dst"
  fi
done

step "6. 部署 headless.dex"
DEX_SRC="$SRC_DIR/prebuilt/headless.dex"
DEX_DST=/data/local/tmp/headless.dex
if [ -f "$DEX_SRC" ]; then
  if [ -f "$DEX_DST" ] && [ "$(stat -c%s "$DEX_SRC")" = "$(stat -c%s "$DEX_DST" 2>/dev/null)" ]; then
    say "  $DEX_DST 已是最新，跳过"
  else
    cp "$DEX_SRC" "$DEX_DST" 2>/dev/null && chmod 644 "$DEX_DST" && say "  已部署到 $DEX_DST" \
      || say "  [WARN] 复制到 $DEX_DST 失败（可能无权限），请手动：cp '$DEX_SRC' '$DEX_DST'"
  fi
else
  say "  [WARN] 仓库里没有 prebuilt/headless.dex，需自行 make dex"
fi

step "7. 检查 rish"
if [ -x "$HOME/rish" ]; then
  say "  $HOME/rish 存在"
else
  say "  [WARN] 缺少 \$HOME/rish —— 这是 Shizuku 的接入脚本，需要手动准备："
  say "    1) 打开 Shizuku App → 使用指南，或从 Shizuku APK 内 assets 提取 rish / rish_shizuku.dex"
  say "    2) 两个文件放进 \$HOME"
  say "    3) chmod 700 ~/rish && chmod 400 ~/rish_shizuku.dex"
  say "    详见 docs/TROUBLESHOOTING.md 第 1 节"
fi

step "8. 定时任务"
if [ "$WITH_CRON" = "1" ]; then
  "$BASH_BIN" "$PREFIX/vd-auto" cron on
else
  say "  跳过（需要时执行：vd-auto cron on）"
fi

step "9. 自检"
"$BASH_BIN" "$PREFIX/vd-auto" check
RC=$?
say ""
say "安装完成：$PREFIX"
say "常用命令："
say "  $PREFIX/vd-auto check     # 自检"
say "  $PREFIX/vd-auto run       # 跑一轮"
say "  $PREFIX/vd-auto status    # 看状态"
say "  $PREFIX/vd-auto cron on   # 开定时"
exit $RC