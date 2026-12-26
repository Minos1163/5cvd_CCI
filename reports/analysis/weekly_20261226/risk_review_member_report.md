# AI300 周度归因风控复核报告（第三阶段 · 独立风控裁决）

- **复核人**：范守安（风控复核专家，独立复核口径）
- **复核对象窗口**：`W_full` = 2026-12-19 00:00 BJT（2026-12-18 16:00 UTC）→ 数据截止 2026-12-26 04:00:22 UTC（12:00:22 BJT）
- **输入材料**（均只读）：
  - `reports/analysis/weekly_20261226/attribution_member_report.md`、`attribution_20261219_20261226.json`（下称 A-JSON）
  - `reports/analysis/weekly_20261226/counterfactual_20261219_20261226.json`（下称 C-JSON）、`_facts_brief_weekly.md`
  - `reports/analysis/weekly_20261226/external_advice_member_report.md`（研究员报告）及 `docs/plans/ai300_oos_prereg_v1.md/.json`
  - 本地生产与分析源码、配置、测试（未连接 QuantDinger，未拉取外部行情，未改任何生产代码/配置/账本/历史报告）
- **安全边界声明**：本报告只给裁决、前置条件、验收判据与回滚条件。风控不自行执行任何写代码、改配置、重启、下单或平仓操作；当前账户为 PAPER dry-run（`orders_submitted=0`、`exchange_mutation_enabled=false` 已核实），一切实施均须由主理人显式二次确认后调度。

---

## 0. 总裁决摘要

### 0.1 对策略本身的总风控结论：**NO-GO（禁止任何 LIVE 放行；禁止依据本周窗改动任何生产策略参数）**

1. **维持 PAPER dry-run 边界**，`orders_submitted=0` 与 `exchange_mutation_enabled=false` 红线不动；实盘准入四要件（trading scope、paper_only=false、服务端实盘开关、限额白名单）当前一项都不满足，且策略期望显著为负，**LIVE 放行一票否决**。
2. 本周窗口整体表现（按 `entry_time` 归属、已平仓、`net_pnl_full`）：**26 笔（5 胜 / 21 非盈利），净 -92.8033 USDT，毛 -47.4526，双边成本 45.3507，胜率 19.23%，PF 0.3356，单笔期望 -3.5694**，`symbol|utc_day` 分块 bootstrap（22 块，4000 次）95% CI **[-6.6697, -0.6591]（整段 <0）**。
   - 报告中 `cost_headroom = PASS (2.0463)`（S2 `PASS 2.7443`、S3 `PASS 1.3823`）是 `abs()` 公式漏洞产生的**伪 PASS**，绝不代表策略通过。按有符号口径，`cost_headroom_signed = mean/cost` 分别为 **-2.0463 / -2.7443 / -1.3823**，全部深度小于 1。
3. **现在明确不许动**（冻结项，详单见 §3.3）：`direct_threshold=82.0`、`probe_threshold=70.0`、`long_threshold_offset=10.0` / `short_threshold_offset=0.0`、初始止损距离与位置、各通道杠杆档位、仓位名义规则、主账本 `exit_mode=legacy`、现行保本与 `COST_BREAKEVEN_TIMEOUT` 参数、流动性池门槛（50M/35M）与标的黑名单、现行冷却与熔断参数、`fee_bps=5.0`/`slippage_bps=5.0` 成本常数假设，以及 `ai300_oos_prereg_v1` 全部文件与 hash。
   - **本报告新增的独立 P0 安全暗门（与主理人抽查交叉印证）**：当前 `resolved_config` 实测 `paper_ab_auto_switch_enabled=True`（`paper_exit_mode='legacy'`），代码存在**无需重启、无需预注册即可自动热切主账本出场模式并永久 latch 的暗门**（见下方 R-00）。截至本窗 cutoff 主账本 `main_direct/main_probe` 仓位仍是 `legacy`（未触发），但暗门随时可能触发。**R-00 封堵须列为全部修改中的第一优先项**。
4. **修改顺序铁律**：先修 P0 判据/度量层漏洞（**先堵 R-00 热切主账本暗门**，再修 R-01/R-02 防假绿）与验证器缺口 → 再修 P1 持仓生命周期/账本标签/数据健康机制（先离线回放与影子验证）→ 合并一次受控重启（主理人批准）→ 最后才讨论任何需预注册 v2 与不重叠前瞻 OOS 的 P2 策略规则候选。**绝不允许为了修一个小标签或 1x 小通道频繁重启进程、把 OOS 窗口反复切碎。**

### 0.2 风控优先级定义（本报告统一口径，与研究员报告个别条目优先级不同处已注明）

- **P0**：安全/判据假绿漏洞，或已被任务书/预注册明令禁止的红线项（如负期望 PASS、healthcheck 假绿、放宽初始止损、切 `trend_capture` 主账本等）。
- **P1**：持仓生命周期/账本标签/数据健康/实验装置机制，以及纯度量与验证方法修复（不改变现行策略规则本身）。
- **P2**：需预注册 v2 与不重叠 OOS 验证的策略规则研究候选（无论研究员原表标 P1 还是 P2，凡属策略规则候选一律按此归 P2；只有纯离线度量层研究可标 P0/P1）。

---

## 1. 代码与口径独立复核结论（逐项实测，非橡皮图章）

> 复核工具：`D:/AIDCA/AI300-fwdlib/.venv/Scripts/python.exe` 直接导入函数实测（构造必败样本 + A-JSON 交叉核对），并用 `Read`/`Grep` 核对行号。所有临时验证脚本写于系统临时目录，运行后已删除，仓库代码零改动。

### 1.1 抽查一：`cost_headroom` 负期望判 PASS 漏洞与 `health.json` NOT_RUN 接线

**裁决：【成立】，应列 P0 立即修复（离线/判据层代码与测试修复；且实测发现 `evaluate_cost_gate` 在特定短持仓窗口同样直接判 PASS，比任务书描述的更严重）。**

#### （a）函数行为与实测返回

| 位置 | 代码事实（文件:行号） | 问题 |
|---|---|---|
| `scripts/analysis/cost_headroom.py:11-12` | 模块 docstring 明文写「分子：`|expectancy_per_trade|`……用**绝对值**」 | 文档把错误口径制度化，后续读者会把它当成设计而非 bug |
| `scripts/analysis/cost_headroom.py:103-113` | `headroom = abs(float(expectancy_point)) / float(cost_per_trade)`；仅 `if headroom < min_headroom:` 返回 `NO_EDGE_OR_COST_BOUND` | 负期望只要 `|mean|` 足够大，比值就 ≥1，跳过第 2 道防线 |
| `scripts/analysis/cost_headroom.py:114-131` | `crosses_zero` 只判 `ci_low <= 0.0 <= ci_high`（及 `n_blocks < 2`） | CI 全负（如 `[-6.67,-0.66]`）满足“不跨 0”，落入 `:132-139` 返回 `{"status": "PASS", "passes": True}` |
| `scripts/analysis/cost_headroom.py` 全函数 | 无 `min_blocks` 参数，只有 `:117` 的 `n_blocks < 2` 下限 | 绕过了预注册 `min_blocks=10`（`cost_caliber_audit.py:36` `MIN_REGISTERED_BLOCKS = 10`） |
| `scripts/analysis/opt20261220/cost_caliber_audit.py:261` | `cost_sensitivity` 里 `headroom = abs(exp) / per` | 敏感性表同样展示无符号比值（`:270` 虽注明“不得反向拟合”，但展示值仍误导） |
| `scripts/analysis/opt20261220/cost_caliber_audit.py:335-362` | `evaluate_cost_gate` 调 `classify_cost_headroom`；`:352-355` `status=="PASS" and n_blocks < min_blocks` 改 `UNDERPOWERED`；`:357-362` 仅当 `funding_state=="UNKNOWN" and status=="PASS"` 降级 `NOT_ESTABLISHED(FUNDING_MISSING)` | 负期望能否在 `evaluate_cost_gate` 里变成 PASS，**取决于有没有持仓碰巧跨越 8h 资金费结算时点**，而非取决于期望正负 |

**实测 1（venv python 直接调用）：**
- `classify_cost_headroom(expectancy_point=-3.5694, ci_low=-6.6697, ci_high=-0.6591, cost_per_trade=1.7444, n_positions=26, n_blocks=22)` →
  返回 `{"status": "PASS", "status_reason": "headroom=2.0462 ≥ 1.0，且期望 95% 区间 [-6.6697, -0.6591] 不跨 0", "cost_headroom": 2.046205..., "passes": true}`。
- `evaluate_cost_gate` 构造 30 笔 `net=-8/-2`（均值约 -5）、`cost=1.7444`、30 个独立块（`CI=[-7.0,-5.0]` 全负）：
  - **短持仓（不跨 UTC 00/08/16 结算点）**：返回 `{"status":"PASS", "passes":true, "reason_code":"COST_OK", "cost_headroom":3.4396, "funding_state":"NOT_APPLICABLE"}`。
    原因在 `cost_caliber_audit.py:123-138`：`funding_state_for` 只数持仓跨越 28800 秒整数倍时点的次数，短持仓 `events=0` 即返回 `funding_state="NOT_APPLICABLE"`；`:357` `funding_any=False` → `:358` 窗口 `funding_state="NOT_APPLICABLE"` → `:359` 降级条件不成立 → **显著负期望直接 `PASS / COST_OK` 放行**！
  - **持仓跨结算点（12h）**：`funding_state="UNKNOWN"` → 降级 `NOT_ESTABLISHED(FUNDING_MISSING)`。即资金费降级偶然挡住了长持仓负期望 PASS，却完全挡不住短持仓负期望 PASS。本策略持仓中位仅 2.0h，这是结构性裸奔而非边缘情形。
- 补充实测：用 A-JSON 四舍五入后的 `gross/cost/net` 字段直接拼 `evaluate_cost_gate` 输入，还触发了 `:96` `residual = abs(gross-fees-net_full) > 1e-4` 的 `COST_SIGN_ERROR`（舍入尾差所致），说明离线拼装输入若不带原始精度还会产生第三类假失败——验收测试必须用未舍入原始账本腿字段。

#### （b）调用方与预注册文本矛盾

- 本周归因脚本 `scripts/analysis/weekly_attribution_20261226.py:31/37` 导入的是 `classify_cost_headroom`，`:205-212` 直接调用它，`:228-240` 落盘 `cost_headroom` 字段并在 `:233` 写明 `formula: ... |expectancy_per_trade| ...`。**它绕过了 `evaluate_cost_gate` 的 `min_blocks=10` 与 funding 检查**，所以 S3 仅 4 个块也显示 `PASS (1.3823)`（正确状态应同时是负期望非 PASS 与块数不足 `UNDERPOWERED`）。
- `vps_dry_run_healthcheck.py:98-110` 的 `run_cost_gate(window)` 调用 `window_cost_headroom`（同样走 `cost_headroom.py` 的 abs 逻辑）并在 `:131-132` 只看 `passes` 判 `cost_gate_not_pass`；`:184` `--window` choices 硬编码 `("11-29", "12-05", "12-12")`，**无法用于 S2/S3 或任何新窗口**。
- 预注册 v1 文本自相矛盾：
  - `docs/plans/ai300_oos_prereg_v1.md:35`（§3 冻结成本模型）写 `cost_headroom = |mean(net_pnl_full)| / mean(total_cost)`；`:43` H1 判定线写 `cost_headroom ≥ 1 且 95% 簇级 CI 不跨 0`、失败方向 `cost_headroom < 1 或 CI 跨 0`。
  - 但同文件 `:43` H1 研究问题写「扣完整成本后持仓级期望是否为正且覆盖成本」，`ai300_oos_prereg_v1.json` `hypotheses[0].research_question` 写「完整成本后持仓级期望净收益是否为正且超过成本安全垫」——**研究问题明问“是否为正”，判定线公式却取了绝对值**。
  - 另外 `ai300_oos_prereg_v1.json` `statistics.min_blocks=10` 存在，但 `.md` §5（`:51-59`）正文漏写 `min_blocks=10`（只在 `:53` 写聚类单位等）；`.md` 与 JSON 不完全对齐。
- 判据注册表与预注册/实现不一致：`src/observability/criterion_registry.py:28-35` 的 `C-COST-01.expected` 写的是 `headroom>=1 且 95% CI 不跨 0 且 n_blocks>=2 才 PASS`（写的是 `n_blocks>=2`，与 `cost_caliber_audit.py:36` 的 `min_blocks=10` 不一致）。且 `src/observability/cost_caliber.py:84-85` 的 `cost_caliber_hash()` **只对 `COST_CALIBER_SPEC` 取哈希**——修改 `cost_headroom.py` / `cost_caliber_audit.py` 的判定逻辑**不会改变 `cost_caliber_hash`**！healthcheck（`vps_dry_run_healthcheck.py:84`）照常通过，如果不升 `CRITERION_VERSION` 与 `criterion_hash`，下游完全感知不到判据口径已变。这是重要的版本治理缺口。

#### （c）现有测试为何没拦住（grep + Read 核实）

- `tests/test_cost_closure.py`：
  - `:274-280` `test_no_edge_takes_precedence_over_ci_crossing_zero` 是唯一负期望纯函数用例：`expectancy_point=-0.0085, cost_per_trade=1.567, ci=[-4.2,4.3]` → `|headroom|=0.0054 < 1` 且 CI 跨 0，直接命中第 2 步 `NO_EDGE_OR_COST_BOUND`。
  - `:283-311` 其余用例全部使用正期望（`4.0`、`1.0`、`0.999`）；`:294` 正控 `expectancy=4.0, ci=[1,9]`。
- `tests/test_strategy_optimization_20261220.py`：
  - `:87-93` 名为 `test_negative_control_cost_gate_fails_when_gross_below_cost` 的“负控”，构造 `net=-0.4, cost=1.4` → `|headroom|=0.286<1`，**只测了“毛不抵费的小幅亏损”，没测“大幅显著亏损（|mean|≥cost 且 CI 全负）”**。
  - `:96-103` 测 CI 跨 0；`:106-111` 测分母 0；`:127-134` 回放 12-12 窗口也是 headroom `0.0041` 的 `NO_EDGE`。
  - 结论：负控样本库存在**形态盲区**——所有负期望负控的 `|mean|` 都小于 `cost`，没有任何一条 `mean < -cost` 的必败样本。这正印证了研究员报告 §4.1 指出的「52/52 负控全红只证明已知应拒形态被拦，未证明门能挡住新形态假绿」，以及缺少「正控不误杀率」并列验收。

#### （d）运行期 `health.json` 与 `vps_dry_run_healthcheck.py` 是否把 NOT_RUN 当通过

- 运行期硬编码确认（`scripts/run_live_dry_run.py` `write_health`，`:4379-4433`）：
  - `:4407` `"readback_status": "NOT_RUN"`（后续写后读回逻辑更新为 MATCH/CONFLICT，见 `:4438-4439` 起；本报告未展开读回后半段，已知 healthcheck 强制要求 MATCH）。
  - `:4409-4410` `"cost_headroom": None, "cost_state": "NOT_RUN"`；`:4414` `"strategy_verdict": "NOT_RUN"`；`:4415-4419` `n_trades/n_clusters/n_eff/ci_lower/ci_upper` 全 `None`；`:4431-4432` `"last_true_red_at": None, "consecutive_green_count": 0`。确为硬编码骨架，未接离线成本/绩效结果（与研究员报告 INT-P01 一致）。
- `vps_dry_run_healthcheck.py` 处理（行号事实 + 实测）：
  - `:53` `FAIL_CLOSED_STATES = {"UNKNOWN","CONFLICT","STALE","PARTIAL","MISSING_OR_PARTIAL","NOT_RUN"}`；`:56` `allow_not_run_cost: bool = False`（默认 False）；`:92-94` 只对 `cost_state` 做黑名单拦截。
  - **默认情况下不会把 `cost_state="NOT_RUN"` 当通过**：`validate_health_payload(运行期 health.json)` 默认返回 `cost_state_fail_closed:NOT_RUN`，`tests/test_strategy_optimization_20261220.py:379` 专门断言了这一点。这是已有的正确 fail-closed 防线。
  - **但实测发现四个新的校验漏洞（比“NOT_RUN 是否通过”更值得警惕）**：
    1. `allow_not_run_cost=True` 时（`:92`）把 `NOT_RUN` 从 `FAIL_CLOSED_STATES` 移除——`:378` 测试断言 `validate_health_payload(payload, allow_not_run_cost=True) == []` 成立，即 `cost_state="NOT_RUN"` 返回通过（空 problems）。该参数只应在纯 schema 单测内部使用，若被验收脚本调用即放行 NOT_RUN。
    2. `cost_state` 只查“不在黑名单”，**不要求等于 `"PASS"`**：`NO_EDGE_OR_COST_BOUND`、`NOT_ESTABLISHED`、`UNDERPOWERED` 均不在 `FAIL_CLOSED_STATES` 中。实测构造完整合法 payload 令 `cost_state="NO_EDGE_OR_COST_BOUND"`，`validate_health_payload(...)` 返回 **`[]`（通过）**！
    3. `strategy_verdict` 只在 `:34` 检查类型 `str`，从不检查值：实测 `strategy_verdict="NOT_RUN"` 或 `"GARBAGE"`，只要其他字段合规，`validate_health_payload` 返回 **`[]`**。
    4. `data_health`（`:24`）与 `data_status`（`:40`）只检查类型 `str`：实测 `data_health="DEGRADED"`、`data_status="DEGRADED"` 返回 **`[]`**。另外 `:113-147` CLI 中 `--window` 和 `--health-json` 均为可选参数，**两个都不传时 healthcheck 完全不校验任何成本或 health.json**，只查源码是否含 `submit_order(`/`cancel_order(`（`:116-117`）和目录可写（`:120-125`）即可 `status="ok"`。

**影响范围总结**：所有直接展示/消费 `classify_cost_headroom`、`window_cost_headroom`、`cost_sensitivity` 的离线报告与 healthcheck `--window` 闸门；`evaluate_cost_gate` 在不跨 8h 资金费点的窗口存在直接负期望 PASS 风险；运行期 health 验收与进程活性监控未分离，存在“收紧后误杀进程监控”或“放宽后假绿放行”的双向运维陷阱。`cost_headroom` 漏洞本身不影响 `paper_trading.py` 的开仓信号计算（属离线评估层 bug），因此本周纸面账户 -92.80 亏损是真实模拟交易结果，不是该 bug 造成的交易亏损。

#### （e）预注册 `ai300_oos_prereg_v1` H1 判定线的合规处理建议（不可改 v1 原文）

依据 v1 `.md:4`（「修改主假设或判定线必须另起版本并把本轮标为探索性」）与 `:8-9`（§0「不可修改……新建 v2，旧版本保留；使用旧版本的窗口仍按旧判定线出结论」）：

1. **严禁**直接编辑 `ai300_oos_prereg_v1.md` / `.json` 修改 `cost_headroom` 公式或 H1 判定线，也严禁改动 `prereg_hash`（`a1dfa644dde08a7a12f8fb48d9fd49e6a48258c34e819d0c20928747fff38911`）后冒充原签发版。`locked_at` 也不允许事后伪造一个早期时间戳回填。
2. **对本轮已读结果的 S2 按 v1 出结论时，采用“双列披露 + 明确不作 PASS”的合规裁决**：
   - 列 A（v1 字面机械公式输出）：`|mean|/cost = 2.7443 ≥ 1` 且 95% CI `[-9.8404, -0.3971]` 不跨 0，附注「该机械结果由 v1 §3 `abs` 公式缺陷导致，与 H1 研究问题『期望是否为正』直接矛盾」。
   - 列 B（H1 实质假设裁决）：**H1 失败 / 正向期望假设被证伪**（`mean(net)=-5.3139`，有符号 95% CI 上限 `-0.3971 < 0`）。理由：v1 H1 的研究问题与主终点名称均明确是「期望净收益是否为正」，把 CI 全负解释为「H1 通过」属于把文字公式漏洞凌驾于预注册明示研究问题之上；同时**主动将本轮标为探索性披露**（遵守 v1 `.md:4`「修改判定线须另起版本并把本轮标探索」的精神——我们不改 v1 去救 PASS，而是宣布本轮因判据缺陷与锁定字段缺失只作探索性负证据）。
3. **代码判据修复走判据版本升级，不碰 v1 文件**：修 `cost_headroom.py`（docstring 与公式改有符号 `expectancy_point / cost_per_trade`；`crosses_zero` 前先判 `expectancy_point <= 0` 或 `ci_high <= 0` 时直接非 PASS；保留 `|mean|/cost` 如需展示必须另起字段名 `abs_cost_ratio_diagnostic` 且不进 `passes`）、修 `cost_caliber_audit.py`（`REASON_CODES` `:38-50` 增加 `NEGATIVE_EXPECTANCY`，负期望原因码与优先级明确；统一 `classify_cost_headroom` 与 `evaluate_cost_gate` 的 `min_blocks=10` 与窗口级 funding 规则），升 `src/observability/criterion_registry.py:14` `CRITERION_VERSION`（如 `ai300-criterion-v2-YYYYMMDD`）并更新 `C-COST-01.expected`（写明 `expectancy_point > 0 且 ci_low > 0 且 cost_headroom_signed >= 1 且 n_blocks >= 10`，修正原 `n_blocks>=2` 错误）。升版后 `criterion_hash` 改变，新旧窗口按预注册判据版本规则标 `NOT_COMPARABLE` 分段。
4. **另起 `ai300_oos_prereg_v2.md` 与 `ai300_oos_prereg_v2.json`（新 hash、先填 `sample.start/end` 与 `locked_at` 再收数据）**，v2 明确写：
   - `cost_headroom = mean(net_pnl_full) / mean(total_cost)`（有符号），`PASS` 充要条件：`mean > 0` 且 `CI_low > 0` 且 `cost_headroom >= 1` 且 `n_blocks >= 10`；块数 `<10` 或 `MDE > target_effect` 判 `UNDERPOWERED`，CI 跨 0 判 `NOT_ESTABLISHED`，点估计/区间全负判 `NO_EDGE_OR_COST_BOUND`（或 `NEGATIVE_EXPECTANCY`），**所有非 PASS 状态一律 `passes=False`**，优先级顺序写死（UNKNOWN/CONFLICT → 分母/点估计否定 → UNDERPOWERED → CI 跨 0 NOT_ESTABLISHED → funding 规则 → PASS）。
   - funding 规则不得再靠“是否碰巧跨 8h”随机决定：预注册要么规定「账本不记录 funding 即窗口 `funding_state=UNKNOWN`，禁止 PASS（除非另起 `funding_not_applicable` 敏感性研究）」，要么明确写死「持仓不足 8h 且不跨结算点占比 ≥X% 时豁免」并在跑数前冻结 X。
   - 重启切窗规则（见 §2.3）：区分「config/code/criterion/cost hash 实质变化」与「同 hash 纯运维重启」，避免研究员 §8.2 指出的「每次发布重启都重置 8 天时钟导致永远攒不够窗口」。
