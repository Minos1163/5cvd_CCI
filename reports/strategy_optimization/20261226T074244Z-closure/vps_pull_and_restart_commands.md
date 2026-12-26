# VPS 拉取与受控重启命令清单（分支 `20261226`）

> 安全纪律（必须遵守）：
> 1. 先执行 **A. 只读核查** 并把输出发回；其中 AB override、工作树脏状态、实际 systemd/cron 命令行在核查前全部为 UNKNOWN。
> 2. 若 `ab_switch_state.json` 的 `paper_exit_mode_override` 为 `trend_capture`：**不要删除或编辑状态文件**（item 204–205），先停止自动处置并报告主理人；新代码已保证 override 不再影响主账本。
> 3. **B. 拉取代码** 若发现 tracked 文件脏改动，禁止直接 `git checkout --` 或 `git reset --hard` 丢弃，先归档 diff。
> 4. **C. 重启 dry-run 必须由主理人显式批准后执行一次**（item 570–571）。重启不得夹带任何 P2 策略参数修改，不开启 R-19 数据硬门。
> 5. readiness 红灯（当前 W_full 为 `NEGATIVE_EXPECTANCY` / 运行期成本 `NOT_RUN`）**属预期诚实结果**：它只禁止 LIVE 晋级，绝不停止 PAPER dry-run 采集（item 255–256, 578–579）。

## A. 重启前只读核查（无任何写副作用，可在未批准重启时先做）

```bash
cd /root/AIBOT

# A1. 分支、HEAD 与脏工作树来源核查（vps_dirty_tree_status 证据）
git rev-parse --abbrev-ref HEAD
git rev-parse HEAD
git status --short
git diff --stat

# A2. 只读定位并核查 AB 状态文件（ab_state_readback_status 证据）
# 默认代码路径 state_dir=/root/AIBOT/state/paper → paper_ab_state_dir=/root/AIBOT/state/paper/paper_ab；
# 同时兼容 --paper-state-dir / --output-dir 指定的位置，统一用只读 find 搜索：
find /root/AIBOT -type f \( -name ab_switch_state.json -o -name ab_report_state.json \) -print
/root/anaconda3/bin/python - <<'PY'
import hashlib, json
from pathlib import Path
root = Path("/root/AIBOT")
found = sorted(set(list(root.rglob("ab_switch_state.json")) + list(root.rglob("ab_report_state.json"))))
print("found_files:", [str(p) for p in found])
for p in found:
    b = p.read_bytes()
    d = json.loads(b.decode("utf-8"))
    if p.name == "ab_switch_state.json":
        keys = ["paper_exit_mode_override", "qualifying_streak", "report_count"]
        print(json.dumps({"path": str(p), "sha256": hashlib.sha256(b).hexdigest(), "fields": {k: d.get(k) for k in keys}}, ensure_ascii=False))
    else:
        print(json.dumps({"path": str(p), "sha256": hashlib.sha256(b).hexdigest(), "top_keys": sorted(d.keys())[:20]}, ensure_ascii=False))
PY

# A3. 实际运行进程、systemd unit 与 cron/supervisor 真实命令行（item 540–542）
ps -eo pid,lstart,args | grep -E "run_live_dry_run|healthcheck" | grep -v grep
systemctl list-units --all | grep -Ei "ai300|dry|aibot"
systemctl cat ai300-dry-run.service aibot.service 2>/dev/null || true
systemctl show ai300-dry-run.service -p ExecStart -p WorkingDirectory -p Restart -p Environment 2>/dev/null || true
crontab -l 2>/dev/null | grep -Ei "healthcheck|ai300|dry_run|python" || true

# A4. 当前 health.json 的 liveness（部署新代码前用当前代码旧参数仅作运行状态记录；新代码部署后再跑分离模式）
/root/anaconda3/bin/python - <<'PY'
import json
from pathlib import Path
paths = sorted(Path("/root/AIBOT/logs").glob("2026-*/**/health.json"), key=lambda p: p.stat().st_mtime)
if paths:
    p = paths[-1]
    d = json.loads(p.read_text(encoding="utf-8"))
    print("latest_health:", p, {k: d.get(k) for k in ("cost_state", "criterion_version", "data_health", "strategy_verdict")})
PY
```

