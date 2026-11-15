"""量化条目（🔢）：纯函数，只看资料包里的数字，结果只由输入决定。

阈值是我们定的量化口径（2026-11-15 与用户确认）：ROE 15%、负债率 50%、现金流 / 净利 80%、
毛利率 30%、估值看自身近 5 年的分位（≤30% 偏低、≥70% 偏高）。
"""

from __future__ import annotations

from dataclasses import dataclass

from family_app.masters.data import Pack, Year

ROE_LINE = 15.0
DEBT_OK, DEBT_HIGH = 50.0, 70.0
CASH_OK, CASH_LOW = 0.8, 0.5
GM_LINE = 30.0
GM_STABLE, GM_SHAKY = 10.0, 20.0
PE_LOW, PE_HIGH = 0.3, 0.7
MIN_YEARS = 3
MIN_PE_DAYS = 250
DEDUCT_LINE = 0.7  # 扣非净利不到净利润的七成：利润较依赖一次性收益


@dataclass(frozen=True)
class Verdict:
    status: str    # ok / partial / fail / unknown
    evidence: str


def _yi(v: float) -> str:
    return f"{v / 1e8:,.0f} 亿" if abs(v) >= 1e8 else f"{v / 1e4:,.0f} 万"


def _span(years: list[Year]) -> str:
    return f"{years[0].year}→{years[-1].year} 年报"


def _have(pack: Pack, attr: str) -> list[Year]:
    return [y for y in pack.years if getattr(y, attr) is not None]


def roe(pack: Pack) -> Verdict:
    ys = _have(pack, "roe")
    if len(ys) < MIN_YEARS:
        return Verdict("unknown", f"年报 ROE 数据不足 {MIN_YEARS} 年")
    vals = [y.roe for y in ys]
    text = f"近 {len(ys)} 年 ROE：{'、'.join(f'{v:.1f}%' for v in vals)}（{_span(ys)}）"
    above = sum(v >= ROE_LINE for v in vals)
    if above == len(vals):
        return Verdict("ok", text + f"，每年都在 {ROE_LINE:.0f}% 以上")
    count = f"{len(vals)} 年里有 {above} 年达到 {ROE_LINE:.0f}%"
    if above >= len(vals) - 1 or sum(vals) / len(vals) >= ROE_LINE:
        return Verdict("partial", text + f"，{count}" + ("" if above >= len(vals) - 1 else "（平均达标）"))
    return Verdict("fail", text + f"，{count}")


def debt(pack: Pack) -> Verdict:
    if pack.is_financial:
        return Verdict("unknown", "银行、保险、证券等金融企业靠负债经营，这条不适用")
    ys = _have(pack, "debt_ratio")
    if not ys:
        return Verdict("unknown", "没有取到资产负债率")
    v = ys[0].debt_ratio
    text = f"{ys[0].year} 年报资产负债率 {v:.1f}%"
    if v <= DEBT_OK:
        return Verdict("ok", text + f"，在 {DEBT_OK:.0f}% 以下")
    if v <= DEBT_HIGH:
        return Verdict("partial", text + f"，超过 {DEBT_OK:.0f}%")
    return Verdict("fail", text + f"，超过 {DEBT_HIGH:.0f}%，负债偏高")


def _cash_ratio(pack: Pack) -> tuple[list[Year], float, float] | None:
    ys = [y for y in pack.years if y.op_cash is not None and y.net_profit is not None]
    if len(ys) < MIN_YEARS:
        return None
    return ys, sum(y.op_cash for y in ys), sum(y.net_profit for y in ys)


def cash(pack: Pack) -> Verdict:
    if pack.is_financial:
        return Verdict("unknown", "金融企业的经营现金流含存款、保费等进出，和利润不可比，这条不适用")
    got = _cash_ratio(pack)
    if got is None:
        return Verdict("unknown", f"经营现金流或净利润数据不足 {MIN_YEARS} 年")
    ys, c, p = got
    if p <= 0:
        return Verdict("fail", f"近 {len(ys)} 年净利润合计为负（{_yi(p)}）")
    r = c / p
    text = f"近 {len(ys)} 年经营现金流合计 {_yi(c)}，是净利润合计（{_yi(p)}）的 {r:.0%}"
    if r >= CASH_OK:
        return Verdict("ok", text)
    if r >= CASH_LOW:
        return Verdict("partial", text + f"，低于 {CASH_OK:.0%}")
    return Verdict("fail", text + "，利润中现金占比偏低")


def _pe_position(pack: Pack) -> tuple[str, Verdict | None, float | None]:
    """(描述, 无法判断时的结论, 分位)。"""
    if pack.pe_now is None:
        return "", Verdict("unknown", "没有取到市盈率"), None
    if pack.pe_now <= 0:
        return "", Verdict("fail", "目前亏损，市盈率为负，谈不上安全边际"), None
    if len(pack.pe_history) < MIN_PE_DAYS:
        why = ("近 5 年多数时间亏损（市盈率为负）" if pack.pe_days >= MIN_PE_DAYS
               else "上市不足一年或估值记录不足")
        return "", Verdict("unknown", f"市盈率 {pack.pe_now:.1f} 倍；{why}，没法和自身历史比较"), None
    pct = sum(v <= pack.pe_now for v in pack.pe_history) / len(pack.pe_history)
    years = len(pack.pe_history) / 243
    span = "近 5 年" if years >= 4.5 else f"近 {years:.1f} 年"
    return f"处于自身{span}的 {pct:.0%} 分位（越低越便宜）", None, pct


