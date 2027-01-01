"""离线统计工具（纯标准库，零依赖）。

为什么单独成模块：归因脚本、负控测试、以及后续的评审复算都要用同一套统计口径。
过去每个脚本各写一份 `spearman`（大多直接 import numpy/scipy 或用简化公式且**不处理并列**），
结果是"同一批数据不同脚本给出不同 ρ"。本模块是唯一出处。

适用边界（**先读再信**）：

- `spearman` 的 p 值用 t 近似（`t = rho*sqrt((n-2)/(1-rho^2))`，df = n-2）。
  n < 10 时 p 值不可信（t 近似 + 并列秩双重误差），只能当"量级参考"；
  n < 3 或任一侧方差为 0 时 ρ 无定义，返回 `(nan, nan)` 而不是 0——
  0 会被误读成"无相关"，而 nan 会强制调用方处理。
- `block_bootstrap` 假设"块之间近似独立"。本项目按 `symbol|utc_day` 分块，理由是
  同一标的同一天的持仓共享行情与同日预算（同向敞口、日交易上限），**不是**独立样本。
  块数为 1 或 0 时区间无意义，直接返回 `None` 区间而不是伪造一个窄区间。
- `permutation_test` 的 p 值分辨率下限是 `1/(n_perm+1)`；n_perm=2000 时最小 0.0005。
  本项目的 47 笔样本远小于此，别把 p=0.0005 当"极显著"。
- 所有函数都**不做**多重比较校正：6 个分量 × 3 个口径 = 18 次比较，
  单看某个 p<0.05 毫无意义，必须配合 block bootstrap 区间与负控一起读。
"""

from __future__ import annotations

import math
import random
from statistics import mean
from typing import Any, Iterable, Mapping, Sequence


# ---------------------------------------------------------------- 秩与相关


def average_ranks(values: Sequence[float]) -> list[float]:
    """1-based 平均秩（并列取平均），Spearman 必须用它，否则并列会被系统性高估相关。

    例：[10, 20, 20, 30] → [1.0, 2.5, 2.5, 4.0]。
    """
    n = len(values)
    order = sorted(range(n), key=lambda i: values[i])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        shared = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = shared
        i = j + 1
    return ranks


def pearson(x: Sequence[float], y: Sequence[float]) -> float:
    """皮尔逊相关；任一侧方差为 0 时返回 nan（不返回 0，见模块 docstring）。"""
    if len(x) != len(y) or len(x) < 2:
        return float("nan")
    mx, my = mean(x), mean(y)
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    if sxx <= 0.0 or syy <= 0.0:
        return float("nan")
    return sxy / math.sqrt(sxx * syy)


def _betacf(a: float, b: float, x: float, max_iter: int = 200, eps: float = 3e-16) -> float:
    """不完全 Beta 函数的连分式（Numerical Recipes 6.4 的 Lentz 变体）。"""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def _betainc(a: float, b: float, x: float) -> float:
    """正则化不完全 Beta 函数 I_x(a,b)。"""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_front = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    )
    front = math.exp(log_front)
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def t_two_sided_p(t: float, df: float) -> float:
    """t 分布双侧 p 值（df>0）。用 I_{df/(df+t²)}(df/2, 1/2) 的恒等式，纯标准库。"""
    if df <= 0 or math.isnan(t):
        return float("nan")
    if math.isinf(t):
        return 0.0
    x = df / (df + t * t)
    return _betainc(df / 2.0, 0.5, x)


