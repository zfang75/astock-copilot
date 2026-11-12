"""页面共用的小组件与文案。"""

from __future__ import annotations

import functools
import logging
from datetime import datetime
from typing import Callable

import streamlit as st

from family_app.market.codes import normalize_stock_code
from family_app.market.quotes import QuoteStatus
from family_app.market.session import BEIJING

logger = logging.getLogger(__name__)

SITE_DISCLAIMER = (
    "本平台仅供家庭内部研究与风险分析，不构成投资建议，不提供任何交易功能。"
    "AI 生成的内容可能有错误，重要信息请自行核实。"
)

STATUS_ICONS = {
    QuoteStatus.LIVE: "🟢",
    QuoteStatus.CLOSED: "🔵",
    QuoteStatus.STALE: "🟠",
    QuoteStatus.SUSPENDED: "⚪",
    QuoteStatus.UNAVAILABLE: "🔴",
}

# 评级的中文说法刻意不用「买入 / 卖出」，避免读起来像交易指令
RATING_CN = {
    "Buy": "积极",
    "Overweight": "偏积极",
    "Hold": "中性",
    "Underweight": "偏谨慎",
    "Sell": "谨慎",
}


def rating_text(rating: str | None) -> str:
    if not rating:
        return "无"
    return f"{RATING_CN.get(rating, rating)}（{rating}）"


def status_badge(status: QuoteStatus | str, label: str) -> str:
    try:
        status = QuoteStatus(status)
    except ValueError:
        return label
    return f"{STATUS_ICONS[status]} {label}"


def bj_time(dt: datetime | None, fmt: str = "%Y-%m-%d %H:%M") -> str:
    if dt is None:
        return "—"
    return dt.astimezone(BEIJING).strftime(fmt)


def footer() -> None:
    st.divider()
    st.caption(SITE_DISCLAIMER)


def resolve_stock_input(raw: str) -> str:
    """把「600519 / sh600519 / 贵州茅台」统一成 6 位代码。失败抛 ValueError（中文原因）。"""
    text = (raw or "").strip()
    if not text:
        raise ValueError("请输入股票代码或名称，例如 600519 或 贵州茅台。")
    if any("一" <= ch <= "鿿" for ch in text):
        text = _resolve_name(text)
    return normalize_stock_code(text)


def _resolve_name(name: str) -> str:
    """中文名 → 代码。先问腾讯（一秒内返回），查不到再走原项目的 resolve_ticker。

    原项目先拉通达信全市场名称表；通达信不可达的网络下要逐台探测十几台服务器，
    实测输入「贵州茅台」后约 158 秒才提交成功，家人会以为页面卡死。
    """
    from tradingagents.dataflows import a_stock

    clean = name.replace(" ", "").replace("　", "")
    try:
        candidates = a_stock._tencent_name_candidates(clean, RuntimeError("腾讯优先"))
    except ValueError:
        candidates = {}
    # 腾讯结果里确实有名字能对上才用它（与原项目同一套规则：精确优先、唯一模糊、多个则列出）；
    # 对不上（例如只按拼音命中）时交给原项目的完整名称表，不在这里武断地报「找不到」
    if any(clean in n for n in candidates):
        return a_stock._match_stock_name(name, clean, candidates)
    return a_stock.resolve_ticker(name)


def _is_streamlit_control_flow(exc: BaseException) -> bool:
    # st.stop() / st.rerun() / st.switch_page() 通过异常实现，必须放行
    return any(c.__name__ in ("StopException", "RerunException", "ScriptControlException")
               for c in type(exc).__mro__)


def safe_page(fn: Callable[[], None]) -> Callable[[], None]:
    """页面出错时只显示通俗中文，技术细节记到服务端日志。"""

    @functools.wraps(fn)
    def wrapper() -> None:
        try:
            fn()
        except Exception as exc:
            if _is_streamlit_control_flow(exc):
                raise
            logger.exception("页面 %s 出错", fn.__name__)
            st.error("页面出了点问题，请刷新后重试。如果一直出现，请联系家庭管理员。")
        footer()

    return wrapper
