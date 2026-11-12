"""每个用户自己的风险阈值与压力情景参数。

默认值只是通用的起点，**不是投资建议**，也不适用于所有人：
年龄、收入稳定性、投资经验、这笔钱多久要用，都会影响一个人能承受多集中、
多大的亏损。页面上要让用户能改，并说明这一点。

全部用小数存（0.30 表示 30%），页面上按百分数显示和输入。
"""

from __future__ import annotations

from dataclasses import dataclass, fields, replace
from decimal import Decimal, InvalidOperation
from typing import Any

D = Decimal


@dataclass(frozen=True)
class RiskSettings:
    # 集中度是「上限」：超过才提醒，正好等于不提醒（设成 100% 即关闭这条提醒）
    max_single_weight: Decimal = D("0.30")      # 单只股票占组合市值
    max_industry_weight: Decimal = D("0.50")    # 单个行业占组合市值
    # 浮亏是「提醒线」：达到就提醒
    position_loss_alert: Decimal = D("0.15")    # 单只浮亏达到成本的这个比例
    portfolio_loss_alert: Decimal = D("0.10")   # 组合浮亏达到成本的这个比例
    # 压力情景（假设的下跌幅度）
    scenario_market_drop: Decimal = D("0.10")   # 全部持仓
    scenario_top_drop: Decimal = D("0.20")      # 最大持仓
    scenario_industry_drop: Decimal = D("0.15") # 单个行业


# 每项的合法范围（含端点）与中文名
LIMITS: dict[str, tuple[Decimal, Decimal, str]] = {
    "max_single_weight": (D("0.05"), D("1"), "单只股票仓位上限"),
    "max_industry_weight": (D("0.10"), D("1"), "单个行业仓位上限"),
    "position_loss_alert": (D("0.01"), D("0.90"), "单只股票浮亏提醒线"),
    "portfolio_loss_alert": (D("0.01"), D("0.90"), "组合浮亏提醒线"),
    "scenario_market_drop": (D("0.01"), D("0.90"), "情景：全部持仓下跌幅度"),
    "scenario_top_drop": (D("0.01"), D("0.90"), "情景：最大持仓下跌幅度"),
    "scenario_industry_drop": (D("0.01"), D("0.90"), "情景：单个行业下跌幅度"),
}

DEFAULTS = RiskSettings()


class InvalidRiskSettings(ValueError):
    """消息可直接展示给用户。"""


def _pct_text(fraction: Decimal) -> str:
    """0.05 → "5%"，0.125 → "12.5%"（去掉多余的 0）。"""
    return f"{format((fraction * 100).normalize(), 'f')}%"


def _to_fraction(value: Any, *, percent: bool) -> Decimal:
    if isinstance(value, bool) or value is None or value == "":
        raise InvalidOperation
    d = D(str(value).strip().rstrip("%"))
    if not d.is_finite():
        raise InvalidOperation
    return d / 100 if percent else d


def build_settings(*, percent: bool = False, base: RiskSettings = DEFAULTS, **values: Any) -> RiskSettings:
    """校验并构造设置。``percent=True`` 时输入按百分数理解（30 表示 30%）。

    只传要改的项，其余沿用 ``base``。
    """
    known = {f.name for f in fields(RiskSettings)}
    unknown = set(values) - known
    if unknown:
        raise InvalidRiskSettings(f"未知的设置项：{'、'.join(sorted(unknown))}")

    parsed: dict[str, Decimal] = {}
    for name, raw in values.items():
        lo, hi, label = LIMITS[name]
        try:
            v = _to_fraction(raw, percent=percent)
        except (InvalidOperation, ValueError):
            raise InvalidRiskSettings(f"「{label}」需要填写数字。") from None
        if not lo <= v <= hi:
            raise InvalidRiskSettings(
                f"「{label}」需要在 {_pct_text(lo)} 到 {_pct_text(hi)} 之间，收到 {_pct_text(v)}。"
            )
        parsed[name] = v
    return replace(base, **parsed)


def as_dict(s: RiskSettings) -> dict[str, Decimal]:
    return {f.name: getattr(s, f.name) for f in fields(RiskSettings)}
