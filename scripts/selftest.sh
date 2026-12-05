#!/usr/bin/env bash
# 不依赖真机 / 不联网 / 60 秒内跑完的自测入口（DoD 第 1 条）。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1

START="$(date +%s)"
TMP_WHITELISTS="$(mktemp -d)"
trap 'rm -rf "$TMP_WHITELISTS"' EXIT

echo "==> [1/7] 单元测试（不接真机、不联网）"
python3 -m unittest discover -s tests -t . -v

echo "==> [2/7] 全仓库断言：无付费识别 API / 云端识别凭据"
python3 scripts/check_no_paid_api.py

echo "==> [3/7] 全仓库断言：触摸必须走拟人引擎"
python3 scripts/check_no_hardcoded_touch.py

echo "==> [4/7] 真机执行脚本断言：触摸必须走拟人引擎"
python3 scripts/check_real_device_touch.py

echo "==> [5/7] 拟人引擎 dry-run 1 小时（虚拟时钟）"
python3 -m farm.cli humanize --dry-run 3600 --seed 20261205 --out-dir artifacts/humanize

echo "==> [6/7] 生成探路清单（探路机 000，临时白名单验证自动摘除）"
for app in douyin kuaishou; do
  cp "config/tasks.$app.json" "$TMP_WHITELISTS/tasks.$app.json"
  python3 -m farm.cli probe \
    --app "$app" \
    --whitelist "$TMP_WHITELISTS/tasks.$app.json" \
    --apply-auto-retire \
    --now "2026-12-04T10:00:00" \
    --out-dir artifacts
done

echo "==> [7/7] 生成日报"
python3 -m farm.cli report \
  --date "2026-12-04" \
  --now "2026-12-04T23:50:00" \
  --out "artifacts/daily-report-20261204.md"

python3 - <<'PY'
import json
import pathlib

dry_path = pathlib.Path("artifacts/humanize/dry-run-3600s.json")
assert dry_path.exists(), dry_path
dry = json.loads(dry_path.read_text(encoding="utf-8"))
summary = dry["summary"]
assert dry["ok"], dry["invariants"]
assert summary["touches"] <= 360, summary
assert summary["median_interval_s"] is not None, summary
assert 5.0 <= summary["median_interval_s"] <= 15.0, summary
assert summary["long_pause_count"] >= 1, summary
assert summary["max_touches_per_60s"] <= 6, summary
assert dry["config"]["swipe_interval_s"] == [5.0, 15.0], dry["config"]
print(
    "    dry-run: touches={touches} median={median}s long_pause={pause} max60={max60}".format(
        touches=summary["touches"],
        median=summary["median_interval_s"],
        pause=summary["long_pause_count"],
        max60=summary["max_touches_per_60s"],
    )
)
PY

python3 - <<'PY'
import json
import pathlib

root = pathlib.Path("artifacts")
required = {
    "task_name",
    "entry_path",
    "expected_coins",
    "needs_ad",
    "external_risk",
    "conclusion",
}
for app in ("douyin", "kuaishou"):
    json_path = root / f"probe-{app}.json"
    md_path = root / f"probe-{app}.md"
    assert json_path.exists(), json_path
    assert md_path.exists(), md_path
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["probe_machine"] == "000", data["probe_machine"]
    assert data["entries"], "探路清单不能为空"
    for entry in data["entries"]:
        missing = required - set(entry)
        assert not missing, f"{app} 缺少字段: {missing}"
    assert data["auto_retire_applied"], f"{app} 未执行 auto_retire"
    md = md_path.read_text(encoding="utf-8")
    for column in ("任务名", "入口路径", "预期金币", "需否广告", "外跳风险", "结论"):
        assert column in md, f"{md_path} 缺少列: {column}"
    assert "已自动摘除" in md, f"{md_path} 未体现自动摘除"
    print(f"    {json_path}: {data['summary']['total']} 条，字段齐全，自动摘除已落盘")

report = root / "daily-report-20261204.md"
assert report.exists(), report
text = report.read_text(encoding="utf-8")
assert "探路与版本" in text, "日报缺少探路与版本"
print(f"    {report}: 含探路与版本行")
PY

ELAPSED="$(( $(date +%s) - START ))"
if [ "$ELAPSED" -gt 60 ]; then
  echo "SELFTEST FAILED: 用时 ${ELAPSED}s，超过 60s 上限" >&2
  exit 1
fi
echo "SELFTEST OK: 单测全绿，产物已生成，用时 ${ELAPSED}s"