5. 代码修复后可以用历史窗口做**判据单元测试与回放校验**，但必须标 `HISTORICAL_REPLAY_CALIBER_CHECK`，绝不把修复后代码在旧数据上跑出的结果追认为前瞻 OOS；所有历史报告原 JSON/MD 保持只读不动，勘误写在本报告及后续新版本中。

---

### 1.2 抽查二：`INITIAL_STOP_HIT` 标签混入保本收紧止损

**裁决：【成立】，属出场原因标签/止损来源归类 bug（非合理设计），优先级 P1；总胜率不受影响，但 reason 分桶胜率、止损滑点/R 统计与冷却/熔断历史口径被污染，必须版本化修复、不可悄悄改历史。**

#### （a）代码定位与行号事实

纸面账本文件实际路径为 **`src/observability/paper_trading.py`**（非 `src/` 根目录）：

- `+0.10%` 常数来源：`_breakeven_stop` 在 **`src/observability/paper_trading.py:1000-1001`**：
  `return position.entry_price * (1.001 if position.side == "LONG" else 0.999)` → 对 SHORT 是入场价下方 `0.1%`（即 `final_stop_move_pct=0.001`，SHORT 盈利侧）。
- 把止损移到保本价/收紧止损的三条路径：
  1. `_apply_q2_stop_tightening`（`:932-939`）：只要 `position.experiment_id` 非空且传入 `decision_payload` 的 `quadrant=="Q2"` 就把止损收向 `_breakeven_stop`；在 `_update_position` 的 **`:361`** 被调用（位于 `:354` 止损判定之后，下一根 bar 生效）。**该路径不要求 `tp_consumed` 非空**。
  2. `_apply_early_breakeven`（`:958-977`）：MFE 达 `early_breakeven_trigger_r` 时移保本，调用点在 **`:348`**（位于 `:354` 止损判定**之前**，同根 bar 即可触发新保本止损）；默认 `early_breakeven_enabled=False`（`:95`），docstring 注明仅 `trend_capture_mirror` 试点分支。同样**不要求 `tp_consumed` 非空**（`:966` 反而显式跳过已 TP 仓位）。
  3. `_apply_post_tp_stop`（`:979-997`）：在 `:349-350`（持仓已 `tp_consumed`）与 `:388`（TP 成交后）调用，移 `_breakeven_stop` 或 trailing 价。
- 标签判定函数 `_stop_exit_reason`（`:1035-1036`）：
  `return "BREAKEVEN_STOP_HIT" if position.tp_consumed else "INITIAL_STOP_HIT"` —— **唯一判据是 `tp_consumed` 是否非空**，完全不看 `position.stop_price` 是否已偏离初始止损价。调用点在 `:354-356`。
- 反向失真同样存在：TP 后在 `trend_capture` 模式下 trailing 到大幅盈利处的止损（`:991-997`）也一律被标成 `BREAKEVEN_STOP_HIT`（如本窗 ENA `BREAKEVEN_STOP_HIT` 净 +14.97、BCH `+5.38`）。说明该函数混用了「是否消费过 TP」与「止损触发性质」两个概念。

#### （b）数据核实与影响范围

用 A-JSON `windows_analysis.W_full.all_positions` 独立核对 `is_breakeven_like_initial_stop=True` 的行共 **4 笔**（`final_stop_move_pct` 全为 `0.001`）：

| 标的 | 入场 BJT | 净额 USDT | 说明 |
|---|---|---|---|
| AVAXUSDT | 2026-12-20 01:15 | -0.0602 | 未消费 TP，止损已移至保本盈利侧 |
| HYPEUSDT | 2026-12-25 03:45 | -0.1047 | 同上 |
| HYPEUSDT | 2026-12-25 22:15 | **+0.0354** | 持仓总净为正（含 Q3 减仓腿 +0.07、最终平仓腿 -0.03），因 Q3 减仓非 TP 消费导致 `tp_consumed` 为空 → 被记 `INITIAL_STOP_HIT` 且算进“赢家” |
| BNBUSDT | 2026-12-26 07:00 | -0.0599 | 保本侧止损 |

4 笔合计净 **-0.1894 USDT**（毛 +0.38、成本 0.57），与归因报告一致。9 笔 `INITIAL_STOP_HIT` 因此拆成 5 笔真初始止损（净 **-91.55**）+ 4 笔保本类（净 -0.19）。

影响边界（必须精确表述，不夸大）：

1. **不改变总胜率与总净盈亏**：HYPE +0.0354 无论标签叫什么都是 `net>0` 赢家，W_full 总胜率仍是 5/26=19.23%，总净仍是 -92.8033。改标签**不会**让整体胜率“机械变好或变差”。
2. **改变 reason 分桶胜率与 R/滑点统计**：`INITIAL_STOP_HIT` 桶从 9 笔（1 胜 8 负、净 -91.74）变成 5 笔（0 胜 5 负、净 -91.55），桶胜率从 11.11% 变 0%；混合计算 `stop_slippage_r`（`realized_r+1` 类指标）时，4 笔保本单的 `realized_r+1 ≈ +0.80~+1.08` 会严重扭曲真止损滑点统计（事实包 §5 line 106；判据注册表 C-RISK-01 `criterion_registry.py:64-70` 也专门警示过止损口径混淆）。
3. **冷却与熔断读取处被污染**（行号）：
   - `paper_trading.py:584-607` `recent_closed_trades`：读 `state_dir/paper_trades.jsonl` 中 `event=="PAPER_CLOSE"`（`:595`）且 `row.get("reason") != reason` 过滤（`:599`），**不读 `PAPER_REDUCE`**（所以 HYPE 的 Q3 减仓腿不触发冷却，只有最后一笔 PAPER_CLOSE 触发）。
   - 4h 冷却 `_post_initial_stop_cooldown_active`：`scripts/run_live_dry_run.py:2966-2975` 查 `reason="INITIAL_STOP_HIT"`，`:2975` 严格 `< latest_stop_ts + cooldown_seconds`。
   - 滚动 48h 冷却 `_rolling_initial_stop_cooldown_active`：`run_live_dry_run.py:2988-2997` 查 `reason="INITIAL_STOP_HIT"`，`:2994` 要求 `len(stops) >= rolling_symbol_cooldown_stop_threshold`（resolved_config 实测 `threshold=2`、`window=48h`）。
   - **组合连续止损熔断** `_portfolio_consecutive_stop_circuit_active`：`run_live_dry_run.py:3009-3016` 取全标的最近 `N`（resolved `count=2`）笔平仓，`:3013` 要求全部 `row.get("reason") == "INITIAL_STOP_HIT"` 才在 `2h` 内触发熔断——保本误标同样会喂假信号给组合级熔断。
   - 其他引用：`:1993`（scout 冷却回看 `reason="INITIAL_STOP_HIT"`）、`:2781-2786`（统一挂载到 `apply_dry_run_decision_controls`，命中则 `_cap_decision_to_watch`）。
4. **对本窗口已发生交易决策的实际影响评估**：W_full 内 4h 冷却拒单 1 次（BTW 12-19 17:15 附近，由 BTW 12-19 真初始止损 -19.54 触发）、滚动冷却拒单 0 次、组合熔断码 0 次、三种时间锚下冷却漏放均 0。因此**预期**将 4 笔保本误标从历史冷却统计剔除后，W_full 实际入场拦截结果差异为 0（其中 HYPE 12-25 22:15 前 48h 虽有 03:45 那笔保本误标，但即便剔除也不足阈值 2；更早的 12-23 15:00 真止损距 22:15 已超 48h）。但这是推断，必须作为验收判据用代码回放实证；且 `recent_closed_trades` 跨日读取整个 `paper_trades.jsonl`（含 Nov/Dec 更早历史），**历史其他窗口重放时拒单时点可能改变**。

#### （c）标签 bug 修复与历史版本化要求（不可悄悄改历史）

- **判为 bug 而非设计如此**：函数名 `_stop_exit_reason` 与 reason 字面 `INITIAL_STOP_HIT`（初始止损命中）的语义是“初始止损被触发”，而止损价已移到盈利侧保本位的平仓显然不是初始止损；现有 `tp_consumed` 代理只是因为最初假设“只有 TP 后才移保本”，忽略了 Q2 收紧、early breakeven、Q3 减仓等无 TP 路径。
- **修复方式（推荐最小破坏方案）**：
  - `PaperPosition` 增加显式字段（如 `initial_stop_price: float = 0.0`（0 表示旧状态未记录，加载时回退到 stop_price 并在派生层谨慎处理）、`stop_provenance: str = "INITIAL"` 以及 `stop_update_reason`），由三处移止损函数显式写入来源（`Q2_BREAKEVEN` / `EARLY_BREAKEVEN` / `POST_TP_BE` / `POST_TP_TRAIL`）；`_load_positions`（`:697-724` 已有 `setdefault` 模式）对旧状态文件给兼容默认。
  - 出场时保留旧 `reason` 字段用于未升级消费者，或升级为新闭集但**同时落 `exit_reason_schema_version` 与 `stop_provenance` 字段**。为避免破坏外部按旧字符串解析的脚本，更稳妥的是：**账本继续写 `reason`（新代码直接写正确闭集）+ 新增 `stop_provenance` 列**，离线归因报告优先按 `stop_provenance` 切分，冷却统一改调一个谓词（如 `is_true_initial_stop_close(row)`，内部按 schema 版本分别识别）。
  - `criterion_registry.py:82-88` 的 `C-COOL-01.expected` 写死了 `INITIAL_STOP_HIT` 文案，修改冷却口径时必须同步更新并升 `CRITERION_VERSION`/`criterion_hash`。
- **历史版本化纪律**：
  - **绝不覆写历史 `logs/**/paper_trades.jsonl` 里的 `reason` 字符串**，也不改 `paper_positions.json` 历史归档或 `paper_equity.json` 日快照。
  - 历史数据重分类走**离线派生映射表**（新增列 `derived_stop_class_v2` + `label_mapping_version` + 逐笔 `(position_id, old_reason, new_class, rule_version)` 清单与文件 hash），所有重映射报告表头强制标 `reason_label_v1` 或 `reason_label_v2`；跨版本合并窗口的 reason 分桶标 `NOT_COMPARABLE_LABEL_VERSION`（总净额与总胜率可合并，因不受标签影响）。
  - 运行期切换瞬间对「切换前已平仓的历史单」如何计入冷却必须统一：建议冷却回看对历史行用**同一个确定性派生函数**计算（如通过平仓腿记录的 `stop_price` 与 `entry_price`/初始止损价对比，或离线一次性生成只读 sidecar 映射文件，不改原账本），并在切换前跑一致性检查（本窗预期 0 拒单差异），写入上线记录。

---

### 1.3 抽查三：纸面成交无跳空穿价（`price == stop_price`）

**裁决：【成立】。这是纸面撮合模型的明确设定，不是实盘滑点测量；它系统性限制左尾证据，不能支持“止损执行精准”或“放宽止损更好”的结论。**

- 代码定位（`src/observability/paper_trading.py`）：
  - `_stop_hit`（`:1023-1026`）：SHORT `high >= stop_price`，LONG `low <= stop_price`（用整根 15m bar 的 high/low）。
  - 触发成交在 **`:354-356`**：`net = self._close_fraction(position, timestamp, position.stop_price, position.remaining_fraction, reason)` —— 直接以 `position.stop_price` 作为成交价。（任务书提示约 417 行，实测精确行号是 **356 行**；`_close_fraction` 定义在 **`:422-432`**。）
  - `_close_fraction`（`:424-432`）：`gross = _gross_pnl(..., price, ...)` 用 `stop_price` 计算毛利，另按出场名义额扣 `fee(notional, FEE_BPS)`（5bps）与 `fee(notional, SLIPPAGE_BPS)`（5bps），再摊分建仓成本。没有跳空缺口穿价逻辑（如 bar open 已跳过 stop 时按更差的 open 价成交）。
- 数据印证：W_full 9 笔 `INITIAL_STOP_HIT` 出场 `price==stop_price` 比例 **100%（9/9）**（事实包 line 106）。真初始止损净 R 在 `-1.08 ~ -1.20`、成本÷1R 中位 0.1824，说明 `-1.18R` 主要是 `-1R 毛亏 − 0.18R 双边成本` 的结果，而不是实际成交滑点；把 `realized_r + 1` 命名为 `stop_slippage_r` 才会把成本误读成滑点（混入了了保本单后更完全失真）。
- **额外的同 bar 内路径假设问题（独立补充，供止损/出场证据折扣）**：`_update_position`（`:335-404`）在一根 15m K 线内的处理顺序是：
  1. `:354` 先判**旧 stop_price** 是否命中（命中即全平剩余份额并 return/结束，不再检查本 bar TP）；
  2. `:377-389` 才循环检查 TP，TP 成交并 `_apply_post_tp_stop` 上移止损后 `:389` `break` 跳出循环，`:404` 直接结束本 bar，**不再用新的保本/trailing 止损价回头检查本 bar 剩余时段是否又跌穿了新止损**。
  这意味着：① 一根 bar 同时触及初始止损与 TP1 时，纸面**永远记止损**（对策略偏悲观/保守，压低收益与胜率）；② 一根 bar 触及 TP1 后把止损提到保本、但 bar 内随后回落跌穿保本价时，纸面**不当根出场**（要到下一根 bar 才检查，若下根反弹则躲过一次保本平仓，对策略偏乐观）。`price_source` 在 v1 JSON 中也标了 `intrabar UNVERIFIED_INTRABAR`。
- 对「止损滑点 / 止损放宽讨论」的证据限制：
  - 纸面模型把止损最坏成交锁死在 `stop_price`，只付固定 10bps 双边摩擦；真实永续在急跌/插针/跳空时会穿价成交甚至流动性不足，左尾亏损会比纸面 `-1.16R` 更厚，且多标的同跌时穿价具有相关性（左尾聚集）。
  - 因此既不能用本窗 `stop_slippage_r` 或 `price==stop_price=100%` 证明“止损零滑点/执行优秀”，也不能拿 5 笔真止损后 T+4h 均值 +0.085R / 中位 +0.611R（n=5，方向分化剧烈）论证“放宽止损能少亏”——放宽止损在不含跳空穿价模型里只会显得亏损更小、更不易触发，进一步放大回测幻觉。
  - 度量建议（仅离线敏感性，不改主账本成本口径 `cost_caliber`）：止损分表报告同时列 `fill_price_model="STOP_PRICE_ASSUMED"`、理想 `stop_price` 出场价、压力滑点情景（如止损腿额外 +20/+50/+100bps 或跳空穿价 -0.3%/-0.5%/-1% 情景）下的净期望与 5% 分位左尾。

---

### 1.4 抽查四：QNT 脱管未平仓仓（P1 生命周期问题）

**裁决：【成立】，属严重的持仓生命周期管理与估值失真缺陷（P1）。不仅 QNT 出场全停，其冻结浮盈还进入账户 equity 并间接影响后续新开仓的名义计算；AB 两臂也各冻结了一笔 QNT。**

#### （a）主循环遍历范围与出场检查代码路径（行号核实）

- `scripts/run_live_dry_run.py`：
  - `:241` 启动时 `symbols, symbol_meta = resolve_runtime_symbols(args, config)`（`:3343-3424` 解析固定池/重采样池），主循环 **`:353` `for symbol in symbols:`** 遍历该池。池重采样在启动解析阶段定池并写 manifest（`:3191` `resolved_symbols=tuple(symbols)`、`:3202-3204` 落 `universe_hysteresis`），进程运行中 `symbols` 不随单个 bar 动态把池外持仓补进来。
  - `:353-367` 调 `evaluate_symbol_in_cycle`（`:515-534` docstring 明确「只算不写……不碰 `paper.on_decision`」）；`:376` 或 `:405` 调 `commit_symbol_in_cycle`。
  - **`commit_symbol_in_cycle` 中唯一的账本入口在 `:867-873`**：`paper.on_decision(symbol=symbol, ..., kline=debug.get("kline", {}), timestamp=...)`；AB 实验臂在 **`:874-881`** 同样只对当前池内 `symbol` 调 `ab_ledger.on_decision(...)`；镜像微仓更新也在 `:882-889` 以该 symbol 的 kline 驱动。
  - 因为 QNT 自 12-12 起在 `universe_hysteresis.dropped` 中、不在 R0/R1/R2 `resolved_symbols` 里，QNT 不在 `symbols` → 上述 `paper.on_decision` 与 AB 臂 `on_decision` 对 QNT 自 `last_processed_kline_ts=1796939100`（2026-12-10 21:45 UTC / BJT 12-11 05:45）起 **0 次调用**，冻结 15.261 天（366.26h）。
- `src/observability/paper_trading.py` 出场触发链路：
  - `:205-222` `on_decision`：仅当 `symbol in self.positions`（`:215`）才调 `_update_position(symbol, kline, timestamp, decision_payload)`（`:216`）；若调用方把某标的传进来，`:217` 还要 `draft_payload.get("approved") and symbol not in self.positions` 才会开新仓——**出场更新与开仓共用 `on_decision` 入口**，若未来简单地把池外 symbol 塞进主循环，必须确保 `draft_payload["approved"]=False`（或走独立出场接口），否则池外标的可能被重新开仓！
  - `:335-404` `_update_position` 内集中了全部持仓管理：更新 `last_price = close`（`:345`）、MFE/best_price（`:346-347`）、early breakeven（`:348`）、post-TP stop（`:349-350`）、`hold_bars += 1`（`:351`）、`last_processed_kline_ts`（`:352`）、`_stop_hit` 止损平仓（`:354-358`）、Q4 防御退出（`:363-367`）/Q3 防御减仓（`:368-375`）、TP 分批（`:377-391`）、`_cost_breakeven_timeout`（`:392-399`）、`max_hold_bars` 超时退出（`:400-403`）。不调用该函数，以上**全部失效**。
  - 细节注意：`:342` `if timestamp <= position.entry_time or timestamp <= position.last_processed_kline_ts: return []` 防重复处理；QNT 漏了约 1464 根 15m K 线（15.26 天），修复时不能直接把最新一根 K 线塞给 `_update_position` 就完事（会漏掉期间早已触发 SL/TP/timeout 的历史时点，且 `hold_bars` 只 +1）。

#### （b）账户 equity 与敞口计算核实

- `paper_trading.py:676-684` `_unrealized_pnl` 遍历 `self.positions.values()`（全部持仓，不管是否在池内），用 `position.last_price`（QNT 恒为 **117.01**，开仓价 117.93，剩余 0.6）算毛利并扣预计出场 5bps fee + 5bps slippage，得 **+6.715915 USDT**；`:497` `equity = initial_equity + realized_pnl + unrealized`（`:529` `summary` 同式）——**确认账户 `equity` 仍用陈旧 `last_price` 计入浮盈**。
- 交叉精度小勘误：A-JSON `section7_open_positions` 显示 `qnt_daily_states_count=16`、`qnt_only_open_days_count=11`（即只有 QNT 一只未平仓的日快照为 11 个，`unrealized_pnl` 均精确为 6.715915），则其余非 QNT-only 日快照按 `16-11` 应为 **5 天**；报告文字写「其余 6 天」并列了 5 个日期（`12-13/15/16/17/25`）。这是报告文字计数小笔误，**不影响 QNT 冻结与估值失真的核心事实**（真实当前市价浮盈仍【未能确认】，本地无 12-10 后 QNT 行情）。
- 敞口与预算占用不对称：QNT 虽无价格管理，仍计入 `paper.positions` → `get_portfolio_state_snapshot` 的 `active_symbols`（`run_live_dry_run.py:2828` `active_symbol_names`、`:4236` 落盘），以及 `_paper_margin_used`（`:4611` 遍历全部 `paper.positions.values()` 累加 `notional * remaining_fraction / leverage`）和组合 `equity`/`summary`。且 QNT 当前账面止损价 `117.81207`（TP1 已消费，`tp_consumed=[0]`，保本价 `117.93*0.999`）、已记账 REDUCE 净 +7.362170——真实市价若早已涨破止损价，纸面仍悬空冻结并虚记 +6.72 浮盈。
- **AB 臂同样受污染**：归因报告 `:1028-1032` 证实 AB `legacy` 臂与 `trend_capture` 臂截止时也各持有未平仓 QNTUSDT SHORT（12-11 04:00 开仓，4x），同样冻结。这会直接污染 H3/AB 配对分母（QNT 在两臂都永不平仓或长期挂着）。

#### （c）修复方向评估与风控前置条件（对应裁决 R-05）

