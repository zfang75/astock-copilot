"""图表数据。

- 日 K：腾讯前复权（``qfq``），与「AI 准确率」同源；列序 日期、开、收、高、低、量。
  成交量单位沿用原项目的结论（``a_stock._tencent_volume_multiplier``）：科创板是「股」、其余是「手」，这里统一换成「手」。
- 估值历史：东财数据中心 ``RPT_VALUEANALYSIS_DET`` 的 PE(TTM)、PB(MRQ)，近 5 年逐日（约 1200 条，每页 500）。
- 财务：复用大师视角的年报解析（``masters.data.parse_years``），只取四张表，不取公司简介和股东资料。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable

from family_app.masters import data as mdata
from family_app.track import prices

RANGES = {"3 个月": 92, "6 个月": 183, "1 年": 366, "2 年": 731}
DEFAULT_RANGE = "6 个月"
MA_WINDOWS = (20, 60)
VALUATION_YEARS = 5


@dataclass(frozen=True)
class Bar:
    day: date
    open: float
    close: float
    high: float
    low: float
    volume: float   # 手


def is_star(code: str) -> bool:
    return code.startswith(("688", "689"))


def parse_ohlc(payload: dict, code: str) -> list[Bar]:
    sym = prices.symbol(code)
    node = (payload.get("data") or {}).get(sym) or {}
    rows = node.get("qfqday") or node.get("day") or []
    div = 100.0 if is_star(code) else 1.0
    out = []
    for r in rows:
        try:
            d = date.fromisoformat(str(r[0])[:10])
            o, c, h, lo, v = (float(x) for x in r[1:6])
        except (IndexError, TypeError, ValueError):
            continue
        if min(o, c, h, lo) <= 0:
            continue
        out.append(Bar(d, o, c, h, lo, v / div))
    return sorted(out, key=lambda b: b.day)


def fetch_ohlc(code: str, days: int, *, today: date, get: Callable | None = None) -> list[Bar]:
    """多取 MA 最长窗口所需的天数，均线从图的第一天起就是完整的。"""
    if get is None:
        import requests

        get = requests.get
    start = today - timedelta(days=days + MA_WINDOWS[-1] * 2)
    resp = get(prices.URL, params={"param": f"{prices.symbol(code)},day,{start.isoformat()},{today.isoformat()},"
                                            f"{prices.MAX_BARS},qfq"},
               headers={"User-Agent": prices.UA}, timeout=15)
    resp.raise_for_status()
    return parse_ohlc(resp.json(), code)


def moving_average(values: list[float], window: int) -> list[float | None]:
    out: list[float | None] = []
    total = 0.0
    for i, v in enumerate(values):
        total += v
        if i >= window:
            total -= values[i - window]
        out.append(total / window if i >= window - 1 else None)
    return out


@dataclass(frozen=True)
class ValuationPoint:
    day: date
    pe: float | None
    pb: float | None


def parse_valuation(rows: list[dict]) -> list[ValuationPoint]:
    out = []
    for r in rows:
        try:
            d = date.fromisoformat(str(r.get("TRADE_DATE") or "")[:10])
        except ValueError:
            continue
        out.append(ValuationPoint(d, mdata._num(r.get("PE_TTM")), mdata._num(r.get("PB_MRQ"))))
    return sorted(out, key=lambda p: p.day)


def fetch_valuation(code: str, *, today: date, get: Callable | None = None) -> list[ValuationPoint]:
    if get is None:
        from tradingagents.dataflows import a_stock

        get = a_stock._em_get
    since = (today - timedelta(days=365 * VALUATION_YEARS)).isoformat()
    rows: list[dict] = []
    for page in range(1, 4):
        batch = mdata._query(get, mdata.DATACENTER_URL, {
            "reportName": "RPT_VALUEANALYSIS_DET", "columns": "TRADE_DATE,PE_TTM,PB_MRQ",
            "filter": f"(SECURITY_CODE=\"{code}\")(TRADE_DATE>='{since}')", "sortColumns": "TRADE_DATE",
            "sortTypes": -1, "pageSize": mdata.PE_PAGE, "pageNumber": page})
        rows.extend(batch)
        if len(batch) < mdata.PE_PAGE:
            break
    return parse_valuation(rows)


def percentile_lines(values: list[float], qs=(0.3, 0.5, 0.7)) -> dict[float, float]:
    """正值样本的分位数（最近秩法，和「大师视角」的估值分位口径一致：≤ 该值的比例）。"""
    vals = sorted(v for v in values if v is not None and v > 0)
    if not vals:
        return {}
    out = {}
    for q in qs:
        k = max(0, min(len(vals) - 1, math.ceil(q * len(vals)) - 1))
        out[q] = vals[k]
    return out


def position(values: list[float], current: float | None) -> float | None:
    vals = [v for v in values if v is not None and v > 0]
    if current is None or current <= 0 or not vals:
        return None
    return sum(v <= current for v in vals) / len(vals)


def fetch_years(code: str, *, now: datetime, get: Callable | None = None) -> tuple:
    """近 5 年年报（新 → 旧），四张表任一失败就当缺失，不影响其它。"""
    if get is None:
        from tradingagents.dataflows import a_stock

        get = a_stock._em_get
    years_in = ",".join(f"'{y}-12-31'" for y in range(now.year - 1, now.year - mdata.YEARS - 2, -1))

    def q(report: str, cols: str, date_col: str) -> list[dict]:
        try:
            return mdata._query(get, mdata.DATACENTER_URL, {
                "reportName": report, "columns": cols, "pageNumber": 1, "pageSize": 20,
                "filter": f'(SECURITY_CODE="{code}")({date_col} in ({years_in}))'})
        except mdata.PackError:
            return []

    return mdata.parse_years(
        q("RPT_LICO_FN_CPD", "SECURITY_CODE,REPORTDATE,WEIGHTAVG_ROE,XSMLL,YSTZ,SJLTZ,PARENT_NETPROFIT,TOTAL_OPERATE_INCOME",
          "REPORTDATE"),
        q("RPT_DMSK_FN_INCOME", "SECURITY_CODE,REPORT_DATE,PARENT_NETPROFIT,DEDUCT_PARENT_NETPROFIT", "REPORT_DATE"),
        q("RPT_DMSK_FN_CASHFLOW", "SECURITY_CODE,REPORT_DATE,NETCASH_OPERATE", "REPORT_DATE"),
        q("RPT_DMSK_FN_BALANCE", "SECURITY_CODE,REPORT_DATE,DEBT_ASSET_RATIO", "REPORT_DATE"),
    )


def peers(universe, code: str, limit: int = 10) -> tuple[str, list]:
    """同一东财行业板块里市值最大的若干家（含本股）。本股不在候选范围里时返回 ("", [])。"""
    if universe is None:
        return "", []
    me = next((s for s in universe.stocks if s.code == code), None)
    if me is None or not me.industry:
        return "", []
    group = sorted((s for s in universe.stocks if s.industry == me.industry),
                   key=lambda s: -(s.market_cap or 0))
    top = group[:limit]
    if me not in top:
        top = top[:limit - 1] + [me]
    return me.industry, top
