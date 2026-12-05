# 拟人化操作引擎（防风控）

## 1. 为什么

PRD 第七节要求"像真人、不像机器"。旧实现把滑动/点击写成固定节奏
（`sleep(3)`、`TICK + RANDOM % 3`、固定坐标连点），2026-12-05 实测一天就把
账号刷成「设备异常 + 广告单价 58→18」。本引擎只做一件事：

> 所有触摸操作都交给一个可配置的拟人引擎，统一产出「下一步动作 + 等待多久」。

## 2. 边界

- **不接真机长跑**：本步只做引擎、单测、dry-run；真机 72h 另开单。
- **不改任务业务逻辑**：广告/视频/宝箱的判定、白名单、档位、提现逻辑不变。
- **不破解验证码/人脸**：读到这些信号只降速、熔断、报警。
- **不引入付费依赖**：纯 Python 标准库。

## 3. 结构

```
业务适配层（真机 / shell）
        │  只问：下一步做什么？等多久？
        ▼
farm/humanize.py      HumanizeEngine → Action(kind, params, wait_s, touch)
        │
        ├── farm/humanize_device.py  HumanizedTouch / AdbTouchDevice / ScriptedTouch
        ├── farm/touch_policy.py     全仓库固定节奏/固定坐标断言
        └── farm/cli.py humanize     dry-run / --next / --risk / --summary / --status
```

- `wait_s` 的语义是**从这一刻到动作执行**的等待；调用方先 `sleep(wait_s)`，
  再执行 `Action.command()` / `HumanizedTouch` 的触摸。
- `Action.touch=True` 表示这个动作会产生触摸（`swipe_up` / `swipe_down` / `tap`）；
  `watch` / `long_pause` / `segment_rest` 不产生触摸。
- 引擎不直接碰 adb；真机适配层只实现 `TouchDevice.swipe/tap/screen_size`。

## 4. 行为参数（`config/farm.json` → `humanize`）

| 参数 | 默认 | 说明 |
|---|---|---|
| `enabled` | true | 总开关；false 时真机脚本拒绝启动，禁止退回固定节奏 |
| `swipe_interval_min_s` / `max_s` | 5 / 15 | 滑动间隔，对数正态（中位数 `sqrt(min*max)`） |
| `swipe_interval_sigma` | 0.25 | 对数正态 sigma；禁止均匀分布 |
| `swipe_distance_min_ratio` / `max_ratio` | 0.30 / 0.80 | 滑动距离占屏幕高度比例 |
| `swipe_speed_min_px_s` / `max_px_s` | 300 / 900 | 滑动速度 |
| `swipe_ease_frames_min/max` | 1 / 2 | 起止缓动帧数 |
| `stay_min_s` / `max_s` | 8 / 30 | 单条停留 |
| `stay_video_ratio` / `stay_jitter` | 0.95 / 0.15 | 与视频时长自适应 + 抖动 |
| `long_pause_every_min/max` | 20 / 40 | 每 N 条插入一次长停顿 |
| `long_pause_min_s` / `max_s` | 30 / 120 | 长停顿（走神）时长 |
| `replay_probability` | 0.05 | 上滑后回看前一条的概率 |
| `rate_limit_window_s` / `max_touches` | 60 / 6 | 任意 60 秒触摸 ≤6 次 |
| `active_start` / `active_end` | 09:00 / 23:00 | 作息 |
| `daily_cap_minutes` | 240 | 单日时长上限 |
| `segment_minutes` | 45 | 分段长度 |
| `segment_rest_min_s` / `max_s` | 600 / 900 | 段间休息 10~15 分钟 |
| `weekly_rest_enabled` / `count` | true / 1 | 每周随机休 1 天 |
| `risk_task_streak` / `risk_halt_streak` | 2 / 3 | 同任务 2 次 / 全局连续 3 次 |
| `risk_pace_factor` / `risk_daily_cap_factor` | 4 / 0.5 | 命中后间隔 ×4、日上限减半 |
| `risk_task_cooldown_hours` | 2 | 同任务熔断 2 小时 |

改配置即可调参，不需要改代码；单测 `test_config_override_changes_distribution`
和 `test_dry_run_respects_custom_config` 覆盖了这一点。

开关优先级：命令行 `--no-humanize` / `--humanize` > 环境变量
`FARM_HUMANIZE_ENABLED` > `config/farm.json` 的 `humanize.enabled`。
关闭后 `humanize --next/--risk/--status` 返回非 0 且不写状态；真机脚本收到后
直接停跑，**不会**静默退回固定 sleep/固定坐标。dry-run 是离线仿真，不受开关影响。

> 由于「60 秒 ≤6 次」等价于平均最小间距 10 秒，引擎额外强制最小间距
> `60/6=10s`，避免"5 秒连点 6 次、再歇 35 秒"的机器式爆发。因此稳态下
> 间隔中位数落在 10 秒附近，仍满足 5~15 秒的验收范围。

`HumanizeRuntime.drag(y1, y2)` 用于任务中心这类需要精确滚动距离的页面：
起止 y 由页面布局给出（可能小于屏幕高度 30%），但 x、速度、时长、缓动、
间隔、60 秒限速、长停顿仍全部由引擎决定。它和 `next_tap` 一样计入触摸历史。

## 5. 风控自适应

`HumanizeEngine.note_risk()` / `Executor.observe_screen()` 识别：

