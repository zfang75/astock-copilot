"""持仓计价用的行情：价格 + 行情时间 + 来源 + 状态，四样一起返回。

为什么不直接用原项目的 ``a_stock._tencent_quote``：它把价格转成 float，而且不解析
行情时间和成交量。持仓盈亏要用精确价格，界面还必须说明价格是不是实时的，所以
这里直接解析腾讯返回的原始字符串（同一个接口 qt.gtimg.cn）。新浪日 K 兜底则
复用原项目的 ``a_stock._sina_kline_fallback``。

状态口径见 :class:`QuoteStatus`。原则：**宁可说「可能已过期」，也不把旧价格说成实时**。
"""

from __future__ import annotations

import logging
import threading
import time as _time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Callable, Iterable

from family_app.market.codes import exchange_of, normalize_stock_code
from family_app.market.session import (
    AM_CLOSE,
    AM_OPEN,
    BEIJING,
    PM_CLOSE,
    beijing_now,
    in_continuous_session,
    is_weekday,
    last_completed_trading_day,
    last_session_end,
    to_beijing,
)

logger = logging.getLogger(__name__)

SOURCE_TENCENT = "腾讯财经"
SOURCE_SINA = "新浪财经日K"

LIVE_MAX_AGE = timedelta(minutes=5)
CLOSE_TOLERANCE = timedelta(minutes=10)
CLOCK_SKEW_TOLERANCE = timedelta(minutes=2)
TENCENT_BATCH = 50


class QuoteStatus(str, Enum):
    LIVE = "live"
    CLOSED = "closed"
    STALE = "stale"
    SUSPENDED = "suspended"
    UNAVAILABLE = "unavailable"


STATUS_LABELS = {
    QuoteStatus.LIVE: "实时",
    QuoteStatus.CLOSED: "最近收盘价",
    QuoteStatus.STALE: "可能已过期",
    QuoteStatus.SUSPENDED: "疑似停牌",
    QuoteStatus.UNAVAILABLE: "暂无行情",
}


@dataclass(frozen=True)
class Quote:
    code: str
    name: str
    price: Decimal | None
    prev_close: Decimal | None
    change_pct: Decimal | None
    quote_time: datetime | None  # 北京时间
    source: str
    status: QuoteStatus
    note: str  # 给用户看的中文说明
    fetched_at: datetime

    @property
    def is_realtime(self) -> bool:
        return self.status is QuoteStatus.LIVE

    @property
    def status_label(self) -> str:
        return STATUS_LABELS[self.status]

    @property
    def has_price(self) -> bool:
        return self.price is not None


# ---------------------------------------------------------------------------
# 腾讯原始数据解析（纯函数）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RawTencentQuote:
    code: str
    name: str
    price: Decimal | None
    prev_close: Decimal | None
    open: Decimal | None
    volume_lots: int | None
    change_pct: Decimal | None
    quote_time: datetime | None


def _dec(s: str) -> Decimal | None:
    s = (s or "").strip()
    if not s:
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def _int(s: str) -> int | None:
    s = (s or "").strip()
    return int(s) if s.isdigit() else None


def _parse_quote_time(s: str) -> datetime | None:
    s = (s or "").strip()
    try:
        return datetime.strptime(s, "%Y%m%d%H%M%S").replace(tzinfo=BEIJING)
    except ValueError:
        return None


def parse_tencent_response(text: str) -> dict[str, RawTencentQuote]:
    """解析 qt.gtimg.cn 的返回。查不到的代码不会出现在结果里（腾讯直接不返回）。

    字段（实测）：1 名称、2 代码、3 现价、4 昨收、5 今开、6 成交量（手）、
    30 行情时间 ``YYYYMMDDHHMMSS``（北京时间）、32 涨跌幅 %。
    """
    out: dict[str, RawTencentQuote] = {}
    for line in (text or "").split(";"):
        if "=" not in line or '"' not in line:
            continue
        key = line.split("=", 1)[0].strip()  # v_sh600519
        body = line.split('"')[1]
        vals = body.split("~")
        if len(vals) < 33:
            continue
        code = vals[2].strip()
        # 以 key 里的市场前缀为准，防止 sz000001（平安银行）与 sh000001（上证指数）混淆
        if not key.endswith(code):
            continue
        out[key[-8:]] = RawTencentQuote(
            code=code,
            name=vals[1].strip(),
            price=_dec(vals[3]),
            prev_close=_dec(vals[4]),
            open=_dec(vals[5]),
            volume_lots=_int(vals[6]),
            change_pct=_dec(vals[32]),
            quote_time=_parse_quote_time(vals[30]),
        )
    return out


