# Phase 0 初始仓库与运行现场只读盘点（2027-01-01 任务包 1）

> 盘点原则：**完全离线、只读**；未连接交易所写接口、未下单、未重启任何线上进程（`vps_restarted=false`）、未修改任何生产代码/配置/日志或预注册文件。
> 证据分级标签：`【代码事实】`（从源码静态读取/AST 核验）、`【配置声明】`（配置文件/预注册/参数声明）、`【日志实跑】`（原始运行落盘日志或报告实测复算）、`【未能确认】`（现场未记录、无法事后无损还原）。

## 1. 工作区、分支、HEAD 与远端

| 项目 | 实测值 | 证据等级 |
| --- | --- | --- |
| `pwd` | `/d/AIDCA/AI300-fwdlib`（Windows 路径 `D:\AIDCA\AI300-fwdlib`） | 【代码事实】 |
| `git rev-parse --show-toplevel` | `D:/AIDCA/AI300-fwdlib` | 【代码事实】 |
| `git branch --show-current` | `20270101`（开工第一步即核验为该分支，未自行 checkout/reset） | 【代码事实】 |
| 任务包 BASE SHA（`5aa9a8f`） | `5aa9a8fb80bee2ce5f198556411ce7f5de6802db` | 【代码事实】 |
| 生成本文时的 `git rev-parse HEAD`（初稿盘点快照） | `5aa9a8fb80bee2ce5f198556411ce7f5de6802db`（本文与产物首次提交 `10bfdac` 及 reviewer 修复提交后 HEAD 已前移，属本轮白名单提交；F01 封存时点 HEAD 与进程重启时的运行 commit `9814ae6` 是更早的历史封存点，另见 §3） | 【代码事实】 |
| `git remote get-url origin` | `https://github.com/Minos1163/5cvd_CCI.git` | 【代码事实】 |
| 受保护路径 `git diff 5aa9a8f` | `src/`、`configs/`、`scripts/run_live_dry_run.py`、`scripts/vps_dry_run_healthcheck.py`、`scripts/analysis/opt20261226/exit_sim.py`、`docs/plans/ai300_oos_prereg_v2.json`/`.md` 全部 **0 diff**（reviewer 修复轮亦将 `reports/analysis/`、`reports/strategy_optimization/` 纳入实测保护路径） | 【代码事实】 |

### 1.1 `git status --short` 现场分类（生成时刻快照）

- **已跟踪文件修改（tracked modified）= 0**：`git status --short` 中没有任何 ` M`/`M ` 行，即未改动任何已跟踪生产/测试/文档文件；新增文件均先以 untracked 形式出现，随后按任务书白名单精确暂存提交。
- **本轮新增任务产物（提交时按精确白名单纳入，其余 untracked 绝不动）**：
  - `scripts/analysis/opt20270101/` 下 5 个 `.py`（`__init__.py`、`baseline_reproduction.py`、`manifest_binding_sidecar.py`、`reason_provenance_audit.py`、`ledger_isolation_audit.py`）
  - `tests/test_opt20270101_baseline_audits.py`
  - `docs/research/20270101_initial_repo_inventory.md`（本文）
  - `research/strategy_brainstorm_20270101/oos_deviation_log.jsonl`
  - `reports/research/` 下 5 个 JSON + 1 个 CSV（被 `.gitignore` 的 `/reports/` 忽略，故不在普通 `git status --short` 列出，提交时用 `git -c core.autocrlf=false add -f <精确路径>` 白名单加入）
- **历史遗留 untracked 文件（共 26 个，全程不修改、不删除、不提交）**：实测 `git -c core.quotepath=false ls-files --others --exclude-standard` 中非本轮产物项为：
  - `configs/entry_chain.dry_run - 副本.json`、`configs/trading_config_fund_flow.json`（注意：虽然位于 `configs/` 目录下，它们是历史未跟踪文件而非受保护的已跟踪配置；`git diff 5aa9a8f -- configs/` 为空）
  - `docs/2026-11-21-deep-research-report.md`、`docs/2026-11-29-deep-research-report.md`、`docs/2026-12-05-gemini建议.md`、`.txt`、`docs/2026-12-12_AI300_12-05窗口盈亏归因与外部建议综合.md`
  - `docs/AI300_strategy_optimization_recommendations_20261212.md`、`docs/_facts_brief_20261212.md`
  - `docs/analysis/` 下 11-21、11-22、11-29、12-05 四份历史分析文档（untracked）
  - `docs/audit/config-wiring-20261205.json` / `.md`、`docs/plans/2026-12-05-liquidity-and-concurrency.md`
  - `scripts/analysis/` 下历史 untracked 脚本 10 个：`entry_position_probe_20261205.py`、`ledger_audit_20261117.py`、`ledger_audit_20261119.py`、`research_probe_20261129.py`、`restart_attribution_20261121.py`、`restart_attribution_20261122.py`、`restart_attribution_20261205.py`、`restart_attribution_20261212.py`、`restart_counterfactual_20261205.py`、`restart_counterfactual_20261212.py`