| 文案 | signal |
|---|---|
| 设备异常 | `device_abnormal` |
| 金币已领完 | `coins_exhausted` |
| 验证码 | `captcha` |
| 人脸 / 刷脸 | `face` |
| 滑块 | `slider` |

命中任一：

1. **立即**把节奏降到 1/4：间隔 ×4、日上限减半（当天保持，不自动恢复）。
2. 同一任务连续 2 次：该任务停 2 小时；期间 `order_tasks` 只排其它任务。
3. 连续 3 次（跨任务累计、成功一次会清零）：写 `RISK_HALT`，当天停止全部任务；
   `next_swipe` 返回 `risk_halt`，`Executor` 收到后 `break`，不会自动恢复。
4. 第二天 `_roll_day` 重置当天熔断/降速；任务冷却按绝对时间自然过期。

## 6. 可观测

每个动作一行 JSONL（默认 `artifacts/humanize/actions.jsonl`）：

```json
{"ts":"2026-12-08T09:00:10.931","action":"swipe_up","params":{"x":360,"y1":1300,"y2":420,"distance_px":880,"distance_ratio":0.5466,"speed_px_s":612.3,"duration_ms":1437,"ease_in_frames":1,"ease_out_frames":2,"frame_ms":16},"page":"feed","coins_before":1200,"coins_after":1500,"risk_flag":false}
```

必填字段：`ts, action, params, page, coins_before, coins_after, risk_flag`
（风控动作额外带 `task_id`）。

日汇总：

```bash
python3 -m farm.cli humanize --summary artifacts/humanize/actions.jsonl \
  --day 2026-12-08 --out artifacts/humanize/daily-summary.md
```

包含：动作数、触摸数、每分钟次数、间隔中位数/范围、60 秒窗口最大触摸、
长停顿次数、分段休息次数、命中风控次数、`RISK_HALT` 次数。

## 7. dry-run（1 小时，虚拟时钟）

```bash
python3 -m farm.cli humanize --dry-run 3600 --seed 20261205
```

当前默认配置 + seed 20261205 的结果：

| 指标 | 值 |
|---|---|
| 动作数 | 269 |
| 触摸数 | 260（≤360） |
| 每分钟触摸 | 4.333 |
| 间隔中位数 | 10.0s（5~15） |
| 60 秒窗口最大触摸 | 6 |
| 长停顿次数 | 8 |
| 分段休息次数 | 1 |
| 命中风控 / RISK_HALT | 0 / 0 |

输出文件：`artifacts/humanize/dry-run-3600s.json` / `.md`。
`ok=false` 时 CLI 退出码为 1，`scripts/selftest.sh` 会直接失败。

## 8. 真机接入

### Python 适配层

仓库内的适配层是 `farm/humanize_device.py`：
`AdbTouchDevice` 只执行引擎算好的 swipe/tap；`HumanizedTouch` 提供
`swipe()/tap(x,y)/watch()` 门面。

部署机上的 `artifacts/day-run/day_cruise.py`、`artifacts/safe-run/safe_lib.py`
使用 `farm/real_runtime.py` 的 `HumanizeRuntime`：

```python
from farm.real_runtime import HumanizeRuntime
runtime = HumanizeRuntime(ROOT, shell=lambda cmd: sh(*cmd.split()),
                          screen_size=(720, 1610), page="task_center")
runtime.tap(617, 1187)   # 坐标来自本地 OCR；间隔/限速/风控由引擎决定
runtime.drag(1100, 650)  # 任务中心滚动：起止 y 来自布局，x/速度/时长由引擎决定
runtime.watch(20)        # 单条停留 8~30s，与视频时长自适应
```

`HumanizeRuntime` 启动时读取 `humanize.enabled`；false/配置缺失直接抛
`HumanizeUnavailable`。风控/作息/日上限/周休抛 `HumanizeHalt` 让脚本停机；
45 分钟分段休息会睡满后自动重试。状态默认写 `~/.farm-humanize.json`，
可用 `FARM_HUMANIZE_STATE` / `FARM_HUMANIZE_JSONL` 覆盖。

### shell 适配层

`scripts/auto_pool.sh` / `auto_dual.sh` / `auto_douyin_vd.sh` 已改为：

```bash
humanize_next "feed" "$VID"
```

内部调用 `python3 -m farm.cli humanize --next ... --format shell`，解析
`SWIPE/TAP` 与 `WAIT`，先 sleep 再执行 `rish -c "<input 命令>"`。
找不到引擎时**报错退出，不再回退到固定节奏**。

风控文案由适配层在 OCR 到关键词时调用：

```bash
python3 -m farm.cli humanize --risk "设备异常，领取失败" --task-id dy_open_chest
```

## 9. 自测与回滚

```bash
./scripts/selftest.sh
```

覆盖全部单测 + 无付费 API 断言 + 固定节奏断言 + 真机脚本接线断言
（`scripts/check_real_device_touch.py`，检查 day_cruise / safe_run 的
`tap/swipe/drag` 包装函数必须调用 `HumanizeRuntime`，且内部无固定 sleep）
+ 1 小时 dry-run + 探路/日报。当前耗时约 2 秒（上限 60 秒）。

回滚：

```bash
# 1) 先停真机脚本（开关 false 时它们会拒绝启动，不会退回固定节奏）
export FARM_HUMANIZE_ENABLED=0
# 2) 代码回滚
git revert <commit>
# 3) 清掉运行时状态，避免旧状态影响新版本
rm -f ~/.farm-humanize.json artifacts/humanize/state.json
```