def _pe_verdict(text: str, pct: float) -> Verdict:
    if pct <= PE_LOW:
        return Verdict("ok", text + "，估值偏低")
    if pct < PE_HIGH:
        return Verdict("partial", text + "，估值居中，谈不上便宜")
    return Verdict("fail", text + "，估值偏高")


def price_buffett(pack: Pack) -> Verdict:
    where, early, pct = _pe_position(pack)
    if early:
        return early
    return _pe_verdict(f"市盈率 {pack.pe_now:.1f} 倍（{pack.pe_date}），{where}", pct)


def price_duan(pack: Pack) -> Verdict:
    where, early, pct = _pe_position(pack)
    if early:
        return early
    return _pe_verdict(f"按当前利润大约 {pack.pe_now:.0f} 年赚回市值（市盈率 {pack.pe_now:.1f} 倍），{where}", pct)


def stable(pack: Pack) -> Verdict:
    ys = _have(pack, "net_profit")
    if len(ys) < MIN_YEARS:
        return Verdict("unknown", f"净利润数据不足 {MIN_YEARS} 年")
    losses = [y.year for y in ys if y.net_profit < 0]
    if losses:
        return Verdict("fail", f"{'、'.join(map(str, losses))} 年亏损")
    gms = [y.gross_margin for y in ys if y.gross_margin is not None]
    if pack.is_financial or len(gms) < MIN_YEARS:
        why = "金融企业没有毛利率" if pack.is_financial else "毛利率数据不全"
        return Verdict("ok", f"近 {len(ys)} 年都盈利（{why}，只看是否盈利）")
    spread = max(gms) - min(gms)
    text = f"近 {len(ys)} 年都盈利，毛利率 {min(gms):.1f}%～{max(gms):.1f}%，波动 {spread:.1f} 个百分点"
    if spread <= GM_STABLE:
        return Verdict("ok", text)
    if spread <= GM_SHAKY:
        return Verdict("partial", text + "，波动偏大")
    return Verdict("fail", text + "，波动很大")


def quality(pack: Pack) -> Verdict:
    rs = [y.roe for y in pack.years if y.roe is not None]
    if len(rs) < MIN_YEARS:
        return Verdict("unknown", f"ROE 数据不足 {MIN_YEARS} 年")
    avg_roe = sum(rs) / len(rs)
    gms = [y.gross_margin for y in pack.years if y.gross_margin is not None]
    if pack.is_financial or len(gms) < MIN_YEARS:
        text = f"近 {len(rs)} 年平均 ROE {avg_roe:.1f}%（{'金融企业没有毛利率' if pack.is_financial else '毛利率数据不全'}，只看 ROE）"
        if avg_roe >= ROE_LINE:
            return Verdict("ok", text)
        return Verdict("partial" if avg_roe >= 10 else "fail", text)
    avg_gm = sum(gms) / len(gms)
    text = f"近 {len(rs)} 年平均 ROE {avg_roe:.1f}%、平均毛利率 {avg_gm:.1f}%"
    hits = (avg_roe >= ROE_LINE) + (avg_gm >= GM_LINE)
    return Verdict({2: "ok", 1: "partial", 0: "fail"}[hits],
                   text + {2: "，两项都达标", 1: "，只有一项达标", 0: "，两项都没达标"}[hits])


def folly(pack: Pack) -> Verdict:
    ys = _have(pack, "net_profit")
    if len(ys) < MIN_YEARS:
        return Verdict("unknown", f"净利润数据不足 {MIN_YEARS} 年")
    losses = [y.year for y in ys if y.net_profit < 0]
    if losses:
        return Verdict("fail", f"{'、'.join(map(str, losses))} 年亏损")
    concerns = []
    reliant = [y.year for y in ys if y.deduct_profit is not None and y.net_profit > 0
               and y.deduct_profit < DEDUCT_LINE * y.net_profit]
    if len(reliant) >= 2:
        concerns.append(f"{'、'.join(map(str, reliant))} 年扣非净利不到净利润的七成，利润较依赖一次性收益")
    got = None if pack.is_financial else _cash_ratio(pack)
    if got is not None and got[2] > 0 and got[1] / got[2] < CASH_LOW:
        concerns.append(f"经营现金流只有净利润的 {got[1] / got[2]:.0%}")
    if concerns:
        return Verdict("partial", f"近 {len(ys)} 年都盈利，但 " + "；".join(concerns))
    has_deduct = any(y.deduct_profit is not None for y in ys)
    return Verdict("ok", f"近 {len(ys)} 年都盈利" + ("，扣非净利与净利润接近" if has_deduct else "")
                   + ("" if pack.is_financial or got is None else "，现金流与利润基本匹配"))


RULES = {
    ("buffett", "roe"): roe,
    ("buffett", "debt"): debt,
    ("buffett", "cash"): cash,
    ("buffett", "price"): price_buffett,
    ("duan", "stable"): stable,
    ("duan", "price"): price_duan,
    ("munger", "quality"): quality,
    ("munger", "folly"): folly,
}


def evaluate(pack: Pack) -> dict[tuple[str, str], Verdict]:
    return {key: fn(pack) for key, fn in RULES.items()}
