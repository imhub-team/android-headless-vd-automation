# Android Headless VirtualDisplay Automation

在 **不 Root** 的 Android 手机上，用 `Termux + Shizuku(rish) + app_process` 做**后台离屏自动化**：
创建一个用户看不见的虚拟屏，把目标 App 拉到该屏运行、自动滑动、抓帧取证，主屏完全不受打扰。

> Background automation on a non-rooted Android phone using a headless VirtualDisplay
> created from `app_process` (shell uid) plus a Termux/Shizuku task-pool scheduler.

---

## 它能做什么

- **零遮挡**：虚拟屏不在主屏上绘制任何悬浮窗（区别于 `overlay_display_devices` 的"模拟副屏"，那个会盖屏）
- **主屏优先**：你有事要用手机时，脚本自动让位；同一个 App 正在主屏用时，**绝不 force-stop**
- **任务池调度**：可配置多个 App，按优先级 / 配额 / 冷却自动轮转
- **音频跟随**：副屏上的 App 被 `PLAY_AUDIO=ignore` 静音，让给主屏的 App 恢复 `allow`
- **截图取证**：因为我们自己持有虚拟屏的 `Surface`，可以随时把当前帧存成 JPEG（`screencap -d` 对虚拟屏是会被系统拒绝的）
- **文字取证**：评论区等白底界面用 Tesseract 读文字（可选）
- **定时运行**：`crond`（runit 托管）+ `termux-wake-lock`

## 架构

```
┌──────────────────────────── Termux ────────────────────────────┐
│  crond (runit supervised)                                      │
│    └─ auto_pool.sh  ── 任务池调度                              │
│          │                                                     │
│          ├─ main_audio.sh   判断主屏是否在用声音               │
│          ├─ shot.sh / ocr_panel.sh   抓帧 / OCR 取证           │
│          └─ vd_start.sh  ── 启动 HeadlessVD                    │
└───────────────────────┬────────────────────────────────────────┘
                        │  rish (Shizuku, uid=2000 shell)
                        ▼
        app_process  com.example.headless.HeadlessVD
            │  DisplayManager.createVirtualDisplay(...)
            │  ImageReader 帧 → 按需写 /data/local/tmp/vd_shot.jpg
            ▼
        Display N (headless, FLAG_OWN_CONTENT_ONLY)
            ▲  am start --display N / input -d N
            │
     目标 App（抖音 / B站 / …）
```

## 组件

| 文件 | 作用 |
|---|---|
| `java/com/example/headless/HeadlessVD.java` | 创建无界面虚拟屏 + 按需抓帧存 JPEG |
| `scripts/vd_start.sh` | 编译产物启动器（清理控制文件 → setsid 拉起 → 报告 displayId）|
| `scripts/auto_pool.sh` | **主调度器**：任务池 / 主屏互斥 / 配额 / 冷却 / 音频跟随 |
| `scripts/auto_dual.sh` | 双 App 版调度器（auto_pool 的精简前身）|
| `scripts/auto_douyin_vd.sh` | 单 App（抖音）版 + 主屏用声避让 |
| `scripts/auto_comment.sh` | 自动评论流水线（扫视频 → OCR 评论数 → 评论 → 留证）|
| `scripts/comment_guard.sh` | 评论节流守卫（间隔 / 每日上限 / 同目标去重）|
| `scripts/ocr_panel.sh` | 从评论区面板截图读评论数（tesseract `chi_sim+eng`）|
| `scripts/main_audio.sh` | 解析 `dumpsys audio` 焦点栈，判断主屏是否在放声音 |
| `scripts/shot.sh` | 抓一帧存成带时间戳的证据图 |
| `scripts/prep.py` | 图像预处理（裁剪右侧数字列，供 OCR/调参用）|

## 快速开始

### 1. 手机端准备