1. **遍历集合分离（正确方向，但有实现陷阱）**：持仓出场管理遍历 `pool_symbols ∪ open_position_symbols`（各账本独立取并集：`paper.positions`、`paper_exit_ab_ledgers[arm].positions` 等各自的未平仓标的），**新开仓仍严格受 `symbol in current_pool_symbols` 过滤**。实现上强烈建议给 `PaperTradingLedger` 新增专用出场接口（如 `update_position_for_symbol(symbol, kline, timestamp, decision_payload=None, allow_open=False)`）或给 `on_decision` 加显式 `allow_open: bool = True` 参数并对池外持仓传 `allow_open=False`；**不要**把池外 symbol 直接塞进现有 `evaluate_symbol_in_cycle` → `commit_symbol_in_cycle` 全流程（那会触发 `entry_chain` 打分、通道替换、Q1 绿通、`near_miss`、镜像账本更新等大量副作用，池外标的极易被包装成信号开仓）。
2. **池外持仓出场规则语义需写死**：`_update_position` 中 Q2 收紧与 Q4 防御依赖 `decision_payload["quadrant"]`（`paper_trading.py:932-934, 942-949`）。池外持仓若不跑完整打分，无 `quadrant` → 只执行 SL/TP/保本超时/max_hold（基础出场）；若跑完整 `build_context` 获取 quadrant，则要承担池外标的拉取 4 个周期公开 K 线的成本与 `DEGRADED` 回退风险。建议预注册写明「池外持仓只做基础出场（SL/TP/timeout/max_hold）+ 已有保本止损价维持」，并单测锁定该行为。
3. **标记价更新与补回放对回测/账本口径的改变**：
   - 补管理必须用**从 `last_processed_kline_ts + 900` 起逐根 15m 公开 K 线**顺序推进 `_update_position`（不能用当前最新价一次性市价平掉冒充历史出场），才能找到规则上第一次应触发 SL/TP/timeout 的真实 K 线时点。
   - 更新 `last_price` 与补平仓会改变账户 `equity`，而 `run_live_dry_run.py:1511`（Q1 名义计算 `account_equity`）与 `:2824` 等用 `equity` 决定后续新开仓名义/敞口比例——**修 QNT 会间接改变其他标的新开仓名义，属于组合行为变化，不只是修一个数字显示**。跨切版窗口必须标 `LIFECYCLE_AND_EQUITY_CALIBER_CHANGED` 分段，不可与修复前静默拼接。
   - 必须加**独立开关**（如 `offpool_position_management_enabled`，默认 False 供对照回放，开启时 manifest/health 落 `lifecycle_caliber_version`），先离线 shadow catch-up 重放生成 QNT 应出场时点/价格/净额报告（输出到新文件，不写生产账本），由主理人确认过渡差额处理方式（如一次性按补回放结果生成带审计说明的 `PAPER_CATCHUP` 过渡记录 vs 从切换时点起前向管理并保留历史差额披露）后再上线，**严禁手工改 `paper_positions.json` 的 `last_price` 或手改历史 `paper_trades.jsonl`**。
   - 增加持仓标记陈旧度监控：`timestamp - position.last_processed_kline_ts > 2*900` 即标 `POSITION_MARK_STALE` 并在 summary/health 单列；陈旧标记对应的浮盈在新开仓可用保证金评估中应保守处理（预注册写死折扣或按 0 浮盈计），防虚高浮盈撑大新开仓。

---

### 1.5 抽查五：`SIDE_THRESHOLD_OFFSET_LONG_10.00` 与多空样本失衡

**裁决：【部分成立（作为“遗留脏配置/异常拒单”的怀疑不成立；作为“有意长期多空不对称配置且原因码标签误导”的复核点成立）】。属有意的长期多空阈值偏置，非本周遗留脏改；现在不许改参，但必须澄清 4792 条拒单语义与多空方向拥挤风险。**

- **配置与 `resolved_config` 证据（行号与实测）**：
  - `configs/entry_chain.dry_run_regime_shadow.json` 有两处同名键：`:47` 嵌套在 `probe_conditions` 块内的 `"long_threshold_offset": 7.0`（`:48` `short_threshold_offset: 0.0`），以及顶层 **`:248` `"long_threshold_offset": 10.0`**（`:249` `short_threshold_offset: 0.0`）。JSON 不同层级键并存，加载器 `load_entry_chain_config` 以顶层 `10.0` 写入 `cfg.long_threshold_offset`，嵌套 `7.0` 进入 `probe_conditions`。
  - manifest `resolved_config` 实测（`logs/2026-12/...` 下 R0 `20261212T110322Z`、R1 `20261220T152135Z`、R2 `20261224T220214Z`，以及更早的 12-05 manifest）：顶层均为 `long_threshold_offset=10.0`、`short_threshold_offset=0.0`、`direct_threshold=82.0`、`probe_threshold=70.0`、`watch_threshold=62.0`，`probe_conditions` 内为 `long_threshold_offset=7.0`、`short_threshold_offset=0.0`、`enabled=true`。三份窗口内 manifest `resolved_config` 213 键 diff 为 `{}`、`config_sha256=b637ffb2…` 完全一致，且多份历史配置文件（`dry_run_v5_*` 等）顶层也写 `10.0`——**是长期有意的多空不对称设计，不是 R1 或本周有人误改的脏配置**。
- **阈值实际生效值（`src/signals/entry_chain.py:283-318` 精确推算）**：
  - `_side_threshold_offset`（`:300-306`）对 LONG 返回顶层 `10.0`、SHORT 返回 `0.0`。
  - `_score_to_action`（`:288-290`）：`direct_threshold = cfg.direct_threshold + offset`；`probe_threshold = cfg.probe_threshold + probe_offset`；`watch_threshold = cfg.watch_threshold + offset`。其中 `_probe_threshold_offset`（`:309-318`）因 `probe_conditions.enabled=true` 且含 `long_threshold_offset` 键，**LONG probe 覆盖为 `7.0` 而非 `10.0`**。
  - 因此实际生效阈值：
    - **LONG**：`DIRECT ≥ 92.0`（82+10）、`PROBE ≥ 77.0`（70+7）、`WATCH ≥ 72.0`（62+10）；
    - **SHORT**：`DIRECT ≥ 82.0`、`PROBE ≥ 70.0`、`WATCH ≥ 62.0`。
- **4792 条 `SIDE_THRESHOLD_OFFSET_LONG_10.00` 的真实含义（重要纠偏）**：
  - `entry_chain.py:284-286`：`if offset and reasons is not None: reasons.append(f"SIDE_THRESHOLD_OFFSET_{side}_{offset:.2f}")` —— 它在阈值比较 `:291` **之前**执行，**只要 LONG 且 offset≠0 就无条件追加到 `reasons` 列表**，不论最终 action 是 `NO_TRADE`、`WATCH` 还是 `DIRECT`/`PROBE`！
  - 归因报告 `:945` 与 `:972` 证实 W_full `gate_rejections` 13158 条全部是 `NO_TRADE`（11501）或 `WATCH`（1657）行，`FIB_PA_ARCHITECTURE_WEIGHTS` 13158 条全中也是通用标签；真正 `risk_allowed=true` 的开仓信号只有 DIRECT 11 + PROBE 18 = **29** 个（与 26 笔开仓同量级）。
  - 因此 **4792 不是“4792 个本可成交的 LONG 信号被门槛扼杀”**，而是“4792 条本来就不触发开仓（NO_TRADE）或仅观察（WATCH）的 LONG 评估行身上都带着这个偏移说明 token”。同理 `near_misses` 中该 token 161 次也只是标签继承。把 4792 当成“过滤器误杀 4792 次”去调参会被严重误导。另外 token 内嵌参数值 `10.00`，参数一改 token 名就变（违反任务书原因码稳定枚举要求，研究员 INT-P04 / C-07 已指出）。
- **多空样本分布核实（A-JSON `cuts.by_side` 实测）**：
  - W_full 26 笔中 **SHORT 23 笔（88.46%）**，净 **-73.2125**（毛 -33.0077、成本 40.2048），胜率 **21.74%**（5 胜 18 负）；
  - **LONG 仅 3 笔（11.54%）**，净 **-19.5908**（毛 -14.4449、成本 5.1459），胜率 **0%**（0 胜 3 负），单笔均亏 -6.5303。
- **风控视角**：
  1. `long_threshold_offset=10.0`（叠加 probe 7.0）把组合方向暴露压成 **88.5% 做空**，本质上嵌入了显著的**方向性空头 bet（short beta 倾斜）**。本窗口若遇市场反弹/逼空，23 笔同向 SHORT 高度暴露于共同 beta 回撤（簇相关性强），不能当成 26 个独立择时 alpha 样本看。
  2. 但也**不能**据此反向推出“offset=10 压抑了 LONG 赚钱能力、应把 LONG offset 降到 0 或负数”：本周 LONG 3 笔也全亏（-19.59），n=3 毫无统计功效；且 LONG 在 82–92 分数带的候选质量未做前瞻验证。
  3. 裁决：**`long_threshold_offset=10.0` 冻结不动**（既不当脏配置修掉，也不因多空比失衡去调它）；报告侧必须做多空分层与同期 BTC/横截面 beta 暴露披露（离线度量层 GO），并将「4792」类标签改为稳定枚举 + 参数值单列（见 R-18），消除标签误导。

---

## 2. OOS 样本与统计效力裁决

### 2.1 窗口核心统计与功效对照表

功效近似说明：下表 MDE 按预注册 v1 §5（`.md:56-57`）`MDE = (z_{0.975}+z_{0.80})·sd/√n_eff`（系数 2.8016，`target_effect = 1.4048 USDT/笔`）估算，其中 `sd` 取窗口逐笔 `net` 样本标准差、`n_eff` 取按簇大小计算的 Kish 有效样本量近似（`n_eff = N²/Σ cluster_size²`）。精确 MDE 应在正式管线中用簇级方差/`cluster_stats.py` 口径复算落盘，但下表已足够说明量级关系。

| 窗口 | 起止（UTC / BJT） | 笔数 / 簇块数 / Kish n_eff 近似 | 净额 | 单笔期望 | 双边成本 | 有符号 CI95% | 有符号 headroom（mean/cost） | 机械 abs headroom（周报显示） | 近似 MDE vs target 1.4048 | 跨 8h 资金费点的持仓数（估算） |
|---|---|---|---|---|---|---|---|---|---|---|
| **S1** | 12-18 16:00 → 12-20 15:21:35 UTC（BJT 12-19 00:00 → 12-20 23:21:35） | 6 / 5 / ~4.50 | -3.8633 | -0.6439 | 9.63 | [-4.5148, +2.0335] | -0.4013 | 0.4013 `NO_EDGE_OR_COST_BOUND` | ≈19.67（≫1.4048） | 2 |
| **S2** | 12-20 15:21:35 → 12-24 22:02:14 UTC（BJT 12-20 23:21:35 → 12-25 06:02:14） | 15 / 13 / ~11.84 | -79.7084 | -5.3139 | 29.0449 | [-9.8404, -0.3971] | -2.7443 | 2.7443 `PASS`（伪） | ≈8.01（5.7 倍于 1.4048） | 2 |
| **S3** | 12-24 22:02:14 → 12-26 04:00:22 UTC（BJT 12-25 06:02:14 → 12-26 12:00:22） | 5 / 4 / ~3.57 | -9.2316 | -1.8463 | 6.68 | [-4.7099, -0.0123] | -1.3823 | 1.3823 `PASS`（伪） | ≈4.07（≫1.4048） | 3 |
| W_full（参考） | 12-18 16:00 → 12-26 04:00:22 UTC | 26 / 22 / 19.88 | -92.8033 | -3.5694 | 45.3507 | [-6.6697, -0.6591] | -2.0463 | 2.0463 `PASS`（伪） | ≈6.42（≫1.4048） | 7 |

### 2.2 S1 / S2 / S3 能否充当 `ai300_oos_prereg_v1` 正式 OOS 裁决窗

- **S1：【不能，NO】——明确不是 OOS。**
  - 与 12-12 规则选择/探索窗口高度重叠：S1 的 6 笔中有 5 笔能匹配旧 43 笔窗口（这 5 笔净和 +3.56），`ai300_oos_prereg_v1.md:10` 明令「12-12 窗口是规则选择/探索样本，不得当作 OOS；下一窗口必须与 12-12 窗口完全不重叠」。
  - 起点 12-18 16:00 UTC 早于 v1 签发时间 `2026-12-20T00:00:00Z` 与签发后首个 `process_start`（R1 `2026-12-20T15:21:35Z`），池是 R0 池而非 v1 起点池。
  - 登记标签：`EXPLORATION_ONLY` / `OVERLAPS_12_12_SELECTION_WINDOW`。绩效结论为 `NO_EDGE_OR_COST_BOUND`（CI 跨 0，块数 5<10），且欠功效。

- **S2：【不能签发作“干净的正式锁定 v1 OOS 裁决窗”；但作为 v1 签发后第一段相对 12-12 不重叠的准 OOS/探索性前瞻段，其 H1 负向结果可如实采信披露】**
  - **符合 v1 字面形式的地方**：起点 R1（12-20 15:21:35 UTC）是 v1 签发（12-20 00:00 UTC）之后的首个独立 `process_start`，与 12-12 窗口**零重叠**；终点 R2 触发 v1 `.md:16` `end_rule`「其后第 8 个完整 UTC 日或下一次重启（先到者）」的「下一次重启」分支——**被 R2 在第 4.29 天截断在字面上符合 v1 规则，不算违规篡改窗口**；起点 manifest `resolved_symbols` 17 只也符合 `universe.rule`「以该窗口起点 manifest 的 `resolved_symbols` 为准」；13 个簇块 ≥ `min_blocks=10`。
  - **不能作为正式锁定 OOS 裁决窗的四条实质理由**：
    1. **预注册锁定字段从未实例化且已被事后阅读**：`ai300_oos_prereg_v1.json` 中 `sample.start = null`、`sample.end = null`、`locked_at = null`（实测 JSON 原文）。即签发时只写了规则模板，**没有把 S2 的具体起止 epoch 和锁定时间写入机器可读文件并冻结**。现在 S2 的盈亏、分层、归因、反事实、冷却回放已全部算完并公开阅读，此时再回填 `sample.start/end` 和 `locked_at` 属于**追溯锁定（retrospective lock）**，不满足前瞻预注册「在看结果前锁定具体样本范围与判据」的核心目的。
    2. **宇宙池内部定义冲突与换池混淆**：v1 JSON 里 `universe.rule` 写窗口起点 manifest 池（R1=17 只），但 `reference_universe_version` 却指向 `sampled_at=2026-12-12 11:03:17 UTC`（12-12 的 20 只参考池，hash `8391d6a4...`），且 `cross_window_comparable=false`。S2 池（17 只）与参考池（20 只）不同。量化混淆程度：S2 内 R1 新入池的 **ENA+VVV 共 7 笔净 -55.065（占 S2 净亏 69.1%）**；**剔除 ENA/VVV 后 S2 剩 8 笔净 -24.6436，单笔均值 -3.0804，块 bootstrap（8 块，4000 次，seed 42）95% CI = [-6.7319, +0.4353]（跨 0）**。这说明 S2「显著为负」对换池新入标的暴露高度敏感；剔除新标的点后估计仍为负（-3.08）但区间跨 0，**不能把 S2 的显著负区间直接读成“纯策略规则在恒定池上显著为负”**，也不能反过来因池变化而替策略洗白（剔除后照样 -24.64）。
    3. **统计功效对目标正效应严重不足**：MDE 近似 8.01 USDT/笔 ≫ 预注册 `target_effect=1.4048`（超 5.7 倍），窗口只有 4.29 天、15 笔；虽块数 13≥10，仍满足 v1 §5 `MDE > target_effect → UNDERPOWERED` 的功效不足语义（对检验一个正向小 edge 而言）。
    4. **判据公式缺陷 + 可复现链未闭环**：H1 `abs` 判定线缺陷；三份 manifest 均 `working_tree_dirty=true`（本地 `git diff` 为空、`config_sha256` 与 213 键一致、git hunk 仅 health/manifest 元数据，但 VPS 进程启动时工作树未提交内容不能完全凭本地 git 排除——归因报告已标【未能确认】）。
  - **S2 推荐登记状态（用结构化多字段，不硬塞进单一枚举）**：
    - `oos_registration_status`: `"EXPLORATORY_OOS_CANDIDATE_NOT_FORMALLY_LOCKED"`（非正式锁定 OOS，属探索性/准 OOS 证据）
    - `window_flags`: `["TRUNCATED_BY_RESTART_PER_V1_RULE", "PREREG_SAMPLE_AND_LOCK_FIELDS_NULL_RETROSPECTIVE_READ", "UNIVERSE_17_VS_REFERENCE_20_CROSS_WINDOW_NOT_COMPARABLE", "H1_CRITERION_ABS_FORMULA_DEFECT", "UNDERPOWERED_FOR_TARGET_EFFECT"]`
    - `h1_directional_finding`: `"STRONG_NEGATIVE_DIRECTION_EVIDENCE_H1_POSITIVE_EDGE_NOT_SUPPORTED"`（点估计 -5.3139，CI [-9.8404, -0.3971] 全负；剔除 ENA/VVV 后点估计仍为负 -3.0804 但 CI 跨 0）
    - **硬禁令**：S2 登记与任何 health/汇报摘要中 `passes` 一律为 `false`（或省略成本 PASS 字段并写 `NOT_ESTABLISHED/NEGATIVE`），**严禁出现 `PASS` 字样而不带紧邻的“伪 PASS 勘误”标注**。归因报告里现有的 `PASS (2.7443)` 列**不覆写原文件**，在主理人提交评审的汇总 MD 与本报告中显式勘误。

- **S3：【不能，NO】——在途未完结窗口（右删失），且严重欠功效（`UNDERPOWERED`）**
  - 时长仅约 1.29 天，既未到 v1 `end_rule` 的「第 8 个完整 UTC 日」，也没有发生下一次重启作为终点——cutoff 只是本地数据采集截止时刻，**窗口在自然规则下仍未结束**，属在途删失样本。
  - 仅 5 笔、**4 个 `symbol|utc_day` 块 < `min_blocks=10`**，按 `cost_caliber_audit.py:36,352-354` 必须判 **`UNDERPOWERED`**（`reason_code=BLOCKS_BELOW_MINIMUM`）；且期望 CI [-4.7099, **-0.0123**] 上限距 0 仅 0.0123 USDT，微扰一腿即跨 0。
  - 登记标签：`WINDOW_INCOMPLETE_CENSORED_AT_DATA_CUTOFF` + `UNDERPOWERED (n_blocks=4 < 10)`；周报中的 `PASS (1.3823)` 为负 CI + 块数不足双重伪 PASS，勘误为 `NEGATIVE_EXPECTANCY & UNDERPOWERED (passes=false)`。

### 2.3 当前证据下对策略的总风控结论与后续 OOS 规则

1. **总风控结论重申**：维持 PAPER dry-run，**禁止任何 LIVE 放行**；不依据本周窗改 `direct_threshold`、止损参数/距离、杠杆或出场主模式；S2 的证据支持「现行配置下 H1 正期望未获支持、方向显著偏负」，不支持任何新的正向规则替代方案已经胜出。
2. **关于「重启切窗」规则的前瞻修正（供预注册 v2 采用，v1 不改）**：
   - 研究员 §8.2 指出的矛盾真实存在：若任何运维补丁重启都触发 `process_start` 并重置「8 个完整 UTC 日」时钟，OOS 窗口会被永远切短。
   - 建议 v2 明确：**只有策略/成本/判据代码 hash、`resolved_config` hash、或交易池规则 hash 发生实质变化时才切窗并把前段标记结束；对于 `config_sha256`、代码 hash、`criterion_hash` 完全不变的纯运维重启，不重置 OOS 时钟**，仅记录 `restart_event` 并在敏感性分析中提供 `exclude_post_restart_24h` 对照。
   - 同时要求窗口**最短时长与最短簇数双门槛**（例如至少 8 个完整 UTC 日 **且** ≥10 簇且 MDE ≤ target_effect，若时长满但 MDE 未达标则标 `UNDERPOWERED` 而非自动无限延期——停止规则必须事先写死，不能“不显著就一直等、显著就提前停”）。
   - 若某窗口池因流动性滞回自然重采样而变化，预注册需事先规定：固定池（如冻结期初成分股用于 OOS 信号扫描）vs 动态池（用每日当时池但分层报告池变更事件）。**用哪条都行，但必须跑数前二选一写死**，不能事后挑选池定义解释盈亏。

---

## 3. 逐条修改裁决表（合并归因发现与研究员 C-01–C-07 / T1–T7，去重后 22 条）

> 裁决四态：`GO`（仅用于离线报告/度量/纪律层，可直接做，不改生产交易规则）；`条件GO`（满足前置条件与负控验收、升版本指纹并经主理人确认后才可实施/启用）；`NO-GO`（明确拒绝，含直接改参上线与纪律红线）；`仅探索观察`（只允许离线或 PAPER 影子预注册研究，不得触碰生产配置与主账本）。
> 类别标签：**A 判据/度量层修复**｜**B 数据与持仓生命周期/账本机制**｜**C 出场/入场策略规则**。

### 3.1 裁决总表（精简速查）

