# AI300 `20270101` GitHub 外部策略与引擎只读审查报告（Task 4）

- **范围与治理**：本报告仅记录只读公开 GitHub 元数据与代码/文档摘录审查结论，并映射到本地 pre-v2 探索候选 A0–A9。全局 `strategy_verdict="NO_GO"`、`live_permission="NO_GO"`；正式 v2 确认性家族 `H1/H4/H5` 恒为 `NOT_RUN`，正式读数时间窗口锚点为 `2027-01-11 16:00 BJT` 之后。
- **冻结证据包**：`research/strategy_brainstorm_20270101/github_review_cache/github_evidence_bundle.json` 及 9 个单仓库 `github_repo_evidence_<owner>__<repo>.json`。
  - `bundle_payload_sha256 = 165266f8e6716a956f03c3bfb28a8975dec2c447a2c4ffb356ae1aa2d331e605`
  - 抓取时间跨度：2027-01-01T12:57:01Z 至 2027-01-01T13:00:31Z（各仓 `fetched_at_utc` 与 `commit_fetched_at_utc` 见冻结 JSON）。
  - 本地源码核验：AI300 本地代码在本仓库 `D:/AIDCA/AI300-fwdlib`（分支 `20270101`，BASE `bf8684910df4de2fa88102b5c1e47bef83c125bd`）直接本地只读核验；远端 `Minos1163/5cvd_CCI` 的可见性不改变本地 OOS 冻结与预注册锁定。
- **证据标签约定**：【代码事实】sha 锁定源码行直接核验；【官方文档事实】`G1_OFFICIAL_DOC` 官方文档行为陈述；【作者未验证声明】`G3_AUTHOR_REPORT_DOC` + `UNVERIFIED_AUTHOR_CLAIM`（绝不视为 alpha 证据）；【配置声明】API 元数据字段；【日志实跑】本地缓存哈希重算/离线核验结果；【推论】方法学解释；【未能确认】无认证上下文或空仓库等不可核验项。
- **证据分级标签**：
  - `G1_CODE`（`author_claim_status="VERIFIED_CODE_BEHAVIOR"`）：sha 锁定源码行行为可直接复核。
  - `G1_OFFICIAL_DOC`（`author_claim_status="OFFICIAL_DOC_BEHAVIOR"`）：官方文档对框架行为的说明。
  - `G3_AUTHOR_REPORT_DOC`（`author_claim_status="UNVERIFIED_AUTHOR_CLAIM"`）：README/研究报告自报绩效或建议；文档文字本身的存在是 G1 观察，但其策略有效性/收益数值是 `UNVERIFIED_AUTHOR_CLAIM`（两者严格区分，避免把“文档里写了这句话”误当“策略收益已被证明”）。

---

## 1. 方法学、网络传输与抓取时间戳

1. **HTTP 与传输方式【配置声明】**：`requests` Session `trust_env=True`（使用当前环境 HTTPS 代理配置，直连与代理路径在抓取脚本中按公开只读 GET 实测）；`git ls-remote` 解析分支 tip 的 40 位完整 commit sha（不消耗 REST rate quota）；源码与文档通过 `https://raw.githubusercontent.com/<owner>/<repo>/<40-char-sha>/<path>` 按完整 commit sha 拉取（HTTP 200），**不向 `raw.githubusercontent.com` 发送任何认证头**。token 从不打印、从不写入任何落盘文件。
2. **行摘录与哈希约定**：`excerpt_text = "\n".join(full_text.splitlines()[start-1:end])`（1-indexed 闭区间），`excerpt_sha256 = sha256(excerpt_text.encode("utf-8"))`，同时对完整下载文件字节计算 `file_sha256` 并记录 `file_line_count`。所有离线测试直接对缓存的 `excerpt_text` 重算 sha256，不依赖网络。
3. **API 元数据**：`GET https://api.github.com/repos/<owner>/<repo>`（无认证头）读取 `private`、`default_branch`、`pushed_at`、`size_kb`、`license.spdx_id`、`permissions`；另查 `/git/trees/<sha>?recursive=1` 与 `/contents` 验证文件存在性与空仓库状态。凡 API 404/空仓库/非 200 均如实记录，绝不伪造路径或摘录。
4. **404 / 未拉取路径情况【日志实跑】**：9 个冻结仓库条目的 `paths_checked_not_in_tree` 均为空列表 `[]`——即最终锁入摘录的各目标路径在 pinned commit tree 中全部存在并返回 HTTP 200；早期探测 Nautilus 时仓库已迁移至 Rust `crates/`（旧 Python 路径假设未入包），最终改用 `crates/backtest/src/lib.rs` 与 `crates/execution/src/matching_engine/mod.rs`（均 200）。`Minos1163/fund_flow` `/contents` 返回 404（空仓库），`Minos1163/MACD4HVWAP` 仓库元数据 API 返回 HTTP 404。NFI 无 LICENSE 缺失问题（有 `LICENSE` 文件，200）。
5. **抓取时间戳总表**：freqtrade `2027-01-01T12:57:01Z`；NFI `2027-01-01T12:57:23Z`；MoniGoMani `2027-01-01T12:57:36Z`；Nate `2027-01-01T12:57:43Z`；Hummingbot `2027-01-01T12:58:20Z`；Nautilus `2027-01-01T12:58:42Z`；vectorbt `2027-01-01T12:59:02Z`；`5cvd_CCI` `2027-01-01T12:59:10Z`；`fund_flow` `2027-01-01T13:00:31Z`（UTC）。

