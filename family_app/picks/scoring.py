"""每日关注的规则筛选与打分：纯函数，结果只由输入决定（不联网、不调用模型）。

打分用「在候选中的排名百分位」，不用原始数值相加：PE、市值、增速量纲不同，
一两个极端值（例如基数很低导致净利同比 +3000%）也不会主导结果。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

from family_app.picks.preferences import Preferences
from family_app.picks.universe import Stock

# (指标, 方向, 权重)。方向 +1 越大越好，-1 越小越好
PROFILE_WEIGHTS: dict[str, tuple[tuple[str, int, float], ...]] = {
    "steady": (("pe_ttm", -1, 0.35), ("pb", -1, 0.15), ("market_cap", +1, 0.25), ("roe", +1, 0.25)),
    "balanced": (("roe", +1, 0.35), ("pe_ttm", -1, 0.25), ("profit_yoy", +1, 0.20), ("market_cap", +1, 0.20)),
    "growth": (("profit_yoy", +1, 0.35), ("revenue_yoy", +1, 0.30), ("roe", +1, 0.20), ("pe_ttm", -1, 0.15)),
}
PROFILE_RULES = {
    "steady": "低估值、规模大、盈利稳定",
    "balanced": "盈利能力强、估值合理、利润在增长",
    "growth": "营收和利润增长快、盈利能力较好",
}


@dataclass(frozen=True)
class Pick:
    stock: Stock
    score: float
    reasons: tuple[str, ...]


def board_of(code: str) -> str:
    if code.startswith(("688", "689")):
        return "科创板"
    if code.startswith(("300", "301")):
        return "创业板"
    if code.startswith(("8", "4", "92")):
        return "北交所"
    return "主板"


def _profile_ok(s: Stock, profile: str) -> bool:
    if profile == "steady":
        return s.profit_yoy is None or s.profit_yoy >= -10
    if profile == "balanced":
        return s.pe_ttm is not None and 0 < s.pe_ttm <= 60
    if profile == "growth":
        return (s.revenue_yoy or 0) > 0 and (s.profit_yoy or 0) > 0
    return True


def eligible(stocks: Iterable[Stock], prefs: Preferences, held_codes: set[str]) -> list[Stock]:
    out = []
    wanted = set(prefs.industries)
    for s in stocks:
        if s.code in held_codes or s.price is None or s.price <= 0:
            continue
        if board_of(s.code) == "北交所":  # 原项目的数据源不支持北交所
            continue
        if prefs.exclude_growth_boards and board_of(s.code) in ("创业板", "科创板"):
            continue
        if prefs.exclude_st and "ST" in s.name.upper():
            continue
        if prefs.exclude_loss and (s.pe_ttm is None or s.pe_ttm <= 0):
            continue
        if prefs.max_lot_amount is not None and s.price * 100 > float(prefs.max_lot_amount):
            continue
        if wanted and s.industry not in wanted:
            continue
        if not _profile_ok(s, prefs.risk_profile):
            continue
        out.append(s)
    return out


def percentiles(stocks: list[Stock], metric: str, direction: int) -> dict[str, float]:
    """每只股票该指标「好于候选中多少比例的公司」（0~1）。缺值记 0.5（不奖不罚）。

    PE 只在 >0 时参与排名：亏损股的负 PE 不是「便宜」。
    """
    vals = []
    for s in stocks:
        v = getattr(s, metric)
        if v is None or (metric in ("pe_ttm", "pb") and v <= 0):
            continue
        vals.append((v * direction, s.code))
    vals.sort()
    n = len(vals)
    out = {s.code: 0.5 for s in stocks}
    for i, (_, code) in enumerate(vals):
        out[code] = i / (n - 1) if n > 1 else 0.5
    return out


def _cap_text(v: float) -> str:
    return f"{v / 1e12:.2f} 万亿" if v >= 1e12 else f"{v / 1e8:.0f} 亿"


def _period(report_date: str | None) -> str:
    if not report_date:
        return ""
    y, md = report_date[:4], report_date[5:10]
    name = {"03-31": "一季报", "06-30": "半年报", "09-30": "三季报", "12-31": "年报"}.get(md, report_date)
    return f"{y} {name}"


def _reason(metric: str, s: Stock, pct: float) -> str | None:
    beat = round(pct * 100)
    period = _period(s.report_date)
    if metric == "pe_ttm" and s.pe_ttm and s.pe_ttm > 0:
        return f"市盈率 {s.pe_ttm:.1f} 倍，低于候选中 {beat}% 的公司"
    if metric == "pb" and s.pb and s.pb > 0:
        return f"市净率 {s.pb:.2f} 倍，低于候选中 {beat}% 的公司"
    if metric == "market_cap" and s.market_cap:
        return f"总市值 {_cap_text(s.market_cap)}，规模大于候选中 {beat}% 的公司"
    if metric == "roe" and s.roe is not None:
        return f"净资产收益率 {s.roe:.1f}%（{period}），高于候选中 {beat}% 的公司"
    if metric == "profit_yoy" and s.profit_yoy is not None:
        return f"净利润同比 {s.profit_yoy:+.1f}%（{period}）"
    if metric == "revenue_yoy" and s.revenue_yoy is not None:
        return f"营收同比 {s.revenue_yoy:+.1f}%（{period}）"
    return None


BIG_GROWTH_PCT = 300.0


def growth_note(p: "Pick") -> str | None:
    """理由里显示的营收或净利同比达到 300% 时的提示：这类数字多半来自上年同期基数很低。

    只看显示出来的那几项，免得提示一个页面上看不到的数字。
    """
    shown = []
    if any(r.startswith("净利润同比") for r in p.reasons):
        shown.append(p.stock.profit_yoy)
    if any(r.startswith("营收同比") for r in p.reasons):
        shown.append(p.stock.revenue_yoy)
    if any(v is not None and v >= BIG_GROWTH_PCT for v in shown):
        return "增幅特别大，多半是因为上年同期基数很低，不代表以后能保持这样的速度。"
    return None


def rank(
    stocks: Iterable[Stock],
    prefs: Preferences,
    held_codes: set[str] | None = None,
    *,
    blocked: Callable[[list[Stock]], set[str]] | None = None,
) -> list[Pick]:
    """筛选 → 打分 → 尽量每个行业 1 只（行业不够时按分数补）→ 取 prefs.pick_count 只。

    ``blocked``：给一批候选，返回其中应跳过的代码（例如所在一级行业已超过本人的仓位上限）。
    只对排在前面的少量候选调用，避免为 1500 只股票逐个查行业。
    """
    pool = eligible(stocks, prefs, held_codes or set())
    if not pool:
        return []
    weights = PROFILE_WEIGHTS[prefs.risk_profile]
    pcts = {m: percentiles(pool, m, d) for m, d, _ in weights}
    scored = []
    for s in pool:
        score = sum(w * pcts[m][s.code] for m, _, w in weights)
        scored.append((round(score, 6), s))
    scored.sort(key=lambda x: (-x[0], x[1].code))  # 同分按代码，结果稳定

    def make(score: float, s: Stock) -> Pick:
        # 理由：按「权重 × 百分位」贡献最大的两项
        contrib = sorted(weights, key=lambda x: -x[2] * pcts[x[0]][s.code])
        reasons = [r for m, _, _ in contrib if (r := _reason(m, s, pcts[m][s.code]))][:2]
        return Pick(stock=s, score=score, reasons=tuple(reasons))

    picks: list[Pick] = []
    used_industries: set[str] = set()
    same_industry: list[tuple[float, Stock]] = []  # 只因行业重复被跳过的，按分数顺序
    window = max(prefs.pick_count * 6, 20)
    start = 0
    while len(picks) < prefs.pick_count and start < len(scored):
        batch = scored[start:start + window]
        start += window
        skip = blocked([s for _, s in batch]) if blocked else set()
        for score, s in batch:
            if s.code in skip:
                continue
            if s.industry and s.industry in used_industries:
                same_industry.append((score, s))
                continue
            picks.append(make(score, s))
            if s.industry:
                used_industries.add(s.industry)
            if len(picks) >= prefs.pick_count:
                break
    # 行业不够分（例如只关注一两个行业）：剩下的名额按分数从已选行业里补
    for score, s in same_industry[:prefs.pick_count - len(picks)]:
        picks.append(make(score, s))
    return picks