def spearman(x: Sequence[float], y: Sequence[float]) -> tuple[float, float]:
    """Spearman 秩相关 + 双侧 p 值（t 近似，df = n-2）。

    并列用**平均秩**处理（见 `average_ranks`）；不处理并列会把"大量同值"误算成高分相关——
    本项目 `flow_cvd_confirmation` 47 笔全是同一值，正是这种情形。

    返回 `(rho, p)`。n < 3、长度不等、任一侧方差为 0 时返回 `(nan, nan)`。
    n < 10 时 p 值不可信（见模块 docstring），只能看 rho 的符号与量级。
    """
    if len(x) != len(y) or len(x) < 3:
        return float("nan"), float("nan")
    rho = pearson(average_ranks(x), average_ranks(y))
    if math.isnan(rho):
        return float("nan"), float("nan")
    rho = max(-1.0, min(1.0, rho))
    n = len(x)
    if abs(rho) >= 1.0:
        return rho, 0.0
    t = rho * math.sqrt((n - 2) / (1.0 - rho * rho))
    return rho, t_two_sided_p(t, n - 2)


# ---------------------------------------------------------------- 分块自助


def profit_factor(values: Iterable[float]) -> float | None:
    """PF = Σ盈利 / |Σ亏损|。无亏损时 PF 无定义（返回 None，不返回 inf/1e9）。"""
    wins = sum(v for v in values if v > 0)
    losses = -sum(v for v in values if v < 0)
    if losses <= 0:
        return None
    return wins / losses


