"""每日关注的个人偏好：纯数据 + 校验。存取在 repositories（按 user_id 隔离）。"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

RISK_PROFILES = {
    "steady": "稳健",
    "balanced": "平衡",
    "growth": "进取",
}
PICK_COUNTS = (3, 5)
MAX_INDUSTRIES = 20
MAX_LOT_AMOUNT = Decimal("10000000")  # 一手金额上限的合理范围（元）


class InvalidPreferences(ValueError):
    """消息可直接展示给用户。"""


@dataclass(frozen=True)
class Preferences:
    risk_profile: str = "balanced"
    industries: tuple[str, ...] = field(default_factory=tuple)   # 空 = 不限行业
    exclude_st: bool = True
    exclude_loss: bool = True
    exclude_growth_boards: bool = False   # 创业板（300/301）与科创板（688/689），涨跌幅 20%
    max_lot_amount: Decimal | None = None  # 一手（100 股）金额上限，None = 不限
    pick_count: int = 3

    @property
    def risk_label(self) -> str:
        return RISK_PROFILES[self.risk_profile]


DEFAULT_PREFERENCES = Preferences()


def build_preferences(
    *,
    risk_profile: Any = "balanced",
    industries: Iterable[str] | None = None,
    exclude_st: Any = True,
    exclude_loss: Any = True,
    exclude_growth_boards: Any = False,
    max_lot_amount: Any = None,
    pick_count: Any = 3,
) -> Preferences:
    """校验并规范化。``max_lot_amount`` 传 0 / 空表示不限。"""
    profile = str(risk_profile or "").strip()
    if profile not in RISK_PROFILES:
        raise InvalidPreferences("请选择稳健、平衡或进取。")
    inds: list[str] = []
    for raw in industries or ():
        name = "".join(ch for ch in str(raw) if ch.isprintable()).strip()
        if name and name not in inds:
            if len(name) > 20:
                raise InvalidPreferences("行业名称太长。")
            inds.append(name)
    if len(inds) > MAX_INDUSTRIES:
        raise InvalidPreferences(f"关注方向最多选 {MAX_INDUSTRIES} 个。")
    lot: Decimal | None
    if max_lot_amount in (None, "", 0, "0"):
        lot = None
    else:
        try:
            lot = Decimal(str(max_lot_amount).strip().replace(",", ""))
        except (InvalidOperation, ValueError):
            raise InvalidPreferences("一手金额上限必须是数字。") from None
        if not lot.is_finite() or lot < 0:
            raise InvalidPreferences("一手金额上限不能是负数。")
        if lot == 0:
            lot = None
        elif lot > MAX_LOT_AMOUNT:
            raise InvalidPreferences("一手金额上限超出合理范围。")
    try:
        count = int(pick_count)
    except (TypeError, ValueError):
        raise InvalidPreferences("每天关注的数量只能选 3 或 5。") from None
    if count not in PICK_COUNTS:
        raise InvalidPreferences("每天关注的数量只能选 3 或 5。")
    return Preferences(
        risk_profile=profile,
        industries=tuple(inds),
        exclude_st=bool(exclude_st),
        exclude_loss=bool(exclude_loss),
        exclude_growth_boards=bool(exclude_growth_boards),
        max_lot_amount=lot,
        pick_count=count,
    )


def with_changes(p: Preferences, **changes: Any) -> Preferences:
    return replace(p, **changes)