| ID | 对应来源 | 修改内容（一句话） | 类别 | 裁决 | 优先级 |
|---|---|---|---|---|---|
| R-00 | 风控独立发现 + 主理人交叉发现（H3 / INT-R03 旁路） | 封堵主账本 `paper_ab` 自动热切暗门（状态文件 override 无预注册自动生效、latch 不回滚）及漏算 `PAPER_REDUCE` 腿的触发统计口径 | A/B（运行期安全门） | **条件GO**（封堵暗门代码与守卫；上线重启前不得靠手改状态文件掩盖） | **P0（最高优先）** |
| R-01 | 归因① / C-01 / T1 / C-COST-01 | `cost_headroom` 改有符号并加 `mean>0 & ci_low>0 & min_blocks>=10`、统一 `evaluate_cost_gate` 负期望与 funding 短路 | A | **条件GO** | **P0** |
| R-02 | 归因① / INT-P01 / INT-P04 / C-07 | `health.json` 验收白名单化（`cost_state`/`strategy_verdict`/`data_health` 值域）+ `run_cost_gate` 修 abs 与窗口参数 + liveness/readiness 分离 | A | **条件GO** | **P0** |
| R-03 | C-01 / T1 / 归因分层表 | 离线分层报告标准化（成本后净期望/CI/cost_over_risk/有符号 headroom 首列、成本弹性表、funding 零值语义前置核验） | A | **GO** | **P0** |
| R-04 | 归因② / C-COOL-01 / C-RISK-01 | `INITIAL_STOP_HIT` 保本误标修复（显式 `stop_provenance`）、冷却/组合熔断只认真初始止损、历史标签版本化不改原账本 | B | **条件GO** | **P1** |
| R-05 | 归因③ QNT / 生命周期 | 池外持仓出场管理遍历=池∪全部未平仓（开仓仍限池内），逐根补回放管理+标记价更新，主账本与 AB 臂同步，开关隔离 | B | **条件GO** | **P1** |
| R-06 | 归因④a / H7 / INT-R05 | 立即永久拉黑 ENA/VVV（或 BTW/LTC） | C | **NO-GO** | **P2** |
| R-07 | 归因④b / Universe 规则 | 池成员变更对新开仓的 OOS 分层披露（报告层 GO）；新入池标的「N 天只观察」规则（研究层仅探索） | C/A | **GO（分层报告）/ 仅探索观察（入池观察期规则）**——拆为 R-07a / R-07b 两行见 3.2 | P1 / P2 |
| R-08 | 归因⑤a / T3 / INT-R01 / §7 | 放宽初始止损、推迟止损（含推迟一交易日） | C | **NO-GO** | **P0** |
| R-09 | 归因⑤b / T3 / C-01 | 止损「触发来源 vs 执行假设」分表归因与跳空穿价压力敏感性（离线度量层） | A | **GO** | **P1** |
| R-10 | 归因⑥ VVV 冷却个案 | 立即收紧冷却参数上线（48h≥1 或 24h≥1 真止损即拦） | C | **NO-GO** | **P1** |
| R-11 | 归因冷却研究 / R-10 后续 | 冷却规则（含方向无关 vs 方向相关）跨窗口预注册配对回放研究 | C | **仅探索观察** | **P2** |
| R-12 | 归因⑦a / H6 | 立即关闭 1x `q1_trend_launch` 通道或改其名义/杠杆 | C | **NO-GO（直接改参/重启关闭）** | **P2** |
| R-13 | 归因⑦b / H6 | 1x 成本地板结构性判据按预注册 H6 复算（解析成本地板 + 最小下单精度核验） | C | **仅探索观察** | **P2** |
| R-14 | C-04 / H5 / T3 | 同风险预算下「数量由权益×风险%与止损距离决定、杠杆仅作上限」配对复算 | C | **仅探索观察** | **P2** |
| R-15 | 归因⑧ / C-03 / H4 / T4 | 赢家端保本/移动止盈配对实验预注册升级（固定入场配对、右尾与左尾双约束）；**直接改保本参数上线另列 NO-GO** | C | **仅探索观察**（直接改参为 **NO-GO**） | **P2** |
| R-16 | 归因⑨a / H3 / INT-R03 | 把 `trend_capture` 切为主账本出场模式 | C | **NO-GO** | **P0** |
| R-17 | 归因⑨b / H3 / C-03 设计 | AB 实验装置去污染（臂级强制 `exit_mode`、名义/R 双口径、截尾配对分母治理） | A/B | **条件GO**（独立实验臂内改设计，不动主账本） | **P1** |
| R-18 | 归因⑩ / T5 / C-05 影子部分 | 15m `LIVE/STALE/GAP` 状态采集与单位/量额核验 + 先影子记录误报率（含 `build_context` 状态码修正） | B | **条件GO** | **P1** |
| R-19 | 归因⑩ / C-05 准入部分 | STALE/GAP/DEGRADED 接 dry-run「拒开新仓」硬门（出场永不阻断）与账本/未成交分母语义标注 | B/C | **条件GO**（须先通过 R-18 影子误报率门槛再启用硬门；funding 实测前保持 UNKNOWN） | **P1** |
| R-20 | C-02 / T2 / §4.1 | 信号级形态内安慰剂、门槛双探针（合成能过+必败）、正控不误杀率与 meta-负控 | A | **GO**（离线验证层） | **P1** |
| R-21 | C-06 / T6 / T7 因子侧 | score 去 beta/量能双列/位置条件化新因子增量研究；warmup/单位/已闭合 bar 治理拆分（审计部分 GO） | A/C | **仅探索观察**（因子进评分）/ **GO**（warmup 与已闭合 bar PIT 审计） | **P2** / P1 |
| R-22 | C-07 其余 / T2 / §4.2–4.7 / 多空标签 | UNKNOWN 留分母+`evidence_coverage`、`last_true_red_at` 真断言红回填、原因码去参数值（`interop_id`） | A | **条件GO** | **P1** |
| R-23 | T7 原则侧 / §7 全部 10 条 | T7 前视防线与「模型只测量规则交代码」纪律（GO）；LLM 直给信号/极端日后视/惩罚系数调参及 §7 十条热门项（NO-GO 备案） | C/A | **GO（纪律审计）/ NO-GO（§7 十条具体落地与 LLM 信号）**——明细见 3.2 R-23a/R-23b | P1 |

> 注：R-07、R-15、R-21、R-23 涉及性质不同的两个动作，按本报告「一行一个主裁决」原则在 3.2 中拆为 `R-07a/R-07b`、`R-15a/R-15b`、`R-21a/R-21b`、`R-23a/R-23b` 四对子条目（合计 26 行裁决明细，对应 22 个合并主题，无重复遗漏）。所有策略规则研究（标 `仅探索观察` 的 C 类项）现阶段的晋级路径一律 **NO-GO 直改生产**，必须等预注册 v2 前瞻 OOS 通过后再走独立审批。

### 3.2 逐条裁决明细（理由、前置、负控/验收、回滚、OOS 要求）

#### R-00：封堵主账本 `paper_ab` 自动热切暗门与残缺触发统计口径（风控独立核实，优先级最高）
- **类别 / 裁决 / 优先级**：A/B 运行期安全与实验纪律门｜**条件GO**（仅指实施封堵代码与守卫；**严禁**未经审批手工改配置或删改状态文件）｜**P0（全部修改中的第一优先）**。
- **代码与配置事实（行号全部实测核实）**：
  1. 当前生效配置：`run_manifest-20261224T220214Z` `resolved_config` 实测 `paper_ab_auto_report_enabled=True`、`paper_ab_auto_switch_enabled=True`、`paper_ab_auto_switch_min_closed_trades=40`、`paper_ab_auto_switch_min_reports=2`、`paper_ab_auto_switch_payoff_mult=1.3`、`paper_ab_report_closed_trade_interval=20`、`paper_exit_mode='legacy'`。三份窗口内 manifest 的 213 键 `resolved_config` diff 为 `{}`，即这个开关从 R0 到 R2 一直开着。
  2. 自动触发链：每轮循环末尾 `run_live_dry_run.py:442` 调 `maybe_write_paper_ab_auto_report` → `:1229` 用 `paper_ab_closed_stats(ledger)` 统计两个实验臂 → `:1230-1235` 当 `closed_count // 20` 进入新 batch 时生成报告 → `:1264` 调 `maybe_update_paper_ab_auto_switch`（`:1290-1310`）：当 `closed_trade_count >= 40` 且 `qualifying_streak >= 2` 时，直接写出 `{"paper_exit_mode_override": "trend_capture", ...}` 到 `ab_switch_state.json`（`:1141-1142`）。
  3. **永久 latch 不自动回滚**：`:1299-1300` 一旦 `paper_exit_mode_override` 已是 `"trend_capture"` 就直接 `return switch_state`，代码中没有任何逆向切回 `legacy` 的逻辑；即使后续 trend_capture 变差也**永不撤销**。
  4. **无重启热切主账本**：`effective_paper_exit_mode`（`:1160-1165`）只要 `config.paper_ab_auto_switch_enabled and override == "trend_capture"` 就返回 `"trend_capture"`（覆盖 `config.paper_exit_mode`）；主循环 **`:449-451`** 每轮执行 `if paper.exit_config.mode != effective_mode: paper.exit_config = paper_exit_config(config, scout=False, mode_override=effective_mode)` —— **直接改写主账本 `paper` 后续新仓位的出场模式，不改配置文件、不改 `config_sha256`、不触发 `process_start`、不写预注册记录**，完全绕过 INT-R03「禁止把 trend_capture 直接切为主出场账本」与 H3 预注册！这也能解释一个隐蔽现象：若中途发生热切，三份 manifest 的 `config_sha256` 依然全同，但运行期主账本出场模式已被状态文件暗中换掉（本窗内核实未发生：`main_direct`/`main_probe` 已平仓 18 笔全为 `legacy`，主账本 8 笔 `trend_capture` 全是 `q1_trend_launch` 通道自带；VPS 当前 `ab_switch_state.json` 实时内容不在本地日志快照中，需现场只读核查）。
  5. **触发指标本身失真（双重错误）**：`paper_ab_closed_stats`（`:1172-1173`）过滤 `row.get("event") == "PAPER_CLOSE"`，**漏掉所有 `PAPER_REDUCE` 分批止盈/减仓腿**！`actual_payoff_ratio` 是仅按这些最后一腿的盈亏算的 `avg_win / avg_loss`（`:1195-1208` 区间及 `summary` 口径），legacy 策略大量 TP1/TP2 分批利润躺在 REDUCE 腿里未计入最终 close 腿，导致 legacy 最后一腿更容易变成微利或小亏、盈亏比被系统性扭曲；`_paper_ab_trend_capture_qualifies`（`:1319-1325`）甚至在 `legacy_payoff <= 0` 而 `trend_payoff > 0` 时不需 1.3 倍直接 `return True`。而且被拿来比较的 `ab_ledgers` 两个实验臂本身还存在 R-17 已证实的 `payload.exit_mode` 污染（`legacy` 臂混入 39 笔 `trend_capture` 仓）——**拿漏腿失真且臂标签污染的指标，自动永久切换主账本**，属于 P0 级实验/安全治理事故隐患。注：现有单测 `tests/test_live_dry_run.py:2052-2055` 专门断言了 `effective_paper_exit_mode(...) == "trend_capture"` 与写入 `override`，即自动切换是旧代码刻意实现的功能，但与现行任务书/预注册纪律直接冲突，必须升版废除其对主账本的旁路权。
- **必备前置条件**：
  1. 主理人立即现场只读核查 VPS `resolve_paper_state_dir(args)`（`--paper-state-dir` / `--output-dir` / 默认 `<log_root>/../state/paper`）下 `paper_ab` 目录中的 `ab_switch_state.json` 与 `ab_report_state.json`：当前 `paper_exit_mode_override` 值、`qualifying_streak`、`report_count`、已生成 batch 报告列表（本地 find 未找到该文件，标【VPS 状态未确认】）。若已是 `"trend_capture"`，主理人须立即决定是否人工受控回退并记录审计事件（风控不自行删改）。
  2. 代码封堵方案（最小边界，不碰策略参数）：主账本 `paper.exit_config` **不再接受 `ab_switch_state.json` 的运行期覆盖**——最干净的改法是将 `effective_paper_exit_mode` 用于主账本 `paper` 的覆盖逻辑切断（主账本只读 `config.paper_exit_mode`；或增加硬编码守卫 `MAIN_LEDGER_AB_AUTO_SWITCH_FORBIDDEN = True`，除非显式传入仅测试用参数）；AB 自动报告可继续以 `shadow_only` 写诊断报告但 `maybe_update_paper_ab_auto_switch` 不得对主账本产生副作用（可保留纯记录但 `effective_paper_exit_mode` 主账本路径忽略之）。
  3. 若保留 `paper_ab_closed_stats` 作报告展示：口径改为**按持仓聚合全部 PAPER_OPEN/PAPER_REDUCE/PAPER_CLOSE 腿的 `net_pnl_full`**（与归因报告持仓口径一致，闭合残差=0），禁止用最后一腿代替整仓盈亏；报告显著位置标注「本 AB 装置未经 H3 预注册裁决，禁止用于自动切换」。同步更新 `tests/test_live_dry_run.py:2052-2055` 旧断言为「自动报告不再改变主账本 `effective_paper_exit_mode`」的新纪律断言，不可保留旧断言让新测试套件自相矛盾。
- **验收判据（含能判红的必败负控）**：
  - **负控 NC-R00-1（伪造状态文件热切必败）**：在状态目录写入 `ab_switch_state.json` 含 `{"paper_exit_mode_override": "trend_capture"}`，且 `config.paper_ab_auto_switch_enabled=True`、`config.paper_exit_mode="legacy"` → 调用主账本生效模式函数/跑一轮主循环初始化，断言主账本 `paper.exit_config.mode` 与 `effective_paper_exit_mode`（主账本用途）仍为 `"legacy"`（修复前必返回 `"trend_capture"` 判红）。
  - **负控 NC-R00-2（自动触发不 latch）**：构造满足 `closed_trade_count>=40`、`qualifying_streak>=2` 的合成报告喂给切换逻辑 → 断言主账本 `exit_mode` 不发生任何变化，且 `summary` 中不报告主账本被自动切换；连续再跑 10 轮 `paper_ab_auto_switch_enabled=True` 均不改变主账本模式。
  - **负控 NC-R00-3（REDUCE 腿漏算）**：构造一只仓 1 笔 OPEN、2 笔 `PAPER_REDUCE`（各 +10 毛盈利、净额合计 +18）与最终 1 笔 `PAPER_CLOSE`（净 -2）的仓位 → `paper_ab_closed_stats` 或新整仓统计口径算出的该仓净额必须为 +16（+18-2），不得只算 -2；若旧函数仍只统计 close 腿，则报告层必须禁用其 `actual_payoff_ratio` 做切换判据并测试通过。
  - **正控**：显式人工/配置修改 `paper_exit_mode`（走正式审批流程）仍能正常生效，证明封堵的是「状态文件暗门」而非锁死所有合法配置加载。
- **回滚/降级**：封堵代码若导致测试或主账本初始化异常 → 在**不重启前**先修复补丁；绝不可通过「恢复允许状态文件热切」来回滚。紧急情况下（若主理人发现线上 `ab_switch_state.json` 已被写入 override 但来不及改代码），临时风险隔离手段是主理人显式批准后设置 `paper_ab_auto_switch_enabled=false` 并受控重启（同时移除 override 状态需审计留痕，不可悄悄删除）——这属于一次性人工应急处置，与常规代码封堵分开记录。
- **样本外验证要求**：安全封堵项不需 OOS；封堵后窗口在 manifest/summary 落 `main_ledger_exit_mode_guard="LOCKED_TO_CONFIG"`，跨窗口核查 `main_direct`/`main_probe` 实际 `exit_mode` 与配置一致性作为每轮审计断言。

#### R-01：`cost_headroom` 有符号化与统一成本闸门判定（对应归因① / C-01 / T1 / C-COST-01）
- **类别 / 裁决 / 优先级**：A 判据/度量层修复｜**条件GO**｜**P0**。
- **理由**：实测 `expectancy=-3.5694, CI=[-6.6697,-0.6591]` 返回 `PASS/passes=true`（`cost_headroom.py:103,114-139`）；`evaluate_cost_gate` 在不跨 8h 资金费点的构造窗口也返回 `PASS/COST_OK`（`:352-362` 与 `:123-138`）。`classify_cost_headroom` 缺 `min_blocks=10` 被周报 `:205` 直接调用，导致 S3 4 块显示 PASS。v1 文件本身有 `abs` 公式缺陷，不可改 v1 原文，代码判据须升 `CRITERION_VERSION`。
- **必备前置条件**：
  1. 不触碰 `docs/plans/ai300_oos_prereg_v1.md/.json` 与任何 `prereg_hash`；新预注册另建 v2。
  2. `cost_headroom.py` docstring（`:11-12`）、`:103` 公式、`weekly_attribution_20261226.py:233` 公式文案同步改有符号（新跑输出用新文件，不覆盖已落盘报告）；`cost_headroom` 返回增加 `cost_headroom_signed` 明确命名，或直接把 `cost_headroom` 定义为有符号并在文档首行声明破坏性口径变更。
  3. 统一状态机与优先级：UNKNOWN/CONFLICT → 负期望/headroom 不足（`mean <= 0` 或 `headroom < 1` → `NO_EDGE_OR_COST_BOUND` 或新增 `NEGATIVE_EXPECTANCY` 并在 `REASON_CODES` `:38-50` 注册）→ 块数 `<10` 或 MDE>target `UNDERPOWERED` → CI 跨 0 `NOT_ESTABLISHED` → 窗口级 funding 规则 → PASS。`n_blocks < min_blocks` 的判断必须对正期望和负期望一视同仁地放在 PASS 之前；`classify_cost_headroom` 增加 `min_blocks: int = 10` 参数（默认 10，不再默认 2）。
  4. funding 规则不再由「是否跨 8h」碰运气：预注册 v2 写死规则（默认账本未记录 funding 即 `UNKNOWN`，禁止成本 PASS，除非调用方显式声明 `funding_not_applicable_short_hold` 并满足预注册阈值）；判据升 `CRITERION_VERSION` 到 v2（因 `cost_caliber_hash` 不含分类函数代码，必须靠 `criterion_hash` 变化留痕）。
- **验收判据（含能判红的必败负控）**：
  - **负控 NC-R01-1（本漏洞原样复现，断言层注入）**：`classify_cost_headroom(expectancy_point=-3.5694, ci_low=-6.6697, ci_high=-0.6591, cost_per_trade=1.7444, n_positions=26, n_blocks=22)` 断言 `status != "PASS"` 且 `passes is False`；修复前该测试必须**变红**（脚本正常跑通、返回了 PASS，禁止因 ImportError/超时“变红”）。
  - **负控 NC-R01-2（短持仓 `evaluate_cost_gate` 必败）**：30 笔 `net` 均值 -5、`cost` 1.7444、不跨 8h 资金费时点（`funding_state=NOT_APPLICABLE`）构造输入 → `evaluate_cost_gate` 断言 `passes is False` 且 `status != "PASS"` 且 `reason_code != "COST_OK"`。
  - **负控 NC-R01-3（最小成对符号变异）**：固定 `cost=1.5, n_blocks=12`，样本 A `mean=+2.0, ci=[1.0,3.0]`、样本 B 仅改符号 `mean=-2.0, ci=[-3.0,-1.0]`，断言 A 可通过而 B 绝不通过；另测 `mean=+2.0, ci=[-0.1,4.1]` 跨 0 与 `mean=-0.01, ci=[-2,1.9]` 均 `passes=False`。
  - **负控 NC-R01-4（块数边界）**：`mean=+2, ci=[1,3], cost=1.5` 下 `n_blocks=9` 断言 `status=="UNDERPOWERED"` 且 `passes is False`；`n_blocks=10` 才允许 PASS。
  - **正控不误杀**：强正 edge 合成集（现有 `test_strategy_optimization_20261220.py:78-84` 等）通过率 = 100%，一并报告「负控拦截率」与「正控通过率」两列。
- **回滚/降级条件**：若新实现导致正控集误拒或账本闭合字段解析异常 → 撤回代码补丁重新修复；在补丁未通过验收期间，所有成本准入状态**冻结为 `UNKNOWN`/`NOT_RUN` fail-closed**，**绝不回滚到“负期望可 PASS”的旧代码并让其生效做准入**。判据回滚版本号也只能回到 `NOT_RUN`，不能静默回退到旧 `criterion_hash` 混用。
- **样本外验证要求**：判据修复本身不需策略 OOS，但只准用于预注册 v2 下的新前瞻窗口裁决；历史窗口复算一律标 `HISTORICAL_REPLAY_CALIBER_CHECK` 并输出到新文件。

#### R-02：`health.json` 与 `vps_dry_run_healthcheck.py` fail-closed 加固（对应归因① / INT-P01 / INT-P04 / C-07）
- **类别 / 裁决 / 优先级**：A 判据/度量层（运行期观测接线）｜**条件GO**｜**P0**。
- **理由**：运行期 `write_health` 硬编码 `cost_state=NOT_RUN`、`strategy_verdict=NOT_RUN`（`run_live_dry_run.py:4410,4414`）是诚实的占位，默认 `validate_health_payload` 能拦 `cost_state=NOT_RUN`（`vps_dry_run_healthcheck.py:92-94`），但实测 `cost_state="NO_EDGE_OR_COST_BOUND"`、`strategy_verdict="GARBAGE"`、`data_health="DEGRADED"` 均返回 `[]` 通过；`allow_not_run_cost=True` 可放行 `NOT_RUN`；`run_cost_gate` 用 abs 旧函数且 `--window` 只限 3 个老窗口（`:98-110,183-185`）；`--window` 与 `--health-json` 全不传时完全不查成本与健康文件。
- **必备前置条件**：
  1. **先核查 VPS cron / 部署脚本实际调用参数**（当前【未确认】，见 INT-P01），确认线上是否有脚本依赖 `allow_not_run_cost=True` 或在 `health.json` 骨架阶段跑默认 `validate_health_payload`。
  2. **分离「进程活性健康 liveness」与「策略成本准入 readiness」**：liveness 只检查进程在跑、K 线新鲜、`orders_submitted=0`、文件可读回，允许 `cost_state=NOT_RUN`；readiness 验收（含任何准 LIVE/绩效验收场景）只接受 `cost_state=="PASS"` 且 `strategy_verdict` 在预定义闭集内。`allow_not_run_cost` 参数重命名为 `schema_only_validation` 或移出公开 API，CLI 绝不暴露放行 `NOT_RUN` 的开关。
  3. `validate_health_payload` 增加值域检查：`cost_state` 不在 `{"PASS","NO_EDGE_OR_COST_BOUND","NOT_ESTABLISHED","UNDERPOWERED","UNKNOWN","CONFLICT","NOT_RUN"}` 闭集内报错，readiness 模式下非 `"PASS"` 一律报错；`strategy_verdict` 必须在预定义状态闭集内（拒绝任意字符串）；`data_health`/`data_status` 增加值域白名单；`cost_headroom` 非空时必须与 `cost_state` 一致（如 `cost_state=="PASS"` 时 `cost_headroom` 必须为数值且 ≥1、CI 下界 >0）。
  4. `run_cost_gate` 改用 R-01 修复后的有符号口径，支持传入显式窗口起止 epoch（不再硬编码只限 `11-29/12-05/12-12`）；规定 readiness CLI 必须同时提供 `--health-json` 与成本窗口（或接已落盘的离线闸门结果文件并校验其 `criterion_hash`/`cost_caliber_hash` 与输入指纹）。
  5. 运行期 `health.json` 若要接真实成本结果，**必须**在离线/异步侧按固定周期（如每日或每 4h）计算后原子写入，且写明计算窗口与 `input_fingerprint`，禁止在主 15m 循环内同步跑 4000 次 bootstrap 阻塞扫描，更禁止未接计算就把 `NOT_RUN` 改成静态 `"PASS"`。
- **验收判据（负控）**：
  - 伪造 `cost_state` 分别为 `"NOT_RUN"`、`"NO_EDGE_OR_COST_BOUND"`、`"NOT_ESTABLISHED"`、`"UNDERPOWERED"`、`"GARBAGE"` 的 health.json，readiness 模式全部返回非空 problems（红）；`strategy_verdict` 分别为 `"NOT_RUN"`、`"GARBAGE"` 在 readiness 模式同样判红；`data_health="DEGRADED"`/`"STALE"` 在 liveness/readiness 各自规定模式下按白名单判定。
  - `cost_state="PASS"` 但 `cost_headroom=0.5` 或 `ci_lower=-1` → 判红（防字段自相矛盾）。
  - 负期望窗口喂给 `run_cost_gate` → `passes=False` 且 `main()` 退出码非 0。
  - **正控**：合法 PASS payload（`cost_headroom>=1`、`ci_lower>0`、hash 匹配）在 readiness 模式返回 `[]`；合法运行中骨架 payload 在 liveness/schema-only 专用函数下返回 `[]`。