def _percentile(sorted_values: Sequence[float], q: float) -> float:
    """线性插值分位数（与 numpy 默认口径一致：位置 = (n-1)*q）。"""
    if not sorted_values:
        return float("nan")
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    pos = (len(sorted_values) - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return float(sorted_values[lo])
    frac = pos - lo
    return float(sorted_values[lo] * (1.0 - frac) + sorted_values[hi] * frac)


def block_bootstrap(
    values: Sequence[float],
    block_ids: Sequence[str],
    *,
    n_boot: int = 2000,
    seed: int = 42,
    alpha: float = 0.05,
) -> dict:
    """按块重抽样的自助区间（净额均值 + PF）。

    为什么必须分块：本项目同一标的同一天的持仓共享行情、同向敞口上限与当日交易预算，
    逐笔独立重抽样会把区间算窄（假装有 47 个独立样本）。按 `symbol|utc_day` 分块后，
    每次重抽**整块**，块内相关性因此保留。

    `block_ids` 与 `values` 等长；相同 id 的样本被视为同一块。

    返回::

        {
          "n": 逐笔样本数, "n_blocks": 块数, "n_boot": 实际有效重抽样次数,
          "mean": {"point":..., "ci_low":..., "ci_high":...},
          "pf":   {"point":..., "ci_low":..., "ci_high":...},   # 无亏损重抽样被跳过，见下
          "skipped_pf": PF 在重抽样中无定义的次数,
          "alpha": alpha,
        }

    边界：块数 < 2 时区间无意义，`ci_low/ci_high` 返回 None 而不是伪造窄区间。
    若某次重抽样里没有亏损笔（PF 无定义），该次不计入 PF 区间，并记入 `skipped_pf`。
    """
    if len(values) != len(block_ids):
        raise ValueError("values 与 block_ids 长度必须一致")
    if n_boot <= 0:
        raise ValueError("n_boot 必须为正")

    blocks: dict[str, list[float]] = {}
    for value, bid in zip(values, block_ids):
        blocks.setdefault(str(bid), []).append(float(value))
    block_keys = sorted(blocks)
    n_blocks = len(block_keys)

    point_mean = mean(values) if values else float("nan")
    point_pf = profit_factor(values)

    report = {
        "n": len(values),
        "n_blocks": n_blocks,
        "n_boot": 0,
        "mean": {"point": point_mean, "ci_low": None, "ci_high": None},
        "pf": {"point": point_pf, "ci_low": None, "ci_high": None},
        "skipped_pf": 0,
        "alpha": alpha,
    }
    if n_blocks < 2 or not values:
        return report

    rng = random.Random(seed)
    means: list[float] = []
    pfs: list[float] = []
    for _ in range(n_boot):
        draw = [rng.choice(block_keys) for _ in range(n_blocks)]
        sample: list[float] = []
        for key in draw:
            sample.extend(blocks[key])
        means.append(mean(sample))
        pf = profit_factor(sample)
        if pf is None:
            report["skipped_pf"] += 1
        else:
            pfs.append(pf)

    report["n_boot"] = n_boot
    means.sort()
    report["mean"]["ci_low"] = _percentile(means, alpha / 2.0)
    report["mean"]["ci_high"] = _percentile(means, 1.0 - alpha / 2.0)
    if pfs:
        pfs.sort()
        report["pf"]["ci_low"] = _percentile(pfs, alpha / 2.0)
        report["pf"]["ci_high"] = _percentile(pfs, 1.0 - alpha / 2.0)
    return report


# ---------------------------------------------------------------- 置换检验


def permutation_test(
    x: Sequence[float],
    y: Sequence[float],
    *,
    n_perm: int = 2000,
    seed: int = 42,
) -> float:
    """置换 y 的双侧 p 值（统计量 = |Spearman ρ|）。

    p = (1 + #{|ρ_perm| ≥ |ρ_obs|}) / (n_perm + 1)——把观测值算进分母，避免 p=0
    这种"无穷显著"的假象（分辨率下限即 1/(n_perm+1)）。

    `x` 固定、只置换 `y`：这对应"分数与盈亏的配对是否可被随机重排复现"。
    n < 3 或 ρ 无定义时返回 nan。
    """
    obs, _ = spearman(x, y)
    if math.isnan(obs) or n_perm <= 0:
        return float("nan")
    rng = random.Random(seed)
    shuffled = list(y)
    hits = 0
    for _ in range(n_perm):
        rng.shuffle(shuffled)
        rho, _p = spearman(list(x), shuffled)
        if not math.isnan(rho) and abs(rho) >= abs(obs):
            hits += 1
    return (1.0 + hits) / (n_perm + 1.0)


def cluster_permutation_spearman(
    x: Sequence[float],
    y: Sequence[float],
    block_ids: Sequence[str],
    *,
    n_perm: int = 4000,
    seed: int = 42,
) -> dict:
    """**簇级**置换的 Spearman 双侧 p 值（主口径；逐笔 `permutation_test` 只作参考）。

    做法：把 y 按 `symbol|utc_day` 分块，每次重排时**整块**把某块的 y 值搬到另一块
    的位置（块大小保持不变）。这样同一标的同一天的持仓在零假设下仍绑在一起，
    不会像逐笔 shuffle 那样把簇内相关性打散、把 p 值算小（任务书 §8.1 / §13.4
    NC-STAT-09）。
    """
    obs, _ = spearman(x, y)
    if math.isnan(obs) or n_perm <= 0:
        return {"n": len(x), "n_blocks": 0, "rho": obs, "p_cluster_perm": float("nan"),
                "method": "cluster_block_shuffle_v1"}
    blocks: dict[str, list[int]] = {}
    for idx, bid in enumerate(block_ids):
        blocks.setdefault(str(bid), []).append(idx)
    keys = sorted(blocks)
    if len(keys) < 2:
        return {"n": len(x), "n_blocks": len(keys), "rho": obs, "p_cluster_perm": float("nan"),
                "method": "cluster_block_shuffle_v1"}
    rng = random.Random(seed)
    hits = 0
    y_list = list(y)
    for _ in range(n_perm):
        order = keys[:]
        rng.shuffle(order)
        perm_y = [0.0] * len(y_list)
        for src_key, dst_key in zip(keys, order):
            src = blocks[src_key]
            dst = blocks[dst_key]
            for s_idx, d_idx in zip(src, dst):
                perm_y[d_idx] = y_list[s_idx]
        rho, _p = spearman(list(x), perm_y)
        if not math.isnan(rho) and abs(rho) >= abs(obs):
            hits += 1
    return {
        "n": len(x),
        "n_blocks": len(keys),
        "rho": obs,
        "p_cluster_perm": (1.0 + hits) / (n_perm + 1.0),
        "n_perm": n_perm,
        "seed": seed,
        "method": "cluster_block_shuffle_v1",
    }


def effective_sample_size(cluster_sizes: Sequence[int]) -> float:
    """Kish 有效样本量 n_eff = (Σn_i)² / Σn_i²。

    43 笔分布在 31 个 `symbol|utc_day` 块里时 n_eff < 43：块越大，独立信息越少。
    """
    total = sum(int(n) for n in cluster_sizes)
    denom = sum(int(n) ** 2 for n in cluster_sizes)
    return 0.0 if denom <= 0 else (total * total) / denom


def mde_two_sided(sd: float, n_eff: float, *, alpha: float = 0.05, power: float = 0.8) -> float | None:
    """双侧检验的最小可检测效应（均值尺度）：(z_{1-α/2}+z_{power})·sd/√n_eff。"""
    if sd is None or n_eff is None or sd <= 0 or n_eff <= 0:
        return None
    from statistics import NormalDist

    z_alpha = NormalDist().inv_cdf(1.0 - alpha / 2.0)
    z_power = NormalDist().inv_cdf(power)
    return (z_alpha + z_power) * float(sd) / math.sqrt(float(n_eff))


# ---------------------------------------------------------------- 成本闭合闸门（F1）

#: 残差容差。1e-4 USDT 远小于任何一笔交易的成本（单笔往返 ≈1.57 USDT），
#: 只用来吸收浮点加法的末位误差，不会掩盖"少扣一半成本"这类错误（那会是 30+ USDT）。
COST_CLOSURE_TOL = 1e-4


class CostClosureError(AssertionError):
    """成本不闭合。`code` 给下游脚本一个稳定的判据字符串，不用去解析消息文本。"""

    code = "COST_NOT_CLOSED"


class MissingEntryCost(CostClosureError):
    """行里没有 `entry_cost`。

    **这一类必须单独成异常，不能按 0 处理**：2026-12-05 窗口报告把双边成本算成
    35.65（只加了 fee+slippage），真实值是 71.29（entry_cost ≈ 35.64 被漏掉）——
    `entry_cost` 缺失时静默按 0，正是那个错的口子。按 0 处理会让残差恰好等于
    漏掉的建仓成本，从而"闭合"，闸门形同虚设。
    """

    code = "MISSING_ENTRY_COST"


#: 生产账本里只有这两类事件带 `net_pnl_full`/`gross_pnl`（PAPER_OPEN 不写 entry_cost）。
COST_CLOSURE_EVENTS = frozenset({"PAPER_CLOSE", "PAPER_REDUCE"})


def _require_number(row: Mapping[str, Any], key: str, *, index: int) -> float:
    if key not in row or row[key] is None:
        raise CostClosureError(f"{CostClosureError.code}: 第 {index} 行缺字段 {key}（position_id={row.get('position_id')!r}）")
    try:
        return float(row[key])
    except (TypeError, ValueError) as exc:
        raise CostClosureError(
            f"{CostClosureError.code}: 第 {index} 行 {key}={row[key]!r} 不是数字（position_id={row.get('position_id')!r}）"
        ) from exc


def assert_cost_closed(
    rows: Iterable[Mapping[str, Any]],
    *,
    tol: float = COST_CLOSURE_TOL,
) -> dict:
    """F1 成本闭合闸门：逐行断言 ``gross_pnl − (entry_cost+fee+slippage) − net_pnl_full ≈ 0``。

    为什么要有它：分维度归因表里的"成本"列如果少了 `entry_cost`，结论会**静默**偏
    乐观一半。2026-12-05 那份 11-29 窗口报告就写成了 35.65（真实 71.29），而所有下游
    汇总都只是把这些字段相加——没有任何一处会自己发现少加了一项。这个函数把那句
    "相加应该闭合"变成可执行的断言，不闭合就拒绝出报告。

    参数
    ----
    rows:
        账本事件行（`paper_trades.jsonl` 的 `PAPER_CLOSE` / `PAPER_REDUCE` 行）。
        传入 `PAPER_OPEN` 行会因缺 `entry_cost`/`net_pnl_full` 抛
        `MISSING_ENTRY_COST` / `COST_NOT_CLOSED`——这是刻意的：闸门只认平仓行。
        `event` 字段存在且不在 `COST_CLOSURE_EVENTS` 里时抛 `COST_NOT_CLOSED`。
    tol:
        残差绝对值上限（USDT）。

    返回
    ----
    ``{"n_rows", "n_positions", "gross", "entry_cost", "fee", "slippage",
    "cost_two_sided", "net", "residual", "max_abs_row_residual", "tol"}``
    其中 ``residual = gross - cost_two_sided - net``，``cost_two_sided`` 是三项之和。

    异常
    ----
    - `MissingEntryCost`（`code="MISSING_ENTRY_COST"`）：缺 `entry_cost` 字段或为 None；
    - `CostClosureError`（`code="COST_NOT_CLOSED"`）：残差超容差 / 缺其他字段 / 非数字 / 非平仓行。
    """
    gross_total = 0.0
    entry_total = 0.0
    fee_total = 0.0
    slippage_total = 0.0
    net_total = 0.0
    max_abs_row_residual = 0.0
    n_rows = 0
    positions: set[str] = set()

    for index, row in enumerate(rows):
        event = row.get("event")
        if event is not None and str(event) not in COST_CLOSURE_EVENTS:
            raise CostClosureError(
                f"{CostClosureError.code}: 第 {index} 行 event={event!r} 不是平仓/减仓行"
                f"（position_id={row.get('position_id')!r}）"
            )
        # entry_cost 单独判：缺失时绝不能落进下面的 `or 0` 路径。
        if "entry_cost" not in row or row["entry_cost"] is None:
            raise MissingEntryCost(
                f"{MissingEntryCost.code}: 第 {index} 行缺 entry_cost（position_id={row.get('position_id')!r}）。"
                "建仓成本不允许按 0 处理——上期成本 35.65 vs 71.29 就是这个口子。"
            )
        entry_cost = _require_number(row, "entry_cost", index=index)
        fee = _require_number(row, "fee", index=index)
        slippage = _require_number(row, "slippage", index=index)
        gross = _require_number(row, "gross_pnl", index=index)
        net = _require_number(row, "net_pnl_full", index=index)

        residual = gross - (entry_cost + fee + slippage) - net
        if abs(residual) > tol:
            raise CostClosureError(
                f"{CostClosureError.code}: 第 {index} 行残差 {residual:.10f} 超容差 {tol}"
                f"（position_id={row.get('position_id')!r} event={event!r} "
                f"gross={gross} entry_cost={entry_cost} fee={fee} slippage={slippage} net={net}）"
            )
        max_abs_row_residual = max(max_abs_row_residual, abs(residual))
        gross_total += gross
        entry_total += entry_cost
        fee_total += fee
        slippage_total += slippage
        net_total += net
        n_rows += 1
        pid = row.get("position_id")
        if pid is not None:
            positions.add(str(pid))

    cost_two_sided = entry_total + fee_total + slippage_total
    return {
        "n_rows": n_rows,
        "n_positions": len(positions),
        "gross": gross_total,
        "entry_cost": entry_total,
        "fee": fee_total,
        "slippage": slippage_total,
        "cost_two_sided": cost_two_sided,
        "net": net_total,
        "residual": gross_total - cost_two_sided - net_total,
        "max_abs_row_residual": max_abs_row_residual,
        "tol": tol,
    }


# ---------------------------------------------------------------- 对齐守卫


def assert_alignment(entry_time: int | None, kline_ts: int | None, tol: int = 0) -> None:
    """断言"账本入场时间"与"决策 K 线时间"同源同刻（默认要求完全相等）。

    为什么需要它：2026-11-14 的一次归因把 `decisions.timestamp`（周期收盘后 10 秒的
    **处理时刻**）当成了 K 线时间，整批样本因此偏移一根 15m K 线，算出 ρ=−0.332 的假象。
    正确键是 `decisions.kline.timestamp`（与 `paper_trades.entry_time` 差 0 秒）。

    **只在离线分析脚本里调用**。不要加到生产链路：生产那边的对齐本来就是对的，
    加断言只会让一次脏数据把正在跑的进程打挂。
    """
    if entry_time is None or kline_ts is None:
        raise ValueError(f"对齐校验需要两个时间戳，收到 entry_time={entry_time!r} kline_ts={kline_ts!r}")
    delta = int(kline_ts) - int(entry_time)
    if abs(delta) > tol:
        raise ValueError(
            f"时间未对齐：paper entry_time={int(entry_time)} 与 decisions kline.timestamp={int(kline_ts)} "
            f"相差 {delta} 秒（容差 {tol}）。常见原因：用了 decisions.timestamp（周期处理时刻，"
            f"通常比 K 线晚 10 秒）而不是 decisions.kline.timestamp。"
        )


# ---------------------------------------------------------------- F1 可运行入口

#: 12-05 窗口起点 = 2026-12-05 12:45:38 UTC（进程 process_start 实跑时刻）。
WINDOW_12_05_START_TS = 1796474738
#: 11-29 窗口起点 = 2026-11-29 07:26:44 UTC。
WINDOW_11_29_START_TS = 1795937204
#: 12-12 窗口起点 = 2026-12-12 11:03:22 UTC（process_start 实跑）。
#: 12-05 窗口必须以此为**上界**，否则随日志增长会把 12-12 之后的持仓吞进 12-05 窗口。
WINDOW_12_12_START_TS = 1797073402


def ledger_legs_from_logs(log_dirs: Sequence[str]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """读若干日志目录下的 `paper_trades.jsonl`，去重后只留平仓/减仓行。

    去重键沿用 `restart_attribution_*` 系列脚本的口径
    ``(position_id, event, recorded_at, fraction, reason)``：同一行会被日志轮转复制到
    多个目录，不去重会重复计成本。

    返回 ``(legs, stats)``；`stats` 里带读入行数/去重命中数/缺 position_id 的行数，
    用来判断"这份账本是否完整到可以做闭合校验"。
    """
    import json as _json
    import os as _os

    seen: set[tuple] = set()
    legs: list[dict[str, Any]] = []
    stats = {"files": 0, "rows": 0, "duplicates": 0, "missing_position_id": 0}
    for directory in log_dirs:
        path = _os.path.join(directory, "paper_trades.jsonl")
        if not _os.path.exists(path):
            continue
        stats["files"] += 1
        with open(path, encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = _json.loads(line)
                except Exception:
                    continue
                stats["rows"] += 1
                event = str(row.get("event") or "")
                key = (row.get("position_id"), event, row.get("recorded_at"), row.get("fraction"), row.get("reason"))
                if key in seen:
                    stats["duplicates"] += 1
                    continue
                seen.add(key)
                if not row.get("position_id"):
                    stats["missing_position_id"] += 1
                    continue
                if event in COST_CLOSURE_EVENTS:
                    legs.append(row)
    return legs, stats


def select_window_legs(
    legs: Iterable[Mapping[str, Any]],
    *,
    entry_start_ts: int,
    entry_end_ts: int | None = None,
    recorded_before_ts: int | None = None,
) -> list[Mapping[str, Any]]:
    """按**持仓 entry_time** 切窗口（不是按平仓时间，也不是按事件时间）。

    为什么按入场时间：一笔 12-04 开的仓可能在 12-05 平掉，按平仓时间切会让两个窗口
    互相偷单，成本归属也跟着错位。`restart_attribution_*` 系列一直用入场时间。

    **只保留已平仓持仓**（有 `PAPER_CLOSE` 行）：窗口末尾仍开着的仓位只有部分减仓行，
    把它们的 TP 收益算进来会让"窗口内已实现盈亏"多出一截（实测 12-05 窗口会多算
    +7.36 USDT / 1 笔），与归因报告的口径对不上。
    """
    materialized = list(legs)
    if recorded_before_ts is not None:
        # 封口时点之后写入的腿（例如窗口结束后才平仓的 PAPER_CLOSE）不属于该历史快照。
        materialized = [
            leg for leg in materialized
            if (leg.get("recorded_at") if leg.get("recorded_at") is not None else leg.get("timestamp") or 0)
            < recorded_before_ts
        ]
    entry_time_by_position: dict[str, int] = {}
    closed_positions: set[str] = set()
    for leg in materialized:
        pid = str(leg.get("position_id") or "")
        ts = leg.get("entry_time")
        if pid and ts is not None:
            entry_time_by_position.setdefault(pid, int(ts))
        if pid and str(leg.get("event") or "") == "PAPER_CLOSE":
            closed_positions.add(pid)
    picked = []
    for leg in materialized:
        pid = str(leg.get("position_id") or "")
        if pid not in closed_positions:
            continue
        entry_time = entry_time_by_position.get(pid)
        if entry_time is None:
            continue
        if entry_time < entry_start_ts:
            continue
        if entry_end_ts is not None and entry_time >= entry_end_ts:
            continue
        picked.append(leg)
    return picked


def cost_closure_windows(root: str = ".") -> dict[str, dict[str, Any]]:
    """对 11-29 与 12-05 两个窗口各跑一遍闭合闸门，返回每窗口的汇总。

    目录口径与 `scripts/analysis/restart_attribution_20261205.py` / `_20261212.py` 对齐：
    11-29 窗口取 `2026-11-28` 起的日志目录，12-05 窗口取 `2026-12-05` 起的目录；
    两个窗口用入场时间切成互不重叠的两段。
    """
    import glob as _glob
    import os as _os

    dirs = [
        d
        for d in sorted(_glob.glob(_os.path.join(root, "logs", "2026-11", "2026-11-*")))
        if _os.path.basename(d) >= "2026-11-28"
    ] + sorted(_glob.glob(_os.path.join(root, "logs", "2026-12", "2026-12-*")))
    legs, stats = ledger_legs_from_logs(dirs)
    windows = {
        "11-29": select_window_legs(
            legs, entry_start_ts=WINDOW_11_29_START_TS, entry_end_ts=WINDOW_12_05_START_TS,
            recorded_before_ts=WINDOW_12_05_START_TS,
        ),
        "12-05": select_window_legs(
            legs, entry_start_ts=WINDOW_12_05_START_TS, entry_end_ts=WINDOW_12_12_START_TS,
            recorded_before_ts=WINDOW_12_12_START_TS,
        ),
    }
    report: dict[str, dict[str, Any]] = {"_ledger": stats}
    for name, rows in windows.items():
        report[name] = assert_cost_closed(rows)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    """``python scripts/analysis/stat_tools.py --cost-closure``：打印两个窗口的残差。"""
    import argparse
    import json as _json

    parser = argparse.ArgumentParser(description="离线统计工具（当前只有 F1 成本闭合入口）")
    parser.add_argument(
        "--cost-closure",
        action="store_true",
        help="对 11-29 与 12-05 两个窗口各跑一遍 assert_cost_closed 并打印残差",
    )
    parser.add_argument("--root", default=".", help="仓库根目录（默认当前目录）")
    args = parser.parse_args(argv)
    if not args.cost_closure:
        parser.print_help()
        return 2
    report = cost_closure_windows(args.root)
    ledger = report.pop("_ledger")
    print(f"ledger: files={ledger['files']} rows={ledger['rows']} duplicates={ledger['duplicates']} "
          f"missing_position_id={ledger['missing_position_id']}")
    for name in ("11-29", "12-05"):
        row = report[name]
        print(
            f"[{name}] positions={row['n_positions']} legs={row['n_rows']} "
            f"gross={row['gross']:.4f} cost_two_sided={row['cost_two_sided']:.4f} "
            f"(entry_cost={row['entry_cost']:.4f} fee={row['fee']:.4f} slippage={row['slippage']:.4f}) "
            f"net={row['net']:.4f} residual={row['residual']:.10f} "
            f"max_abs_row_residual={row['max_abs_row_residual']:.3e}"
        )
    print(_json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
