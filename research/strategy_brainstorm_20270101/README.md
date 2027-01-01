# AI300 `20270101` 策略头脑风暴离线研究工作区 README（Task 4）

> **全局判定**：`strategy_verdict="NO_GO"`、`live_permission="NO_GO"`。本目录及关联产物全部属于 **pre-v2 探索性/测量性研究**，不是确认性 OOS 结论。

## 1. 研究范围与硬边界（Non-goals）

- **安全三原则**：`NO_LIVE`（绝不下真实订单）、`NO_EXCHANGE_MUTATION`（绝不调用交易所私有/写接口）、`OOS_PARAMETER_FREEZE`（绝不修改生产参数、绝不重启任何本地/VPS 进程）。
- **正式 v2 确认家族禁跑**：`H1 / H4 / H5` 在本轮恒为 `status="NOT_RUN"`，绝不进入 `holm_adjust`，绝不计算确认性调整 p 值。正式确认性读数必须等到 **2027-01-11 16:00 BJT**（v2 窗口 14 天 + 48h 宽限）之后由主理人按 `docs/plans/ai300_oos_prereg_v2.json` 执行。
- **禁止在 23 笔交易上做调参**：禁止对 W_all 的 23 笔交易或任何 pre-v2 结果做 hyperopt、LLM 参数搜索、事后挑参。`parameter_tuning_performed=False`、`parameter_search_count=0` 贯穿全部候选。
- **ML 无下单权**：ML 特征类型仅登记在固定分母中并标 `NOT_EVALUATED`（`ML_MODEL_NOT_TRAINED_NOT_AUTHORIZED`），绝不让 ML 模型直接决定或执行下单。
- **A6/A7 纪律**：A6（H5 仓位 sizing）与 A7（H4 1R 保本出场）是 v2 锁定确认成员，本轮只做静态公式/精度/参数漂移审计，`status="NOT_EVALUATED"`，全部指标为 `None`（CSV 空串），绝不填 0，绝不模拟 v2 OOS 收益。
- **状态词与指标纪律**：状态字段只使用白名单词；`NOT_RUN` / `NOT_EVALUATED` / `UNKNOWN` 指标恒为 `None`（CSV 空字符串）。探索计算行的 `status`/`strategy_edge_status` 为 `NOT_ESTABLISHED`（未建立正 edge），工程完整性另列 `execution_integrity_status`（`PASS`/`FAIL`/`NOT_EVALUATED`）。

## 2. 目录布局

```text
research/strategy_brainstorm_20270101/
├── README.md                        # 本文件
├── prereg.json                      # Task 4 矩阵正式冻结预注册（锁后不可改）
├── prereg_lock_receipt.json         # prereg 锁定回执（canonical + 文件 sha256）
├── first_matrix_run_lock.json       # 首次矩阵运行时间排他锁（x 创建）
├── m18_prereg.json                  # M18 负控判据预注册（只读引用）
├── cost_scenarios_prereg.json       # 成本场景预注册（只读引用）
├── m18_denominator_manifest.json    # M18 分母清单（只读引用）
├── pit_universe_manifest.json       # PIT 历史池分段冻结清单（16 段）
├── pit_nc_manifest.json             # PIT 5 类注入负控期望清单
├── pit_signal_type_denominator.json # 信号类型固定分母 v1（历史保留，sha 不变）
├── pit_signal_type_denominator_v2.json # 信号类型固定分母 v2（当前 canonical：策略级断言分派 + interval 分型）
├── oos_deviation_log.jsonl          # append-only OOS 偏差日志
├── market_cache/                    # 冻结 K 线 / 资金费缓存（本任务 pre_v2_* + Task 2/3 缓存）
└── github_review_cache/             # GitHub 公开元数据/源码摘录冻结包（bundle + 9 个单仓 JSON）

docs/research/20270101_candidate_registry.yaml          # 候选注册表（YAML 1.2 JSON 语法，A0–A9）
docs/research/20270101_experiment_prereg_template.json  # §6.5 预注册模板（TEMPLATE_NOT_LOCKED）
docs/research/20270101_github_strategy_review.md        # GitHub 9+ 仓源码/文档审查报告
docs/research/20270101_exploratory_matrix_report.md     # pre-v2 探索矩阵中文报告
reports/research/20270101_candidate_matrix.csv          # 固定 10 行矩阵 CSV
reports/research/20270101_candidate_matrix_summary.json # 矩阵汇总（含 run_id/run_dir/sha256）
reports/research/runs/20270101_prereg_70f2fb84d2d5_q2_A{0..9}/  # 当前 10 个 canonical run 目录（param_wiring_audit 元数据真实性 Fix-2 轮）
reports/research/runs/20270101_prereg_70f2fb84d2d5_q1_A{0..9}/  # 上一轮 q1 10 个旧 run 目录（superseded_runs 登记，逐字节保留未覆盖）
reports/research/runs/20270101_prereg_70f2fb84d2d5_A{0..9}/     # 首批 q0 10 个旧 run 目录（superseded_runs 登记，逐字节保留未覆盖）
scripts/analysis/opt20270101/                           # pit_harness / candidate_* / performance_metrics / experiment_matrix 等模块
```