- **gitignored 文件（不进 `git status --short`，亦不提交）**：`logs/`、`.venv/`、`.workbuddy/`（含本轮 RED/GREEN 日志 `.workbuddy/tdd_task1/` 与 F09 脚本 `.workbuddy/weekly_0101/build_deliverables.py`）、`.pytest_cache/` 等。

### 1.2 远端仓库与任务书 §3.10 口径差异说明

- 【代码事实】本仓库 git remote 为 `https://github.com/Minos1163/5cvd_CCI.git`（账户 `Minos1163` 下名为 `5cvd_CCI` 的私有库，非 `AI300`/`AI8` 命名）。
- 【代码事实+背景口径】任务书 §3.10 记录外部检索时以关键词 `AI300`、`AI8`、`AIBOT` 在用户可访问仓库列表中未搜到对应仓库，且任务书只看到 `MACD4HVWAP`、`F-15mMACD_CVD-F`、`AI_Trading_Bot` 等仓库。两者不矛盾：① 公开网页/GitHub 公共搜索无法检索私有（private）仓库内容；② 本库仓库名是 `5cvd_CCI` 而非 `AI300`，按 `AI300` 关键词检索也匹配不到库名；③ 本任务全程在本地实际 AI300 仓库（`D:/AIDCA/AI300-fwdlib`）完成代码与日志核验，符合 §3.10「DeepSeek 必须在用户的本地实际 AI300 仓库完成代码核验」的要求。本轮离线任务不执行任何 GitHub 网络访问（远端 URL 只通过本地 `git remote` 读取，`【未能确认】`远端当前私有/公开设置状态，因本轮未联网查询 GitHub API）。

## 2. Exchange 安全标志与下单隔离证据

| 项目 | 位置与实测值 | 证据等级 |
| --- | --- | --- |
| `orders_submitted` 初始化 | `scripts/run_live_dry_run.py:261`：`orders_submitted = 0` | 【代码事实】 |
| `orders_submitted` 读取点 | `scripts/run_live_dry_run.py:464`（运行日志字符串 `runtime_lines.append(f"...orders_submitted={orders_submitted}")`）、`:467-478`（调用 `write_health(output_dir, symbols, orders_submitted, ...)`，其中 `:470` 将 `orders_submitted` 传入 `write_health`）、`:551`（调用 `write_summary(..., orders_submitted=orders_submitted, ...)`，传给 `write_summary`）、`:560`（结束打印 `dry_run_completed`）；另有 dry-run order draft 返回字典 `:4561`、`:4567` 处字面量 `"orders_submitted": 0` | 【代码事实】 |
| `orders_submitted` 自增检查 | 全文搜索 `orders_submitted +=` / `orders_submitted =`：除 `:261` 赋 `0` 外无任何重新赋值或自增 | 【代码事实】 |
| `exchange_mutation_enabled` | `scripts/run_live_dry_run.py:4700`：`"exchange_mutation_enabled": False`（写入 `health.json`）；`:4810` 启动横幅 `DRY-RUN安全: exchange_mutation_enabled=False, orders_submitted=0, ...` | 【代码事实】 |
| 无交易所下单客户端 | `scripts/run_live_dry_run.py` 中 `create_order`、`fapi/v1/order`、`/order`、私有下单接口出现次数均为 0；行情模式为 `public-binance`（公共只读 K 线/行情拉取），纸面账本为 `src/observability/paper_trading.py` 本地模拟 | 【代码事实】 |
| 运行落盘安全字段 | `logs/2027-01/2027-01-01/health.json` 实测 `orders_submitted=0`、`exchange_mutation_enabled=False`（另 `run_status=running` 是最后落盘快照字段，`data_status='OK'`）；A-JSON `PINNED_HEALTH_CUTOFF` 同样固定记录二者为 0/False | 【日志实跑】 |
| 本轮核验边界 | 以上安全值属于**代码与落盘日志声明**，本轮仅做只读源码/日志核验与离线脚本复算，**未启动或重启任何线上 dry-run 进程**（`vps_restarted=false`），未在 VPS 进程内实测运行时状态 | 【代码事实】 |