---

## 2. Pinned Commit SHAs、API 元数据 vs LICENSE 双重核验与离线 SHA 复核

### 2.1 Pinned 40-hex Commit SHA 与 License 双核验表

| 仓库 | `ref_commit_sha`（40 hex） | 默认分支 | API `license.spdx_id`（`api_license_spdx`） | LICENSE 文件路径 / 实测标题 | `license_spdx` | `license_cross_check_status` | 备注 |
|---|---|---|---|---|---|---|---|
| `freqtrade/freqtrade` | `c09558cf2dedba07e7b8baed327f86dce0eee35f` | develop | `GPL-3.0` | `LICENSE` / GNU General Public License v3.0 | `GPL-3.0` | `MATCH` | copyleft，仅数学公式重述 |
| `iterativv/NostalgiaForInfinity` | `e2422aed801762b742ea41965227872318f8a261` | main | `GPL-3.0` | `LICENSE` / GNU General Public License v3.0 | `GPL-3.0` | `MATCH` | **NFI 实测为 GPL-3.0**（非 MIT/Apache），copyleft 严禁复制代码 |
| `Rikj000/MoniGoMani` | `6572c167c2e8fab999ded4ce2b5c035868f89e95` | development | `GPL-3.0` | `LICENSE` / GNU General Public License v3.0 | `GPL-3.0` | `MATCH` | README 自带实验/勿直接实盘警示 |
| `nateemma/strategies` | `c950789da558b89490044288bc20a305235fc96f` | master | `GPL-3.0` | `LICENSE` / GNU General Public License v3.0 | `GPL-3.0` | `MATCH` | 研究报告与策略混杂，G3 数字全部未验证 |
| `hummingbot/hummingbot` | `3351adad0a09f6a57a202219d3e52fe794672421` | master | `Apache-2.0` | `LICENSE` / Apache License 2.0 | `Apache-2.0` | `MATCH` | 宽松许可证，仍仅借鉴架构纪律 |
| `nautechsystems/nautilus_trader` | `e6276456cd6365eac04fc7821f25a0a8e1456f5a` | develop | `LGPL-3.0` | `LICENSE` / GNU Lesser General Public License v3 | `LGPL-3.0` | `MATCH` | weak copyleft，架构参考不复制源码 |
| `polakowo/vectorbt` | `68f943b5fe6bc35427124b0b9c62e41dcf6dad69` | master | `NOASSERTION` | `LICENSE.md` / Commons Clause v1.0 + Apache 2.0（Fair Code，限制 Sell） | `UNKNOWN` | `UNKNOWN` | **许可证纠正**：任务书曾提示可能 GPL-3.0，实测非 GPL，而是 Commons Clause 限制销售条款 + Apache-2.0；无 GPL 授权误认 |
| `Minos1163/fund_flow` | `None`（`ref_commit_sha=None`，空仓库无 commit） | main | `UNKNOWN` | 无（未找到 LICENSE） | `None` / `UNKNOWN` | `UNKNOWN` | `empty_repository=True`、`size_kb=0`、`code_files_examined=0` |
| `Minos1163/5cvd_CCI` | `b2a6c2b6a4f991aad3f693b6590cbe4bbc220326` | main | `UNKNOWN` | 无（pinned tree 无 LICENSE 文件） | `UNKNOWN` | `UNKNOWN` | 无许可证文件 ⇒ 不假设获得复制授权 |

### 2.2 离线 SHA 重核验汇总【日志实跑】

`offline_verification` 在 bundle 冻结前及本地复核均为：

- `repos_n = 9`，`required_9_present = True`（7 个外部仓 + `fund_flow` + `5cvd_CCI` 共 9 个全部在包）。
- `excerpts_total_n = 38`；`excerpt_sha_mismatch_n = 0`（38/38 `sha256(excerpt_text.encode('utf-8')) == excerpt_sha256` 成立）。
- `bad_40hex_ref_n = 0`（除空仓库 `fund_flow` 合法 `ref_commit_sha=None` 外，其余 8 个 ref 全部匹配 `^([0-9a-f]{40})$`）。
- `license_file_fulltext_sha_checked_n = 7`，`license_file_sha_mismatch_n = 0`（7 份完整 LICENSE 文本字节 sha256 与 `license_file_sha256` 完全一致；`fund_flow` 与 `5cvd_CCI` 无 LICENSE 故不计入 7）。
- `ok = True`；`bundle_payload_sha256 = 165266f8e6716a956f03c3bfb28a8975dec2c447a2c4ffb356ae1aa2d331e605`。

