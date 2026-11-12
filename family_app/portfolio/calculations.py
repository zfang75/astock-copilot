"""持仓估值：全部是确定性纯函数，不联网、不调用 LLM。

口径（界面上也要这样解释）：
- 持仓成本 = 股数 × 平均买入成本
- 当前市值 = 股数 × 当前价格
- 浮动盈亏（未实现盈亏）= 当前市值 − 持仓成本
- 浮动收益率 = 浮动盈亏 ÷ 持仓成本
- 仓位占比 = 单只市值 ÷ **有价格的持仓**的总市值

第一版不记录交易流水，因此：
- 不计算已实现盈亏；
- 不含佣金、印花税等交易费用；
- 如果用户填的是券商的「摊薄成本」（已把卖出盈亏摊进去），算出的浮动盈亏会混入
  已实现部分。录入页面应提示填写「持仓均价 / 买入均价」。

精度：内部全程 ``Decimal``，不提前四舍五入；只在显示时格式化（四舍五入到分 / 0.01%）。
取不到价格的持仓不参与市值、盈亏和仓位计算，也**不会被当成 0**，结果里会列出并告警。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable, Mapping

from family_app.market.quotes import Quote, QuoteStatus

COST_NOTE = "持仓成本按「股数 × 平均买入成本」计算，不含佣金、印花税等费用。"
REALIZED_NOTE = "第一版不记录交易流水，已实现盈亏暂不计算。"
DILUTED_COST_HINT = (
    "请填写券商显示的「持仓均价」或「买入均价」。如果填的是「摊薄成本」，"
    "算出的浮动盈亏会包含已经卖出部分的盈亏。"
)


@dataclass(frozen=True)
class PositionInput:
    code: str
    name: str
    shares: int
    avg_cost: Decimal


@dataclass(frozen=True)
class PositionValuation:
    code: str
    name: str
    shares: int
    avg_cost: Decimal
    cost_basis: Decimal
    price: Decimal | None
    market_value: Decimal | None
    unrealized_pnl: Decimal | None
    unrealized_pnl_pct: Decimal | None  # 小数，0.05 表示 5%
    weight: Decimal | None              # 小数，占有价格持仓总市值的比例
    price_status: QuoteStatus
    price_status_label: str
    price_is_realtime: bool
    quote_time: datetime | None
    price_source: str
    price_note: str

    @property
    def has_price(self) -> bool:
        return self.price is not None


@dataclass(frozen=True)
class PortfolioSummary:
    positions: tuple[PositionValuation, ...]
    total_cost_basis: Decimal            # 全部持仓的成本
    priced_cost_basis: Decimal           # 有价格的持仓的成本（盈亏的分母）
    total_market_value: Decimal | None   # 有价格的持仓的市值；一只都没有价格时为 None
    total_unrealized_pnl: Decimal | None
    total_unrealized_pnl_pct: Decimal | None
    unpriced_codes: tuple[str, ...]
    non_realtime_codes: tuple[str, ...]  # 有价格但不是实时的
    warnings: tuple[str, ...]

    @property
    def is_complete(self) -> bool:
        """每只持仓都有价格。"""
        return not self.unpriced_codes

    @property
    def all_realtime(self) -> bool:
        return self.is_complete and not self.non_realtime_codes and bool(self.positions)


def _validate(p: PositionInput) -> None:
    if isinstance(p.shares, bool) or not isinstance(p.shares, int) or p.shares <= 0:
        raise ValueError(f"{p.code} 的持有股数必须是正整数")
    if not isinstance(p.avg_cost, Decimal) or not p.avg_cost.is_finite() or p.avg_cost <= 0:
        raise ValueError(f"{p.code} 的平均成本必须是正的 Decimal")


def value_portfolio(
    positions: Iterable[PositionInput], quotes: Mapping[str, Quote]
) -> PortfolioSummary:
    """给一组持仓估值。``quotes`` 里缺的代码视为「暂无行情」。"""
    positions = list(positions)
    for p in positions:
        _validate(p)
    codes = [p.code for p in positions]
    if len(set(codes)) != len(codes):
        raise ValueError("同一只股票出现了多条持仓，应先合并")

    # 第一遍：成本、市值、盈亏
    rows = []
    for p in positions:
        q = quotes.get(p.code)
        price = q.price if q is not None and q.price is not None and q.price > 0 else None
        cost = p.avg_cost * p.shares
        mv = price * p.shares if price is not None else None
        pnl = mv - cost if mv is not None else None
        pnl_pct = pnl / cost if pnl is not None else None
        rows.append((p, q, cost, price, mv, pnl, pnl_pct))

    total_cost = sum((r[2] for r in rows), Decimal(0))
    priced = [r for r in rows if r[4] is not None]
    priced_cost = sum((r[2] for r in priced), Decimal(0))
    total_mv = sum((r[4] for r in priced), Decimal(0)) if priced else None
    total_pnl = total_mv - priced_cost if total_mv is not None else None
    total_pnl_pct = total_pnl / priced_cost if total_pnl is not None else None

    # 第二遍：仓位占比（分母只含有价格的持仓）
    valuations = []
    for p, q, cost, price, mv, pnl, pnl_pct in rows:
        weight = mv / total_mv if mv is not None and total_mv else None
        status = q.status if q is not None else QuoteStatus.UNAVAILABLE
        if price is None:
            status = QuoteStatus.UNAVAILABLE
        valuations.append(
            PositionValuation(
                code=p.code,
                name=(q.name if q is not None and q.name else p.name),
                shares=p.shares,
                avg_cost=p.avg_cost,
                cost_basis=cost,
                price=price,
                market_value=mv,
                unrealized_pnl=pnl,
                unrealized_pnl_pct=pnl_pct,
                weight=weight,
                price_status=status,
                price_status_label=(q.status_label if q is not None and price is not None else "暂无行情"),
                price_is_realtime=bool(q is not None and price is not None and q.is_realtime),
                quote_time=q.quote_time if q is not None and price is not None else None,
                price_source=q.source if q is not None and price is not None else "",
                price_note=(q.note if q is not None else "没有取到这只股票的行情。"),
            )
        )

    unpriced = tuple(v.code for v in valuations if not v.has_price)
    non_rt = tuple(v.code for v in valuations if v.has_price and not v.price_is_realtime)

    warnings = []
    if unpriced:
        warnings.append(
            f"{len(unpriced)} 只股票暂时没有价格（{'、'.join(unpriced)}），没有计入总市值和浮动盈亏，"
            "仓位占比也只按有价格的持仓计算。"
        )
    if non_rt:
        warnings.append(
            f"{len(non_rt)} 只股票的价格不是实时行情（{'、'.join(non_rt)}），请查看每只股票的行情时间。"
        )

    return PortfolioSummary(
        positions=tuple(valuations),
        total_cost_basis=total_cost,
        priced_cost_basis=priced_cost,
        total_market_value=total_mv,
        total_unrealized_pnl=total_pnl,
        total_unrealized_pnl_pct=total_pnl_pct,
        unpriced_codes=unpriced,
        non_realtime_codes=non_rt,
        warnings=tuple(warnings),
    )


# ---------------------------------------------------------------------------
# 显示格式（只在这里四舍五入）
# ---------------------------------------------------------------------------

_CENT = Decimal("0.01")


def round_money(d: Decimal) -> Decimal:
    return d.quantize(_CENT, rounding=ROUND_HALF_UP)


def round_pct(fraction: Decimal) -> Decimal:
    """0.123456 → 12.35（百分数，两位小数）。"""
    return (fraction * 100).quantize(_CENT, rounding=ROUND_HALF_UP)


def fmt_money(d: Decimal | None, *, signed: bool = False) -> str:
    if d is None:
        return "—"
    r = round_money(d)
    if r == 0:
        r = abs(r)  # 避免显示 -0.00
    s = f"{r:,.2f}"
    return f"+{s}" if signed and r > 0 else s


def fmt_pct(fraction: Decimal | None, *, signed: bool = False) -> str:
    if fraction is None:
        return "—"
    r = round_pct(fraction)
    if r == 0:
        r = abs(r)
    s = f"{r:.2f}%"
    return f"+{s}" if signed and r > 0 else s