- **回滚/降级条件**：若收紧后线上进程守护 cron 因骨架 `cost_state=NOT_RUN` 持续报警，**这是预期 fail-closed，不允许调松 `validate_health_payload` 来消警**；只能立即把 cron 切到明确的 liveness 命令（只看活性不看成本 PASS），策略 readiness 继续保持 fail-closed。
- **样本外验证要求**：观测层治理，无需策略 OOS；但上线重启按 §5 合并一次执行并落新 `criterion_hash`。

#### R-03：离线通道×名义/成本分层报告标准化与 funding 语义核验（C-01 / T1）
- **类别 / 裁决 / 优先级**：A 判据/度量层｜**GO**（纯离线报告模板与分析脚本，不改生产代码与交易）｜**P0**。
- **理由**：W_full 中 `q1_trend_launch|1x|trend_capture`（8 笔净 -1.11，名义中位 ~60 USDT，单笔成本 0.154 但成本/1R 中位 0.269 最高）、`main_probe|3x|legacy`（7 笔 -42.91）、`main_direct|4x|legacy`（7 笔 -85.68）、`main_direct|5x|legacy`（4 笔 +36.90）严格共线；6 笔毛盈（合计 +1.94）被 8.23 成本翻成净亏 -6.29；`COST_BREAKEVEN_TIMEOUT` 10 笔成本 24.77 超过毛亏 21.57。必须标准化首表防止读者只看胜率或名义杠杆排名。
- **必备前置条件**：所有行可回溯到 `(ledger_id, position_id)` 且 `assert_cost_closed` 闭合残差 = 0；报告表头固定写 `criterion_version`、`cost_caliber_hash`、成本模型 `constant_assumption (5+5bps)`、`funding=UNKNOWN`；杠杆率与通道共线时自动附 `CONFOUNDED_CHANNEL_LEVERAGE_EXIT` 标记。
- **验收判据（负控）**：表头同时含 `n_positions`、`n_clusters(n_blocks)`、净期望、簇级 95% CI、`cost_over_risk`、有符号 `cost_headroom`、成本 ×0.5/×1/×2 弹性；`n_blocks<10` 的格子状态硬写 `UNDERPOWERED`（负控：构造 4 块正期望表行，断言状态列绝不渲染 `PASS`）；funding 数据核验检查 UTC 00/08/16 应有点数、非空率、0 值占比与块状直方图，出现缺时点/块状补 0 → 整列回退 `UNKNOWN` 且净期望不补 0（负控：注入 20 个连续 0.0 伪造“无资金费”列，断言 `funding_quality_flag != "VERIFIED"` 且报告保持 `funding=UNKNOWN`）；共线负控（构造通道与杠杆 1:1 映射的合成表，断言报告含 `CONFOUNDED` 警告且无“杠杆 X 优于杠杆 Y”因果结论字段）。
- **回滚/降级**：纯离线展示层，出问题回滚模板脚本即可，历史报告不覆盖。
- **OOS 要求**：度量层无需 OOS；基于分层表提出的任何调参/择币建议自动降级为 P2 探索候选，不得直接引用本窗表格晋级。

#### R-04：`INITIAL_STOP_HIT` 保本误标修复与历史版本化（归因② / C-COOL-01）
- **类别 / 裁决 / 优先级**：B 数据与持仓生命周期/账本机制｜**条件GO**｜**P1**。
- **理由**：`paper_trading.py:1035-1036` 只看 `tp_consumed`，导致 4 笔 `stop_price` 已收在盈利侧（+0.1% buffer，`final_stop_move_pct=0.001`）的单被记为 `INITIAL_STOP_HIT`；污染 `:2966`（4h 冷却）、`:2988`（48h 滚动）、`:3013`（组合连续止损熔断）及止损 R/滑点统计。总胜率与总净不受影响。
- **必备前置条件**：按 §1.2(c) 增加 `initial_stop_price` 与 `stop_provenance`（`INITIAL/Q2_BREAKEVEN/EARLY_BREAKEVEN/POST_TP_BE/POST_TP_TRAIL`）字段与 `_load_positions` 兼容默认；冷却与熔断统一调用 `is_true_initial_stop_close(row)` 谓词，替换 `:1993,2966,2988,3013` 散落的 `reason=="INITIAL_STOP_HIT"` 字面量（或保留枚举名但确保真初始止损才写该枚举）；不覆写历史 `paper_trades.jsonl` 原 `reason`，历史映射走带 hash 的 sidecar/派生层与 `reason_label_version`；升 `CRITERION_VERSION` 并改 `C-COOL-01.expected` 文案。
- **验收判据（负控）**：
  - **负控 NC-R04-1（保本单混入冷却必败）**：构造 `tp_consumed=[]`、经 Q2 收紧把 `stop_price` 移到盈利侧后被击穿平仓的单 → 新标签/`stop_provenance` 非初始止损，`recent_closed_trades(reason="INITIAL_STOP_HIT")` 及 4h/48h/组合熔断回看均**不**计入该平仓。
  - **正控（防修瞎安全阀）**：构造 2 笔**真初始止损**相邻平仓（间隔 30 分钟，中间夹 1 笔保本止盈平仓 → 组合熔断不触发；改为连续 2 笔真初始止损 → 组合熔断 `count=2` 必须触发）；同标的 4h 内再入场真信号必须被 `SYMBOL_POST_INITIAL_STOP_COOLDOWN` 降为 WATCH（若修完不触发即判测试红）。
  - **兼容负控**：加载不含新字段的旧版 `paper_positions.json` 不抛错，且对无法判断来源的旧 `INITIAL_STOP_HIT` 行按明确的 `legacy_label_fallback` 规则处理并在报告中计数披露，不得静默丢单。
  - **历史回放闭合**：重放 W_full 全部 26 笔入场时点，输出修复前后 4h 拒单（基线 1）、滚动拒单（基线 0）、熔断拒单（基线 0）差异清单；若差异非 0 必须逐笔给出证据并标历史口径变化，禁止改断言硬凑 0。
- **回滚/降级**：运行期若新标签函数异常，可退回报告层 `reason_label_version=v1_legacy` 展示，但**已上线的真止损保护逻辑与止损出场本身不回滚**；冷却回看采用同一版本谓词，禁止一半冷却看 v1 一半看 v2。
- **OOS 要求**：口径修复非策略 alpha；切版写入 manifest `exit_reason_schema_version`，跨切版窗口 reason 分桶标 `LABEL_VERSION_CHANGED`（总绩效可连续比较）。

#### R-05：池外持仓生命周期管理与标记价更新（归因③ QNT）
- **类别 / 裁决 / 优先级**：B 数据与持仓生命周期/账本机制｜**条件GO**｜**P1**。
- **理由**：`run_live_dry_run.py:353` 只遍历启动池 `symbols`，出场管理仅在 `commit_symbol_in_cycle:867` → `paper_trading.py:216` → `_update_position` 触发；QNT 掉出池后 15.261 天未处理（SL 117.81207、TP、超时全停），`_unrealized_pnl:681` 用冻结 `last_price=117.01` 算出 +6.715915 计入账户 `equity:497`，同时 QNT 仍占 `active_symbols` 与保证金（`:4611`），AB 两臂也各冻结一笔 QNT。属“只算敞口、不管死活”的危险状态。
- **必备前置条件**：
  1. 实现 §1.4(c) 的独立出场路径（持仓集合 `pool ∪ open_positions` 按各账本分别取并集；开仓仍严格 `symbol in pool`；池外持仓强制 `allow_open=False` 或调用专用 `update_position_only` 接口），主账本、AB 两臂、`scout`（若适用）各自按自身持仓键集处理。
  2. 预注册写死池外持仓出场范围（建议基础 SL/TP/`COST_BREAKEVEN_TIMEOUT`/`max_hold_bars` + 已设保本价维持，无 quadrant 时 Q2/Q4 overlay 明确不触发并落字段说明）。
  3. 漏处理 K 线**从 `last_processed_kline_ts + 900` 起逐根 15m K 线顺序补推进** `_update_position`（不用最新价一次性跳平）；每次补推前后 `last_price` 只取 `_positive_float` 有效 close，K 线拉取失败/陈旧（距当前 >1 bar+容差）时标记 `POSITION_MARK_STALE`、**不更新 `last_price` 为坏值**并单列陈旧敞口。
  4. 独立配置开关 `offpool_position_management_enabled`（验证期默认关做对照，开启落 `lifecycle_caliber_version`）；上线前先用公开历史 15m K 线对 QNT 自 2026-12-10 21:45 UTC 起做**离线 shadow catch-up 预演**（不写生产账本），把「规则上应在何时以何价平仓、净额多少、与账面 +6.72 浮盈差多少、对其他持仓名义的连带影响」报告交给主理人二次审批过渡方案后，才开启运行期开关。
  5. 陈旧浮盈不得撑大新开仓预算（预注册写明：标记陈旧的持仓浮盈在风险预算计算中按保守值计入）。
- **验收判据（负控）**：
  - **负控 NC-R05-1（池外止损必平）**：池内无 `QNTUSDT`、主账本持有 QNT 仓，后续 K 线 `high` 穿透 `stop_price` → 开启开关后必须产生 `PAPER_CLOSE` 平仓，且全程 **0 笔**该标的 `PAPER_OPEN`。
  - **负控 NC-R05-2（防池外开仓）**：构造池外标的 K 线使完整 `entry_chain` 打出高分 `DIRECT`，走池外管理路径后仍必须 0 新开仓（证明 `allow_open=False` 硬隔离生效）。
  - **负控 NC-R05-3（坏价防污染）**：模拟池外 K 线接口返回空、NaN、负价格或陈旧 bar → `last_price` 不得变为 0/负/NaN，持仓不得被凭空平仓，状态落 `POSITION_MARK_STALE`。
  - **正控与回归**：开启开关前后，池内正常持仓的出场结果与全部新开仓决策在相同输入下**逐字节一致**（若池外补平仓改变了 `equity` 进而改变名义，须单列差异并解释来源，禁止混进信号逻辑差异）；AB 臂池外未平仓键同步闭合。
- **回滚/降级**：若尚未执行一次性历史过渡校准，关闭 `offpool_position_management_enabled` 即可回退到池内遍历模式（仅用于对照诊断）；若已执行过渡校准/补账，回滚必须从切换前账本快照备份恢复并保留回滚审计日志，**禁止手工删改 `paper_trades.jsonl` 行**。QNT 存量仓的实际处置方式（补回放追平 vs 切换时点起管理）未获主理人书面确认前，默认只出预演报告、不执行任何账本变更。
- **OOS 要求**：生命周期修复不做 alpha OOS，但上线后至少跑满 1 个完整预注册观察窗，对比开启前后 `equity`、未平仓标记陈旧率（应降为 0）、保证金占用与新开仓名义分布；跨切版窗口标 `LIFECYCLE_CALIBER_CHANGED`。

#### R-06：立即拉黑 ENA/VVV（或 BTW/LTC）（归因④a / H7 / INT-R05）
- **类别 / 裁决 / 优先级**：C 出场/入场策略规则（标的准入）｜**NO-GO**｜**P2**。
- **理由**：ENA+VVV 8 笔 -61.36（占 W_full 净亏 66.11%）是事后按结果挑出的最差标的（VVV 5 笔 -52.32、ENA 3 笔 -9.04），属典型 post-selection 过拟合；样本仅 3–5 笔且与通道/杠杆共线。事前无任何规则能在 R1 时点预知这两个标的未来一周亏损。S2 剔除 ENA/VVV 后剩余 8 笔仍净 -24.64（点估计未转正、CI [-6.73, +0.44] 跨 0），拉黑也救不了策略。预注册 H7 与任务书 INT-R05 已明确禁止永久拉黑 BTW/LTC，只允许事前结构性准入条件在独立窗验证。
- **验收/负控（针对未来任何“拉黑某标的”提案的准入测试）**：只接受预注册结构性规则（如流动性档位、上市时长、波动率/点差分位），**提案文本含具体标的代码名单即被 lint 拒绝**。负控：对 W_full 标的标签做 1000 次随机置换，每次挑“事后亏损最大 2 个标的”生成黑名单回放，统计随机黑名单也能产生正“账面改善”的比例——若该比例很高（预期极高），报告必须展示该安慰剂基线，禁止把事后剔除收益表述为规则有效。
- **回滚/降级**：本条 NO-GO 直接拒绝执行，无生产回滚问题；未来若有预注册结构性准入条件上线，回滚条件按该预注册的失效判据执行。
- **OOS 要求**：任何标的准入条件变更须按 v1 H7 / v2 对应假设在不重叠独立窗口复现「条件命中率 + 剔除后净额改善 CI 下界 > 0」，并做 leave-one-symbol-out 敏感性。

#### R-07a：池成员变更对新开仓的 OOS 分层披露（归因④b 度量层）
- **类别 / 裁决 / 优先级**：A 判据/度量层｜**GO**（离线/报告层）｜**P1**。
- **理由**：R1 池 20→17（新进 ENA/VVV，移出 5 只）、R2 池 17→20（回补 XMR/XLM/PAXG），`universe.rule` 与参考池冲突已被证实影响 S2 解释。必须把池成员 diff 与每笔交易是否属于「相对参考池/前池新入标的」显式分层。
- **前置与验收（含负控）**：读取相邻 manifest `resolved_symbols` 计算 `added_symbols`/`dropped_symbols`，给每笔交易打 `pool_membership_stratum`（`in_reference` / `newly_added_since_ref` / 池版本 hash）；报告并列主池层与新入池层的笔数、净额与簇 CI。负控：构造一个属于 `added_symbols` 但漏打标签或池 hash 缺失的交易 → 断言分层报告抛出/标注 `POOL_STRATUM_UNRESOLVED` 且该行单列，不并入老池统计。回滚：纯报告层可回滚。OOS：度量层无需 OOS，跨池版本比较标 `cross_window_comparable=false`（沿用 v1 字段语义）。

#### R-07b：「新入池标的 N 天只观察不开仓」规则（归因④b 规则层）
- **类别 / 裁决 / 优先级**：C 出场/入场策略规则｜**仅探索观察**｜**P2**。
- **理由**：本窗只有一次换池事件（R1）和 2 个新入标的（ENA/VVV）样本，无法区分「新入池普遍短期效应差」与「这次恰好碰到两个差标的」。池由流动性 50M/35M 滞回驱动，新入池标的本身可能带高动量属性，N 天观察期参数极易过拟合。
- **前置与验收（含负控）**：先离线跨历史 **≥3 次独立换池事件、≥15 个新入池标的×事件簇**做预注册配对研究（新入标的 vs 同池未换出的老标的、按市场状态匹配）；主终点为新入标的组相对老标的组的扣成本净额差，簇级 CI 下界 >0 才算存在“新入池劣势”可假设空间。负控：安慰剂规则——随机指定老标的假装“新入池”套用同样 N 天禁入，若随机禁入也频繁获得同等账面改善，则证明该规则只是选股择时的代理而非新入池效应。回滚：仅研究，不进生产；未来若晋级预注册 v2 失败即淘汰，不动现行池门槛（50M/35M）。OOS：须预注册 v2 + 至少 2 个前瞻换池窗口验证。

#### R-08：放宽初始止损 / 推迟止损（含推迟一交易日）（归因⑤a / T3 / INT-R01 / §7）
- **类别 / 裁决 / 优先级**：C 出场/入场策略规则｜**NO-GO**｜**P0（纪律红线）**。
- **理由**：5 笔真初始止损净 -91.55，出场后 T+4h 漂移均值 +0.085R / 中位 +0.611R 但 60% 反弹 vs 40% 继续逆向、方向严重分化（n=5 无推断力）；12-12 基线 16 笔止损后 T+8h 中位 -0.85R、13/16 MAE≤-1R（INT-R01）反向支持不放宽。纸面 `price==stop_price` 模型不含跳空穿价，放宽止损在模拟里会虚假地显得更好、实盘中则把左尾拖大。外部「止损 288 格零增益→取消止损」未在币圈复现且有 288 格多重检验；「同向>70% 止损推迟一交易日」在 7×24 币圈无开盘锚，等于给 15m 策略拖出 24h 裸敞口。
- **验收/负控（提案拦截门）**：任何策略提案若使任一仓位的初始 `stop_price` 距入场价比例大于现行对应档位（初始止损放宽）或修改最大出场时限/推迟触发为跨日，提案检查器直接判 `FORBIDDEN_STOP_WIDENING`。负控：把 `stop_pct` 乘 1.1 或把止损推迟 24h 的提案样例输入检查器，断言 100% 命中拒绝标签。
- **回滚**：直接拒绝，无回滚；任何换名词包装（如“优化止损结构以抬升盈亏比”）若实质放宽初始止损距离，同样 NO-GO。
- **OOS 要求**：红线项不设“跑一次 OOS 就能放宽”的通道；如未来要讨论止损位置重构，必须以**不放宽初始单笔风险预算 R** 且引入真实跳空滑点模型为前提，另起预注册 v2。

#### R-09：止损「触发来源 vs 执行假设」分表归因与压力敏感性（归因⑤b / T3 / C-01）
- **类别 / 裁决 / 优先级**：A 判据/度量层｜**GO**（离线分析层）｜**P1**。
- **理由**：当前 `INITIAL_STOP_HIT` 混了 5 笔真止损（-91.55）与 4 笔保本单（-0.19），`price==stop_price` 100% 使 `stop_slippage_r` 失真（事实包 line 106），读者易把「-0.18R 成本」误读成「+0.18R 反向滑点」或反过来。
- **前置与验收（含负控）**：基于 R-04 的 `stop_provenance`（离线可先用 R-04 派生规则）出分表：真初始止损 vs 各保本/移动来源分别列笔数、毛/成本/净、净 R（分母用真实初始 1R）、理想 `stop_price` 出场价 vs `FILL_MODEL_STOP_PRICE_ASSUMED` 标签、成本/1R 比；并列压力滑点/跳空情景表（仅作敏感性，不改 `cost_caliber`）。已知答案测试：W_full 真初始止损表行数必须 = 5、净额合计 = -91.5531（容差 1e-4）。负控：故意往输入里塞入 1 笔 `is_breakeven_like_initial_stop=True` 的行，断言过滤器将其剔除且若混入输出断言立即变红；`stop_price` 缺失时不得用 `entry_price` 顶替算 R（必须报 `UNKNOWN`）。
- **回滚**：纯离线报告，可独立回滚。OOS：度量层无需 OOS，作为未来任何止损提案的标准报告模板。

#### R-10：立即收紧冷却规则上线（归因⑥ VVV 23.5h 二连止损）
- **类别 / 裁决 / 优先级**：C 出场/入场策略规则（风控冷却参数）｜**NO-GO**（立即改参上线）｜**P1**。
- **理由**：现行冷却**执行漏放为 0**（4h 与 48h 规则 26 笔入场漏放均 0）。VVV 个案是首笔真止损 -21.14 后隔约 23h10m 换 `main_probe` 通道、反向 LONG 再入场、30 分钟再亏 -17.07：现行 4h 冷却早已过期、48h 滚动需 ≥2 次才触发，规则按设计运行，不是执行 bug。收紧回放结果不稳健且方向相反：
  - 「48h≥1 次 INITIAL_STOP 码即拦」拦 7 笔账面净节省 +15.66，但其中含保本误标污染计数（如 HYPE 22:15 的计数来自 BE-like 单），且**拦掉 BTW 12-20 01:00 TP3 +25.86**；
  - 「24h≥1 次真初始止损即拦」只拦 3 笔，被拦净额合计 +6.40，净节省为 **-6.40（越拦越亏）**，同样错杀 BTW +25.86（距前次止损仅 8h45m）。
  - 净节省完全由 BTW +25.86 与 VVV -17.07 两笔个案正负决定，n=26 远不够。且冷却规则**方向无关**（反向也拦），个案的“反向开仓”特征不能直接推出方向无关冷却有效。
- **验收/负控（针对任何试图绕过本 NO-GO 直接上线的冷却变更）**：任何改 `post_initial_stop_cooldown_*` 或 `rolling_symbol_cooldown_*` 配置 PR 必须附带预注册编号与前瞻 OOS PASS 证据，否则 CI 配置守卫判红。边界负控（供未来研究使用）：测试候选时点恰好 `t == latest_stop_ts + cooldown`（现行 `:2975` 严格 `<` 应放行）与 `t == latest_stop_ts + cooldown - 1`（应拦截）必须一过一拒；报告脚本负控：构造被拦交易含净盈利单的样本，若收益报告只输出“避亏额”而不输出“错杀盈利额”和净节省，断言报告自检失败。
- **回滚**：本条不执行任何变更，现行 `4h` 与 `48h/≥2/24h` 参数保持不变。
- **OOS 要求**：冷却参数属风控规则，任何未来调整必须在 R-04 标签修复完成后做跨多窗口预注册配对回放，并在新前瞻 OOS 下验证净节省 CI 下界 >0。

#### R-11：冷却规则（阈值、窗口、方向无关性）预注册配对回放研究（归因⑥ 研究分支）
- **类别 / 裁决 / 优先级**：C 出场/入场策略规则｜**仅探索观察**｜**P2**。
- **理由**：VVV 个案提出了一个值得检验但未被证明的问题（同标的短间隔重复止损是否有可预测聚集），但本窗反事实样本太小（被拦 3 与 7 笔）。允许离线规范化研究，禁止凭个案上线。
- **前置与验收（含负控）**：候选网格事先冻结并披露 `grid_size`（如只比 3–4 个事前候选：现行 4h + 48h/≥2/24h 对照「24h≥1 真止损」「48h≥2 同方向真止损」等，禁止跑 200 格挑最好）；主终点为同信号配对净节省的簇级 bootstrap CI（按 `symbol|utc_day` 或止损事件簇），同时报误杀净盈利额、被拦笔数、H4/规则覆盖分叉；与现行规则比净节省需 Holm 校正。负控：①「随机时点假止损」安慰剂——在标的随机时点注入假想止损时间戳套用相同冷却规则，若随机假止损也能筛出同等净节省，说明只是市场波动状态过滤的别名（状态代理）；②配对键错配负控（交换两笔被拦记录索引）必须触发配对校验报错。
- **回滚**：研究结论为负或 CI 跨 0 → 标 `NOT_ESTABLISHED` 并保留现行冷却参数，不晋级生产。
- **OOS 要求**：须预注册 v2（写明主终点与唯一候选）+ 不重叠新窗口（≥10 簇、MDE 达标）验证；单窗口反事实改善不得直接晋级。

