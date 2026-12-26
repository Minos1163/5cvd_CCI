# 阶段 0 只读审计基线（2026-12-26）

- 生成时间：2026-12-26T06:32:07.691459+00:00
- HEAD：`ce494bc3bea9343df5f476f60074daf9571cb9a9`（分支 `20261226`，从 `20261220` 新建 `20261226`）
- 原始文件跟踪 diff：空（仅既有 untracked 文件）；`working_tree_dirty` 在 3 份 manifest 均为 true。
- 三份 manifest `resolved_config` 逐键相同：`False`；config sha256 均为 `b637ffb2…`。
- `cost_caliber_hash`：`db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c`（v1，未改）；`criterion_version` 修改前为 `ai300-criterion-v1-20261220`，hash `5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11`。
- A-JSON SHA256：`5c705c927f2ab9b31d10fe26d7c97e2303f690dd211f061840599f6dccf8323d` — 与附录 B 参考值一致。
- C-JSON SHA256：`4e9cb3fda22cf7a33e007072baf1c0295d0783b8d17695746f46ca50ec59d57a` — 与附录 B 参考值一致。
- `ab_state_readback_status = UNKNOWN`：本机无 `ab_switch_state.json` / `ab_report_state.json`，未访问 VPS，不推断 VPS override。
- `vps_dirty_tree_status = UNKNOWN`；VPS 实际 cron/systemd 命令行未在 VPS 上核查（本地 unit 文件见 JSON）。
- 安全边界：PAPER dry-run，`orders_submitted=0`，`exchange_mutation_enabled=false`，`live_permission=false`。