```bash
# Termux（GitHub 版，debug 构建，才能被 run-as 驱动）
pkg install -y cronie termux-services tesseract python python-pillow libc++ curl

# Shizuku：用 adb 启动其 native starter（无需 root）
adb shell "$(pm path moe.shizuku.privileged.api | sed 's/package://;s/base.apk/lib\/arm64\/libshizuku.so/')"
```

把 `rish` 与 `rish_shizuku.dex` 放进 `$HOME`，`rish_shizuku.dex` 需要 `chmod 400`（Android 14+ 要求）。

### 2. 编译 HeadlessVD

```bash
export ANDROID_JAR=$ANDROID_HOME/platforms/android-34/android.jar
javac -nowarn -source 8 -target 8 -bootclasspath $ANDROID_JAR \
      -d out java/com/example/headless/HeadlessVD.java
d8 --lib $ANDROID_JAR --output dex out/com/example/headless/*.class
adb push dex/classes.dex /data/local/tmp/headless.dex
```

### 3. 部署脚本

```bash
adb push scripts/*.sh /data/local/tmp/
adb shell run-as com.termux sh -c \
  'cp /data/local/tmp/*.sh files/home/ && chmod 700 files/home/*.sh'
```

### 4. 配置任务池

编辑 `scripts/auto_pool.sh` 顶部的 `TASK_POOL`：

```bash
# 包名|优先级(小=高)|单轮步数配额|冷却秒数|权限保障(1/0)
TASK_POOL=(
  "com.ss.android.ugc.aweme|10|40|120|0"
  "tv.danmaku.bili|20|30|180|1"
)
```

需要弹权限框的 App（例如 B 站）把第 5 个字段设为 `1`，脚本切过去前会先 `pm grant` 一整套运行时权限——否则首次启动会把 `com.android.permissioncontroller` 弹到主屏。

### 5. 定时

```bash
crontab -l   # */5 * * * * /data/data/com.termux/files/usr/bin/bash $HOME/auto_pool.sh >> $HOME/pool_cron.log 2>&1
sv up crond  # termux-services 托管，进程挂了自动重启
termux-wake-lock
```

## 关键实现细节（踩过的坑）

1. **`DisplayManagerGlobal.createVirtualDisplay` 在 Android 15 上签名变了**
   → 改用 `DisplayManager` 的 6 参重载：`createVirtualDisplay(name,w,h,dpi,surface,flags)`。
2. **`SecurityException: packageName must match the calling uid`**
   → 用 `ContextWrapper` 把包名伪装成 `com.android.shell`（uid 2000 确实拥有它）。
3. **`ActivityThread.systemMain()` 报 `Can't create handler ... Looper`**
   → 先 `Looper.prepareMainLooper()`。
4. **`screencap -d <id>` 对虚拟屏返回 `Status: -2`**
   → 无解，但我们的虚拟屏 `Surface` 归自己所有，直接从 `ImageReader` 取帧存 JPEG 反而更好。
5. **`/data/local/tmp` 下控制文件属主是 `shell`，Termux 删不掉**
   → `vd_stop.req` 残留会导致新虚拟屏"秒退"，所有控制文件操作都必须走 `rish`。
6. **副屏上的 App 通常没有音频焦点**，`PlaybackState` 常是 `STOPPED`；声音会从主屏扬声器直接外放
   → 用 `PLAY_AUDIO=ignore` 静音，用 `TAKE_AUDIO_FOCUS` 在部分 ROM 上无效（MagicOS 实测无效）。
7. **`overlay_display_devices`（模拟副屏）会盖住主屏**，不是真正的后台
   → 这就是为什么本项目要用 `app_process` 自己建无界面虚拟屏。

## 已知限制

- **Shizuku 非 root 无法自启动**：手机重启或进程被杀后，必须用 adb 重新拉起一次
- 副屏 App 无法获得音频（`PLAY_AUDIO=ignore` 是刻意为之）
- 部分 App（如 B 站）首次启动会弹权限框，必须提前 `pm grant`
- `uiautomator dump` 只能 dump 默认屏，虚拟屏上的节点树拿不到 → 用抓帧 + OCR 替代

## License

MIT