## B. 拉取分支 `20261226` 代码与部署前自检（不重启进程）

```bash
cd /root/AIBOT

# B1. 若 A1 显示 tracked 文件有未提交改动，先备份归档到 /tmp（不删除、不覆盖状态文件与账本）：
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p /tmp/ai300_pre_20261226_$STAMP
git status --short > /tmp/ai300_pre_20261226_$STAMP/git_status_before.txt
git diff > /tmp/ai300_pre_20261226_$STAMP/tracked_changes.patch
cp -a configs/entry_chain.dry_run_regime_shadow.json /tmp/ai300_pre_20261226_$STAMP/regime_shadow_config.bak.json

# 若有 tracked 脏改动，先人工审阅 /tmp/ai300_pre_20261226_$STAMP/tracked_changes.patch；
# 确认与本分支改动无冲突或完成 stash（tracked only，不含 untracked 数据）后再继续：
# git stash push -m "pre-20261226-closure-$STAMP"   # 仅在有未提交 tracked 改动且确认需要时手工执行

# B2. 拉取并切到 20261226（ff-only 保证不产生意外合并 commit）
git fetch origin 20261226
git checkout 20261226
git pull --ff-only origin 20261226
git rev-parse HEAD

# B3. 验证生产 config 与锁定 v2 预注册文件 SHA256 完全未变（必须与下面期望值精确相等）
sha256sum configs/entry_chain.dry_run_regime_shadow.json
# 期望：b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea
sha256sum docs/plans/ai300_oos_prereg_v2.json
# 期望：caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560

# B4. 运行关键 P0/P1 回归测试（离线，不碰生产账本）
/root/anaconda3/bin/python -m pytest \
  tests/test_main_ledger_guard_r00.py \
  tests/test_cost_headroom_sign_v2.py \
  tests/test_paper_lifecycle_p1.py \
  tests/test_market_data_health.py \
  tests/test_pit_audit.py \
  tests/test_reason_codes_v2.py \
  tests/test_validator_governance.py \
  tests/test_prereg_v2.py \
  -q
```

## C. 一次受控重启（**必须取得主理人显式批准后再执行**，默认 unit `ai300-dry-run.service`）

> 若 A3 显示实际承载 dry-run 的 unit 不是 `ai300-dry-run.service`（例如 `aibot.service` 或非 systemd 托管），
> 先把下面的 `UNIT=ai300-dry-run.service` 改为实际 unit，并把完整命令行发回确认，**只重启一次**。