## 3. 冻结时间线与 prereg 锁定证明

- 正式 v2 `prereg_hash`：`82e6d96503391426df2c15ca571d16c101e58f77b734fd2663888ca502644730`（`locked_at_unix=1798267750`，`start_ts=1798272000`，锁定早于窗口起点）。
- M18 预注册 `locked_at_utc`：`2027-01-01T11:15:24Z`（canonical sha256 `4ea2c1a6bf3e303a4e7907b7c5252851f049c0fca8fb68cd467826110ba2a1e7`）。
- 成本场景预注册 `locked_at_utc`：`2027-01-01T11:58:15.470Z`（`prereg_sha256=73a898f2a3ec9f1f23c63aede72b32927e459261503e0738847c09eadf145a31`）。
- **矩阵 `prereg.json` 锁定时间 `locked_at_utc`**：`2027-01-01T13:09:27.045Z`
  - canonical `prereg_sha256` = `70f2fb84d2d52a7d6d95ceb699a08c1e20aef74e27a3a59a7d0b5367a491c76f`（算法：`prereg_common.compute_prereg_sha256` —— 对排除 `prereg_sha256` 与 `locked_at_unix` 的对象做 `json.dumps(..., sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)` 后取 sha256）。
  - `prereg.json` 文件字节 sha256 = `b5939a065a80e0d3aaefe603afb0fc27fd178b4a45f01b8add764cde7b7ed172`。
- **首次真实矩阵运行开始时间 `first_run_started_at_utc`**：`2027-01-01T13:30:03.612Z`（`first_matrix_run_lock.json` 文件 sha256 `ea662f51cc00a909be573404dab9de02a99b0c19144c432e3bb2d9583967c3e1`）。
- **结论**：`prereg_locked_before_first_matrix_run = True`（`2027-01-01T13:09:27.045Z` 严格早于 `2027-01-01T13:30:03.612Z`）。`first_matrix_run_lock.json` 以 `"x"` 排他创建，永不覆盖；runner 在创建任何 run 目录之前先校验 canonical hash 与 lock receipt，不一致抛含 `PREREG_HASH_MISMATCH` 的 `CostPreregMismatchError`。

## 4. 数据路径与 sha256 总表

> 所有 JSON/CSV/JSONL 均以 UTF-8 + LF 写入；`.gitattributes` 对 `research/**`、`reports/research/**`、`docs/research/**` 配置了 `-text`，提交后 git blob sha256 与工作区磁盘 sha256 完全一致。

