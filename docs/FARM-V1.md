# 真机农场 v1：隐形副屏挂机回本（第 0 关 + 工程骨架）

## 1. 范围

本步只交付第 0 关与工程骨架：

- 探路机 `000` 的工具链：产出「任务名 / 入口路径 / 预期金币 / 是否需看广告 / 是否可能外跳 / 结论」对照清单（md + json）。
- 执行者引擎骨架：读白名单 + 当天班表，按档位执行，每步前做「画面认得吗 / 手机还扛得住吗」判断。
- 版本机制：`major.minor.patch`，候选 → 灰度（1 台）→ 全量 / 回滚，夜间升版窗口。
- 日报骨架：本地 md，可配置推飞书。
- 单元测试 + 离线自测入口。

**不做**：第 3 个 App、破滑块/人脸、网页监控大屏、自动扩白名单、真机 72h、修改现有 100 台生产环境、修改 `/etc` 或主屏 ESP32 相关配置。

## 2. 三条红线与实现位置

| 红线 | 实现 |
|---|---|
| 主屏零打扰 | 执行引擎只通过 `TaskDevice` 操作虚拟屏；画面出现外跳意图时在点击前拦截，记 `blocked_external_intent`（`farm/executor.py`） |
| 零声音 | 沿用宿主 `PLAY_AUDIO=ignore`；`farm/` 内无任何音频播放代码 |
| 不烧钱 | 识别只允许本地抓帧 / Tesseract / 模板；`farm/policy.py` + `scripts/check_no_paid_api.py` 做全仓库断言 |

## 3. 目录

```
farm/
├── config.py      # 点号配置 + 默认值 + 时间解析
├── events.py      # 结构化事件（need_human / rejected / blocked / skipped ...）
├── tiers.py       # full / safe / pause 判档（阈值可配）
├── whitelist.py   # 任务白名单，唯一授权来源；只有 retire，没有 add
├── schedule.py    # 每周班表（星期 / 时段 / App / 单班上限）
├── device.py      # TaskDevice 协议 + SimulatedDevice + Clock
├── probe.py       # 探路四类分流 + md/json 渲染
├── humanize.py    # 拟人行为引擎（节奏/几何/限速/作息/风控/日志/dry-run）
├── humanize_device.py # 拟人触摸门面 + adb/rish 触摸适配
├── touch_policy.py # 全仓库固定节奏/固定坐标断言
├── executor.py    # 班次执行、逐步校验、pause 暂停/续跑、提现接线
├── withdraw.py    # 只攒提醒 / 每日小额自动；风控即停
├── versioning.py  # SemVer、夜间窗口、灰度、监控、自动回滚
├── report.py      # 日报 markdown + 飞书推送（默认关闭）
├── policy.py      # 付费识别 API 断言
└── cli.py         # probe / report / tier / version / plan
```

配置与产物：

```
config/farm.json               # 全局阈值
config/tasks.*.json            # 白名单
config/schedule.json           # 班表
config/versions.json           # 版本表
config/probe_catalog.json      # 离线探路样例（标注 offline_fixture）
examples/daily_input.json      # 日报假数据
artifacts/                     # 自测生成的 md/json
```

## 4. 业务规则映射

### 4.1 白名单唯一授权

`Whitelist.authorize(task_id)` 只认任务清单里的 `id`：

- 清单外 → `not_in_whitelist`，执行器记 `rejected_not_in_whitelist`。
- 已停用 / 已摘除 → `disabled` / `retired`，同样拒绝并留痕。
- `Whitelist` 刻意**没有** `add` / `auto_add` 方法（单测断言），新条目只能人工维护。

### 4.2 三档降级

| 档位 | 触发 | 允许任务 |
|---|---|---|
| `full` | 温度/内存/卡顿均不超过 full 上限 | 全套，含激励广告与提现 |
| `safe` | 超过 full 但不超过 safe 上限 | 刷视频、关弹窗、签到、开宝箱；**不碰激励广告** |
| `pause` | 超过 safe 上限 | 停副屏、关副屏内 App；冷却后探测，恢复则自动续跑 |

阈值见 `config/farm.json` 的 `tiers.full` / `tiers.safe`，比较符为 `>`（等于阈值仍留在该档）。
`pause` 的冷却秒数与最大探测次数也可配；超时发 `tier_pause_timeout` + `need_human`。

### 4.3 探路四类分流

| 条件 | 结论 |
|---|---|
| 老任务连续 N 天 0 收益 | `auto_retire`，自动从白名单摘除并落盘 |
| 新增轻任务（刷视频/签到/开宝箱/关弹窗） | `candidate_gray`，先 1 台灰度 1~2 天 |
| 新 App | `candidate_new_app`，只产出候选，**绝不自动接入** |
| 需广告 / 外跳 / 下载风险 | `candidate_risk` + 风险说明，人工拍板 |

优先级：新 App → 老任务 0 收益 → 广告/外跳风险 → 新轻任务灰度 → 保留。
`N` 由 `probe.zero_revenue_days` 配置，默认 3。
真机探路使用 `python3 -m farm.cli probe --app douyin --apply-auto-retire` 时，
命中的老任务会由 `Whitelist.retire` 标记并写回 `config/tasks.douyin.json`；
候选任务只出现在报告的 `gray_plan` 中，绝不会被自动加入白名单。