## 3. Config、判据哈希与 manifest sidecar 绑定结论

| 项目 | 实测值与结论 | 证据等级 |
| --- | --- | --- |
| `configs/entry_chain.dry_run_regime_shadow.json` 原始 CRLF sha256 | `b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea` | 【配置声明】 |
| 同文件 LF 规范化后 sha256 | `b637ffb280fb8e97887ef12b4cb660fc4d49c549f0b6b6a3b48d324818758104` | 【配置声明】 |
| `manifest.config_sha256` 匹配 | 匹配 `config_sha256 = b637ffb2…758104`（manifest 采用 LF 规范化口径，`config_lf_sha_matches_manifest=True`） | 【日志实跑】 |
| `criterion_hash()` 实测 | `src/observability/criterion_registry.py` 的 `criterion_hash()` = `9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4`，与预注册/A-JSON `PINNED_HEALTH_CUTOFF` 期望值完全一致（`True`） | 【代码事实】 |
| F01（A-JSON） | 工作树 sha256 = `ddb13026aba959018323b4486f00a2db34d377e8e8c2850faa1b6e46d44d73d4`，与预期完全一致，且 `is_tracked_by_git=True` | 【日志实跑】 |
| F02（C-JSON） | 工作树 sha256 = `2d27d9f57e8a4068482e05d6ce78c304b85ec9eac7998b81a10639820091e2d7` 完全一致；隔离重跑 C（`--out`）逐字节相等（`byte_identical=True`） | 【日志实跑】 |
| F11（`ai300_oos_prereg_v2.json`） | 文件 sha256 = `caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560` 完全一致；canonical compact（剔除 `prereg_hash` 自引用键、`separators=(',',':')`）重算 = `82e6d96503391426df2c15ca571d16c101e58f77b734fd2663888ca502644730` 匹配（默认分隔符 sha = `a8b3a4c2…` 不同，已记录） | 【配置声明】 |
| F13（运行 manifest） | 文件 sha256 = `35b54edd7b2d691b3294cf66f86faca102e81098a9e13365f3ca515dbfe0a40e` 完全一致；`is_tracked_by_git=False`（位于 gitignored 的 `logs/` 内，直接按磁盘原始字节核验） | 【日志实跑】 |
| 其余 F01–F14 | F03–F09、F12、F14 共 11 项工作树 sha 亦直接匹配（其中 F09 `.workbuddy/weekly_0101/build_deliverables.py` 未被 git 跟踪，sha 匹配为 True）；**F10（`cost_headroom.py`）特殊如实处理**：工作树 sha=`56ef6c04…` 不等于原封存 sha `40d86e57…`（`working_tree_matches_expected=False`），因 S6 提交 `5aa9a8f` 为封口历史窗口在 `window_cost_headroom` 加了 `recorded_before_ts=end_ts` 过滤；已从 F01 封存时点 HEAD `9814ae6f98b7397ffa23220470cb045bdf32fda0` 提取封存 git blob 验证 sha=`40d86e57…`（`sealed_git_blob_sha256_verified=True`），且 `classify_cost_headroom` 的 AST dump 与工作树完全一致（`classify_cost_headroom_ast_identical=True`），状态 `SEALED_BLOB_VERIFIED_WITH_DOCUMENTED_LOCAL_FIX` | 【代码事实】 |
| 进程 `working_tree_dirty` | F13 `working_tree_dirty = true`、`git_commit = "9814ae6"`、`exit_mode = "legacy"`、`main_ledger_exit_mode_guard = "LOCKED_TO_CONFIG"` | 【日志实跑】 |
| F13 缺失字段缺口 | F13 **不含** `prereg_hash` 与 `v2_restart_process_start_unix` 字段（`prereg_hash_present_in_manifest=False`、`v2_restart_process_start_unix_present_in_manifest=False`） | 【日志实跑】 |
| process_start 绑定 | `logs/2026-12/2026-12-26/runtime.out.06.log` 程序实测第 **396** 行：`=== AI300_DRY_RUN process_start @ 2026-12-26 07:52:16 UTC === [mode=public-binance, kline_align=ON, tf=900s]`；epoch `1798271536`（UTC `2026-12-26T07:52:16+00:00`、北京 `15:52:16`），`start_ts - restart_epoch = 1798272000 - 1798271536 = 464` 秒，`start_ts` = BJT `2026-12-26 16:00:00` / UTC `2026-12-26 08:00:00` | 【日志实跑】 |
| 绑定结论与治理立场 | sidecar `evidence_chain_status="EVIDENCE_CHAIN_BOUND"`，但 `governance_compliance_status="NOT_EVALUATED"`（恒不自动给 PASS），owner = `human_principal_post_readout_or_explicit_ruling`；未捕获项 `uncommitted_diff_content_hash_at_restart="UNKNOWN"`、`untracked_file_inventory_hash_at_restart="UNKNOWN"`，原因码 `NOT_RECORDED_IN_MANIFEST_AT_RESTART`；`9814ae6..HEAD -- src/` diff 实测为空。详见 **`reports/research/20270101_manifest_binding_sidecar.json`** | 【代码事实】 |
| 代码未捕获部分 | VPS 进程 `working_tree_dirty=true` 的具体未提交代码补丁字节与未跟踪文件内容哈希：【未能确认】（manifest 未记录，原因码 `NOT_RECORDED_IN_MANIFEST_AT_RESTART`） | 【未能确认】 |

