"""结算与统计：纯函数，结果只由输入决定（测试预期值手算）。

结算口径（2026-11-23 定）：
- **入场**：研究完成后第一个收盘价。分析日当天 15:00 前完成 → 当天收盘；否则 → 分析日之后第一个交易日收盘。
  （分析日之后完成的历史复盘，数据层已按分析日截断，同样从分析日之后第一个交易日算起。）
- **出场**：入场后第 N 个交易日的收盘（按这只股票自己的交易日数，停牌日不计）。
- **基准**：沪深 300 在入场日、出场日的收盘（当天没有就用之前最近一天）。超额 = 个股收益 − 基准收益。
统计直接用原项目 ``tradingagents.performance`` 的口径与 20 条样本门槛。
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass
from datetime import date, datetime

from family_app.market.session import BEIJING
from tradingagents.agents.utils.rating import RATINGS_5_TIER
from tradingagents.performance import MIN_MEANINGFUL_SAMPLE, DecisionRecord, GroupStats, _stats, rating_monotonicity

HORIZONS = (5, 20, 60)
DEFAULT_HORIZON = 20
CLOSE_CUTOFF = (15, 0)


@dataclass(frozen=True)
class Decision:
    report_id: int
    user_id: int
    code: str
    rating: str
    trade_date: date
    completed_at: datetime | None
    mode: str = "deep"


@dataclass(frozen=True)
class Outcome:
    horizon: int
    entry_date: date
    entry_price: float
    exit_date: date
    exit_price: float
    raw_return: float
    bench_return: float

    @property
    def alpha(self) -> float:
        return self.raw_return - self.bench_return


def entry_date(d: Decision, days: list[date]) -> date | None:
    """``days`` 为升序交易日。"""
    same_day = False
    if d.completed_at is not None:
        bj = d.completed_at.astimezone(BEIJING)
        same_day = bj.date() == d.trade_date and (bj.hour, bj.minute) < CLOSE_CUTOFF
    i = bisect.bisect_left(days, d.trade_date)
    if i < len(days) and days[i] == d.trade_date and not same_day:
        i += 1
    return days[i] if i < len(days) else None


def _on_or_before(series: dict[date, float], days: list[date], day: date) -> float | None:
    i = bisect.bisect_right(days, day) - 1
    return series[days[i]] if i >= 0 else None


def settle(d: Decision, closes: dict[date, float], bench: dict[date, float], horizon: int) -> Outcome | None:
    """持有期还没走完、或缺价格时返回 None（以后再结算，不当成 0）。"""
    days = sorted(closes)
    start = entry_date(d, days)
    if start is None:
        return None
    i = days.index(start)
    if i + horizon >= len(days):
        return None
    end = days[i + horizon]
    bdays = sorted(bench)
    b0, b1 = _on_or_before(bench, bdays, start), _on_or_before(bench, bdays, end)
    if b0 is None or b1 is None or (bdays and bdays[-1] < end):
        return None  # 基准还没更新到出场日
    p0, p1 = closes[start], closes[end]
    return Outcome(horizon, start, p0, end, p1, p1 / p0 - 1, b1 / b0 - 1)


# ---------------------------------------------------------------------------
# 统计
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Summary:
    count: int
    overall: GroupStats
    by_rating: dict[str, GroupStats]
    by_mode: dict[str, GroupStats]
    monotonic: bool | None

    @property
    def meaningful(self) -> bool:
        return self.overall.directional_count >= MIN_MEANINGFUL_SAMPLE


def summarize(rows: list[tuple[str, str, float, float]], horizon: int) -> Summary:
    """rows：(评级, 模式, 个股收益, 基准收益)。"""
    recs = [(mode, DecisionRecord(date="", ticker="", rating=rating, raw_return=float(raw),
                                  alpha_return=float(raw) - float(bench), holding_days=horizon))
            for rating, mode, raw, bench in rows]
    allr = [r for _, r in recs]
    by_rating = {k: _stats([r for r in allr if r.rating == k]) for k in RATINGS_5_TIER}
    by_mode = {m: _stats([r for mm, r in recs if mm == m]) for m in ("quick", "deep")}
    return Summary(count=len(allr), overall=_stats(allr), by_rating=by_rating, by_mode=by_mode,
                   monotonic=rating_monotonicity(by_rating))


def direction_hit(rating: str, alpha: float) -> bool | None:
    """看多（Buy/Overweight）跑赢基准、看空（Underweight/Sell）跑输基准才算对；Hold 无方向。"""
    sign = {"Buy": 1, "Overweight": 1, "Underweight": -1, "Sell": -1}.get(rating, 0)
    return None if sign == 0 else alpha * sign > 0