# ---------------------------------------------------------------------------
# 状态判定（纯函数）
# ---------------------------------------------------------------------------


def _fmt(dt: datetime) -> str:
    return to_beijing(dt).strftime("%Y-%m-%d %H:%M:%S")


def classify_tencent(raw: RawTencentQuote, now: datetime) -> tuple[QuoteStatus, Decimal | None, str]:
    """返回 (状态, 用于计价的价格, 中文说明)。"""
    now = to_beijing(now)

    if raw.price is None or raw.price <= 0:
        if raw.prev_close is not None and raw.prev_close > 0:
            return (
                QuoteStatus.SUSPENDED,
                raw.prev_close,
                "没有有效成交价，疑似停牌，显示的是昨日收盘价。",
            )
        return QuoteStatus.UNAVAILABLE, None, "行情数据缺少价格。"

    qt = raw.quote_time
    if qt is None:
        return QuoteStatus.STALE, raw.price, "行情没有时间戳，无法确认是否为最新价格。"
    if qt > now + CLOCK_SKEW_TOLERANCE:
        return QuoteStatus.STALE, raw.price, f"行情时间 {_fmt(qt)} 晚于当前时间，时间可能不一致，请谨慎参考。"

    opened_today = is_weekday(now.date()) and qt.date() == now.date() and now.time() >= AM_OPEN
    if opened_today and raw.volume_lots == 0 and (raw.open is None or raw.open == 0):
        return (
            QuoteStatus.SUSPENDED,
            raw.price,
            f"今天开盘后没有任何成交，疑似停牌。价格为 {_fmt(qt)} 的报价。",
        )

    if in_continuous_session(now):
        age = now - qt
        if age <= LIVE_MAX_AGE:
            return QuoteStatus.LIVE, raw.price, f"行情时间 {_fmt(qt)}。"
        minutes = int(age.total_seconds() // 60)
        return (
            QuoteStatus.STALE,
            raw.price,
            f"交易时段内行情已 {minutes} 分钟没有更新（行情时间 {_fmt(qt)}），"
            "可能是休市、停牌或数据延迟。",
        )

    boundary = last_session_end(now)
    if qt >= boundary - CLOSE_TOLERANCE:
        what = "上午收盘价（午间休市）" if boundary.time() == AM_CLOSE else "收盘价"
        return QuoteStatus.CLOSED, raw.price, f"当前不在交易时段，显示 {_fmt(qt)} 的{what}。"
    return (
        QuoteStatus.STALE,
        raw.price,
        f"行情时间 {_fmt(qt)} 早于最近一个交易时段（{_fmt(boundary)}），"
        "可能已过期。如遇节假日休市属正常。",
    )


def classify_daily_bar(bar_date: date, now: datetime) -> tuple[QuoteStatus, str]:
    """新浪日 K 兜底价格的状态。永远不会是「实时」。"""
    now = to_beijing(now)
    last_done = last_completed_trading_day(now)
    if bar_date == last_done:
        return QuoteStatus.CLOSED, f"实时行情暂时无法获取，显示新浪日K {bar_date} 的收盘价。"
    if bar_date > last_done:
        return QuoteStatus.STALE, f"实时行情暂时无法获取，显示新浪日K {bar_date} 当天尚未收盘的价格，非实时。"
    return (
        QuoteStatus.STALE,
        f"实时行情暂时无法获取，最近可用的是 {bar_date} 的收盘价，可能已过期。",
    )


# ---------------------------------------------------------------------------
# 联网获取（可在测试里替换）
# ---------------------------------------------------------------------------


def fetch_tencent_text(codes: list[str]) -> str:
    import requests

    q = ",".join(f"{exchange_of(c)}{c}" for c in codes)
    r = requests.get(f"https://qt.gtimg.cn/q={q}", headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
    r.raise_for_status()
    return r.content.decode("gbk", errors="replace")


def fetch_sina_last_close(code: str) -> tuple[date, Decimal] | None:
    from tradingagents.dataflows.a_stock import _sina_kline_fallback

    df = _sina_kline_fallback(code)
    if df is None or df.empty:
        return None
    last = df.iloc[-1]
    # 新浪返回的是字符串，原项目转成了 float；float→str 能还原两位小数的报价
    close = Decimal(str(last["Close"]))
    if not close.is_finite() or close <= 0:
        return None
    return last["Date"].date(), close


# ---------------------------------------------------------------------------
# 服务
# ---------------------------------------------------------------------------


class QuoteService:
    """批量取价，带短时缓存。返回值包含每一个请求的代码（取不到的标 UNAVAILABLE）。"""

    def __init__(
        self,
        *,
        fetch_tencent: Callable[[list[str]], str] = fetch_tencent_text,
        fetch_daily_close: Callable[[str], tuple[date, Decimal] | None] = fetch_sina_last_close,
        clock: Callable[[], datetime] = beijing_now,
        ttl_seconds: float = 30.0,
        monotonic: Callable[[], float] = _time.monotonic,
    ):
        self._fetch_tencent = fetch_tencent
        self._fetch_daily_close = fetch_daily_close
        self._clock = clock
        self._ttl = ttl_seconds
        self._mono = monotonic
        self._cache: dict[str, tuple[float, Quote]] = {}
        self._lock = threading.Lock()

    def get_quote(self, code: str) -> Quote:
        return self.get_quotes([code])[normalize_stock_code(code)]

    def get_quotes(self, codes: Iterable[str]) -> dict[str, Quote]:
        now = to_beijing(self._clock())
        wanted: list[str] = []
        result: dict[str, Quote] = {}
        for c in codes:
            try:
                code = normalize_stock_code(c)
            except ValueError as e:
                result[str(c)] = self._unavailable(str(c), "", str(e), now)
                continue
            if code not in wanted:
                wanted.append(code)

        missing: list[str] = []
        with self._lock:
            for code in wanted:
                hit = self._cache.get(code)
                if hit and self._mono() - hit[0] < self._ttl:
                    result[code] = hit[1]
                else:
                    missing.append(code)

        fresh = self._fetch(missing, now)
        with self._lock:
            stamp = self._mono()
            for code, q in fresh.items():
                # 取不到的不缓存，下次刷新时重试
                if q.status is not QuoteStatus.UNAVAILABLE:
                    self._cache[code] = (stamp, q)
        result.update(fresh)
        return result

    # ------------------------------------------------------------------

    def _fetch(self, codes: list[str], now: datetime) -> dict[str, Quote]:
        out: dict[str, Quote] = {}
        raw: dict[str, RawTencentQuote] = {}
        for i in range(0, len(codes), TENCENT_BATCH):
            chunk = codes[i : i + TENCENT_BATCH]
            try:
                raw.update(parse_tencent_response(self._fetch_tencent(chunk)))
            except Exception as e:
                # 不记录具体代码：持仓属于个人隐私，不进日志
                logger.warning("腾讯行情请求失败（%d 只）：%s", len(chunk), type(e).__name__)

        for code in codes:
            r = raw.get(f"{exchange_of(code)}{code}")
            if r is not None:
                status, price, note = classify_tencent(r, now)
                if status is not QuoteStatus.UNAVAILABLE:
                    out[code] = Quote(
                        code=code,
                        name=r.name,
                        price=price,
                        prev_close=r.prev_close,
                        change_pct=r.change_pct,
                        quote_time=r.quote_time,
                        source=SOURCE_TENCENT,
                        status=status,
                        note=note,
                        fetched_at=now,
                    )
                    continue
            out[code] = self._fallback(code, r.name if r else "", now)
        return out

    def _fallback(self, code: str, name: str, now: datetime) -> Quote:
        try:
            bar = self._fetch_daily_close(code)
        except Exception as e:
            logger.warning("新浪日K兜底失败：%s", type(e).__name__)
            bar = None
        if bar is None:
            return self._unavailable(code, name, "腾讯和新浪的行情都暂时无法获取，请稍后刷新。", now)
        bar_date, close = bar
        status, note = classify_daily_bar(bar_date, now)
        return Quote(
            code=code,
            name=name,
            price=close,
            prev_close=None,
            change_pct=None,
            quote_time=datetime.combine(bar_date, PM_CLOSE, tzinfo=BEIJING),
            source=SOURCE_SINA,
            status=status,
            note=note,
            fetched_at=now,
        )

    @staticmethod
    def _unavailable(code: str, name: str, note: str, now: datetime) -> Quote:
        return Quote(
            code=code,
            name=name,
            price=None,
            prev_close=None,
            change_pct=None,
            quote_time=None,
            source="",
            status=QuoteStatus.UNAVAILABLE,
            note=note,
            fetched_at=now,
        )
