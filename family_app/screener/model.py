"""选股策略：数据结构、校验、序列化、执行（纯函数）。"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

from family_app.picks.scoring import PROFILE_WEIGHTS, board_of, percentiles
from family_app.picks.universe import Stock

# key: (名称, 单位, 页面输入值 × 换算 = Stock 里的值)
FACTORS: dict[str, tuple[str, str, float]] = {
    "pe_ttm": ("市盈率 TTM", "倍", 1.0),
    "pb": ("市净率", "倍", 1.0),
    "market_cap": ("总市值", "亿元", 1e8),
    "roe": ("ROE", "%", 1.0),
    "revenue_yoy": ("营收同比", "%", 1.0),
    "profit_yoy": ("净利同比", "%", 1.0),
    "price": ("股价", "元", 1.0),
    "change_pct": ("当日涨跌幅", "%", 1.0),
}
MAX_STRATEGIES = 20
MAX_NAME = 20
MAX_LIMIT = 200
DEFAULT_LIMIT = 50


class InvalidStrategy(ValueError):
    """消息可直接展示给用户。"""


@dataclass(frozen=True)
class Weight:
    factor: str
    direction: int     # +1 越大越好，-1 越小越好
    weight: float      # 1~100


@dataclass(frozen=True)
class Strategy:
    ranges: dict[str, tuple[float | None, float | None]] = field(default_factory=dict)  # 页面单位
    weights: tuple[Weight, ...] = ()
    industries: tuple[str, ...] = ()           # 只看这些行业；空 = 不限
    exclude_industries: tuple[str, ...] = ()
    exclude_st: bool = True
    exclude_growth_boards: bool = False
    exclude_held: bool = True
    one_per_industry: bool = False
    limit: int = DEFAULT_LIMIT

    def to_json(self) -> str:
        d = asdict(self)
        d["ranges"] = {k: list(v) for k, v in self.ranges.items()}
        return json.dumps(d, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> "Strategy":
        d = json.loads(text)
        return build_strategy(**d)


def _num(v: Any, what: str) -> float | None:
    if v is None or v == "":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise InvalidStrategy(f"{what}必须是数字。") from None
    if not math.isfinite(f):
        raise InvalidStrategy(f"{what}必须是有限的数字。")
    return f


def _names(raw: Iterable[str] | None) -> tuple[str, ...]:
    out: list[str] = []
    for x in raw or ():
        s = "".join(ch for ch in str(x) if ch.isprintable()).strip()[:20]
        if s and s not in out:
            out.append(s)
    return tuple(out[:50])


def build_strategy(*, ranges: dict | None = None, weights: Iterable | None = None, industries=None,
                   exclude_industries=None, exclude_st: Any = True, exclude_growth_boards: Any = False,
                   exclude_held: Any = True, one_per_industry: Any = False, limit: Any = DEFAULT_LIMIT) -> Strategy:
    rs: dict[str, tuple[float | None, float | None]] = {}
    for key, bounds in (ranges or {}).items():
        if key not in FACTORS:
            raise InvalidStrategy("未知的筛选条件。")
        lo, hi = (list(bounds) + [None, None])[:2]
        name = FACTORS[key][0]
        lo, hi = _num(lo, f"{name}下限"), _num(hi, f"{name}上限")
        if lo is not None and hi is not None and lo > hi:
            raise InvalidStrategy(f"{name}的下限不能大于上限。")
        if lo is not None or hi is not None:
            rs[key] = (lo, hi)
    ws: list[Weight] = []
    for w in weights or ():
        if isinstance(w, dict):
            factor, direction, weight = w.get("factor"), w.get("direction"), w.get("weight")
        else:
            factor, direction, weight = w.factor, w.direction, w.weight
        if factor not in FACTORS:
            raise InvalidStrategy("未知的打分因子。")
        if direction not in (1, -1):
            raise InvalidStrategy("打分方向只能是越大越好或越小越好。")
        wv = _num(weight, "权重")
        if wv is None or not 1 <= wv <= 100:
            raise InvalidStrategy("权重必须在 1～100 之间。")
        if any(x.factor == factor for x in ws):
            raise InvalidStrategy(f"{FACTORS[factor][0]}重复设置了权重。")
        ws.append(Weight(factor, direction, wv))
    try:
        n = int(limit)
    except (TypeError, ValueError):
        raise InvalidStrategy("结果数量必须是整数。") from None
    if not 1 <= n <= MAX_LIMIT:
        raise InvalidStrategy(f"结果数量在 1～{MAX_LIMIT} 之间。")
    return Strategy(ranges=rs, weights=tuple(ws), industries=_names(industries),
                    exclude_industries=_names(exclude_industries), exclude_st=bool(exclude_st),
                    exclude_growth_boards=bool(exclude_growth_boards), exclude_held=bool(exclude_held),
                    one_per_industry=bool(one_per_industry), limit=n)


def clean_name(raw: str) -> str:
    name = "".join(ch for ch in str(raw or "") if ch.isprintable()).strip()
    if not name:
        raise InvalidStrategy("请给策略起个名字。")
    if len(name) > MAX_NAME:
        raise InvalidStrategy(f"策略名称不超过 {MAX_NAME} 个字。")
    return name


def template(profile: str) -> Strategy:
    """从每日关注的稳健 / 平衡 / 进取权重起步（权重 ×100）。"""
    ws = [Weight(f, d, round(w * 100)) for f, d, w in PROFILE_WEIGHTS[profile]]
    rs = {"pe_ttm": (0.0, None)} if profile != "growth" else {"revenue_yoy": (0.0, None), "profit_yoy": (0.0, None)}
    return build_strategy(ranges=rs, weights=ws)


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Result:
    stock: Stock
    score: float | None          # 0~100；没有设权重时为 None（按市值排序）
    parts: dict[str, float]      # 各因子在候选中的百分位（0~1）


def _passes(s: Stock, st: Strategy, held: set[str]) -> bool:
    if s.price is None or s.price <= 0 or board_of(s.code) == "北交所":
        return False
    if st.exclude_held and s.code in held:
        return False
    if st.exclude_st and "ST" in s.name.upper():
        return False
    if st.exclude_growth_boards and board_of(s.code) in ("创业板", "科创板"):
        return False
    if st.industries and s.industry not in st.industries:
        return False
    if s.industry in st.exclude_industries:
        return False
    for key, (lo, hi) in st.ranges.items():
        v = getattr(s, key)
        if v is None:
            return False  # 设了条件但这一项没有数据：无法确认，不放进来
        scale = FACTORS[key][2]
        if lo is not None and v < lo * scale:
            return False
        if hi is not None and v > hi * scale:
            return False
    return True


def run(stocks: Iterable[Stock], st: Strategy, held: set[str] | None = None) -> tuple[int, list[Result]]:
    """返回（通过筛选的数量, 排好序并截取的结果）。"""
    pool = [s for s in stocks if _passes(s, st, held or set())]
    if not pool:
        return 0, []
    if st.weights:
        pcts = {w.factor: percentiles(pool, w.factor, w.direction) for w in st.weights}
        total = sum(w.weight for w in st.weights)
        scored = [(round(100 * sum(w.weight * pcts[w.factor][s.code] for w in st.weights) / total, 2), s)
                  for s in pool]
        scored.sort(key=lambda x: (-x[0], x[1].code))
    else:
        pcts = {}
        scored = [(None, s) for s in sorted(pool, key=lambda s: (-(s.market_cap or 0), s.code))]
    out: list[Result] = []
    used: set[str] = set()
    for score, s in scored:
        if st.one_per_industry and s.industry and s.industry in used:
            continue
        used.add(s.industry)
        out.append(Result(s, score, {f: pcts[f][s.code] for f in pcts}))
        if len(out) >= st.limit:
            break
    return len(pool), out