| 用途 | 相对路径 | 文件 sha256（当前磁盘实测） | 锁定/抓取时间（UTC） |
|---|---|---|---|
| 矩阵预注册（本任务 A0–A9 参数与 Holm 家族锁定） | `research/strategy_brainstorm_20270101/prereg.json` | `b5939a065a80e0d3aaefe603afb0fc27fd178b4a45f01b8add764cde7b7ed172` | 2027-01-01T13:09:27.045Z |
| 矩阵 prereg 锁定回执（验证 canonical 与文件 sha256） | `research/strategy_brainstorm_20270101/prereg_lock_receipt.json` | `87d8ca8bd28f25bca3702e67855365c9a26b7cb627c86c17a0f9acc9125fca65` | 2027-01-01T13:09:27.045Z |
| 首次矩阵运行排他锁（`"x"` 创建，永不覆盖） | `research/strategy_brainstorm_20270101/first_matrix_run_lock.json` | `ea662f51cc00a909be573404dab9de02a99b0c19144c432e3bb2d9583967c3e1` | 2027-01-01T13:30:03.612Z |
| M18 负控判据预注册（Task 1/3 锁定，只读） | `research/strategy_brainstorm_20270101/m18_prereg.json` | `af8f1324b1079498ab8a1da13baf16d2434e51012302330dba4dea6f140d2860` | 2027-01-01T11:15:24Z |
| 成本场景预注册（Task 3 锁定，只读） | `research/strategy_brainstorm_20270101/cost_scenarios_prereg.json` | `20f484f65fca7ebe980185cee8cd8cff94a17f33b34c1b2e259da171fa2d05d6` | 2027-01-01T11:58:15.470Z |
| PIT universe 分段冻结清单（历史 manifest 只读派生） | `research/strategy_brainstorm_20270101/pit_universe_manifest.json` | `b8786fe24ac87f8007905d29e39d2b90f5e98e7669a3cb24bf8c4b28bae8676b` | 2027-01-01T13:09:26.942Z |
| PIT 五类注入负控期望清单 | `research/strategy_brainstorm_20270101/pit_nc_manifest.json` | `b01456d0612404e82278e1e14bbcd9a520e24642584bb571eb77ad59703d6309` | 2027-01-01T13:09:26.946Z |
| PIT 信号类型固定分母清单 v1（9 类，历史保留原字节不改） | `research/strategy_brainstorm_20270101/pit_signal_type_denominator.json` | `ac1aba25667a1f33eec74cd0872ef3c5638f02f866b91c0896c315e2abf98790` | 2027-01-01T13:09:26.949Z |
| PIT 信号类型固定分母清单 v2（当前 canonical，含 `supersedes_manifest_file_sha256` 指向 v1） | `research/strategy_brainstorm_20270101/pit_signal_type_denominator_v2.json` | `ad166c6d45d5ec628a3216f409205897b484deb0d07de84f9dd5473e8eeadb79` | 质量审查 I-1 修复轮生成（继承 v1 锁定时间戳） |
| pre-v2 15m/1h K 线缓存（30 symbol） | `research/strategy_brainstorm_20270101/market_cache/pre_v2_bars_20270101.json` | `c2b09317b454ca822440a010dd95d68bf6cb2cba2874a32f49011a69c7fee40f` | 2027-01-01T13:03:17Z |
| pre-v2 资金费缓存（30 symbol） | `research/strategy_brainstorm_20270101/market_cache/pre_v2_funding_20270101.json` | `75332968f0cf5956dc3b52567329400483303d039d2b7edf0a557f8a7682db9c` | 2027-01-01T13:03:19Z |
| GitHub 离线证据总包（9 仓 + 3 可选仓元数据） | `research/strategy_brainstorm_20270101/github_review_cache/github_evidence_bundle.json` | `9c5295039d6eb8e2a4af6016a9bb7447678141864c07b2cfb064e0b150e79ee7` | 2027-01-01T12:59:16Z |
| OOS 偏差追加日志（只允许 `append_oos_event` 幂等追加） | `research/strategy_brainstorm_20270101/oos_deviation_log.jsonl` | `e9a950768b6c1fa1ca454a8d2a53643bf02c36edfba37d6dd6c62fd168a0eb00` | 持续追加；本任务事件 `task4_pre_v2_pit_matrix_github_20270101` 仅 1 条 |
| 正式 v2 确认性预注册（只读保护文件） | `docs/plans/ai300_oos_prereg_v2.json` | `caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560` | locked_at_unix=1798267750（2026-12-26T06:49:10Z） |
| Task 2 冻结 1m K 线缓存（W_all 压力测试，只读） | `research/strategy_brainstorm_20270101/market_cache/klines_1m_w_all_fill_stress_20270101.json` | `68d276e45dbd139127ef94bf32c6c1a8946a366e7aa9e5edc874352da38f8f92` | Task 2/3 冻结，未改动 |
| Task 2 冻结 15m K 线缓存（stale 8 symbol，只读） | `research/strategy_brainstorm_20270101/market_cache/klines_15m_stale8_20270101.json` | `9e31f7b33301da9138b20d1e64bb2a2f965bb068ef11867a34f98678ab4fdb37` | Task 2/3 冻结，未改动 |
| Task 2 冻结资金费缓存（W_all，只读） | `research/strategy_brainstorm_20270101/market_cache/funding_history_w_all_20270101.json` | `41951533110625ec8a4726b631fa153c1e2c486327ec20b216683af1d8848a67` | Task 2/3 冻结，未改动 |
| M18 分母清单（Task 1/3 冻结，只读） | `research/strategy_brainstorm_20270101/m18_denominator_manifest.json` | `0d9cf9e79a392688d85bfcf5897a07a142cebde4030786507da3c7decc2679ab` | Task 1/3 冻结，未改动 |
| 外部历史 15m 对照缓存（`cache.json`，只读交叉核对） | `reports/strategy_optimization/20261226_study_cache/cache.json` | `5acb685d792a804582513ebf534a87419809f81edf9454ab15177fe2b1d8cb05` | 受保护路径，0 diff |
| A-JSON 周报归因（只读描述性引用来源） | `reports/analysis/weekly_20270101/attribution_20261226_20270101.json` | `ddb13026aba959018323b4486f00a2db34d377e8e8c2850faa1b6e46d44d73d4` | 受保护路径，0 diff |
| C-JSON 反事实报告（只读引用来源） | `reports/analysis/weekly_20270101/counterfactual_20261226_20270101.json` | `2d27d9f57e8a4068482e05d6ce78c304b85ec9eac7998b81a10639820091e2d7` | 只读 |
| Task 1/3 基线复现 JSON（只读 W_all 桥接来源） | `reports/research/20270101_baseline_reproduction.json` | `6559a08a93ee5a98186bd49e01548f9897ff6515db9604e51607a5568cd3d73e` | Task 1/3 冻结 |
| Task 3 成交压力测试 JSON（只读 W_all 桥接来源） | `reports/research/20270101_fill_model_stress.json` | `223de5ef576db71e751baebdcbdcb6a631d90ef18ccafb9157f53ea1d0a49516` | Task 3 冻结 |
| 本任务矩阵 summary JSON（当前 canonical，指向 `_q2_` 新 run 并含 20 条 `superseded_runs`） | `reports/research/20270101_candidate_matrix_summary.json` | `62fb3c914e7c015a7a7483f722ee177f5575cc8c82959b2b49b0acac2fd41170` | Fix-2 接线审计元数据真实性轮原子提升（首跑锁只读引用不变） |
| 本任务矩阵 CSV（当前 canonical 固定 10 行 A0–A9，指向 `_q2_` 新 run） | `reports/research/20270101_candidate_matrix.csv` | `ae4851b2125ac66ade07192f069a79b6ca05290cec8ca12fe48a241a60bef4bb` | Fix-2 接线审计元数据真实性轮原子提升 |

