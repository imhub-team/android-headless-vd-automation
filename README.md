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
- **定时运行**：`crond`（runit 托管）+ `termux-wake-lock`

## 架构

```
┌──────────────────────────── Termux ────────────────────────────┐
│  crond (runit supervised)                                      │
│    └─ auto_pool.sh  ── 任务池调度                              │
│          │                                                     │
│          ├─ main_audio.sh   判断主屏是否在用声音               │
│          ├─ shot.sh   抓帧取证                                  │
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

## 真机农场 v1：隐形副屏挂机回本（第 0 关 + 工程骨架）

> 完整设计与验收说明见 [`docs/FARM-V1.md`](docs/FARM-V1.md)。
> 本仓库这一步交付的是**可离线自测的工程骨架**；真机跑 72 小时属于第 1 关人工验收，不在此范围。

### 机队编号

- `000` = **探路机**：另加的一台，只做探路 / 候选验证，**不参与回本账**。
- `001`~`100` = 生产机。**新机只填编号即可接入**（`--machine 0xx` / 班表 / 白名单都不需要改代码），
  编号会贯穿事件、日报和 `need_human` 报警。

### 三条红线（代码里是硬约束）

1. **主屏零打扰**：只操作虚拟屏；任何外跳意图在点击前拦截，记 `blocked_external_intent`。
2. **零声音**：沿用 `PLAY_AUDIO=ignore`；引擎不做音频播放。
3. **不烧钱**：画面识别只用本地抓帧 / 本地 OCR / 模板；`scripts/check_no_paid_api.py`
   会全仓库断言不存在付费识别 endpoint 或云端凭据。

### 自测（不依赖真机、不联网、60 秒内）

```bash
cd /root/android-headless-vd-automation
./scripts/selftest.sh
```

自测会跑单元测试、无付费识别 API 断言、固定节奏/固定坐标断言、拟人引擎
1 小时 dry-run，并生成：

- `artifacts/humanize/dry-run-3600s.json` / `.md`
- `artifacts/probe-douyin.md` / `probe-douyin.json`
- `artifacts/probe-kuaishou.md` / `probe-kuaishou.json`
- `artifacts/daily-report-YYYYMMDD.md`

> 探路产物默认由 `config/probe_catalog.json` 的**离线样例**生成，文件内会明确标注
> `offline_fixture`，不代表真机结论。真机探路需在第 1 关接入抓帧/OCR 适配层。

### 常用命令

```bash
# 按健康采样判档（full / safe / pause）
python3 -m farm.cli tier --temp 39 --mem 72

# 生成探路清单（md + json；离线夹具，不改白名单）
python3 -m farm.cli probe --app all

# 真机探路：连续 N 天 0 收益的老任务自动从白名单摘除并落盘
python3 -m farm.cli probe --app douyin --apply-auto-retire

# 生成日报（默认示例假数据；加 --push 才推飞书）
python3 -m farm.cli report --date 2026-12-04
python3 -m farm.cli report --date 2026-12-04 --push

# 版本机制（见下）
python3 -m farm.cli version --action status

# 用模拟设备跑一次班次，不接真机；--humanize 随机打散任务并接风控
python3 -m farm.cli plan --machine 001 --now 2026-12-04T10:00:00
python3 -m farm.cli plan --machine 001 --humanize --now 2026-12-04T10:00:00

# 拟人引擎：虚拟时钟 dry-run 1 小时（不 sleep、不碰真机）
python3 -m farm.cli humanize --dry-run 3600 --seed 20261205

# 拟人引擎：产出下一步动作（shell 适配层用；WAIT 是动作执行前的等待）
python3 -m farm.cli humanize --next --screen-height 1610 --display 12 --format shell

# 记录一次风控命中（设备异常 / 金币已领完 / 验证码 / 人脸 / 滑块）
python3 -m farm.cli humanize --risk "设备异常，领取失败" --task-id dy_open_chest

# 日汇总（--day 可只汇总某天）
python3 -m farm.cli humanize --summary artifacts/humanize/actions.jsonl --day 2026-12-08
```

飞书推送通过环境变量 `FARM_FEISHU_WEBHOOK` 配置，且只接受
`open.feishu.cn` / `open.larksuite.com` 域名；未配置时静默跳过。

### 拟人引擎（防风控）

PRD 第七节的落地：所有滑动/点击/停留由 `farm/humanize.py` 统一决策，
行为参数全部在 `config/farm.json` 的 `humanize` 节，改参数不改代码。

- 间隔对数正态 5~15s、距离 30%~80%、速度 300~900 px/s、1~2 帧缓动；
- 长停顿每 20~40 条一次、回看 5%、任意 60 秒触摸 ≤6 次；
- 09:00–23:00、单日 240 分钟、45 分钟一段、段间休息 10~15 分钟、每周随机休 1 天；
- 命中「设备异常 / 金币已领完 / 验证码 / 人脸 / 滑块」：间隔 ×4、日上限减半；
  同任务连续 2 次停 2 小时；连续 3 次写 `RISK_HALT` 当天停跑，不自动恢复；
- 每动作写 `artifacts/humanize/actions.jsonl`，并输出日汇总；
- `humanize.enabled` 默认 true；命令行 `--no-humanize` / 环境变量
  `FARM_HUMANIZE_ENABLED=0` 可覆盖。关闭后真机脚本直接停跑，不退回固定节奏。

完整参数、日志字段、真机接入和 dry-run 统计见
[`docs/HUMANIZE.md`](docs/HUMANIZE.md)。旧 shell 调度器的触摸已改为调用
`farm.cli humanize --next`；部署机上的 `day_cruise.py` / `safe_run` 已改走
`farm/real_runtime.py`。两处都是找不到引擎/开关关闭就报错。

### 升版规则（只在夜间）

- 版本号 `major.minor.patch`，候选 → 灰度（单台 `001`）→ 全量 / 回滚。
- **升版只在夜间窗口**，默认 `03:00–04:00`（`config/farm.json` 可配，支持跨零点）。
- 灰度至少观察 24h、最长 2 天；超时自动回滚。
- 全量后 24h 监控：收益下跌 / 跳屏 / 卡顿 → 自动回滚上一版。

```bash
# 03:30 的升版窗口内执行
python3 -m farm.cli version --action propose --version 1.0.1
python3 -m farm.cli version --action gray --version 1.0.1 --machine 001 --now 2026-12-05T03:30:00
python3 -m farm.cli version --action promote --version 1.0.1 --now 2026-12-06T03:30:00
python3 -m farm.cli version --action rollback --reason revenue_drop --now 2026-12-06T05:00:00
```

### 关键配置

| 文件 | 作用 |
|---|---|
| `config/farm.json` | 三档阈值、夜间窗口、监控阈值、提现模式、`humanize` 拟人参数 |
| `config/tasks.douyin.json` / `config/tasks.kuaishou.json` | 任务白名单（唯一授权来源） |
| `config/schedule.json` | 每周班表（星期 / 时段 / App / 单班任务上限） |
| `config/versions.json` | 版本表（当前 / 上一版 / 灰度状态） |

## License

MIT