### 2.3 Clean-room 规则（不可违反）

1. 所有信号、指标、成本、组合规则在 AI300 内由我们**用纯 Python 独立书写数学公式实现**（见 `candidate_signals.py`、`performance_metrics.py`、`pit_harness.py`），仅在文档中注明思想/公式出处与 pinned sha。
2. **绝不将 GPL-3.0（freqtrade、NFI、MoniGoMani、Nate）、LGPL-3.0（Nautilus）、Commons Clause/NOASSERTION（vectorbt）、无 LICENSE（`5cvd_CCI`）源码逐字复制进 AI300 `src/` 或脚本**。即便 Apache-2.0（hummingbot）也不复制实现，只借鉴工程校验纪律。
3. 作者回测数字、IC、收益倍数、胜率、`+2.21 bp/bar` 等一律标 `UNVERIFIED_AUTHOR_CLAIM`，`not_alpha_evidence=True`，不进入候选预期收益假设，不用于挑参数。

---

## 3. 逐仓审查（§3.1–§3.10）

### 3.1 `freqtrade/freqtrade`（sha `c09558cf2dedba07e7b8baed327f86dce0eee35f`）

- **核验文件与行号【代码事实 / 官方文档事实】**：
  - `docs/lookahead-analysis.md` 1–115（`G1_OFFICIAL_DOC`，excerpt sha 前缀 `f40af5df7f1b`）：官方 lookahead-analysis 文档指出整段 dataframe 一次性计算指标与信号可能引入未来函数，需递归分析与 lookahead 分析工具核查；官方文档同时提示偏移/位移函数误用会引入前视。
  - `docs/stoploss.md` 19–136 与 173–195（`G1_OFFICIAL_DOC`）：说明 stop-market 与 stop-limit 在跳空/滑点下的成交差异——limit 止损在急跌跳空时可能无法成交，实际止损滑点风险由交易者承担【官方文档事实】。
  - `docs/strategy-customization.md` 39–61、91–113（`G1_OFFICIAL_DOC`）：指标与入场信号应在已收盘 K 线上计算、基于 dataframe 索引使用历史位置。
  - `freqtrade/optimize/backtesting.py` 483–517、588–618（`G1_CODE`，`VERIFIED_CODE_BEHAVIOR`，sha 前缀 `dc20cc56dddb` / `7427558a8151`，行号按冻结 bundle 摘录窗口原样引用）【代码事实，此处收窄更正】：483–517 段为 `reset_custom_data` / OHLCV 自定义数据重置与指标准备代码（不含 next-open 入场成交定价本身）；588–618 段 `_get_close_rate` / `_get_close_rate_for_stoploss` 才是回测出场与止损 close-rate 定价 G1 代码。先前 handoff 把 483–517 一并描述为「下一根 open 入场定价成交」表述过宽，现按实际行段内容更正（冻结 bundle 与 excerpt sha 不动；「信号 K 线 close 决策、下一根 bar open 成交」在本 Task 4 内部由 A2/A3/A9 合成正控独立验证）。
- **作者数值/示例声明（`UNVERIFIED_AUTHOR_CLAIM`）**：`docs/stoploss.md:174`（`"For example, your default stop loss is -10%..."`）与 `docs/strategy-customization.md:432`（`"- Exit whenever 4% profit was reached"`）为说明性数字，非可迁移 alpha，标 `G3_AUTHOR_REPORT_DOC` / `UNVERIFIED_AUTHOR_CLAIM`。
- **License 与复制边界**：GPL-3.0（API 与 LICENSE 双核验 MATCH），仅借鉴“信号 close 决策、下一根 open 成交”与 lookahead 分析纪律，不复制代码与默认参数。
- **借鉴与拒绝**：借鉴 → A2/A3/A9 的下一根 bar open 成交锚点、lookahead/truncation 检查；拒绝 → 直接搬用其 ROI/stoploss 默认阈值、把 4%/10% 示例当参数。

### 3.2 `iterativv/NostalgiaForInfinity`（sha `e2422aed801762b742ea41965227872318f8a261`）

- **License 事实【配置声明 + LICENSE 核验】**：`api_license_spdx="GPL-3.0"`，LICENSE 标题为 GNU GPL v3.0，`license_cross_check_status="MATCH"`——**NFI 许可证状态确认为 GPL-3.0**，copyleft 边界明确：只读研究、绝不复制代码或成段阈值组合。
- **核验文件与行号**：
  - `README.md` 9–38、52–69（`G3_AUTHOR_REPORT_DOC` / `UNVERIFIED_AUTHOR_CLAIM`）：作者建议 5m 周期、6–12 个并发仓位、80–100 个交易对、固定 `use_exit_signal=true`/`ignore_roi_if_entry_signal=true` 等配置。文档包含这些建议是 G1 文本事实，但这些配置对收益的有效性是 `UNVERIFIED_AUTHOR_CLAIM`。
  - `NostalgiaForInfinityX8.py` 66–101、6888–6923（`G1_CODE` / `VERIFIED_CODE_BEHAVIOR`）：主策略文件体量大（数千行），入场/出场条件组织为大量布尔条件组与保护条件分支【代码事实】。