### 4.1 缓存 bar 总量与 HTTP GET 计数

- pre-v2 K 线缓存共 30/30 symbol 成功、0 失败（`fetch_errors_by_symbol_and_endpoint={}`）：15m 合计 `369,600` 根（每币 12,320），1h 合计 `92,400` 根（每币 3,080）；最小 bar open `1787184000`，15m 最大 open `1798271100`、1h 最大 open `1798268400`。
- `requests_total_count = 423` 次公网 GET = `362` 次 `https://fapi.binance.com/fapi/v1/klines` + `61` 次 `https://fapi.binance.com/fapi/v1/fundingRate`；资金费缓存里的 61 条 `requests_provenance_funding_only` 即这同一批 61 次 funding GET（已计入 423，不重复相加）。
- 资金费缓存 30/30 symbol 有数据、`max funding_time_ms = 1798268400000`，跨 symbol `symbol_coverage_ratio=1.0`、`settlement_coverage_ratio` min/median 均 `1.0`、span 覆盖率 min/median `0.997134670487106`。

### 4.2 历史 `logs/` manifest 与运行目录只读规则

- PIT universe 从 `logs/**/run_manifest-*.json` **只读**解析：扫描 16 个，使用 16 个，`skipped_manifest_count=0`；每个分段记录 `manifest_file_sha256` 与 `source_manifest_paths`。绝不在 `logs/` 下写任何文件。
- 矩阵当前 canonical run 目录全部位于 `reports/research/runs/<run_id>/`（`run_id` 为 `20270101_prereg_70f2fb84d2d5_q2_A0` … `20270101_prereg_70f2fb84d2d5_q2_A9`）。每个目录含 `result.json`、`trades.csv`、`skipped_opportunities.csv`、`readback_verification.json`（A5 另有 `tradeability_untradeable_skipped.csv`，A9 另有 `potential_breakout_events.csv`）。前两轮共 20 个旧目录——首批 q0 `20270101_prereg_70f2fb84d2d5_A0` … `_A9` 与上一轮 q1 `20270101_prereg_70f2fb84d2d5_q1_A0` … `q1_A9`——逐字节保留未改，全部在 summary 的 `superseded_runs`（20 条）中登记：q0 10 条 `reason="QUALITY_REVIEW_SUPERSEDED_PRESERVED_NOT_OVERWRITTEN"`，q1 10 条 `reason="PARAM_WIRING_AUDIT_METADATA_ACCURACY_FIX_SUPERSEDED_PRESERVED_NOT_OVERWRITTEN"`。
- **绝不**把任何 `result.json` 写到 `reports/research/runs/<run_id>/` 之外；绝不覆盖 `reports/research/` 下 Task 1/2/3 既有 JSON。