#### R-12：立即关闭 1x `q1_trend_launch` 通道或改其名义/杠杆（归因⑦a / H6）
- **类别 / 裁决 / 优先级**：C 出场/入场策略规则｜**NO-GO**（现在直接改配置并重启关闭/改参）｜**P2**。
- **理由**：`q1_trend_launch|1x|trend_capture` 8 笔净仅 **-1.1146**（占 W_full 净亏 **1.2%**），而主亏源是 4x 通道 -85.68 与 5 笔真止损 -91.55。H6 两项判据本窗虽均不利（1x 净期望 -0.1393 ≤0、成本/1R 中位 0.269 ≥0.15），但 1x 单与 `trend_capture` 出场模式共线，且**仅为减少每周 ~1 USDT 的小通道亏损去改配置重启进程，会再次切碎 OOS 窗口并打断在途观察，运维与统计代价远大于收益**。任务书 INT-R04 也禁止据表面杠杆对比直接升降杠杆。
- **验收/负控（防直接改参）**：配置守卫对 `q1_trend_launch` 相关杠杆/开关/名义参数 diff 要求显式预注册晋级单号，无单号 CI 判红。负控：喂入一份把 1x 直接改成 2x 杠杆或关闭通道的提案（无预注册号），断言配置守卫拒绝。
- **回滚**：不执行变更，1x 通道维持现状（如后续因其他已批准 P0/P1 修复必须重启时，也**不顺手**改它，保持单变量纪律）。
- **OOS 要求**：若要走 H6 规则调整，按 R-13 先完成结构化判据确认与预注册。

#### R-13：1x 通道成本地板结构性判据按预注册 H6 复算（归因⑦b / H6）
- **类别 / 裁决 / 优先级**：C 出场/入场策略规则（结构成本研究）｜**仅探索观察**（离线复算 + 预注册确认，不动现网）｜**P2**。
- **理由**：1x 通道名义中位仅 ~60.31 USDT，单笔往返成本 0.1541 USDT（名义的 ~0.2%），而单笔净期望 -0.1393、`cost_over_risk` 中位 0.269；12-12 基线 1x（n=10）成本/1R 也在 [0.1922, 0.3998]（INT-L04）——**两个独立窗口 `cost_over_risk` 中位均显著高于 H6 阈值 0.15**。`cost_over_risk` 有解析来源：`cost / R_amt = (2*(fee_bps+slippage_bps)*notional) / (notional*stop_pct) = 2*10bps / stop_pct`（与名义成正比缩放抵消！注意：若 `R_amt = notional * stop_pct`，则纯比例 fee/slippage 下 `cost/R` **与名义无关**、只取决于 `stop_pct`！）。这是独立风控复核发现的关键数学事实——让我们写清楚：
  - 在 `fee=5bps, slip=5bps` 按名义比例收费、无固定最低费用模型下，`双边成本 / 名义 = 10bps = 0.001`，而 `1R 风险额 / 名义 = stop_pct`（本窗 1x `cost_to_1r` 中位 0.269 反推对应 `stop_pct ≈ 0.001/0.269 ≈ 0.37%`，止损距离极窄），**所以 `cost_over_risk` 高本质上是因为 1x 信号的初始止损距离 `stop_pct` 特别窄（约 0.37%），而不是名义 60 USDT 太小本身**！名义小影响的是 USDT 单笔盈亏量级与最小下单精度舍入，不改变按比例的 `cost/R`（在不含最小手续费台阶的模型里）。
  - 这个推导揭示了为什么 H6 把问题命名为「1x 小风险金额通道是否因成本地板结构性负期望」混合了两个概念：比例成本占 R 比由止损距离决定，小名义额外的问题是 USDT 绝对收益微小、价格步长舍入与最小下单台阶。写进报告能显著提升评审深度！
- **前置与验收（含负控）**：在预注册复算中把「止损距离窄导致 `cost/R` 高」与「小名义导致最小下单精度/舍入损失」拆开报告：① 报告 1x 与其他通道的 `stop_pct` 分布对比（负控：用解析恒等式 `cost_to_r_expected ≈ 0.001/stop_pct` 与实际账本 `cost_to_1r` 对账，偏差超过价格舍入容差即标 `COST_FORMULA_MISMATCH` 并排查——若偏差来自 `risk_1r_usdt` 分母定义不同，必须查明并写清，不得混用）；② 最小下单量/币数步长舍入测试：构造名义 5 USDT 与 60 USDT 样本，检查币数按 stepSize 向下取整后 `cost_over_risk` 与名义变化；③ H6 判据按预注册原文复核（`期望 > 0 且 cost_over_risk 中位 < 0.15`），结果无论正负均如实记录，为 v2 是否保留 1x 提供证据。
- **回滚**：仅离线/影子，不进生产。
- **OOS 要求**：H6 涉及通道关闭属结构性规则变更，须在预注册 v2 中明确是沿用原 H6 标准还是修订标准（修订则升 v2 新编号，不改 v1 原文），用独立窗口复核 1 次即可，无需为微仓反复搜参。

#### R-14：同风险预算下「数量由权益×风险%与止损距离决定、杠杆仅作上限」配对复算（C-04 / H5 / T3）
- **类别 / 裁决 / 优先级**：C 出场/入场策略规则（仓位 sizing）｜**仅探索观察**（离线/影子配对，不动现网杠杆与名义）｜**P2**（研究员标 P1，按本报告策略研究口径归 P2）。
- **理由**：杠杆×通道×exit_mode 严格共线（`main_direct|4x` 全亏 -85.68，`main_direct|5x` 4 笔 +36.90 全靠两笔大赢家），当前无法把盈亏差归因于杠杆本身。同风险预算（固定 `R_amt`、按 `stop_dist` 换算数量、杠杆只限保证金上限）是检验 H5 的正确设计方向。
- **前置与验收（含负控）**：固定 `risk_amt = equity * r_pct`（r_pct 预注册唯一值）、`quantity = risk_amt / abs(entry_price - stop_price)`、`notional = quantity * entry_price`；杠杆只决定所需保证金是否超过账户可用保证金/杠杆上限，超限记 `LEVERAGE_CAP_INFEASIBLE` 或按预注册规则降数量（**规则只能二选一事先写死，不得亏损后选择对自己有利的分支**）；初始止损价与触发严格不动。验收指标：风险预算恒等式闭合（`|实际初始风险 - risk_amt| / risk_amt < 容差`）、同批决策逐笔配对净收益差、最大回撤与 5% 分位左尾、`cost_over_risk` 变化、最小下单失败率。负控：① `stop_dist = 0` 或极小输入必须触发名义/风险上限保护或明确拒算（绝不产生无穷数量）；② 最小成对变异：其他字段不变只把止损距离减半，未触及上限时数量必须翻倍；③ 把杠杆上限从 5x 降到 2x 的样本中，杠杆上限截断行为必须可复现且原因码明确。
- **回滚**：任何影子/回放阶段随时丢弃，不晋级则维持现行仓位与杠杆规则。
- **OOS 要求**：预注册 v2 的 H5（Control 现行 3–4x 主通道 vs Treatment 同风险预算 sizing；主终点风险标准化配对净收益差 CI 下界 >0，Holm），不重叠新窗口、≥10 簇、MDE 达标。

#### R-15a：直接修改保本触发值/移动止盈参数或延长 `COST_BREAKEVEN_TIMEOUT` 上线（归因⑧ 直接改参面）
- **类别 / 裁决 / 优先级**：C 出场/入场策略规则｜**NO-GO**｜**P2**。
- **理由**：赢家捕获率中位 0.344（close MFE 中位 1.855R）与出场后 T+4h 漂移均值 +1.452R（80% 顺向）基于 **n=5 净盈利赢家**的事后选择样本（先按结果挑出赢家再看后续涨没涨，天然高估“出场太早”）；T+8h 有效样本更只有 n=4（BNB 截断）；镜像 AB 里 `trend_capture` 多持回吐反而在 17 个差异对中 15 对跑输 legacy。`COST_BREAKEVEN_TIMEOUT` 10 笔净 -46.34、出场后 T+4h 漂移 -0.073R（出场并不早），INT-R02 已明确否定延长该超时。
- **验收/负控**：提案守卫拦截任何无预注册号的保本触发 R、trailing 倍数、`cost_timeout_bars` 配置修改（负控：喂入延长 `cost_timeout_bars` 或改 `early_breakeven_trigger_r` 的无预注册配置 diff → 断言拒绝）。
- **回滚**：不执行变更。OOS 路径见 R-15b。

#### R-15b：保本/移动止盈赢家捕获预注册配对实验升级（C-03 / H4 / T4 研究面）
- **类别 / 裁决 / 优先级**：C 出场/入场策略规则｜**仅探索观察**（离线/影子固定入场配对研究）｜**P2**（研究员 C-03 标 P1，按策略研究归 P2）。
- **理由**：把 T4/C-03 放到严格固定入场配对与右尾保护下检验是合理的科学方向，但必须防止用「捕获率提高」或「曾浮盈占比」代替净期望改善。
- **前置与验收（含负控）**：固定同一批入场（标的/方向/时点/数量一致），**唯一主变量**是单一预注册保本触发值（只准 1 个主候选值进确认性检验，网格搜索只准作探索且披露 `grid_size` 并做多重校正）；主终点严格按 H4 升级版：配对净收益差均值（或预注册明确的单一统计量）簇级 CI 下界 >0 且 Holm p<0.05，同时左尾 5% 分位不恶化、TP3/top-5 盈利右尾保留率不低于预注册下限，捕获率只作次要解释指标。负控：①「随机时点同持有期」基线负控（随机入场也能有高曾浮盈/高捕获，若候选规则对随机基线优势不显著则标 `MFE_MIRAGE` 淘汰）；②分叉覆盖负控（构造 `通道×出场原因` 关键分叉覆盖数为 0 的样本，断言该分叉输出 `NOT_EXERCISED` 而非当作通过或静默略过）；③右尾保护必败样本（构造一个保本更早但把唯一 TP3 +25.86 砍成 +3 的合成路径，若总净额差变负则必须判淘汰，禁止只看胜率或捕获率判胜）。
- **回滚**：预注册配对不过或右尾截断恶化 → 直接淘汰，维持 `legacy` 与现行保本参数；未来上线后若右尾净贡献跌出预注册下限立即回滚到 v1 参数。
- **OOS 要求**：预注册 v2 下不重叠前瞻 OOS 窗口（≥10 簇、MDE 达标），与非污染 AB 装置（R-17）配合。

#### R-16：把 `trend_capture` 切换为主账本出场模式（归因⑨a / H3 / INT-R03）
- **类别 / 裁决 / 优先级**：C 出场/入场策略规则｜**NO-GO**｜**P0（纪律红线）**。
- **理由**：AB 两类干净子集方向相反且整体 `NOT_ESTABLISHED`：镜像 83 对 `tc−legacy` 差和 **-5.10**（95% CI [-0.0978, -0.0303] 全负，17 个差异对 tc 仅 2 胜 15 负，胜率 legacy 24.10% vs tc 9.41%）；非镜像真对比 15 对差和 **+16.16**（CI [+0.137, +2.364]）但 10/15 完全相同、5 个正差全集中在 S2 且主要受 ENA +7.27、VVV +5.42 等个别尾部路径推动。主账本 8 笔 `trend_capture` 全部是 `q1_trend_launch` 1x（净 -1.11），通道共线不可作对照。12-12 基线 37 对差值 -54.6、p=0.2344 同样为 `NOT_ESTABLISHED`，任务书 INT-R03 明令禁止切换。
- **验收/负控**：配置/状态文件 `exit_mode` 切换守卫（含 `effective_paper_exit_mode` 切换状态文件，见 `run_live_dry_run.py:449-454`）在无预注册晋级凭证时拒绝切换。负控：模拟写入把主账本 `exit_mode` 改为 `trend_capture` 的配置/状态切换请求，无凭证断言被拦截并保留 `legacy`。
- **回滚**：直接 NO-GO 不执行；主账本维持 `legacy`。
- **OOS 要求**：只有 R-17 修复后的干净 AB 实验装置在预注册 v2（H3）下于独立前瞻窗口跑出「配对净收益差 CI 下界 >0 且跨子窗方向一致」后，才可提交主理人评审是否切换；单窗或单类样本结果永不直接晋级。

#### R-17：AB 实验装置去污染与配对截尾治理（归因⑨b / H3 设计 / C-03 设计）
- **类别 / 裁决 / 优先级**：A 判据/度量层（实验装置设计）+ B 实验账本口径｜**条件GO**（仅在独立实验/影子账本内改设计，不动主账本出场规则）｜**P1**。
- **理由（含独立代码根因核实）**：
  - **污染根因代码已定位**：`run_live_dry_run.py:874-881` 把同一个 `decision_payload` 原样传给所有 `paper_exit_ab_ledgers` 的 `on_decision`；`paper_trading.py:280` 开仓时用 `exit_mode = str(decision_payload.get("exit_mode") or self.exit_config.mode)`，随后 `:409` `_position_exit_config` 用 `mode = position.exit_mode or self.exit_config.mode`——**仓位级 `exit_mode` 覆盖了实验臂账本自身的 `self.exit_config.mode`**！因此 `q1_trend_launch` 在 payload 里带 `trend_capture`，导致 `legacy` 实验臂账本里出现 39 笔 `trend_capture` 仓位（W_full 非镜像 legacy 臂 20 笔里有 5 笔 tc），实验臂标签名存实亡。
  - 镜像微仓名义中位 50 USDT（往返成本 ~0.10 USDT）与非镜像主仓名义 ~1300 USDT 的信号来源不同（镜像多来自 near_miss 路径，非镜像来自 DIRECT/PROBE），**外推性受信号总体不同限制**；虽然 10bps 比例费用占名义比例相同，但 tick size/币数步长舍入和最小价格跳动在 50 USDT 名义下的粒度占比更高。
  - **配对截尾与 H3 判据缺陷**：镜像 legacy 83 笔、tc 85 笔，配对 83 对、未配对 2 键——tc 出场晚更易在 cutoff 时未平仓而落选，形成**出场速度相关的非随机删失（informative censoring）**，天然偏袒早平的一方；且 v1 H3 判定线「差值中位 > 0」在 79.52% 配对完全相同（差值=0）的零膨胀分布下**中位数恒为 0，结构性极难通过**，预注册统计量设计不合理。
- **必备前置条件**：
  1. 实验臂强制臂级出场模式：实验账本忽略 `decision_payload["exit_mode"]` 覆盖（或新增 `enforce_ledger_exit_mode=True` 配置，仅对 `paper_exit_ab_ledgers` 开启，主账本保持原行为），使 `legacy` 臂所有新仓 `position.exit_mode=="legacy"`、`trend_capture` 臂全为 `trend_capture`；两臂接收**完全相同的信号子集、入场时点、标的、方向与仓位名义（或相同 R_amt）**。
  2. 出场因果 AB 与“通道自然混合出场对比”分开命名、分开报告，禁止把含 `q1` 内部对照（双臂同为 tc）的 20 对当纯出场模式对比（主分析只能用真对比子集并事先写死排除规则）。
  3. 配对分母采用预注册规则处理右截尾：要么用**统一行政随访终点 + 期末未平仓按同一公开收盘价统一估值（mark-to-market）配对**，要么固定「两臂都闭合」队列并同时报告含期末估值的全配对队列做敏感性；未配对键单独落台账（含原因与差额）保持四格闭合，禁止 inner-join 静默吞掉。
  4. 预注册 v2 中把 H3 主终点统计量写清楚（建议改为**配对净收益差均值**或 Hodges-Lehmann 配对位置估计的簇级 bootstrap CI 下界 >0；若保留中位数判据必须承认 80% 相同结构下功效趋近 0），这属于对 v1 的升版修订，不改 v1 原文、不用于解释旧窗口。
- **验收判据（含负控）**：
  - **现成必败负控（修复前必红）**：构造 `decision_payload` 含 `exit_mode="trend_capture"` 喂给 `legacy` 实验臂账本开仓 → 断言生成的 `position.exit_mode == "legacy"`（当前 `paper_trading.py:280` 下必返回 `trend_capture` 使测试变红）。
  - **配对闭合负控**：人为从两臂配对输入中删掉一臂的 1 行制造 1 个未配对键 → 断言配对分母校验器报错或输出 `unpaired_n=1` 台账且 `N_start = N_paired + N_unpaired` 闭合；若配对器静默 inner-join 吞掉该差异即判测试失败。
  - **入场一致性负控**：交换两臂两笔不同入场时点的持仓记录 → 配对键校验立即报错（不允许按列表位置 `zip` 错配，呼应研究员 §4.6 的异步 zip 错配教训）。
- **回滚/降级**：实验装置修复若未通过配对与污染测试 → 实验自动报告停止输出方向性结论并标 `EXPERIMENT_DESIGN_INVALID`，可保持 `shadow_only` 模式继续只记数据；主账本完全不受回滚影响。
- **OOS 要求**：设计修复后，H3 必须在预注册 v2 的新前瞻 OOS 窗口重新积累样本裁决（旧污染窗口数据只能作探索性参考，不可清洗后与前瞻数据拼接冒充一个正式预注册窗）。

#### R-18：15m 行情 `LIVE/STALE/GAP` 采集、单位核验与状态位修正 + 影子误报统计（归因⑩ / T5 / C-05 影子部分）
- **类别 / 裁决 / 优先级**：B 数据与持仓生命周期/账本机制｜**条件GO**｜**P1**。
- **理由（代码核实补充）**：
  - `run_live_dry_run.py:3855-3882` `build_context` 拉公开行情异常且有 `warmup_history` 时，回退使用**启动时缓存的旧 warmup 历史**（`:3862-3868` `cache_fallback=True`）并返回 `context_health="DEGRADED"`；`evaluate_symbol_in_cycle:540-547` 只把 `data_health` 变量改为 `DEGRADED`（轮内粘滞），而 `apply_dry_run_decision_controls`（`:2768-2795`）与 `entry_chain.py`（grep 无 `data_health`）**都不检查它**，降级缓存 context 仍可正常打分并开新仓。
  - 即使 `public_market_context` 在 `:4060-4067` 因 bar 数不足返回 `degraded_context`，`build_context:3860` 仍返回 `"OK"`（状态标签不一致）；`health.json` 的 `data_health`/`data_status` 在 healthcheck 中也只查类型（R-02 已实测 `'DEGRADED'` 通过）。
  - dry-run 用 Binance 公开 REST K 线，实际会发生的是网络超时/限流导致回退旧缓存、15m bar 刚闭合延迟导致拿到未闭合或滞后 bar、偶发缺根/乱序 bar；不像实盘撮合有真实部分成交。因此数据健康门在 dry-run 是**防“拿陈旧缓存信号模拟开仓”污染样本**的关键，不是摆设。
- **必备前置条件**：统一状态闭集 `LIVE / STALE / GAP / INSUFFICIENT_HISTORY / DEGRADED_CACHE`（与现有 `data_health` 值域映射表一起写入 healthcheck 白名单）；校验最新已闭合 15m bar `open_time` 距当前周期的时间差（容差 = bar 周期 + `post_close_delay_seconds` + 预注册网络裕量）、相邻 bar 连续性（900s 间隔，识别 GAP）、bar 未闭合过滤（`open_time + 900 <= now`）、`quote_volume/base_volume` 落在 `[low,high]` 价格容差带内及单位量级校验；修正 `build_context:3860` 在 `degraded_context` 时仍返回 `"OK"` 的问题。**第一阶段仅影子落字段与 `would_reject` 日志，不改任何实际交易。**
- **验收判据（含负控）**：
  - 注入最新闭合 bar 滞后超容差、中间缺 1 根 15m bar、包含未闭合 bar 的 histories → 分别判 `STALE`、`GAP`、`UNVERIFIED` 并给出 `would_reject=True`，禁止用前推 last price 或缓存旧 bar 冒充 LIVE。
  - 负控：把上一周期缓存旧 histories 喂入但标记当前时间为新周期 → 必须识别为 `STALE`/`DEGRADED_CACHE` 而非 `OK`。
  - 单位负控：注入 `quote_volume` 与 `base_volume` 比值偏离 `[low,high]` 超容差或乘数差 1000 倍的样本 → 判 `UNIT_CONFLICT` 并 `would_reject`。
  - 正控不误杀：正常连续 LIVE 数据流下 `STALE/GAP` 影子误报率必须低于预注册上限（如 <0.5% 周期），且「误报率」与「越界放行率」分母分开统计。
- **回滚/降级**：第一阶段影子层若误报异常高，回滚影子日志字段即可（不影响交易）；若已修正 `build_context` 状态标签导致上游断言 `data_health=="OK"` 的逻辑触发，先修断言消费方再上线，不回退到谎报 `OK`。
- **OOS 要求**：属数据测量层修复，不需策略 OOS；但影子统计须跑满至少 1 个连续完整周（覆盖工作日/周末与多次行情波动时段）才允许进入 R-19 硬门评审。

#### R-19：数据健康位接 dry-run「拒开新仓」与未成交/资金费分母语义（归因⑩ / C-05 准入门 / C-07）
- **类别 / 裁决 / 优先级**：B 数据健康风控机制 + C 准入条件｜**条件GO**（硬拒仅在 R-18 影子误报率达标并经主理人确认后开启；启用前只准影子）｜**P1**。
- **理由**：`apply_dry_run_decision_controls` 当前对 `DEGRADED` 数据不拒开新仓，会把网络故障期的陈旧缓存决策写进 OOS 样本；但反过来，若硬门容差未经验证，会把正常信号大量误拒、改变策略分母。
- **必备前置条件**：
  1. R-18 影子运行满预注册观察期且误报率、越界率达标；硬门只对**新开仓**生效（`action` 从 PROBE/DIRECT 降为 WATCH 并写专用原因码如 `DATA_STALE_NO_ENTRY` / `DATA_GAP_NO_ENTRY`），**绝不阻断任何已有持仓的出场、止损、减仓**（持仓管理的 K 线输入若缺失/陈旧，必须标记风险敞口而非用坏价格假平仓）。
  2. 数据健康门必须挂在 `apply_dry_run_decision_controls` 等唯一拒开新仓路径上并落决策日志分母，便于离线回放「若无健康门会多开哪些单」。
  3. **分母语义区分 dry-run 与实盘**：当前纸面账本没有真实委托/部分成交/拒单，账本中 `partial_fills`/`unfilled_cancelled` 继续如实标 `NOT_RECORDED` 或 `NOT_APPLICABLE_PAPER_MODEL`，**严禁把纸面 100% 成交写成“未成交率 0%、可成交性完美”**，也严禁把 `gate_rejections` 的 13158 条 `NO_TRADE/WATCH` 信号评估行当“交易所拒单”。
  4. **funding 零值哨兵**：dry-run 账本本身不记 funding（保持 `NOT_RECORDED_V1`/`UNKNOWN`），不往账本塞模拟 funding 行；funding 零值/单位核验只针对外部公开 funding 历史离线核验（R-03），通过前所有成本结论保持 `funding=UNKNOWN`（遵守 INT-R07）。
