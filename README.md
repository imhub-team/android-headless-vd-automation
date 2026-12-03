# Android Headless VirtualDisplay Automation

在 **不 Root** 的 Android 手机上，用 `Termux + Shizuku(rish) + app_process` 做**后台离屏自动化**：
创建一个用户看不见的虚拟屏，把目标 App 拉到该屏运行、自动滑动、抓帧取证，主屏完全不受打扰。

> Background automation on a non-rooted Android phone using a headless VirtualDisplay
> created from `app_process` (shell uid) plus a Termux/Shizuku task-pool scheduler.

---

## 它解决什么问题

- **零遮挡**：虚拟屏不在主屏上绘制任何悬浮窗（区别于 `overlay_display_devices` 的"模拟副屏"，那个会盖屏）
- **主屏优先**：你在用手机时自动让位；同一个 App 正在主屏用时，**绝不 force-stop**
- **任务池调度**：可配置多个 App，按优先级 / 配额 / 冷却自动轮转，没装的 App 自动跳过
- **音频跟随**：副屏 App 静音（`PLAY_AUDIO=ignore`），让给主屏的 App 恢复 `allow`
- **截图取证**：我们自己持有虚拟屏的 `Surface`，可随时把当前帧存成 JPEG
  （系统自带的 `screencap -d` 对虚拟屏会直接拒绝）
- **一键自检**：`vd-auto check` 逐项检查环境、依赖、Shizuku、App、虚拟屏、音频、调度器

## 目录结构

```
android-headless-vd-automation/
├── bootstrap.sh            # 一键部署（幂等，不覆盖已有配置）
├── vd-auto                 # 唯一入口：run / check / status / cron
├── lib/                    # common.sh / perms.sh / scheduler.sh
├── bin/                    # vd-start.sh / vd-stop.sh
├── config/                 # *.example 模板
├── prebuilt/headless.dex   # 预编译产物（免 JDK）
├── java/                   # HeadlessVD 源码
├── docs/TROUBLESHOOTING.md
└── Makefile                # 开发者：重编 dex / 推送
```

安装后落在 `~/vd-auto/`，配置在 `~/vd-auto/config/`，日志在 `~/vd-auto/logs/`。

## 快速开始

### 1. 前置条件（只需做一次）

1. **Termux**（F-Droid 或 GitHub 版均可）
2. **Shizuku** 已安装并通过 adb 启动 server：
   ```bash
   adb shell "$(pm path moe.shizuku.privileged.api | sed 's/package://;s/base.apk/lib\/arm64\/libshizuku.so/')"
   ```
3. 把 Shizuku 的 `rish` + `rish_shizuku.dex` 放进 `~/`：
   ```bash
   chmod 700 ~/rish && chmod 400 ~/rish_shizuku.dex
   ~/rish -c id        # 期望 uid=2000(shell)，并在弹窗选「始终允许」
   ```

### 2. 部署

```bash
git clone https://github.com/imhub-team/android-headless-vd-automation.git
cd android-headless-vd-automation
./bootstrap.sh
```

`bootstrap.sh` 会：装依赖（幂等）→ 复制脚本到 `~/vd-auto` → 生成配置（**不覆盖已有**）→ 部署 dex → 跑一次自检。

常用参数：

```bash
./bootstrap.sh --prefix ~/my-vd      # 自定义目录
./bootstrap.sh --no-deps             # 跳过 pkg install
./bootstrap.sh --with-cron           # 顺便写入 crontab
./bootstrap.sh --force-config        # 覆盖已有配置
./bootstrap.sh --check-only          # 只检查，不落盘
```

### 3. 配置

**`~/vd-auto/config/config.env`** —— 运行参数（间隔、时长、音频、通知）

```bash
TICK=5                 # 每步间隔
ROUND_SECONDS=240      # 单轮时长
SHOT_EVERY=10          # 每 N 步抓图，0=关闭
AUDIO_FOLLOW=1         # 副屏静音、主屏恢复
NOTIFY_ENABLED=0       # 默认不发通知
NOTIFY_WEBHOOK=        # 支持飞书自定义机器人
```