### 4.4 版本

- 严格 `major.minor.patch`；必须大于当前版本才能进入候选。
- `start_gray` / `promote` 必须在夜间窗口（默认 03:00–04:00，可跨零点）。
- 灰度目标只能是 `001`~`100`；`000` 是探路机，拒绝。
- 灰度 24h 后才允许转全量；满 48h 未转全量由 `tick` 自动回滚。
- 转全量后 24h 内评估：收益跌幅、跳屏次数、卡顿超阈值 → 自动回滚上一版。
- 回滚是安全动作，任何时间允许。

### 4.5 其他硬规则

- 未知画面 → `skipped_unknown_ui`，绝不随机点击。
- 验证码 / 人脸 / 掉登录 → 暂停该 App + `need_human`（带机器编号）。
- 外跳意图 → 点击前取消 + `blocked_external_intent`。
- 提现：`remind_only` 只提醒；`daily_small_auto` 受单日上限约束；人脸/短信/风控 → 停 + 报警，不重试。
- 编号：`000` 探路机（不参与回本账），`001`~`100` 生产机；新机只填编号即可接入。

## 5. 真机接入点（第 1 关）

引擎只依赖 `farm.device.TaskDevice`：

```python
class TaskDevice(Protocol):
    def open_app(self, app: str) -> None: ...
    def inspect(self, app: str) -> ScreenState: ...   # 抓帧 + 本地 OCR/模板
    def perform(self, app: str, task: TaskEntry) -> StepResult: ...
    def close_app(self, app: str) -> None: ...
    def suspend_secondary(self) -> None: ...
    def resume_secondary(self) -> None: ...
```

真机适配层把 `inspect` 接到现有 VirtualDisplay 抓帧 + 本地 Tesseract；
`perform` 里的每一次滑动/点击必须经 `farm.humanize_device.HumanizedTouch`
（或 shell 里的 `farm.cli humanize --next`），**禁止**直接拼
`input -d <displayId> swipe/tap` 或写死 `sleep(3)`。**禁止**在该层调用任何云端识别服务。

## 6. 自测矩阵

`scripts/selftest.sh` 覆盖：

1. 三档切换（温度 / 内存 / 卡顿、边界值、自定义阈值）。
2. 白名单外任务拒绝 + 事件留痕。
3. 探路四类分流 + md 六列 / json 字段齐全。
4. 版本：夜间窗口、灰度、24h、48h 超时、收益下跌/跳屏/卡顿回滚。
5. 执行器：full / safe / pause、暂停续跑、未知画面、验证码、人脸、掉登录、外跳拦截。
6. 提现两种模式 + 风控停止。
7. 日报含「探路与版本」行。
8. 全仓库无付费识别 API / 云端凭据。
9. 拟人引擎：间隔对数正态（非均匀）、滑动距离 30%~80%、速度 300~900 px/s、
   1~2 帧缓动、长停顿 20~40 条一次、回看 5%、60 秒 ≤6 次、日上限 240 分钟、
   45 分钟分段休息、09:00–23:00 作息、每周随机休 1 天。
10. 风控：命中即降速 1/4 + 日上限减半；同任务连续 2 次停 2 小时；
    连续 3 次写 `RISK_HALT` 并当天停跑，不自动恢复。
11. 每动作 JSONL 字段齐全 + 日汇总（动作数/每分钟/间隔中位数/停顿/风控次数）。
12. dry-run 1 小时：触摸 ≤360、间隔中位数 5~15s、至少 1 次长停顿、60 秒窗口 ≤6。
13. 真机脚本接线：`artifacts/day-run/day_cruise.py` / `artifacts/safe-run/*`
    的 tap/swipe/drag 包装函数必须调用 `HumanizeRuntime`，且内部无固定 sleep；
    `humanize.enabled=false` 时拒绝启动，不回退旧节奏。

## 7. 运行与回滚

```bash
./scripts/selftest.sh            # 退出码 0 才算通过
```

发布方式：自测全绿后推送 `main`。本次不部署到 100 台生产环境，也不改动任何线上服务；
回滚只需 revert 对应 commit。

## 8. 拟人化操作引擎（防风控）

完整说明见 [`docs/HUMANIZE.md`](HUMANIZE.md)。一句话：

- 所有触摸节奏/几何/停顿/限速/作息/风控降速集中到 `farm/humanize.py`，
  业务代码只问「下一步动作 + 等多久」。
- 配置全部在 `config/farm.json` 的 `humanize` 节，改参数不改代码。
- 每次动作写 `artifacts/humanize/actions.jsonl`；`humanize --dry-run 3600`
  用虚拟时钟跑 1 小时并输出 DoD 断言。
- `scripts/auto_pool.sh` / `auto_dual.sh` / `auto_douyin_vd.sh` 的触摸已改为
  调用 `farm.cli humanize --next`；找不到引擎会报错并拒绝固定节奏触摸。
- 部署机的 `day_cruise.py` / `safe_lib.py` 已改为调用 `farm/real_runtime.py`；
  `humanize.enabled=false` / `FARM_HUMANIZE_ENABLED=0` 时直接拒绝启动。
- 回滚：`git revert <commit>`；运行时回滚为恢复旧脚本并删除
  `~/.farm-humanize.json`（下一次从新状态开始）。