- **借鉴与拒绝**：借鉴 → 出场/保护逻辑分块可审计的函数组织思想；拒绝 → 海量耦合布尔条件堆叠、80–100 对宽池与 5m 固定配置直接照搬、commit 评论区回测截图式自报收益（未独立复现）。

### 3.3 `Rikj000/MoniGoMani`（sha `6572c167c2e8fab999ded4ce2b5c035868f89e95`）

- **核验文件与行号**：
  - `README.md` 31–52、66–88、93–113（`G3_AUTHOR_REPORT_DOC` / `UNVERIFIED_AUTHOR_CLAIM`）：作者介绍加权信号与 HyperOpt 工作流，并带有**实验性/不要未经充分验证直接实盘**的警示文本【文档内容 G1 观察，策略有效性 UNVERIFIED】。另有 `README.md:131` TimeFrame-Zoom 链接声明被提取为作者声明记录，同样标 `UNVERIFIED_AUTHOR_CLAIM`。
  - `user_data/strategies/MoniGoManiHyperStrategy.py` 18–139、161–189（`G1_CODE` / `VERIFIED_CODE_BEHAVIOR`）：`MoniGoMani` 策略源码中加权信号参数/权重组织与 HyperOpt 参数空间结构（只观察结构，不搬用权重数值）。
- **License**：GPL-3.0 MATCH，禁止逐字复制。
- **借鉴与拒绝**：借鉴 → 参数与信号权重显式结构化、研究前先声明参数空间；拒绝 → 在少量交易样本（如数十笔）上跑 HyperOpt 选权重后把样本内收益当外推 alpha（多重比较与过拟合陷阱），直接照搬 pairlist/权重/阈值。

### 3.4 `nateemma/strategies`（sha `c950789da558b89490044288bc20a305235fc96f`）——关键负面教训仓

本仓包含大量作者研究报告与策略代码，**7 段 G3 文档摘录全部标 `UNVERIFIED_AUTHOR_CLAIM`**，1 段 `Funding/FundingCarry.py` 为 `G1_CODE`（`VERIFIED_CODE_BEHAVIOR`）：

1. **BTC 相关性与滞后（`btc_corr/FINAL_REPORT.md` 5–82，`UNVERIFIED_AUTHOR_CLAIM`）**：作者自报小时级关系主要是 lag-0 同步关系；报告 OOS IC 从 `0.040` 到 `0.052`（`ΔIC +0.012`，12 个里 9 个改善）以及“被动 alt 篮子在 Weak Up 下 `+2.21 bp/bar`、53.1% 胜率”等数字（如 `FINAL_REPORT.md:11,14,26,39` 行级声明均已入库）。**这些 IC 与 bp/bar 数字全部未经 AI300 复现，绝不作为 alpha 证据**【作者未验证声明】。
2. **Regime 研究自证失败（`regime/VERDICT.md` 1–25，`UNVERIFIED_AUTHOR_CLAIM` 中明确写出 `VERDICT: FAIL`）**：作者在 `VERDICT.md` 明确写出 **`VERDICT: FAIL`**——没有任何 regime 择时工具在跨多个不相交区间稳定击败固定选择。`regime/README.md` 1–46、60–85 还讨论生存者偏差/PIT universe 与持仓期 regime 切换问题。这直接支持 A1 把 regime 仅作为 **MEASUREMENT 上下文测量**（不过滤入场、不宣称择时 alpha），且如实报告 A1 在真实 BTC pre-v2 上的 M18 移位负控为 `MISS`（未捕获收缩，绝不伪造 red）。
3. **出场诊断与 funding 预测相关性弱（`regime/EXIT_DIAGNOSIS.md` 1–124、`regime/FUNDING_GATE.md` 25–62，`UNVERIFIED_AUTHOR_CLAIM`）**：`FUNDING_GATE.md:38-39` 自报 funding 对未来 12h 收益的 rank 相关系数仅 **`-0.0040` 与 `-0.0090`**（接近零、无单调方向性）。**核心教训：funding 作为方向预测因子（predictor）≠ funding carry（持有期间真实资金费现金流）本身**。作者自报的预测弱相关不构成 A8 carry 的收益证明；A8 只用真实已结算资金费现金流，独立验证 sleeve 成本后净结果。
4. **多空组合共享资金与集中度（`LongShort/README.md` 4–107，`UNVERIFIED_AUTHOR_CLAIM`）**：作者文档承认 long/short 两腿共享钱包/资金/仓位槽位（shared wallet/slots）及收益集中于少数时段、左尾风险等限制。这支持 A4/A8 采用独立子账本、显式 `leg_cost`、双腿同时计手续费/滑点/funding 与极端 funding print 剔除敏感性。
5. **`Funding/FundingCarry.py` 80–126 行 fail-open 代码事实【代码事实，`G1_CODE`】**（excerpt sha 前缀 `c44e6bea2ab4`，文件 sha 已入包）：
   - 第 85–86 行：`if not fpath.exists(): return pd.Series(0.0, index=dates.index)` —— funding feather 文件缺失时直接返回全 0 funding z-score（**把缺失 funding 填 0**）。
   - 第 92 行：`f["fz"] = ((f["funding"] - m) / s).fillna(0.0)` —— 滚动 z-score NaN（含窗口不足/标准差 0）被 `fillna(0.0)`。
   - 第 99 行：`return merged["fz"].fillna(0.0)` —— `merge_asof` 未匹配上（如左表时间早于首个 funding 时间）也被填 0。
   - 第 108–109 行与第 121 行：BTC 数据缺失时 `return pd.Series(1, ...)`；`merge_asof` 后 `m["risk_on"].fillna(1)` —— 市场风控缺失时默认 `risk_on = 1`（放行多头风险敞口，**fail-open**）。
   - **对比 AI300 fail-closed 纪律【代码事实】**：AI300 Task 4 严格采用五态 funding 词表 `MEASURED_OK / STRESS_BOUND_OK / NOT_APPLICABLE_PROVEN / UNKNOWN / NOT_RECORDED`——覆盖无法证明时 `status="UNKNOWN"` 且 `funding_cashflow=None`（绝不填 0）；只有由前后完整结算间隔证明窗口内确无结算时才给 `NOT_APPLICABLE_PROVEN` 的真实 `0.0` 现金流。A8 对 `UNKNOWN` funding 腿直接拒建仓（`FUNDING_COVERAGE_UNKNOWN_NOT_ZERO_FILLED`），`funding_zero_fill_on_missing_count == 0`。
