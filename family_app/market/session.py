"""A 股交易时段（北京时间）。纯函数，不联网。

连续竞价：工作日 09:30–11:30、13:00–15:00。

⚠️ 第一版**没有节假日日历**：法定节假日的工作日会被当成交易日。后果只会
偏向保守——那天的行情时间停在上一个交易日，会被判成「可能已过期」并在界面
说明「如遇节假日休市属正常」，不会把旧价格说成实时。
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

BEIJING = timezone(timedelta(hours=8), name="Asia/Shanghai")

AM_OPEN, AM_CLOSE = time(9, 30), time(11, 30)
PM_OPEN, PM_CLOSE = time(13, 0), time(15, 0)


def to_beijing(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise ValueError("时间必须带时区")
    return dt.astimezone(BEIJING)


def beijing_now() -> datetime:
    return datetime.now(BEIJING)


def is_weekday(d: date) -> bool:
    return d.weekday() < 5


def in_continuous_session(now: datetime) -> bool:
    now = to_beijing(now)
    if not is_weekday(now.date()):
        return False
    t = now.time()
    return AM_OPEN <= t < AM_CLOSE or PM_OPEN <= t < PM_CLOSE


def _at(d: date, t: time) -> datetime:
    return datetime.combine(d, t, tzinfo=BEIJING)


def _previous_weekday(d: date) -> date:
    d -= timedelta(days=1)
    while not is_weekday(d):
        d -= timedelta(days=1)
    return d


def last_session_end(now: datetime) -> datetime:
    """``now`` 之前最近一次连续竞价结束的时刻（午间 11:30 或收盘 15:00）。

    在交易时段内调用时，返回的是上一个结束点（例如下午盘中返回当天 11:30）。
    """
    now = to_beijing(now)
    d, t = now.date(), now.time()
    if is_weekday(d):
        if t >= PM_CLOSE:
            return _at(d, PM_CLOSE)
        if t >= AM_CLOSE:
            return _at(d, AM_CLOSE)
    return _at(_previous_weekday(d), PM_CLOSE)


def last_completed_trading_day(now: datetime) -> date:
    """最近一个已经收盘的交易日（不含节假日判断）。"""
    now = to_beijing(now)
    if is_weekday(now.date()) and now.time() >= PM_CLOSE:
        return now.date()
    return _previous_weekday(now.date())


def describe_market_phase(now: datetime) -> str:
    now = to_beijing(now)
    if not is_weekday(now.date()):
        return "周末休市"
    t = now.time()
    if t < AM_OPEN:
        return "盘前"
    if t < AM_CLOSE:
        return "上午交易中"
    if t < PM_OPEN:
        return "午间休市"
    if t < PM_CLOSE:
        return "下午交易中"
    return "已收盘"