## 4. 本地 Python 环境与依赖事实

- 【代码事实】解释器：`D:\AIDCA\AI300-fwdlib\.venv\Scripts\python.exe`，`python --version` = **Python 3.13.14**。
- 【代码事实】实测 `import numpy` 退出码非 0（`ModuleNotFoundError`）、`import yaml` 退出码非 0（`ModuleNotFoundError`）：**本 `.venv` 没有 numpy，也没有 PyYAML**。
- 【配置声明/代码事实】因为无 numpy，全量 pytest 按 canonical 命令显式忽略依赖 numpy 的正交性测试：
  `.venv/Scripts/python.exe -m pytest tests/ -q --ignore=tests/test_verify_five_factor_orthogonality.py`。
- 【代码事实】因为无 PyYAML，注册表类结构化文件若需 YAML 语法兼容，使用 **JSON 语法（JSON 是 YAML 1.2 合法子集）**（例如 `candidate_registry` 类内容用 `.json` 或 JSON 语法的 `.yaml`，标准库 `json` 可直接解析）；本轮白名单内的注册/日志产物均用 JSON / JSONL 标准库读写，不引入第三方依赖。所有脚本只用标准库与仓库已有纯 Python 模块（`src.observability.*`、`scripts.analysis.stat_tools`）。

## 5. 日志覆盖区间与目录切分口径

- 【日志实跑】`logs/` 月份目录覆盖 `2026-06` 至 `2027-01`（另有 `2026-10B` 备份目录与 `_smoke` 测试目录，A 的 `list_date_dirs` 严格按 `\d{4}-\d{2}-\d{2}` 日期目录名且 `2026-11-01` 起过滤，不混入备份目录）。
- 【日志实跑】主账本 `paper_trades.jsonl`（含 main 事件）最早 `recorded_at` = `1781940600`（BJT `2026-06-20 15:30:00`），CUTOFF 前最后一条事件 `recorded_at` = `1798760716`（BJT `2027-01-01 07:45:16`，即 UTC `2026-12-31 23:45:16`，因此 `logs/2027-01/2027-01-01/paper_trades.jsonl` 在 UTC 2027-01-01 区间无新主账本事件、文件为 0 字节，与 A 报告一致）。
- 【日志实跑】日目录按 **UTC 日期**切分（`2026-12-26 00:00 BJT` 落在 `logs/2026-12/2026-12-25/` 目录，本轮 A/C 重跑与独立重建均已覆盖 `2026-12-25` 至 `2027-01-01` 全部跨边界日目录）。
- 【日志实跑】四账本目录结构经 `ls`/glob 实测核实（每个账本 32 个日分区文件）：
  - 主账本：`logs/<YYYY-MM>/<YYYY-MM-DD>/paper_trades.jsonl`
  - `ab_legacy`：`.../paper_ab/legacy/paper_trades.jsonl`
  - `ab_trend_capture`：`.../paper_ab/trend_capture/paper_trades.jsonl`
  - `scout_micro`：`.../scout_micro/paper_trades.jsonl`
- 【日志实跑】v2 预注册 OOS 窗口：起点 `start_ts=1798272000`（BJT `2026-12-26 16:00:00`），终点 `end_ts=1799481600`（BJT `2027-01-09 16:00:00`），readout `1799654400`（BJT `2027-01-11 16:00:00`）。本报告生成日 `2027-01-01` 距 `end_ts` 尚余约 8.03 天，处于正式 OOS 窗口内，因此本轮严格只做离线描述性审计，不触发 H1/H4/H5 Holm p_adj 确认性裁决、不改生产参数。