- **License**：GPL-3.0 MATCH，仅 clean-room 独立实现五态资金费现金流函数，不复制 `FundingCarry.py` 代码。

### 3.5 `hummingbot/hummingbot`（sha `3351adad0a09f6a57a202219d3e52fe794672421`）

- **核验文件与行号**：`README.md` 5–86、106–126（`G1_OFFICIAL_DOC`：开源交易机器人框架、连接器与 paper trading 架构定位，无入场 alpha 证明）；`hummingbot/connector/exchange/paper_trade/trading_pair.py` 1–7 与 `market_config.py` 1–25（`G1_CODE` / `VERIFIED_CODE_BEHAVIOR`：paper-trade 交易对与 `MarketConfig` 手续费资产类型、买卖手续费字段等配置结构【代码事实】）。
- **License**：Apache-2.0 MATCH。仍只借鉴工程结构。
- **借鉴与拒绝**：借鉴 → 纸面成交适配层与手续费资产/配置显式分离（对应 A5 成本场景重定价与 `fee_tier="UNKNOWN"` 不臆测真实费率等级）；拒绝 → 纸面撮合默认假设直接等同真实成交（需有 spread/slippage/stop gap 压力场景），不借用任何策略参数。

### 3.6 `nautechsystems/nautilus_trader`（sha `e6276456cd6365eac04fc7821f25a0a8e1456f5a`）

- **核验文件与行号**：`README.md` 29–96、149–169（`G3_AUTHOR_REPORT_DOC` / `UNVERIFIED_AUTHOR_CLAIM`：README 对事件驱动架构、回测/实盘适配器一致性的作者陈述，作为文档声明标注，parity 无回撤并不等于无滑点/无前视）；`crates/backtest/src/lib.rs` 16–37 与 `crates/execution/src/matching_engine/mod.rs` 1395–1423（`G1_CODE` / `VERIFIED_CODE_BEHAVIOR`：Rust 回测 crate 事件驱动回放与撮合引擎 `process_mark_price` 等撮合逻辑源码片段【代码事实】）。
- **License**：LGPL-3.0 MATCH（弱 copyleft），clean-room 只读借鉴。
- **借鉴与拒绝**：借鉴 → 撮合/成交价格由撮合引擎与显式 fill model 决定，而非假设信号收盘价必成交（对应 `fill_model` 显式标注与 open-gap-through-stop 压力）；拒绝 → 把框架“回测实盘同构”宣传语当成策略有效证明，不复制 Rust 引擎代码。

### 3.7 `polakowo/vectorbt`（sha `68f943b5fe6bc35427124b0b9c62e41dcf6dad69`）