## 5. 角色与职责分工

| 角色 | 职责 | 明确禁止事项 |
|---|---|---|
| **主理人 / Orchestrator owner** | 审批并锁定预注册（`locked_by=orchestrator_owner_pre_registered`）、保管确认性 readout 时间纪律（2027-01-11 16:00 BJT 后）、决定后续是否立项正式实验 | 看到探索结果后回头改 `prereg.json`；提前宣布 v2 GO |
| **离线研究实现者 agent（本轮 Task 4）** | 实现 PIT harness、注册表审计、纯信号规则、指标/Holm、A0–A9 builder、CSV 独立回读与测试；从冻结缓存离线跑出矩阵并如实报告 `MISS`/翻号/负期望 | 下真实订单、改 `src/`/`configs/`、push、`git amend/reset`、提交 `.workbuddy/`/`.devloop/`、覆盖已存在 run 目录 |
| **独立回读验证器（`verify_run_dir`）** | 用全新 `open` + `csv.DictReader` 从磁盘读取 trades/skipped CSV，按 `result.json` 参数重算 metrics/folds/fragility/cost_scenarios 并逐项 `<1e-9` 比对 | 信任内存返回值代替磁盘回读 |
| **S1/S3 验收审计** | 核对 AC7/AC8 `evidence_text` token 映射、`new_files_manifest.txt`、保护路径 0 diff、全量 pytest `0 failed, 0 skipped` | 只看 summary 自述数字而不跑独立验证 |

## 6. 常用命令（精确可复制）

### 6.1 离线验证缓存（纯本地、无网络）

```bash
.venv/Scripts/python.exe scripts/analysis/opt20270101/fetch_pre_v2_research_cache.py --verify-only
```

预期输出 `verify_ok: true`，`max_open_ts_15m=1798271100`、`max_open_ts_1h=1798268400` 均 `< 1798272000`，funding 最大 `funding_time_ms=1798268400000 < 1798272000000`。

### 6.2 一次性联网重新抓取缓存（仅 operator 显式授权；默认禁止在冻结工作区执行！）