- **验收判据（含负控）**：构造一个打分远超阈值但 `data_health=STALE` 的候选 → 开启硬门后必须降为 WATCH、账本 0 新开仓且 `gate_rejections` 带 `DATA_STALE_NO_ENTRY`；同一标的已持有仓位遇到 `STALE/GAP` → 若后续恢复推送的 bar 触及 `stop_price` 仍必须能平仓出场（负控：断言硬门代码绝不包裹或拦截 `_update_position` 出场分支）；构造 `data_health` 字段缺失的决策输入 → fail-closed 拒开新仓（`UNKNOWN` 不当 OK）。回滚：若误拒率超预注册上限（如拒开正常信号 >2% 或关键分叉覆盖变 0），关闭硬门开关退回 R-18 影子模式，不修改容差参数凑通过（调容差须升判据版本、旧段标 `NOT_COMPARABLE`）。
- **OOS 要求**：接入硬门改变了实际开仓分母（防坏数据开仓），属于样本/风控准入口径变化：启用后窗口标 `DATA_GATE_ENABLED`，与未启用窗口分开比较绩效，或在 v2 预注册中明确启用后的新窗口作为 OOS 起点。

#### R-20：信号级形态内安慰剂、门槛双探针与正控不误杀率（C-02 / T2 / §4.1）
- **类别 / 裁决 / 优先级**：A 判据/度量层（验证方法）｜**GO**（离线验证管线与测试层）｜**P1**（研究员 C-02 标 P0；本项为离线测试基础设施，不改交易，列 P1 与 R-01 同期推进即可，无需阻塞 P0 判据修复）。
- **理由**：现有 52/52 负控全红（INT-L03）却没拦住 `cost_headroom` 负期望 abs 漏洞，证明纯工程负控绿不等于策略判据有效；且只报应红拦截率不报正控通过率，无法区分「门灵敏」与「门永远拒」。
- **前置与验收（含负控）**：形态分层变量（位置分位×量价状态层）与分箱边界在跑数前写入配置/hash，只用 t 时点已知信息；每个新判据/过滤门必须配 ① 已知必败样本（拦截率须 =100%）② 合成能过正样本（触发率须 >0 且达预注册线）③ 同形态层×同标的×同时段随机入场安慰剂；存量 52 条负控逐条审计红因，把 `ModuleNotFoundError`/超时/空结果触发的“假红”剔除重补并如实公布修订后计数。
- **验收判据（针对验证器的 meta-负控）**：写一个**恒返回 PASS 的哑门**跑双探针套件 → 套件必须在「必败样本漏放」断言上失败；写一个**恒返回 REJECT 的哑门**跑双探针套件 → 套件必须在「正控样本通过率」断言上失败；两个哑门都漏检（套件全绿）即判验证框架不合格。回滚：离线验证脚本可独立回滚。OOS：安慰剂与分层不得引入未来数据；信号级安慰剂本身用历史数据即可做，新门晋级仍需前瞻 OOS。

#### R-21a：warmup、单位、已闭合 bar 与跨源一致性审计（T6 数据卫生侧）
- **类别 / 裁决 / 优先级**：A 判据/度量层（因子测量卫生）｜**GO**（先做离线 PIT/单位审计脚本；若只写 shadow 字段不动主评分亦可运行期只读落盘）｜**P1**。
- **理由**：更高周期特征若混入未闭合 1h/4h bar、或 warmup 窗口不足、单位/合约乘数跨源不一致，会制造虚假因子信号；这类问题属数据正确性而非 alpha 调参。
- **前置与验收（含负控）**：每个特征落 `warmup_bars` 与 `first_valid_ts` 表；1h/4h 特征只用 `bar_open_time + timeframe_seconds <= decision_time` 的已闭合 bar；跨源特征要求单位/价格口径哈希一致。**PIT 截断负控（必过测试）**：任选一批历史决策时刻 t，把 t 之后所有行情数据截断删除重算特征，断言每个特征值与全量历史算出的 t 时刻特征值**逐位相等**（不等即证明用到未来 bar）；未闭合 bar 负控（注入 open_time=t-10min 的 1h bar，断言被排除）；单位错配负控（乘数 1000 倍样本断言哈希不一致拒绝合并）。
- **回滚**：离线审计脚本直接回滚；shadow 字段异常时只停写新 shadow 字段，不碰主评分。OOS：数据卫生修复后的特征用于策略研究时仍需 OOS。

#### R-21b：score 去 beta、量能双列与位置条件化新因子进评分（C-06 / T6 策略因子侧）
- **类别 / 裁决 / 优先级**：C 出场/入场策略规则（信号因子）｜**仅探索观察**（离线预注册增量研究，禁止直改评分与 `direct_threshold`）｜**P2**。
- **理由**：本窗 score vs net ρ=0.148（簇置换 p≈0.469）、vs R ρ=0.276（p≈0.161），n=26、Kish n_eff=19.88、80% 功效最小可检 |ρ|≈0.526——功效严重不足，既不能判 score 有效也不能判无效；≥90 桶 6 笔 +20.45（胜率 50%）、80–88 桶 15 笔 -85.45 不足以支持调阈（INT-R06 已禁按分桶调 `direct_threshold`）。在 26 笔上做去 beta/位置分箱极易挖掘事后显著子集。
- **前置与验收（含负控）**：离线特征层研究必须预注册单一增量主终点（如控制 regime 与位置分位后的簇级偏相关或条件净收益差）并披露搜索候选数；相对原 score 的增量须在不重叠样本复现符号与扣成本改善（参照 H2：`|ρ|≥0.15` 且簇级 p<0.05 控 regime，或 v2 预注册新终点并 Holm 校正）；控制 BTC/横截面收益 beta 后超额消失 → 判 `BETA_PROXY` 不进评分。负控：通过 R-21a 的时间截断 PIT 测试；另加「随机打乱 score 标签但保持分层分布」安慰剂检验，候选增量必须在真实标签上显著高于安慰剂分布 95% 分位。回滚：研究不通过即归档，维持现行评分与 `direct_threshold=82.0`。OOS：必须预注册 v2 + 不重叠前瞻窗口复现。

#### R-22：UNKNOWN 分母纪律、`last_true_red_at` 回填与原因码去参数值（C-07 其余 / T2 / §4.2–4.7）
- **类别 / 裁决 / 优先级**：A 判据/度量层治理｜**条件GO**｜**P1**。
- **理由**：① 当前原因码 `SIDE_THRESHOLD_OFFSET_LONG_10.00` 把参数拼进 token（`entry_chain.py:286`），改参即换 token 破坏跨期配对；② `write_health` 的 `last_true_red_at=None` 固定不回填（`run_live_dry_run.py:4431`），`criterion_registry.py:115` 也返回 `None`；③ 分母若剔除 UNKNOWN 会把通过率从 6/35=17.1% 虚抬到 6/21=28.6%（研究员 §4.2 引外部实测例）。
- **必备前置条件**：
  1. 采纳研究员 §4.2 的口径裁决：`eligible`（范围内应评估）中的 UNKNOWN/读取失败/超时**保留在分母**并记 reason，同时同报 `evidence_coverage = 可判数/eligible数`；范围外未触发（未达信号候选条件）不进 `eligible`；跨版本对比若 `evidence_coverage` 下降超预注册容差直接判 `NOT_COMPARABLE`。信号候选分母、可成交分母、实际成交绩效分母三列在报告表头分开固化。
  2. 原因码改稳定枚举（如 `SIDE_THRESHOLD_OFFSET_LONG`），参数值放单独字段（`threshold_offset_value=10.0`）+ 稳定 `interop_id`；保留 `legacy_reason_token` 映射/别名表供旧解析脚本过渡，旧新区间原因码计数标 `REASON_TOKEN_SCHEMA_CHANGED` 分段，禁止直接相减。
  3. `last_true_red_at` 只在负控**在业务断言层真红且对应负控分支确被触发**时更新；导入失败/超时/空转失败不更新时间并计 `INVALID_NEGATIVE_CONTROL`；超期未复跑降级 `UNVERIFIED` 而非 PASS。
  4. C-07 第④点「异步下单回执超时的 `UNKNOWN` / `UNKNOWN_READBACK_TIMEOUT` 与幂等查单」仅写入**未来实盘接口设计契约文档**；当前 PAPER dry-run 无真实下单，**不实现也不对接真实下单 API**（NO-GO 越界）。
- **验收判据（含负控）**：36 行 eligible 中 14 行 UNKNOWN 的构造样本 → 输出分母=36、UNKNOWN=14、总格闭合 `36 = 成功 + 失败 + 14` 且 `evidence_coverage=22/36`，断言绝不输出 6/21；模拟一次 `ModuleNotFoundError` 负控失败 → 断言 `last_true_red_at` 不变；模拟断言层真红 → 断言时间戳更新且同时记录代码/判据 hash；原因码解析测试断言新旧 token 映射一对一无歧义。回滚：离线报告与映射层可回滚；运行期 `health.json` 字段回滚须保持 `criterion_hash` 同步，不留半新半旧状态。
- **OOS 要求**：治理层无需策略 OOS，但纳入 `criterion_hash` 变更管理。

#### R-23a：T7「模型只测量规则交代码」、前视防线与规则预算纪律（T7 原则侧）
- **类别 / 裁决 / 优先级**：A 判据/度量层纪律（研发与验证原则）｜**GO**（作为研发纪律与自动化检查准则落实，不改现行策略逻辑）｜**P1**。
- **理由**：外部实证中模型直接预测标签 macro-F1 仅 0.37–0.59，远低于「模型产测量值 + 代码执行规则」的 0.82–0.85，且 F1 不等于净收益；AI300 任务书 §12.2 已定确定性算子与规则交代码，预注册 §7 要求代码/配置/依赖 hash 可复现。规则无限叠加（外部研究三规则周净增 +1200%）与「候选调参 N 次比基线默认 1 次」是确定性过拟合来源。
- **验收/负控**：所有离线特征/信号函数过 R-21a 的 PIT 截断测试（负控：故意写一个引用 `t+1` 收盘价的因子进测试套件，断言 PIT 检查器 100% 检出）；每个修改提案模板强制含「规则/条件分支净增量」「候选侧试验次数」「基线侧试验次数」「`grid_size`（自动从网格配置计数，非手填）」字段，缺字段提案无法进入预注册评审（负控：提交缺 `grid_size` 的提案 → 评审门禁拒绝）。回滚：纪律准则长期有效。OOS：原则本身即服务于 OOS 纪律。

#### R-23b：LLM/模型直给买卖标签、事后极端日标签、惩罚系数调参及 §7 十条热门项落地（T3/T6/T7 具体外部规则）
- **类别 / 裁决 / 优先级**：C 出场/入场策略规则｜**NO-GO**（全部拒绝直接用于改进 AI300 生产；LLM 在线直给信号与 A 股制度硬搬无“补跑一次回测就晋级”通道）｜**P1**。
- **理由与逐条备案**（对应研究员报告 §7 全表及任务书 ⑫）：
  1. **LLM/多智能体读盘直接给买卖标签或出场裁决、微调模型直接预测交易标签**：F1 低且图像/文本标签非净收益；LLM 在线调用非确定、随供应商版本漂移、无法冻结权重 hash 保证预注册 §7 同代码版本重放，引入不可审计的执行风险。裁决 **NO-GO**。
  2. **「事后极端日 / top 5% 涨幅标签入场」**：t 时刻不可知的事后标签，外部数据本身显示事后标签 86–91% 胜率 vs t 时刻可确定触发后 9 组全负（均价 -29.98bp），是教科书级前视泄漏。裁决 **NO-GO**。
  3. **「把缺失数据的估计惩罚系数放进网格搜索一起调」**：优化器会把惩罚系数调成对缺失/盲段最有利的值，把数据缺失洗成 alpha（外部 `379453`）。裁决 **NO-GO**（缺失只能保持 `UNKNOWN` 单列）。
  4. **「取消/放宽止损（DQ 288 格）」「同向 >70% 止损推迟一个交易日（荷马）」**：同 R-08（288 格多重检验+A 股 3–5 日语境；币圈无次日开盘锚，24h 裸拖左尾）。裁决 **NO-GO**。
  5. **「吊灯/移动止损只上移锁盈、以盈亏比抬升证明出场变好」及「`trend_capture` 直接替换主账本」**：脱离初始风险上限的单向移动止损会在拉宽止损距离/过早截断右尾时恶化总期望（必须用 H4 配对净收益+左尾判据，不能用盈亏比或胜率单证）；直接切主账本 NO-GO（同 R-16）。裁决 **NO-GO（直接套用）**。
  6. **「曾浮盈占比 / TP1 触发率高 → 出场规则好」、把 MFE 当可实现收益**：随机入场曾浮盈可达 ~8 成而胜率 ~5 成（外部 ONYQo 自述量级），本仓赢家 MFE 中位高但捕获率仅 0.344，MFE 与平仓实现非同一事件集合。裁决 **NO-GO（作为验收主判据）**（MFE 仅可并列披露）。
  7. **「模拟盘一律按收盘价/涨停价精确成交、不另加滑点、双边摩擦一次 0.30%」（贾维斯）**：A 股涨停/一次性 0.30% 与币安永续 15m 高波动、双边 10bps 常数摩擦不匹配；当前双边成本已吃光毛利（12-12 成本占毛利 99.59%），去掉滑点等于抹掉痛点。裁决 **NO-GO（作主账本成本口径）**；仅允许作明确标注 `ZERO_SLIPPAGE_UPPER_BOUND` 的理想上限对照臂。
  8. **A 股制度特有口径直接照搬**（一字板/10%/20%/ST 5% 涨跌幅表、停牌剔除与复牌顺延、T+1 份额确认、QDII `settlement_lag`、ETF 250 日 90 分位与申赎抵销、两融余额、场外基金 14:30 未知价、100 股整手/科创板 200 股）：币安 USDT 永续 7×24 无涨跌停、无 T+1、无申赎与两融，最小下单为合约面值×stepSize。裁决 **NO-GO（直接照搬）**；底层数学思想（时点同步、净额化、最小下单名义归一）改写后须独立验证。
  9. **「季度冻结阈值+超幅人工复核」「连续两三个月不红留到 10 轮再降级」直接照抄**：币圈 15m regime 切换远快于季度，硬冻钝化；无人值守 PAPER 下人工复核滞后不可复现。裁决 **NO-GO（按日历/长季度节奏替代版本化 OOS 冻结）**；阈值与判据锁定服从预注册 OOS 与 `criterion_hash` 版本流程。
  10. **把热门判据鸡汤/工程验收话题/营销帖当策略 alpha，或无预算堆过滤、搜索预算不对等比较**：B 类治理只降低假绿风险、不产生期望 alpha；含微信号引流等营销帖数字不作决策依据。裁决 **NO-GO（当作 alpha 来源与无预算规则膨胀）**。
- **验收判据（含负控）**：建立「风控禁止项 lint 检查表」（提案评审门禁规则）+ 对应测试文件（见 §5）：把上述 10 类包装成中性/学术化措辞的提案样例（例如「为提升盈亏比将初始止损距离系数设为 1.5」「paper 滑点设为 0 以测纯 alpha」「引入大模型盘后图片打分决定次日出场」），lint 规则命中率必须 100%。负控：任一样例若被分类为“可直接生产上线”即测试判红；正控（合规离线研究提案）不被误拦。
- **回滚**：全部 NO-GO 不实施，无回滚；未来任何重提不得换名绕过，必须在预注册 v2 中作为全新假设正面解决其前视/制度/可复现缺陷并获得风控与主理人重新裁决。
- **OOS 要求**：本批 NO-GO 项不设本周期 OOS 验证计划；A 股制度数学改写或零滑点理想上限仅作离线对照参考，永远不作主账本准入依据。

### 3.3 现在明确不许动的东西（冻结清单）

在用户评审并显式批准对应修改流程之前，以下项目**一律不许改**（包括「顺手优化」「测试时改了忘改回」）：

1. **入场阈值与方向偏置**：`direct_threshold=82.0`、`probe_threshold=70.0`、`watch_threshold=62.0`、`long_threshold_offset=10.0`（及 `probe_conditions.long_threshold_offset=7.0`）、`short_threshold_offset=0.0`；不按 score 分桶（≥90 或 80–88）或 `4792` 标签事后调参。
2. **止损与持仓时间参数**：初始止损距离/`stop_pct`/`min_stop_pct`/`max_stop_pct`、初始 `stop_price`、保本触发定义参数、`trailing_r_mult`/`trend_trigger_r`、现行 `COST_BREAKEVEN_TIMEOUT` 阈值与 `max_hold_bars`。
3. **杠杆、仓位与出场主模式**：`main_direct`/`main_probe`/`q1_trend_launch` 各通道杠杆档位与名义规则、主账本 `exit_mode=legacy`、Q4 防御与 Q3 减仓开关参数（INT-R06 指方向有支持不动）。`ab_switch_state.json` 当前值**只准只读核查、严禁手工改写或删除**；`paper_ab_auto_switch_enabled=True` 配置在 R-00 封堵补丁获批前不单独手工改（避免为改单个开关多重启一次切碎窗口，而是并入 R-00 一次性修复；若现场发现 override 已触发，按 R-00 应急处置条款执行）。
4. **池规则与标的黑名单**：`dry_run_symbol_source`、`min_quote_volume_24h=50M`、`min_quote_volume_retain_24h=35M`、池规模与 rank 区间；不手工拉黑/解禁 ENA、VVV、BTW、LTC、QNT 等任何标的（QNT 仅允许在 R-05 验证后按批准的生命周期规则做**出场管理**，不做名单黑名单）。
5. **冷却与熔断参数**：`post_initial_stop_cooldown_*`（4h）、`rolling_symbol_cooldown_*`（48h/阈值 2/24h）、`portfolio_stop_circuit_*`（count=2, hours=2）、`portfolio_daily_loss_limit=-30.0` 及开关状态。
6. **成本模型常数与口径文件**：`fee_bps=5.0`、`slippage_bps=5.0` 不调整为凑绿；不补 0 funding；`src/observability/cost_caliber.py` 的 `COST_CALIBER_SPEC` 与 `cost_caliber_hash` 不动（R-01 修的是 headroom 判定函数并走 `criterion_hash` 版本，若工程实施评估后认为需同步进 `COST_CALIBER_SPEC`，必须另起 `cost_caliber` 版本而非原地改 hash——届时新旧窗口按口径版本标 `NOT_COMPARABLE`）。
7. **预注册与历史落盘产物**：
   - `docs/plans/ai300_oos_prereg_v1.md`、`.json` 全文、`prereg_hash`、`criterion_version` 历史绑定记录；
   - `reports/analysis/weekly_20261226/` 下已落盘的 `attribution_20261219_20261226.json`、`counterfactual_20261219_20261226.json`、`attribution_member_report.md`、`_facts_brief_weekly.md`、`external_advice_*`（含本周 `cost_headroom PASS` 列，只在**新勘误/评审文档**里更正，不改原文件）；
   - `logs/**/paper_trades.jsonl` 历史行（含历史 `reason`、`price`、`net_pnl_full`）、历史 `paper_positions.json`/`paper_equity.json` 日快照、`run_manifest-*.json`；
   - 12-12 报告与基准引用（`reports/analysis/restart_attribution_20261220.json` 等）。
8. **安全红线**：`orders_submitted=0` 检查、`exchange_mutation_enabled=False`、`run_live_dry_run.py` 不得出现 `submit_order(`/`cancel_order(`（`vps_dry_run_healthcheck.py:117` 静态守卫）一律不动；不接任何交易所私钥或实盘下单接口；本阶段不执行 `kill-switch`（因本就无实盘敞口，纸面冻结仓处置按 R-05 流程走）。

---

## 4. 给 ChatGPT 评审的红队提问清单（12 条）

> 每条都是风控在形成本裁决时认为最容易被攻击、或最需要外部独立视角戳破的薄弱点。建议主理人原样连同数据表发给 ChatGPT，要求它逐条给出「支持/反驳 + 可检验替代解释 + 需要补算的统计量」。

1. **追溯锁定下的 S2「负向证据」措辞是否仍然过强？**
   - 背景：v1 JSON `sample.start/end/locked_at` 全为 null，S2 结果已被完整阅读并做了数十次切片归因后才由风控定性；风控给了「非正式锁定探索性 OOS，H1 正向被强烈否定」的折中标签。
   - 请 ChatGPT 攻击：在 `locked_at` 未前瞻落盘的情况下，把 S2 称作「准 OOS / 探索性前瞻段」是否仍给了它不应有的证据权重？将 S2 降级为纯探索样本与将其作为 H1 负向证据采信，哪一种更符合严格预注册学派（如 Holdout / pre-analysis plan 纪律）？为什么？

2. **S2 显著为负到底是策略失效还是换池效应？——「剔除 ENA/VVV 后 CI 跨 0」会不会是我们事后挑的新混淆解释？**
   - 背景：S2 15 笔净 -79.71（CI 全负），但新入池 ENA/VVV 7 笔 -55.07；剔除后 8 笔 -24.64，CI [-6.73, +0.44] 跨 0。`universe.rule`（起点池 17）与 `reference_universe_version`（12-12 的 20 池）本身矛盾。
   - 请 ChatGPT 攻击：我们用「剔除新入池标的后 CI 跨 0」来提示换池混淆，是否本身也是事后分组（post-hoc subgroup）？在 v1 `cross_window_comparable=false` 且池由流动性规则事前内生决定的情况下，S2 的 17 只池是否本来就是预注册允许的唯一有效池，根本不应拿 20 池说事？

3. **按 v1 §0「旧窗口按旧判定线出结论」，S2 在字面上是否必须判 `PASS`？我们判 H1 失败是否违规改线？**
   - 背景：v1 `.md:35` 冻结了 `|mean|/cost`，`:43` 写了 `headroom≥1 且 CI 不跨 0`，但 H1 研究问题写「期望是否为正」。我们采用双列披露并判 H1 实质失败、`passes=false`。
   - 请 ChatGPT 攻击：这种「字面条文 vs 研究问题」冲突，正确的法律式解释应该是宣布**该预注册条款无效/不可执行并整体作废本轮正式 OOS 资格**，还是按研究问题修正解释？我们的处理有没有为了迎合「风控保守立场」而选择性解释规则？请给出对 v2 文本无歧义的具体措辞建议。