- **核验文件与行号**：`README.md` 1–160、208–225（`G1_OFFICIAL_DOC`：向量化回测/参数矩阵研究库定位）；`vectorbt/portfolio/base.py` 62–102、252–292（`G1_CODE` / `VERIFIED_CODE_BEHAVIOR`：`from_signals` 等向量化信号到组合/订单模拟入口及 fill/size 参数结构【代码事实】）。
- **License 实测纠正【配置声明】**：API 返回 `NOASSERTION`，`license_spdx="UNKNOWN"`、`license_cross_check_status="UNKNOWN"`；`LICENSE.md` 全文 sha256 `a914859a115b70e80956a3cbd613139ad74c04e5d1bd38da8bcc16725822ec84`，开头为 “Commons Clause” License Condition v1.0（限制 `Sell` 权利）叠加 Apache 2.0 的 Fair Code 条款，**并非 GPL-3.0**。任务书关于 GPL 的提示以实测为准纠正。
- **向量化回测局限与借鉴/拒绝**：向量化矩阵虽快，但若未来信号未错位到下一根 open 成交或参数矩阵被大规模扫参择优，会同时放大前视与多重检验风险（A3 2 组邻近参数也只标 `SANITY_CHECK_NOT_FOR_SELECTION` 绝不择优，v2 `H1/H4/H5` 不进矩阵择优 Holm）。不复制代码。

### 3.8 用户账户仓库：`Minos1163/fund_flow`（实测仍为空仓库）

- **实测 API 状态【配置声明】**：`GET /repos/Minos1163/fund_flow` HTTP 200，`private=False`，`default_branch="main"`，`size_kb=0`，`empty_repository=True`，`api_license_spdx="UNKNOWN"`；`contents_api_http_status=404`，无 tree 策略文件，`code_files_examined=0`。
- **冻结字段**：`ref_commit_sha=None`（附 `ref_commit_sha_none_reason`），`status="NOT_EVALUATED"`，`reason_code="EMPTY_REPOSITORY_NO_STRATEGY_CODE"`，`excerpts=[]`。未抓取到 commit 所以不编造 sha；空仓库结论来自**本次实时 API 实测**，非盲信任务书假设。未填任何收益指标（保持 `None` / 无记录）。

### 3.9 用户账户仓库：`Minos1163/5cvd_CCI`（`private`、HTTP 状态与 pinned 摘录）

- **本地 `origin` 匹配【代码事实】**：本地仓库 `git remote -v` 的 origin 为 `https://github.com/Minos1163/5cvd_CCI.git`，与审查仓库名精确一致；本地 HEAD `bf8684910df4de2fa88102b5c1e47bef83c125bd` 仅作交叉引用，不把本地代码内容冒充远端未拉取文件。
- **API 实测值【配置声明】**：
  - 未认证 `GET https://api.github.com/repos/Minos1163/5cvd_CCI`（无 Authorization header）：HTTP `unauthenticated_http_status = 200`，返回 **`private = False`（公开仓库）**，`default_branch = "main"`，`pushed_at = "2027-01-01T10:08:54Z"`，`api_license_spdx = "UNKNOWN"`（仓库无 LICENSE 文件），`unauthenticated_private_field = False`。
  - **认证 API 查询状态【未能确认】**：环境中 `gh` CLI 二进制存在，但 `gh auth status` 退出码为 1（未登录任何 GitHub host），因此经 `gh api` 的认证查询**未运行**：`gh_authenticated_api_status = "NOT_RUN"`，`gh_authenticated_api_reason_code = "GH_CLI_NOT_AUTHENTICATED"`，`authenticated_private_field = null`（非臆测 `True` 或 `False`）。因此只能报告“本次未认证实测为公开 `private=False`”，对任务书日期时的历史 private 状态不作无证据断言（变化可能来自后续可见性调整，也可能从未私有）。
  - pinned `ref_commit_sha = b2a6c2b6a4f991aad3f693b6590cbe4bbc220326`（40 hex，branch tip 由 `git ls-remote` 解析）。
- **代码摘录（`G1_CODE` / `VERIFIED_CODE_BEHAVIOR`，仅本地缓存短摘录）**：`src/backtest/engine.py` 125–149（sha 前缀 `1a0413cab1c8`）与 `src/backtest/fill_model.py` 2–10（sha 前缀 `abf20c0165eb`）：本地源起源的回测引擎与成交模型源码结构短摘录，仅作结构参考、不扩散、不上传外部服务；无 LICENSE ⇒ `license_spdx="UNKNOWN"`，不假设复制许可。
- **与任务书 §3.10 公共搜索预期差异解释（`section_3_10_discrepancy_explanation`）**：
  1. §3.10 公共搜索使用关键词 `AI300` / `AI8` / `AIBOT`，GitHub 仓库搜索默认匹配 **repo name / description / topics**（除非显式加 `in:readme` 等限定符，它并不全文检索 README 正文或代码内容）。仓库名 `5cvd_CCI` 字面不含这三个关键词中的任何一个，因此**即使仓库当前为公开，按这三个词搜索也会漏掉它**。
  2. 若任务书编制当时仓库确为私有，未认证搜索同样看不到私有仓库（未认证私有仓库 API 通常返回 404 以隐藏存在性）。但本次 2027-01-01 未认证 API 实测返回 **HTTP 200 且 `private=false`**，与“当前私有（预期 404）”的假设不符，故如实以实测为准并记录差异，不硬改 API 字段去迎合预期。
  3. 当前环境无已认证 `gh` 上下文（`GH_CLI_NOT_AUTHENTICATED`），不能拿历史其它已认证 GitHub App token 的可见性来替代本次环境结论。