```bash
# 警告：不带 --verify-only 会发起真实公网 GET（Binance 公共 klines / fundingRate 端点），
# 并在完成后覆盖 research/strategy_brainstorm_20270101/market_cache/pre_v2_*.json！
# 因此绝不可在当前已冻结工作区直接运行；如确需重抓，请先在临时克隆/完整备份目录中执行，
# 并视为全新数据版本（所有引用旧缓存 sha 的 prereg/result.json 都需重新走新研究轮次，严禁改旧 prereg）。
.venv/Scripts/python.exe scripts/analysis/opt20270101/fetch_pre_v2_research_cache.py
```

GitHub 证据抓取同理：`github_strategy_review_fetch.py`（`--out-dir` 参数）为一次性联网只读抓取公开 API / `git ls-remote` / raw 文件（`requests.Session(trust_env=True)`，不打印/落盘任何 token），已冻结的 `github_review_cache/` 不应在原目录覆盖重抓；离线复核直接读取 bundle 与各摘录的 `sha256(excerpt_text.encode('utf-8'))`。

### 6.3 离线运行矩阵（仅限全新未冻结输出路径；当前 canonical 产物已冻结、拒绝覆盖）

```bash
# 当前仓库 canonical summary/CSV 已存在，以下默认命令会按设计抛 FileExistsError 拒绝覆盖，保护冻结产物：
.venv/Scripts/python.exe scripts/analysis/opt20270101/experiment_matrix.py --run-matrix

# 若审计人员要在隔离临时目录复现（仍只读冻结 prereg 与缓存，不改仓库 canonical 文件）：
.venv/Scripts/python.exe scripts/analysis/opt20270101/experiment_matrix.py --run-matrix \
  --summary-path /tmp/task4_repro/summary.json \
  --matrix-csv-path /tmp/task4_repro/matrix.csv \
  --runs-base-dir /tmp/task4_repro/runs \
  --first-run-lock-path /tmp/task4_repro/first_matrix_run_lock.json
```

### 6.4 离线验证 run 目录 / 注册表 / PIT 证据与测试

```bash
.venv/Scripts/python.exe scripts/analysis/opt20270101/experiment_matrix.py --verify-run-dir reports/research/runs/20270101_prereg_70f2fb84d2d5_q2_A0
.venv/Scripts/python.exe scripts/analysis/opt20270101/experiment_matrix.py --validate-registry
.venv/Scripts/python.exe scripts/analysis/opt20270101/experiment_matrix.py --pit-evidence-summary
.venv/Scripts/python.exe -m pytest tests/test_opt20270101_pit_matrix.py -q
```

## 7. 不可修改与不可覆盖清单（再次强调）

1. `prereg.json`、`prereg_lock_receipt.json`、`first_matrix_run_lock.json` 一旦锁定/创建，任何人（含后续 agent）不得修改。若发现代码 bug，只能修代码并在**新 `run_id`** 下运行，保留旧 run 目录不动并记录代码版本差异（首批 q0 `20270101_prereg_70f2fb84d2d5_A{0..9}` 在初审后作为 `superseded_runs` 原样保留，q1 `20270101_prereg_70f2fb84d2d5_q1_A{0..9}` 在 Fix-2 接线审计元数据修正后作为 `superseded_runs` 原样保留，共 20 个旧目录；当前 canonical 为新 `run_id_prefix` 生成的 `20270101_prereg_70f2fb84d2d5_q2_A{0..9}`，旧目录与 v1/v2 denominator JSON 均 0 字节改动）。
2. `reports/research/runs/<run_id>/` 由 `safe_execute_candidate` 排他 `mkdir` 创建：同名 `run_id` 直接抛 `FileExistsError` 且原目录 0 字节改动；运行中途失败的目录保留在磁盘并写 `FAILED_RUN.json`，绝不删除或覆盖。
3. `oos_deviation_log.jsonl` 只能通过 `manifest_binding_sidecar.append_oos_event` 追加，前 4407 字节与 BASE 完全一致。
4. 全局 `strategy_verdict="NO_GO"`、`live_permission="NO_GO"`。