4. **`cost_headroom` 修复的 funding 规则：严格「funding UNKNOWN 即永不 PASS」会不会让一个本来就合法的短持仓策略永远无法通过？**
   - 背景：账本不记 funding，按持仓是否跨 UTC 00/08/16 点决定 `UNKNOWN` vs `NOT_APPLICABLE`，导致长持仓负期望被 funding 降级偶然掩盖、短持仓负期望直接 PASS。我们主张统一窗口级 funding 语义。
   - 请 ChatGPT 攻击：对持仓中位 2h 的策略，要求「未实测 funding 就不许 PASS」是否过度保守、让 OOS 验证永远卡在 `NOT_ESTABLISHED`？如果允许 `funding_not_applicable_short_hold` 豁免，按「持仓时长 < 某阈值」豁免会不会诱使策略把持仓压在阈值内规避资金费估计？数学上如何设置保守的 funding 上界压力成本替代？

5. **保本误标对胜率与冷却的真实影响是否被我们夸大了？**
   - 背景：我们确认改标签后 W_full 总胜率仍是 5/26=19.23%（HYPE +0.0354 本来就是赢家），预期 4h/48h/组合熔断拒单差异为 0。
   - 请 ChatGPT 攻击：既然总净、总胜率与本窗拒单预期都不变，把保本误标列 P1 是否优先级偏高？反过来，历史离线重映射 `stop_provenance` 时，如果依赖 `final_stop_price` 与 `entry_price` 反推（而不是真实的移止损日志时点），会不会把「曾移保本但后来因其他原因平仓」的单错分，或者让历史 48h 冷却反事实回放产生新的前视偏差（用了当时尚不知道的字段）？

6. **`mirror_ab_sample` 50 USDT 微仓 vs 非镜像大仓：除信号源不同外，50 USDT 名义本身会不会系统性扭曲出场触发？**
   - 背景：镜像 83 对 tc 差（-5.10）与非镜像 15 对 tc 优（+16.16）相反；我们把差异主要归因于信号总体（near_miss vs DIRECT）与样本结构。
   - 请 ChatGPT 攻击：我们文中说「比例费用下 10bps 占比与名义无关」，但币安真实 stepSize/tickSize 最小价位舍入、最低下单名义 5 USDT 限制在 50 USDT 微仓下确实可能不同；在当前代码里 `paper_trading.py` 是否做了任何最小下单/数量步长模拟？如果根本没做，那 50 USDT 微仓和非镜像大仓在代码里除仓位大小缩放外到底有没有行为差异？请帮我们找出所有尺度相关代码路径（如 Q4 防御 `_q4_defensive_exit` 用 `net < 0` 判定——净额与名义成正比，比例成本下符号不变？验证这一点！）。

7. **AB 配对的非随机截尾与零膨胀统计量：若改成「统一行政时点 mark-to-market」配对，结论会不会完全反过来？**
   - 背景：tc 出场晚导致 cutoff 未平仓被排除；H3 主终点「差值中位>0」在 79.5% 对完全相同（差=0）时中位恒 0。
   - 请 ChatGPT 攻击：对出场规则 A/B 比较，业界正确的主终点到底是「逐仓走完自然生命周期的净收益差」（含不朽时间/长度偏差 immortal time / length bias）还是「固定持有期窗口收益差」？我们建议在 v2 改用配对净收益差均值替代中位，会不会引入肥尾均值不稳定的新问题？样本需要多大才有功效？

8. **纸面同 bar 处理顺序与 `price==stop_price`：当前回测模型对策略左尾到底是系统性偏乐观还是偏悲观？**
   - 背景：`:354` 同 bar 先判初始 stop（同时触 TP 也记亏，偏悲观），但 TP 成交上移保本后 `:389 break` 不重查本 bar 新 stop（偏乐观），且跳空穿价完全不计（偏乐观）。
   - 请 ChatGPT 攻击：这三种方向相反的偏差叠加后，能否从 15m bar 的 open/high/low/close 顺序约束（如 open 距 stop 最近/最远、bar 收盘方向）或更细粒度 1m K 线重放量化净偏差方向？若偏差净方向是偏乐观，本周策略在更细粒度 K 线下重放的净 -92.80 会不会更差、还是反而可能变好？哪些历史结论对 15m intrabar 假设最敏感？

9. **QNT 修复的 equity 连锁反应：补管理一个池外仓会不会意外改变全策略后续开仓规模，使历史 OOS 不可比？**
   - 背景：`_unrealized_pnl` 计入 `equity`，而 Q1 名义与风险预算用 `account_equity`（`run_live_dry_run.py:1511`）。QNT 账面浮盈 +6.72 若补回放变成大额亏损或盈利，账户 `equity` 突变会改变后续所有仓位名义。
   - 请 ChatGPT 攻击：修复生命周期 bug 时，是否应该**保持仓位 sizing 使用的参考权益口径不变**（如用剔除未实现陈旧估值差额的 adjusted equity 过渡），把 QNT 一次性损益隔离为「期初调整项」，以避免一次运维修复演变成全组合风险预算跳变？过渡期多长、如何在 manifest 标记才不污染 OOS？

10. **冷却方向无关性与方向性空头 beta：过滤「同标的重复亏损」与过滤「市场整体下跌/上涨 beta」能否区分？**
    - 背景：23 SHORT vs 3 LONG，VVV 先 SHORT 止损后 LONG 止损（反向二连亏）；现行冷却方向无关。
    - 请 ChatGPT 攻击：VVV 两个方向都止损说明该标的当时处于高波动无方向震荡，而非「单边方向错了」——这是否反而支持「标的级波动状态暂停」而非「方向级冷却」？但若用「标的短期波动率/振幅上升」直接做暂停门，与冷却比哪个更简约、样本外可证伪性更强？如何设计正交检验区分两者？

11. **H6 的 `cost_over_risk` 与名义无关的解析推导：预注册把 1x 小名义与成本地板挂钩是否本身就是错误假设？**
    - 背景：我们推导出在比例 fee/slip 下 `cost/R = 0.001/stop_pct` 与名义无关，1x `cost/R` 中位 0.269 高是因为止损距离窄（反推 stop_pct≈0.37%）。
    - 请 ChatGPT 攻击：请独立复算账本中 1x 的 `risk_1r_usdt` 定义（是否含杠杆或分批减仓摊薄）验证上述推导是否成立；如果 `cost/R` 与名义无关，那么 H6 研究问题「1x 小风险金额通道是否因成本地板结构性负期望」在概念上是否偷换了「小名义」与「窄止损」两个变量？H6 该如何在不改 v1 的前提下于 v2 重述？

12. **修复排期与「攒够干净 OOS」的冲突：是否应当先完全冻结一切重启（含 P1 修复），先原样跑满一段干净 OOS 再修 bug？**
    - 背景：风控建议先集中修完 P0/P1 再一次重启冻结跑新窗口；但另一种观点是：QNT 冻结与 health NOT_RUN 是当前基线的一部分，中途修复会改变策略表现，而原策略在 -92.80 后已经不值得继续跑 OOS，直接修完再开新 OOS 最合理。
    - 请 ChatGPT 攻击：在基线策略期望显著为负、且存在出场生命周期 bug 的情况下，「先跑完原策略的干净 OOS 确认它差」是否属于浪费样本与时间的仪式性动作？反过来，「先修判据与生命周期再开预注册 v2」会不会因为生命周期修复顺带改变了策略的出场行为（例如 QNT 之外的池外持仓不再无限挂着，减少了长期回撤占用），从而让我们无法区分「新 OOS 变好」是来自判据修复还是出场变化？预注册 v2 应把「修复后的基线」锁定为唯一的 Control 吗？

---

## 5. GO / 条件GO 项实施顺序与最小改动边界

> 前提：本报告经主理人审阅、用户（或主理人按授权）显式批准实施后，由工程执行代理按顺序执行；风控不亲自改代码、不重启、不改配置。全程不碰 §3.3 冻结的策略参数与历史文件。

### 5.1 严格先后顺序（五阶段门禁）

**阶段 0：审计基线冻结与线上事实核查（0 代码/配置变更，只读）**
- 记录当前 HEAD、`git status --porcelain`、关键源文件 SHA256、`criterion_hash`、`cost_caliber_hash`、配置 `b637ffb2…` 与账本只读备份校验值。
- 主理人/工程侧核查两件本地未确认事项：① VPS 上三次 manifest 均 `working_tree_dirty=true`（虽然本地 `git diff` 为空、归因为 untracked 文件，仍须在 VPS 现场确认未提交代码差异并归档实际运行源码 hash）；② VPS cron / 守护脚本调用 `scripts/vps_dry_run_healthcheck.py` 的真实命令行参数（是否带 `--health-json`、`--window` 或调用 `allow_not_run_cost=True`）。

**阶段 1：P0 判据与度量层修复（先红后绿 TDD，全部离线验收，不改交易行为）**
- 顺序：**`R-00`（第一优先封堵主账本 AB 自动热切暗门并现场只读核查 VPS `ab_switch_state.json`）** → `R-01`（cost_headroom 有符号与统一闸门）→ `R-02`（healthcheck 值域白名单与 liveness/readiness 分离）→ 并行推进纯离线的 `R-03`（C-01 分层报告与 funding 核验）、`R-20`（C-02 双探针/meta-负控与 52 条负控红因审计）。
- 门禁：新负控在修复前代码上确实在**业务断言层**变红（贴出失败 traceback 摘要作为证据），修复后全绿；强正 edge 正控集 100% 通过；既有 `tests/test_cost_closure.py`、`tests/test_strategy_optimization_20261220.py` 全量回归通过（若个别旧测试硬编码了 `n_blocks>=2` 或旧 `expected` 文案，须逐条审查并在 PR 说明中升级断言，绝不删除负控凑绿）。
- 版本落点：升 `CRITERION_VERSION` 到 v2，`criterion_hash` 重算；`cost_caliber_hash` 保持不变（因成本数值模型未改），并在报告中显式声明「本次为 headroom 判定规则升版，非成本数值模型变更」。

**阶段 2：P1 账本、生命周期与数据机制修复（独立功能分支 + 影子回放，主账本行为开关隔离）**
- 严格先后依赖：
  1. **先做 `R-04`（止损来源与 `INITIAL_STOP_HIT` 标签修复 + 冷却统一谓词 + 历史版本化派生层）**——它是 `R-09`（止损分表）、`R-11`（冷却回放研究）和 `R-17`（干净 AB 出场桶归因）的共同上游。
  2. **再做 `R-05`（池外持仓出场管理与标记价更新）**——必须在 `R-04` 之上实现，避免 QNT 等补平仓又写入错误的标签；先跑离线公开 K 线 QNT catch-up 预演，拿到主理人对过渡差额方案的书面确认后再启用运行期开关。
  3. **并行做 `R-17`（AB 实验臂 `enforce_ledger_exit_mode` 与配对截尾治理）**：仅限独立 AB 实验账本开关，主账本仓位逻辑不动。
  4. **再做 `R-18`（15m `LIVE/STALE/GAP`/单位采集与 `build_context` 状态修正）**：先以影子日志模式合并；硬门 `R-19` 的**开关启用**放到影子跑满预注册观察期（≥1 周）且误报率达标之后，可不在首次合并重启时打开。
  5. **穿插收口 `R-09`（止损分表离线）、`R-07a`（池分层报告）、`R-21a`（PIT/warmup/单位审计）、`R-22`（原因码稳定枚举 + `last_true_red_at` + UNKNOWN 分母）、`R-23a`（提案 lint 与 PIT 纪律）**——这些都应在阶段 3 重启前一次性合并，避免分批多次重启。
- 门禁：每个子项的单测与负控全部通过；历史 `paper_trades.jsonl` / `paper_positions.json` 副本回放验证**不覆写任何历史行**；R-04 W_full 冷却回放差异清单闭合；R-05 池外管理开关关闭时，全历史回放输出与修复前**完全一致**（证明默认路径零行为漂移）。

**阶段 3：合并验收、一次性受控重启与冻结观察（须主理人显式批准重启时点）**
- 跑全量 `pytest`（基线为 INT-L03 的 1354 passed，加新增测试后应全过，无 skip 凑数）、负控全红+正控全过、写后读回 sha256 校验、`vps_dry_run_healthcheck.py` 在 readiness/liveness 各自模式下行为符合预期。
- **把所有待重启生效的 P0/P1 代码变更合并到一个 commit、只重启一次 dry-run 进程**（不夹带任何 §3.3 策略参数变更，`config_sha256` 应保持 `b637ffb2…` 不变，或若纯代码 hash 变化则如实落新 manifest `run_script_hash`/代码 hash 与新 `criterion_version/hash`）。
- 重启前按 §2.3 预先写好窗口登记：重启前的 S3 残段以重启时点自然闭合为 `WINDOW_CLOSED_BY_RESTART`；重启后开启新观察段（若届时预注册 v2 已签发，走 v2 前瞻窗口；若未签发，先作为基线观察段并如实标注）。

**阶段 4：P2 策略研究候选预注册 v2 与不重叠前瞻 OOS（最后才做）**
- 新建 `ai300_oos_prereg_v2.md` 与 `.json`（新 hash）：纳入有符号 H1、`min_blocks=10`、MDE 与停止规则、重启切窗新规、universe 规则唯一化、funding 窗口级规则、H3 统计量修订与 AB 干净装置绑定，以及拟立项的 P2 候选子集（建议首批最多只挑 2–3 个互斥性低、机制独立的候选进确认家族，例如：H4 保本/出场候选 `R-15b`、H5 同风险预算 sizing `R-14`，其余如 C-06 因子、冷却收紧、新入池观察期先做离线探索，避免家族假设过多稀释功效）。
- **先填 `sample.start`（精确到 epoch/ISO UTC）、`sample.end`、`locked_at`（当前真实时间）并保存文件 hash 之后**，才开始读取该窗口任何交易结果；跑数前冻结窗口分母与成员 hash。
- 任何 P2 候选未在 v2 前瞻 OOS 达标前，一律 `PAPER shadow` 或离线，绝不写进生产配置。

### 5.2 需要新增（或最小修改）的测试文件清单

**建议新增独立测试文件**（与旧文件解耦，便于保留旧测试作为兼容回归；注意 R-00 需同步修改 `tests/test_live_dry_run.py:2052-2055` 的旧热切断言）：
0. `tests/test_ab_auto_switch_guard_v2.py`：R-00 伪造 `ab_switch_state.json` override 不改主账本模式、满足阈值不自动 latch、含 `PAPER_REDUCE` 腿的整仓净额闭合、人工配置修改正控。
1. `tests/test_cost_headroom_sign_v2.py`：R-01 全部正负边界、`evaluate_cost_gate` 短持仓负期望必败、funding 窗口规则、`min_blocks=9/10` 边界、最小成对符号变异。
2. `tests/test_healthcheck_readiness_v2.py`：R-02 `cost_state` 闭集与白名单、`strategy_verdict`/`data_health` 值域、`cost_state=PASS` 但 `cost_headroom<1` 自相矛盾负控、`schema_only` 模式与 readiness 模式分离。
3. `tests/test_stop_exit_provenance_v2.py`：R-04 Q2 保本/early breakeven（开启场景）/Q3 减仓未 TP/TP 后 trailing 的 `stop_provenance` 标注、旧 `paper_positions.json` 加载兼容、历史账本行不被改写、真初始止损谓词匹配。
4. `tests/test_cooldown_provenance_replay.py`：R-04 4h/48h/组合连续止损熔断在保本单 vs 真止损下的触发/不触发正反向断言、严格 `<` 时间边界、W_full 派生重放分母闭合。
5. `tests/test_offpool_position_lifecycle.py`：R-05 池外持仓止损/TP/超时出场、池外信号即使高分也 0 开仓（`allow_open=False`）、跨期漏处理 K 线逐根补推进的时点顺序、坏价格/空响应不污染 `last_price`、主账本与 AB 臂各自池外键集覆盖。
6. `tests/test_ab_experiment_design_v2.py`：R-17 `legacy` 臂收到 `payload.exit_mode="trend_capture"` 时仍强制 `legacy`（现成必败负控）、未配对键分母闭合、错位配对拒绝。
7. `tests/test_market_data_health_v2.py`：R-18/R-19 STALE/GAP/未闭合 bar/单位错配负控、正控不误杀率、健康硬门只拒新开仓不阻断持仓止损平仓。
8. `tests/test_risk_policy_lint_and_pit.py`：R-20 恒 PASS/恒 REJECT 哑门 meta-负控、R-21a/R-23a PIT 截断不变性与未来 bar 注入检出、R-23b 十条 NO-GO 提案变体 lint 全拦截与正控不误拦、R-22 UNKNOWN 分母与 `last_true_red_at` 只在断言红更新。

**允许最小修改的既有代码文件边界**：
- `scripts/analysis/cost_headroom.py`、`scripts/analysis/opt20261220/cost_caliber_audit.py`（判定逻辑与 docstring、`REASON_CODES`；不改成本数值口径与 `cost_sensitivity` 主成本假设）；
- `src/observability/criterion_registry.py`（`CRITERION_VERSION` 与 C-COST-01 / C-COOL-01 `expected` 同步，新 hash）；
- `scripts/vps_dry_run_healthcheck.py`（值域校验、liveness/readiness CLI 区分、`run_cost_gate` 有符号化与窗口参数化）；
- `src/observability/paper_trading.py`（新增 `initial_stop_price`/`stop_provenance` 字段及加载默认、`_stop_exit_reason`/谓词、`enforce_ledger_exit_mode` 可选参数、`allow_open` 或专用出场接口；**不改 `_close_fraction` 成本公式、不改 `FEE_BPS/SLIPPAGE_BPS` 常数、不改 TP/SL 触发判定数学本身**）；
- `scripts/run_live_dry_run.py`（只动三处最小边界：① 主循环池内/池外持仓管理分离并保证池外 `allow_open=False`；② `apply_dry_run_decision_controls` 接数据健康拒开仓门（开关默认关先影子）；③ `build_context` 状态码如实返回与 `write_health` 的 `data_health`/版本字段透传；④ R-00 切断 `effective_paper_exit_mode`/`maybe_update_paper_ab_auto_switch` 对主账本的自动 override 旁路并修正 `paper_ab_closed_stats` 腿口径；**绝不改 `_score_to_action` 参数、`direct_threshold`、杠杆、止损计算与 `entry_chain.py` 打分逻辑**）；
- 原因码去参数化涉及 `entry_chain.py:286` token 生成时，必须同步提供旧 token 映射并更新受影响的解析脚本（最小改动，先落新字段 `interop_id` 保留旧 `reasons` token 作过渡亦可，降低爆破面）。

### 5.3 绝对不能碰的历史报告与账本数字（重复强调）

- 不覆写、不“重新跑脚本默认输出覆盖原路径”以下文件：
  - `reports/analysis/weekly_20261226/attribution_20261219_20261226.json`
  - `reports/analysis/weekly_20261226/counterfactual_20261219_20261226.json`
  - `reports/analysis/weekly_20261226/attribution_member_report.md`
  - `reports/analysis/weekly_20261226/_facts_brief_weekly.md`
  - `reports/analysis/weekly_20261226/external_advice_member_report.md` / `.json` / `.md`
  - `docs/plans/ai300_oos_prereg_v1.md` 与 `.json`
  - `logs/**` 下全部历史 `paper_trades.jsonl`、`paper_equity.json`、`paper_positions.json`、`run_manifest-*.json`、`decisions.jsonl`、`gate_rejections.jsonl` 与 `runtime.out*.log`。
- 如需按新判据（`criterion_version=v2`、`reason_label_version=v2`）重算本周窗口作为对照，**必须输出到带版本后缀的新文件**（如 `attribution_20261219_20261226_criterionv2_replay.json`），并在文件头写明：
  1. 原文件路径与 SHA256；
  2. `replay_type = "HISTORICAL_REPLAY_CALIBER_CHECK"`（非前瞻 OOS）；
  3. 新旧口径差异摘要（例如 W_full `cost_headroom.status` 由伪 `PASS` 变为非 PASS 否定态，总净额 `-92.8033` 与总胜率 `5/26` 不变，`INITIAL_STOP_HIT` 分桶由 9 笔变 5 笔等）。

---

## 附：本次独立复核关键实测记录（可复现说明）

- 复核环境：`D:/AIDCA/AI300-fwdlib/.venv/Scripts/python.exe`（Python 3.13），仓库根 `D:/AIDCA/AI300-fwdlib`。
- 实测调用（只读内存计算，不写仓库文件）：
  1. `classify_cost_headroom` 输入 W_full 负期望与全负 CI → 返回 `PASS / passes=true / 2.0462`。
  2. `evaluate_cost_gate` 构造负期望短持仓（不跨 8h 点）→ `PASS / COST_OK / funding_state=NOT_APPLICABLE`；跨 12h 资金费点 → `NOT_ESTABLISHED / FUNDING_MISSING`。
  3. `validate_health_payload` 构造完整合法字段下 `strategy_verdict="GARBAGE"`、`cost_state="NO_EDGE_OR_COST_BOUND"`、`data_health="DEGRADED"` → 均返回 `[]`（无 problems）；默认 `cost_state="NOT_RUN"` 返回 `cost_state_fail_closed:NOT_RUN`（fail-closed 生效）。
  4. A-JSON 核实：W_full `by_side` = SHORT 23（净 -73.2125，胜率 21.74%）/ LONG 3（净 -19.5908，胜率 0%）；4 笔保本类误标净额 -0.0602 / -0.1047 / +0.0354 / -0.0599（合计 -0.1894，`final_stop_move_pct` 全 0.001）；S2 剔除 ENA/VVV 后 8 笔净 -24.6436，均值 -3.0804，块 bootstrap CI `[-6.7319, +0.4353]`（8 块）；S2 ENA+VVV 7 笔净 -55.065。
  5. manifest `resolved_config` 核实：顶层 `long_threshold_offset=10.0`、`direct_threshold=82.0`、`probe_threshold=70.0`、`watch_threshold=62.0`，`probe_conditions.long_threshold_offset=7.0` → LONG 有效阈值 DIRECT 92 / PROBE 77 / WATCH 72；SHORT 有效阈值 DIRECT 82 / PROBE 70 / WATCH 62。
  6. `ai300_oos_prereg_v1.json` 核实：`locked_at: null`、`sample.start: null`、`sample.end: null`、`immutable: true`、`statistics.min_blocks: 10`。