### 3.10 §3.10 附加公开仓库元数据与用户账户总结表

按任务书提示额外只读抓取了 3 个 `Minos1163` 公开候选仓的元数据（仅元数据，未抓全文摘录，3 次额外 API 调用）：

| 仓库 | API HTTP 状态 | `private` | 默认分支 / `pushed_at` / `size_kb` | `api_license_spdx` | 结论 |
|---|---|---|---|---|---|
| `Minos1163/fund_flow` | 200（`/contents` 404） | `False` | `main` / `size_kb=0` | `UNKNOWN` | 空仓库，`status="NOT_EVALUATED"`，`reason_code="EMPTY_REPOSITORY_NO_STRATEGY_CODE"` |
| `Minos1163/5cvd_CCI` | 200 | `False` | `main` / `2027-01-01T10:08:54Z` | `UNKNOWN` | 公开可未认证读取；认证查询 `NOT_RUN (GH_CLI_NOT_AUTHENTICATED)`；§3.10 关键词不匹配解释见 §3.9 |
| `Minos1163/MACD4HVWAP` | **404** | `null`（404 不返回字段） | 未知（null） | `UNKNOWN` | `status="UNAVAILABLE_AT_FETCH"`：当前无认证环境 404（私有或已删除/改名均无法区分，`【未能确认】`） |
| `Minos1163/F-15mMACD_CVD-F` | 200 | `False` | `master` / `2026-03-18T07:47:16Z` / `144837` KB | `UNKNOWN` | 公开，仅元数据观察（`METADATA_OBSERVED`），未摘录策略源码 |
| `Minos1163/AI_Trading_Bot` | 200 | `False` | `main` / `2026-12-12T10:26:13Z` / `75` KB | `MIT` | 公开 MIT，仅元数据观察（`METADATA_OBSERVED`），未摘录源码 |

---

## 4. GitHub 经验 → 注册表 A0–A9 与机制 §4.1–§4.10 映射表

| GitHub 来源经验（证据级别） | 映射候选 | 映射机制章节（brainstorm §4.x） | 具体落地方式 |
|---|---|---|---|
| Freqtrade 官方 lookahead 文档 + backtesting 下一根 open 成交（G1_DOC/G1_CODE） | A0, A2, A3, A9（全矩阵公共纪律） | §4.1, §4.2, §4.3, §4.9 | 信号 bar close 决策、下一根 15m bar open 成交；PIT 截断不变性测试违规数=0 |
| Freqtrade stoploss 跳空滑点风险（G1_OFFICIAL_DOC） | A3, A5, A9 | §4.3, §4.6 | 显式 `gap_through_stop` / `tp_first_and_open_gap_stress` / `severe_stress` 滑点场景，`stop_price` 与 `stop_fill_price` 分列 |
| NFI 巨型布尔条件组与配置纪律（G1_CODE + G3 警示） | A2, A3, A1 | §4.2, §4.3, §4.1 | 不搬用 NFI 阈值；A1 只测量不叠加过滤；A3 基准族固定 1 组参数 + 2 个邻近 sanity check 不择优 |
| MoniGoMani 加权 HyperOpt 陷阱与实验警示（G3/G1） | A3（参数治理）与全矩阵治理 | §4.3, §4.10 | 参数搜索次数=0（`parameter_search_count=0`）；A3 三组参数全部 `SANITY_CHECK_NOT_FOR_SELECTION`；ML 全候选 `ml_implementation_status="NOT_RUN"` |
| Nate BTC 相关性 lag-0 与 IC 0.040→0.052（G3 `UNVERIFIED_AUTHOR_CLAIM`） | A2, A4 | §4.2, §4.4 | 不把作者 IC 当 alpha；A4 自己用 PIT OLS beta 重算残差并做未来 beta/乱序 beta 因果断言负控 |
| Nate `regime/VERDICT.md` `VERDICT: FAIL`（G3） | A1 | §4.1（上下文测量定位） | A1 降级为 MEASUREMENT，不改变入场允许/拒绝（`entry_allow_deny_changed=False`）；M18 移位真实结果为 `MISS` 如实上报 |
| Nate funding 预测 rank corr `-0.004/-0.009`：预测因子 ≠ carry（G3） | A8 | §4.8, §4.5 | A8 不靠 funding 预测价格方向，而用真实已结算资金费现金流构建多空 carry sleeve，并做 top-1/top-3 极端 funding print 剔除敏感性 |
| Nate `FundingCarry.py` 85–86/92/99/121 行缺失填 0、`risk_on` 默认 1 fail-open（G1_CODE） | A8, A4, A0/A5 覆盖层（全部 funding 覆盖） | §4.8, §4.5 | 五态 funding 词表；`UNKNOWN` 时现金流为 `None` 绝不填 0；A8 `UNKNOWN` 腿直接跳过并计数，`funding_zero_fill_on_missing_count=0` |
| Nate LongShort 共享钱包/集中度/左尾警示（G3） | A4, A8 | §4.4, §4.5, §4.8 | A4 独立 `A4_RESIDUAL_LS_LEDGER` 10000 子账本、每腿 `leg_cost` 与容量 cap；A8 独立 `FUNDING_CARRY_RESEARCH` 10000 账本；两者腿不平衡与组合 beta 敞口单列 |
| Hummingbot paper-trade 手续费/撮合配置分离（G1_CODE） | A5 | §4.6 | 固定信号与固定出场只改成本场景；`fee_tier="UNKNOWN"` 显式声明；调用生产 `classify_cost_headroom` 做正控 PASS、双倍成本等非 PASS 负控 |
| Nautilus 撮合引擎/事件回放与回测一致性问题（G1_CODE/G3） | A0, A5（工程撮合纪律）；A6, A7（治理边界） | §4.6, §4.10（及 crosswalk 中 A0↔H1、A6↔H5、A7↔H4） | 只读桥接 `exit_sim.py` 并显式对账 `-62.7701` vs `-61.3970`；A6/A7 正式 v2 项 `NOT_EVALUATED` 不提前读 OOS |
| vectorbt 向量化参数矩阵速度与过拟合/许可边界（G1_CODE + Commons Clause） | A3, A9, 全局 Holm 治理 | §4.3, §4.9, §4.10 | 探索家族固定 `["A2","A3","A4","A5","A9"]`（m=5）Holm 与 v2 确认家族 `H1/H4/H5` 完全分离；不向量化扫参择优 |
| `5cvd_CCI` 本地成交模型/引擎短摘录（G1_CODE，无 LICENSE） | A5, A9（纪律对照） | §4.6, §4.9 | 仅参考 fill model 模块化结构，不复制无许可代码；`5cvd_CCI` 本身不作为独立策略候选入矩阵 |