```bash
cd /root/AIBOT
UNIT=ai300-dry-run.service

# C1. 重启前冻结基线快照（只读记录）
systemctl is-active "$UNIT"
ps -eo pid,lstart,args | grep run_live_dry_run | grep -v grep > /tmp/pre_restart_ps_$(date -u +%Y%m%dT%H%M%SZ).txt
find /root/AIBOT/logs -name summary.json -printf '%T@ %p\n' | sort -n | tail -1

# C2. 主理人批准后执行唯一一次受控重启
sudo systemctl restart "$UNIT"

# C3. liveness 必须正常（item 577）
sleep 25
systemctl is-active "$UNIT"
systemctl status "$UNIT" --no-pager -n 30
journalctl -u "$UNIT" --since "3 minutes ago" --no-pager | tail -n 80

# 确认新一轮 runtime.out 出现 process_start 且 config_sha256 未变、仍走 regime_shadow / conservative / 10s：
grep -h "process_start" logs/$(date -u +%Y/%Y-%m-%d)/runtime.out*.log 2>/dev/null | tail -n 5 || \
  tail -n 80 $(ls -t logs/2026-*/*/runtime.out*.log 2>/dev/null | head -n 3) | grep -E "process_start|config|tier|exit_mode" | tail -n 20

# C4. 新版 healthcheck liveness 与 readiness 分开执行、分开记录（item 254, 577–579）
# 自动定位最新 health.json：
HEALTH_JSON=$(/root/anaconda3/bin/python -c 'from pathlib import Path; ps=list(Path("/root/AIBOT/logs").glob("2026-*/**/health.json")); print(max(ps, key=lambda p: p.stat().st_mtime) if ps else "")')
echo "HEALTH_JSON=$HEALTH_JSON"

# liveness：进程新鲜度/文件回读/安全开关；readiness 不通过不得停 PAPER 进程
/root/anaconda3/bin/python scripts/vps_dry_run_healthcheck.py \
  --config configs/entry_chain.dry_run_regime_shadow.json \
  --mode liveness --health-json "$HEALTH_JSON"
echo "liveness_exit_code=$?"

# readiness（当前预期 exit 1，属诚实 FAIL，绝不用 schema-only 冒充 PASS）
/root/anaconda3/bin/python scripts/vps_dry_run_healthcheck.py \
  --config configs/entry_chain.dry_run_regime_shadow.json \
  --mode readiness --health-json "$HEALTH_JSON" --window W_full
echo "readiness_exit_code=$? (expected non-zero now; paper_collection_allowed must remain true)"

# C5. manifest 四个强制字段核验（item 575–576），且 config_sha256 不变
/root/anaconda3/bin/python - <<'PY'
import json
from pathlib import Path
logs = Path("/root/AIBOT/logs")
ms = sorted(logs.glob("2026-*/*/summary.json"), key=lambda p: p.stat().st_mtime)
if ms:
    p = ms[-1]
    d = json.loads(p.read_text(encoding="utf-8"))
    blob = json.dumps(d, ensure_ascii=False)
    for k in ("main_ledger_exit_mode_guard", "lifecycle_caliber_version", "data_gate_version", "reason_schema_version", "exit_reason_schema_version", "main_ledger_exit_mode"):
        print(k, "present_in_summary=", k in blob)
    print("summary_path=", p)
PY

# C6. QNT 池外追赶与主账本 exit_mode 只读核查（不手工改账本）
/root/anaconda3/bin/python - <<'PY'
import json
from pathlib import Path
# 主 state/paper 或最新日期目录下的 paper_positions.json：
cands = [Path("/root/AIBOT/state/paper/paper_positions.json")] + list(Path("/root/AIBOT/logs").glob("2026-*/*/paper_positions.json"))
cands = [p for p in cands if p.exists()]
p = max(cands, key=lambda x: x.stat().st_mtime)
d = json.loads(p.read_text(encoding="utf-8"))
q = d.get("QNTUSDT")
print("positions_file=", p)
print("open_position_keys=", list(d.keys()))
if q:
    print("QNT position:", {k: q.get(k) for k in ("last_price", "last_processed_kline_ts", "remaining_fraction", "stop_price", "stop_provenance", "exit_mode")})
PY
```

## D. 重启后观察纪律与回滚预案

- **冻结基线观察段（item 580, 586–587）**：记录重启后第一条 `process_start` 行的 Unix 时间戳为 `v2_restart_process_start_unix`。
  - 按已锁定 `docs/plans/ai300_oos_prereg_v2.json` 的 `start_rule`：`start_ts` = 首个满足 `open_time >= max(locked_at_unix, v2_restart_process_start_unix)` 的 15m bar `open_time`（其中 `locked_at_unix = 1798267750`）。
  - 14 天固定行政窗口 `[start_ts, start_ts + 14*86400)`，结束后 +48h 宽限一次性读确认性 H1/H4/H5（m=3 Holm）。
  - 观察段内不开启任何 P2 候选、不开启 R-19 数据硬门、不把 S1/S2/S3 拼入 OOS、不改任何策略参数。
  - R-18 影子健康数据继续累计满 1 周后，单独评估误报率再讨论 R-19（期间硬门保持关闭）。
- **readiness 红灯处理**：只记录，不停止 dry-run，不在 supervisor/systemd 中用 readiness 作为进程存活依赖。
- **回滚触发条件**：主账本 `exit_mode` 与 config 不一致、池外持仓新开仓或退出中断、保本止损再次计入初始止损冷却/熔断、liveness 持续 FAIL、开关关闭 replay 失配。
- **受控回滚命令（需主理人再次批准）**：
  ```bash
  cd /root/AIBOT
  git revert <本次20261226提交SHA>   # 或在人工核对后 git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <回滚源码文件>
  # 不删除、不覆盖 ab_switch_state.json、paper_trades.jsonl 或 paper_positions.json
  sudo systemctl restart "$UNIT"
  ```