**`~/vd-auto/config/tasks.conf`** —— 任务池

```bash
# pkg | priority | quota_steps | cooldown_sec | ensure_perms | activity
com.ss.android.ugc.aweme | 10 | 40 | 120 | 0 |
tv.danmaku.bili          | 20 | 30 | 180 | 1 |
```

- `priority` 越小越优先；同优先级按「最久未执行」轮转
- `ensure_perms=1`：切换前补运行时权限（防止权限弹窗顶到主屏）
- 未安装的包会被**跳过并记日志**，不会让脚本崩掉

### 4. 使用

```bash
~/vd-auto/vd-auto check     # 自检（0 通过 / 1 有 FAIL / 2 前置缺失）
~/vd-auto/vd-auto run       # 跑一轮
~/vd-auto/vd-auto status    # 看 crond、虚拟屏、最近日志
~/vd-auto/vd-auto cron on   # 开定时（每 5 分钟一轮）
~/vd-auto/vd-auto cron off  # 关定时
```

## 组件职责

| 文件 | 作用 |
|---|---|
| `java/com/example/headless/HeadlessVD.java` | 创建无界面虚拟屏 + 按需抓帧存 JPEG |
| `bin/vd-start.sh` / `vd-stop.sh` | 虚拟屏生命周期（控制文件操作全部走 rish）|
| `lib/common.sh` | 路径、配置加载、日志、rish 封装、依赖探测 |
| `lib/perms.sh` | `ensure_perms()`：单条 `pm grant` 失败只记日志 |
| `lib/scheduler.sh` | 任务池调度：选品 / 配额 / 冷却 / 劫持检测 / 音频跟随 |
| `vd-auto` | CLI 入口 |
| `bootstrap.sh` | 幂等部署 |

## 关键实现细节（踩过的坑）

1. **`DisplayManagerGlobal.createVirtualDisplay` 在 Android 15 上签名变了**
   → 改用 `DisplayManager` 的 6 参重载 `createVirtualDisplay(name,w,h,dpi,surface,flags)`。
2. **`SecurityException: packageName must match the calling uid`**
   → 用 `ContextWrapper` 把包名伪装成 `com.android.shell`（uid 2000 拥有它）。
3. **`ActivityThread.systemMain()` 报 `Can't create handler ... Looper`**
   → 先 `Looper.prepareMainLooper()`。
4. **`screencap -d <id>` 对虚拟屏返回 `Status: -2`**
   → 无解，但虚拟屏的 `Surface` 归我们所有，直接从 `ImageReader` 取帧存 JPEG。
5. **`/data/local/tmp` 下控制文件属主是 `shell`，Termux 删不掉**
   → `vd_stop.req` 残留会让新虚拟屏"秒退"，所有控制文件操作必须走 `rish`。
6. **副屏 App 通常没有音频焦点**，声音会从主屏扬声器直接外放
   → 用 `PLAY_AUDIO=ignore` 静音；`TAKE_AUDIO_FOCUS` 在部分 ROM（如 MagicOS）无效。
7. **`overlay_display_devices`（模拟副屏）会盖住主屏**，不是真正的后台
   → 这就是本项目要用 `app_process` 自建无界面虚拟屏的原因。

## 已知限制

- **Shizuku 非 root 无法自启**：手机重启后需重新用 adb 拉起一次
- 副屏 App 无法获得音频（`PLAY_AUDIO=ignore`，这是刻意设计）
- 部分 App（如 B 站）首次启动会弹权限框 → 用 `ensure_perms=1` 提前补
- `uiautomator dump` 只能 dump 默认屏，拿不到虚拟屏的节点树 → 用抓帧 + OCR 替代
- 需要 Android 10+（开发与验证环境：Android 15 / SDK 35）

## License

MIT