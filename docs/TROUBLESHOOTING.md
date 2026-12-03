# 排障手册

日志位置：`~/vd-auto/logs/sched.log`（调度）、`/data/local/tmp/vd_headless.log`（虚拟屏进程）。

先跑一次自检，大多数问题它会直接指出来：

```bash
~/vd-auto/vd-auto check
```

---

## 1. `rish` 缺失或 `uid` 不是 2000

`vd-auto check` 报 `[FAIL] 找不到 ~/rish` 或 `rish 无法执行`。

**原因**：`rish` 是 Shizuku 提供的 shell 接入脚本，需要你手动准备。

**步骤**：

1. 装好 Shizuku，并通过 adb 启动它的 server（无需 root）：
   ```bash
   adb shell "$(pm path moe.shizuku.privileged.api | sed 's/package://;s/base.apk/lib\/arm64\/libshizuku.so/')"
   ```
   输出 `shizuku_server pid is XXXXX` 即成功。
2. 从 Shizuku APK 里取出 `rish` 与 `rish_shizuku.dex`（App 内有导出入口，或解包 APK 的 `assets/`）。
3. 放进 Termux 家目录并修正权限：
   ```bash
   cp rish rish_shizuku.dex ~/
   chmod 700 ~/rish
   chmod 400 ~/rish_shizuku.dex     # Android 14+ 强制要求 400
   ```
4. 在 Shizuku 弹窗里选「**始终允许**」，然后验证：
   ```bash
   ~/rish -c id     # 期望 uid=2000(shell)
   ```

> Shizuku 非 root 模式**不会开机自启**。手机重启后需要重新做第 1 步。

---

## 2. `crond` 不运行 / 定时任务不触发

```bash
sv status crond      # run: crond: (pid XXXX) 正常
sv up crond          # 没在跑就拉起来
```

- 用 `termux-services`（runit）托管，进程挂了会自动重启
- 手机息屏后被系统冻结：到「设置 → 电池 → 应用启动管理」把 Termux 设为手动管理、全部允许
- `termux-wake-lock` 可辅助，但荣耀/小米等 ROM 主要靠上面的白名单

---

## 3. 虚拟屏创建失败

`vd-auto check` 报 `虚拟屏创建失败`，或 `vd-auto run` 返回码 4。

排查顺序：

1. `/data/local/tmp/headless.dex` 是否存在（`bootstrap.sh` 第 6 步会部署）
2. 看进程日志：`tail -20 /data/local/tmp/vd_headless.log`
3. 常见错误：
   - `NoClassDefFoundError ... HeadlessVD$1` → dex 编译时漏了内部类，改用仓库的 `prebuilt/headless.dex`
   - `SecurityException: packageName must match the calling uid` → dex 版本过旧，用最新 prebuilt
   - `Can't create handler ... Looper` → 同上
4. 残留控制文件导致"秒退"：`/data/local/tmp/vd_stop.req` 若存在，新进程会立刻退出。
   ```bash
   ~/rish -c "rm -f /data/local/tmp/vd_stop.req"
   ```
   （注意必须用 `rish` 删，Termux 用户身份删不掉 shell 拥有的文件）

---

## 4. 切到副屏的 App 把权限弹窗顶到主屏

现象：`SWITCH` 之后主屏突然变成 `com.android.permissioncontroller`。

解决：把该任务在 `config/tasks.conf` 里的第 5 个字段设为 `1`（`ensure_perms`），下次切换前会先补运行时权限。

如果补完仍弹（比如首次启动的用户协议、青少年模式），需要人工在主屏点一次，之后就不会再弹。

---

## 5. 副屏 App 没有声音 / 主屏音乐被打断

- 副屏 App 本来就不该出声：`AUDIO_FOLLOW=1` 会给副屏 App 设 `PLAY_AUDIO=ignore`
- 主屏音乐被 duck（短暂压低）：某些 ROM 不执行 `TAKE_AUDIO_FOCUS` appop，无法完全阻止；调度器检测到主屏在用声音时会主动停掉副屏 App 并等待
- 想彻底关掉音频跟随：`config.env` 里 `AUDIO_FOLLOW=0`

---

## 6. Android 版本差异

`vd-auto check` 会打印 SDK 版本：

| SDK | 说明 |
|---|---|
| ≥ 34 | 完整支持（开发验证环境：Android 15 / SDK 35）|
| 30–33 | 大部分可用；`pm grant` 的媒体权限名不同（`READ_EXTERNAL_STORAGE` 而非 `READ_MEDIA_*`）|
| < 30 | 虚拟屏 API 行为不同，未验证 |

---

## 7. 任务池里的 App 被跳过

日志出现 `TASK-SKIP: <pkg> 未安装`。检查包名：

```bash
pm list packages | grep <关键字>
```

注意有些 App 有多个包名（如 B 站 `tv.danmaku.bili`，小红书 `com.xingin.xhs`）。

---

## 8. 怎么完全卸载

```bash
~/vd-auto/vd-auto cron off
sv down crond                 # 如果不再需要定时
rm -rf ~/vd-auto
rm -f /data/local/tmp/headless.dex /data/local/tmp/vd_*.req /data/local/tmp/vd_headless.log
```

音频权限也会在每轮结束时还原成 `default`，不会残留。