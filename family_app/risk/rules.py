"""组合风险：集中度、浮亏、压力情景。纯函数，输入是估值结果和行业分类。

- 所有数字来自 portfolio.calculations 的确定性计算，不调用 LLM。
- 只覆盖**有价格**的持仓；缺价格、行业未知都在 ``data_notes`` 里说明。
- 压力情景是「假如……会怎样」的算术，不是预测，也不是单日涨跌。
- 文字只描述风险、解释含义，不给买卖指令。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Mapping

from family_app.market.industry import SOURCE as INDUSTRY_SOURCE
from family_app.market.industry import Industry
from family_app.portfolio.calculations import PortfolioSummary, fmt_money, fmt_pct
from family_app.risk.settings import DEFAULTS, RiskSettings

SCENARIO_DISCLAIMER = (
    "以下是假设情景的算术结果，不是对未来走势的预测，也不是单日涨跌"
    "（A 股单日有涨跌幅限制，情景描述的是一段时间内的累计变化）。"
)


class Level(str, Enum):
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class RiskFinding:
    kind: str           # single_stock / industry / position_loss / portfolio_loss
    level: Level
    title: str
    detail: str         # 通俗中文解释
    codes: tuple[str, ...]
    value: Decimal
    threshold: Decimal


@dataclass(frozen=True)
class IndustryExposure:
    industry: str       # 一级行业；「行业未知」单列
    market_value: Decimal
    weight: Decimal
    codes: tuple[str, ...]


@dataclass(frozen=True)
class Scenario:
    key: str
    title: str
    assumption: str
    drop: Decimal
    affected_codes: tuple[str, ...]
    affected_value: Decimal
    loss: Decimal                  # 正数，账面损失金额
    loss_pct_of_portfolio: Decimal
    value_after: Decimal
    pnl_after: Decimal             # 情景发生后的浮动盈亏（相对有价格持仓的成本）
    pnl_after_pct: Decimal


@dataclass(frozen=True)
class RiskReport:
    settings: RiskSettings
    findings: tuple[RiskFinding, ...]
    industries: tuple[IndustryExposure, ...]   # 已知行业，按市值从大到小
    unknown_industry: IndustryExposure | None
    scenarios: tuple[Scenario, ...]
    data_notes: tuple[str, ...]

    @property
    def warnings(self) -> tuple[RiskFinding, ...]:
        return tuple(f for f in self.findings if f.level is Level.WARNING)

    @property
    def is_empty(self) -> bool:
        return not self.scenarios and not self.industries and self.unknown_industry is None


def _label(code: str, name: str) -> str:
    return f"{name}（{code}）" if name else code


def assess(
    summary: PortfolioSummary,
    industries: Mapping[str, Industry | None],
    settings: RiskSettings = DEFAULTS,
) -> RiskReport:
    priced = [p for p in summary.positions if p.has_price]
    total_mv = summary.total_market_value
    names = {p.code: p.name for p in summary.positions}
    findings: list[RiskFinding] = []
    notes: list[str] = list(summary.warnings)

    if not priced or not total_mv:
        if summary.positions:
            notes.append("所有持仓都暂时没有价格，无法计算风险指标，请稍后刷新。")
        return RiskReport(settings, (), (), None, (), tuple(notes))

    # ---- 1. 单股集中度 ----
    for p in sorted(priced, key=lambda x: x.weight, reverse=True):
        if p.weight > settings.max_single_weight:
            only_one = len(priced) == 1
            findings.append(
                RiskFinding(
                    kind="single_stock",
                    level=Level.WARNING,
                    title=f"{_label(p.code, p.name)} 仓位 {fmt_pct(p.weight)}，超过你设定的上限 {fmt_pct(settings.max_single_weight)}",
                    detail=(
                        ("组合里只有这一只股票，" if only_one else "")
                        + f"它每涨跌 10%，整个组合就跟着涨跌约 {fmt_pct(p.weight / 10)}。"
                        "仓位越集中，单一公司的意外（业绩变脸、监管处罚、行业政策变化）"
                        "对你总资产的影响越大。"
                    ),
                    codes=(p.code,),
                    value=p.weight,
                    threshold=settings.max_single_weight,
                )
            )

    # ---- 2. 行业集中度 ----
    groups: dict[str, list] = defaultdict(list)
    unknown: list = []
    for p in priced:
        ind = industries.get(p.code)
        if ind is None or not ind.level1:
            unknown.append(p)
        else:
            groups[ind.level1].append(p)

    exposures = sorted(
        (
            IndustryExposure(
                industry=name,
                market_value=sum((p.market_value for p in ps), Decimal(0)),
                weight=sum((p.market_value for p in ps), Decimal(0)) / total_mv,
                codes=tuple(p.code for p in ps),
            )
            for name, ps in groups.items()
        ),
        key=lambda e: e.market_value,
        reverse=True,
    )
    unknown_exp = None
    if unknown:
        mv = sum((p.market_value for p in unknown), Decimal(0))
        unknown_exp = IndustryExposure("行业未知", mv, mv / total_mv, tuple(p.code for p in unknown))
        notes.append(
            f"{len(unknown)} 只股票（{'、'.join(unknown_exp.codes)}）暂时查不到行业分类，"
            f"占组合 {fmt_pct(unknown_exp.weight)}，没有计入任何行业。"
        )

    for e in exposures:
        if e.weight > settings.max_industry_weight:
            members = "、".join(_label(c, names.get(c, "")) for c in e.codes)
            findings.append(
                RiskFinding(
                    kind="industry",
                    level=Level.WARNING,
                    title=f"「{e.industry}」行业占 {fmt_pct(e.weight)}，超过你设定的上限 {fmt_pct(settings.max_industry_weight)}",
                    detail=(
                        f"这个行业里你持有：{members}。同一行业的股票常常一起涨、一起跌"
                        "——行业政策、需求周期或原材料价格变化时，分散在几只股票上也躲不开。"
                    ),
                    codes=e.codes,
                    value=e.weight,
                    threshold=settings.max_industry_weight,
                )
            )

    # ---- 3. 浮亏 ----
    for p in sorted(priced, key=lambda x: x.unrealized_pnl_pct):
        if p.unrealized_pnl_pct <= -settings.position_loss_alert:
            findings.append(
                RiskFinding(
                    kind="position_loss",
                    level=Level.WARNING,
                    title=f"{_label(p.code, p.name)} 浮亏 {fmt_pct(-p.unrealized_pnl_pct)}（{fmt_money(-p.unrealized_pnl)} 元）",
                    detail=(
                        f"已经达到你设定的 {fmt_pct(settings.position_loss_alert)} 提醒线。"
                        "浮亏本身不说明应该卖出，也不说明应该补仓。比较稳妥的做法是重新核对："
                        "当初买入的理由现在还成立吗？公司基本面有没有变化？"
                        "可以对这只股票重新做一次研究再决定。"
                    ),
                    codes=(p.code,),
                    value=p.unrealized_pnl_pct,
                    threshold=-settings.position_loss_alert,
                )
            )

    if summary.total_unrealized_pnl_pct is not None and (
        summary.total_unrealized_pnl_pct <= -settings.portfolio_loss_alert
    ):
        findings.append(
            RiskFinding(
                kind="portfolio_loss",
                level=Level.WARNING,
                title=f"组合整体浮亏 {fmt_pct(-summary.total_unrealized_pnl_pct)}（{fmt_money(-summary.total_unrealized_pnl)} 元）",
                detail=(
                    f"已经达到你设定的 {fmt_pct(settings.portfolio_loss_alert)} 提醒线。"
                    "可以先看看亏损主要来自哪几只股票、是不是集中在同一个行业。"
                ),
                codes=tuple(p.code for p in priced if p.unrealized_pnl < 0),
                value=summary.total_unrealized_pnl_pct,
                threshold=-settings.portfolio_loss_alert,
            )
        )

    # ---- 4. 压力情景 ----
    pnl = summary.total_unrealized_pnl
    cost = summary.priced_cost_basis

    def scenario(key, title, assumption, drop, members) -> Scenario:
        affected = sum((p.market_value for p in members), Decimal(0))
        loss = affected * drop
        pnl_after = pnl - loss
        return Scenario(
            key=key,
            title=title,
            assumption=assumption,
            drop=drop,
            affected_codes=tuple(p.code for p in members),
            affected_value=affected,
            loss=loss,
            loss_pct_of_portfolio=loss / total_mv,
            value_after=total_mv - loss,
            pnl_after=pnl_after,
            pnl_after_pct=pnl_after / cost,
        )

    scenarios = [
        scenario(
            "market",
            f"全部持仓下跌 {fmt_pct(settings.scenario_market_drop)}",
            "假设所有持仓同时下跌同样的幅度，类似大盘整体回调。",
            settings.scenario_market_drop,
            priced,
        )
    ]
    top = max(priced, key=lambda x: x.market_value)
    scenarios.append(
        scenario(
            "top",
            f"最大持仓 {_label(top.code, top.name)} 下跌 {fmt_pct(settings.scenario_top_drop)}",
            "假设只有仓位最大的这一只下跌，其它持仓不变，类似个股出现利空。",
            settings.scenario_top_drop,
            [top],
        )
    )
    for e in exposures:
        members = [p for p in priced if p.code in e.codes]
        scenarios.append(
            scenario(
                f"industry:{e.industry}",
                f"「{e.industry}」行业下跌 {fmt_pct(settings.scenario_industry_drop)}",
                "假设这个行业的持仓一起下跌，其它行业不变，类似行业政策或景气度变化。",
                settings.scenario_industry_drop,
                members,
            )
        )

    notes.append(f"行业分类来自{INDUSTRY_SOURCE}（一级行业）。")
    notes.append("仓位与情景都只按有价格的持仓计算，不含现金和其它资产。")

    return RiskReport(
        settings=settings,
        findings=tuple(findings),
        industries=tuple(exposures),
        unknown_industry=unknown_exp,
        scenarios=tuple(scenarios),
        data_notes=tuple(notes),
    )