> 注：注册表 `brainstorm_mechanism_map` 已按预注册映射锁定为 `4.1→A1`、`4.2→A2`、`4.3→A3`、`4.4→A4`、`4.5→A4/A8`（共享 sleeve 风险预算与独立账本说明）、`4.6→A5`、`4.7→A6`（含 portfolio heat 说明）、`4.8→A8`、`4.9→A9`、`4.10→全候选测量治理（ML 不实现，NOT_RUN）`，并有 `baseline_and_v2_crosswalk` 把 A0 对齐 legacy/H1 参考、A6 对齐 H5、A7 对齐 H4；正式映射以 `docs/research/20270101_candidate_registry.yaml` 为准。

---

## 5. 负面教训清单（明确拒绝照搬的东西）

1. **Nate regime `VERDICT: FAIL`**：regime 择时切换在作者自己的跨区间复核中失败；AI300 不据此构建新择时入场过滤，A1 只做上下文测量，且 A1 真实 BTC M18 移位负控为 `MISS`（未观察到预期收缩）如实保留。
2. **Funding predictor ≠ funding carry**：funding 对未来价格的 rank 相关接近 0（作者自报 `-0.004/-0.009`），不能用 funding 预测方向；carry 现金流本身在计入双腿费用、滑点后是否为正必须实测（本矩阵 A8 pre-v2 主口径 `net_mean` 亦为负，详见矩阵报告）。
3. **LongShort 集中度与左尾陷阱**：共享保证金槽位、收益集中于少数时段、左尾厚；A4 主臂 folds 出现符号翻转（train/lockbox 负、val 正），报告明确标红提示而非用全样本均值掩盖。
4. **MoniGoMani HyperOpt 陷阱**：在数十笔小样本上调权重/阈值极易过拟合；本矩阵 `parameter_search_count=0`。
5. **Freqtrade lookahead 与 stoploss 滑点**：整段 dataframe 指标与 stop-limit 假设都会扭曲回测；本矩阵严格用 prior channel（排除当根）、PIT beta 窗口 `max_source_close_ts <= decision_ts` 与跳空压力。
6. **Fail-open 资金费/风控默认**：Nate 把缺失 funding 与缺失 `risk_on` 默认为 0 / 1；AI300 坚持 fail-closed（`UNKNOWN`、`None`、拒建仓并保留分母）。
7. **License 与作者收益声明红线**：GPL-3.0 / LGPL-3.0 / Commons Clause (`NOASSERTION`→`UNKNOWN`) / 无 LICENSE 一律 clean-room 数学公式重述；所有 `UNVERIFIED_AUTHOR_CLAIM` 数字绝不作为 alpha 或仓位依据。

**最终结论**：本报告所有外部经验仅用于审计纪律、PIT 防护、成交与成本现实主义、fail-closed 资金费处理及子账本隔离设计；不构成任何策略上线许可。`strategy_verdict="NO_GO"`，`live_permission="NO_GO"`，正式 v2 `H1/H4/H5` 等待 `2027-01-11 16:00 BJT` 后的锁定读数。
