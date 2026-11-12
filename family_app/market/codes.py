"""A 股股票代码校验（家庭版口径）。

比原项目 ``a_stock._normalize_ticker`` 更严：后者放行任意 6 位数字（研究引擎
需要这样），而持仓录入只应接受**沪深股票**。可转债（11/12 开头）、基金 / ETF
（15/16/5 开头）、北交所在这里都会被拒绝，并给出中文原因。

北交所第一版暂不支持：原项目注释提到 920 号段在部分数据源上返回「僵尸报价」，
持仓计价宁可明确拒绝，也不显示一个可能错误的价格。
"""

from __future__ import annotations

import re

# 号段 → 交易所。只列股票号段。
_SH_PREFIXES = ("600", "601", "603", "605", "688", "689")
_SZ_PREFIXES = ("000", "001", "002", "003", "300", "301", "302")
_BJ_PREFIXES = ("920", "43", "83", "87")


class InvalidStockCode(ValueError):
    """用户输入的不是第一版支持的 A 股股票代码。消息可直接展示给用户。"""


def _strip_market(raw: str) -> str:
    s = raw.strip().upper()
    for suffix in (".SH", ".SZ", ".BJ", ".SS"):
        if s.endswith(suffix):
            return s[: -len(suffix)]
    for prefix in ("SH", "SZ", "BJ"):
        if s.startswith(prefix):
            return s[len(prefix):]
    return s


def normalize_stock_code(raw: str) -> str:
    """把 ``600519`` / ``sh600519`` / ``600519.SH`` 统一成 ``600519``。

    不是支持的沪深股票时抛 :class:`InvalidStockCode`。
    """
    if raw is None or not str(raw).strip():
        raise InvalidStockCode("请输入股票代码，例如 600519。")

    code = _strip_market(str(raw))
    # 只认 ASCII 数字：\d 会匹配全角「６」、阿拉伯-印度数字等，存进库后既取不到价格也躲过查重
    if not re.fullmatch(r"[0-9]{6}", code):
        if re.fullmatch(r"[0-9]{4,5}", code) or str(raw).strip().upper().endswith(".HK"):
            raise InvalidStockCode(f"「{raw}」看起来是港股代码，本平台只支持沪深 A 股。")
        if re.search(r"[A-Z]", code):
            raise InvalidStockCode(f"「{raw}」不是 A 股代码。A 股代码是 6 位数字，例如 600519。")
        raise InvalidStockCode(f"「{raw}」不是有效的股票代码。A 股代码是 6 位数字，例如 600519。")

    if code.startswith(_SH_PREFIXES) or code.startswith(_SZ_PREFIXES):
        return code
    if code.startswith(_BJ_PREFIXES):
        raise InvalidStockCode(f"「{code}」是北交所股票，第一版暂不支持北交所。")
    raise InvalidStockCode(
        f"「{code}」不是沪深股票代码。第一版只支持股票，不支持基金、ETF、可转债等品种。"
    )


def exchange_of(code: str) -> str:
    """返回 ``"sh"`` 或 ``"sz"``。输入必须是 :func:`normalize_stock_code` 的结果。"""
    code = normalize_stock_code(code)
    return "sh" if code.startswith(_SH_PREFIXES) else "sz"
