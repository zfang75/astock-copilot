"""行业分类：东方财富行业分类（EM2016），用于行业集中度。

为什么只用这一个来源：
- 原项目的百度接口（申万分类）对 Python requests 有风控，实测连续返回 403。
- 不同分类体系的行业名称对不上（东财「电气设备」≈ 申万「电力设备」），混用会把同一
  行业拆成两个，行业集中度就算错了。拿不到就标「行业未知」，不换来源去凑。

接口：datacenter.eastmoney.com 的 F10 公司资料 ``RPT_F10_BASIC_ORGINFO``，一次可查
多只股票。请求走原项目的东财节流入口 ``a_stock._em_get``（CLAUDE.md 要求所有东财
请求都经过它）。
"""

from __future__ import annotations

import logging
import threading
import time as _time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Iterable

from family_app.market.codes import normalize_stock_code
from family_app.market.session import beijing_now

logger = logging.getLogger(__name__)

SOURCE = "东方财富行业分类"
_URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
_BATCH = 50
_EMPTY_RESULT_CODE = 9201  # 「返回数据为空」：查不到，不是接口故障

CACHE_TTL_SECONDS = 24 * 3600
FAILURE_RETRY_SECONDS = 300


@dataclass(frozen=True)
class Industry:
    code: str
    level1: str
    level2: str
    level3: str
    source: str
    fetched_at: datetime

    @property
    def label(self) -> str:
        return "-".join(x for x in (self.level1, self.level2, self.level3) if x)


class IndustryFetchError(RuntimeError):
    pass


def parse_em2016(value: str) -> tuple[str, str, str] | None:
    """``食品饮料-饮料-白酒`` → ``("食品饮料", "饮料", "白酒")``。空值返回 None。"""
    parts = [p.strip() for p in (value or "").split("-") if p.strip()]
    if not parts:
        return None
    parts += [""] * (3 - len(parts))
    return parts[0], parts[1], parts[2]


def parse_em_response(payload: dict) -> dict[str, str]:
    """返回 {代码: EM2016 原始字符串}。查不到返回空字典；其它失败抛错。"""
    if not payload.get("success"):
        if payload.get("code") == _EMPTY_RESULT_CODE:
            return {}
        raise IndustryFetchError(f"东财接口返回失败：{payload.get('code')} {payload.get('message')}")
    rows = (payload.get("result") or {}).get("data") or []
    out: dict[str, str] = {}
    for row in rows:
        code = str(row.get("SECURITY_CODE", "")).strip()
        em = str(row.get("EM2016") or "").strip()
        if code and em:
            out[code] = em
    return out


def fetch_em_industry(codes: list[str]) -> dict[str, str]:
    from tradingagents.dataflows.a_stock import _em_get

    quoted = ",".join(f'"{c}"' for c in codes)  # 代码已校验为 6 位数字，不存在注入
    r = _em_get(
        _URL,
        params={
            "reportName": "RPT_F10_BASIC_ORGINFO",
            "columns": "SECURITY_CODE,EM2016",
            "filter": f"(SECURITY_CODE in ({quoted}))",
            "pageNumber": 1,
            "pageSize": _BATCH,
        },
        timeout=10,
    )
    r.raise_for_status()
    return parse_em_response(r.json())


class IndustryService:
    """批量查行业，成功结果缓存一天；失败 5 分钟内不重试，避免反复请求东财。"""

    def __init__(
        self,
        *,
        fetch: Callable[[list[str]], dict[str, str]] = fetch_em_industry,
        clock: Callable[[], datetime] = beijing_now,
        monotonic: Callable[[], float] = _time.monotonic,
    ):
        self._fetch = fetch
        self._clock = clock
        self._mono = monotonic
        self._cache: dict[str, tuple[float, Industry | None]] = {}
        self._failed_at: float | None = None
        self._lock = threading.Lock()

    def get_industries(self, codes: Iterable[str]) -> dict[str, Industry | None]:
        """返回每个代码的行业；``None`` 表示行业未知（查不到或暂时取不到）。"""
        norm = []
        for c in codes:
            code = normalize_stock_code(c)
            if code not in norm:
                norm.append(code)

        result: dict[str, Industry | None] = {}
        missing: list[str] = []
        with self._lock:
            now_m = self._mono()
            for code in norm:
                hit = self._cache.get(code)
                if hit and now_m - hit[0] < CACHE_TTL_SECONDS:
                    result[code] = hit[1]
                else:
                    missing.append(code)
            recently_failed = self._failed_at is not None and now_m - self._failed_at < FAILURE_RETRY_SECONDS

        if missing and not recently_failed:
            fetched: dict[str, str] = {}
            ok = True
            for i in range(0, len(missing), _BATCH):
                try:
                    fetched.update(self._fetch(missing[i : i + _BATCH]))
                except Exception as e:
                    ok = False
                    logger.warning("行业分类获取失败：%s", type(e).__name__)
            now = self._clock()
            with self._lock:
                stamp = self._mono()
                self._failed_at = None if ok else stamp
                for code in missing:
                    parsed = parse_em2016(fetched.get(code, ""))
                    ind = (
                        Industry(code, *parsed, source=SOURCE, fetched_at=now) if parsed else None
                    )
                    # 接口正常但确实没有这只股票的行业，也缓存（不会凭空出现）；
                    # 接口失败时不缓存未知，恢复后能立即补上
                    if ind is not None or ok:
                        self._cache[code] = (stamp, ind)
                    result[code] = ind
        for code in missing:
            result.setdefault(code, None)
        return result
