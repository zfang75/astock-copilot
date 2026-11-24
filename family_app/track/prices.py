"""结算用的日线收盘价：腾讯前复权日 K + 沪深 300 指数。

⚠️ 必须用复权价：原项目的新浪 / 腾讯日 K 是**不复权**的，持有期里遇到分红送转，收益会被算错
（10 送 10 看起来就是跌了一半）。2026-11-23 实测腾讯 ``qfq`` 参数返回 ``qfqday``，600519 在
2026-06-26 除息前后的前复权价连续；指数不复权，返回 ``day``。前复权会随以后的分红整体下移，
但两天之间的涨跌幅不变，所以结算结果不受影响。
"""

from __future__ import annotations

from datetime import date
from typing import Callable

URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
BENCHMARK = "sh000300"
BENCHMARK_NAME = "沪深 300"
MAX_BARS = 640
UA = "Mozilla/5.0"


def symbol(code: str) -> str:
    return ("sh" if code.startswith("6") else "sz") + code


def parse_bars(payload: dict, sym: str) -> dict[date, float]:
    node = (payload.get("data") or {}).get(sym) or {}
    bars = node.get("qfqday") or node.get("day") or []
    out: dict[date, float] = {}
    for b in bars:
        try:
            d, close = date.fromisoformat(str(b[0])[:10]), float(b[2])  # 腾讯列序：日期、开、收、高、低、量
        except (IndexError, TypeError, ValueError):
            continue
        if close > 0:
            out[d] = close
    return out


def fetch_closes(sym: str, start: date, end: date, *, adjusted: bool = True,
                 get: Callable | None = None) -> dict[date, float]:
    if get is None:
        import requests

        get = requests.get
    fq = "qfq" if adjusted else ""
    resp = get(URL, params={"param": f"{sym},day,{start.isoformat()},{end.isoformat()},{MAX_BARS},{fq}"},
               headers={"User-Agent": UA}, timeout=15)
    resp.raise_for_status()
    return parse_bars(resp.json(), sym)
