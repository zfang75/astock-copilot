"""family_app.market.codes：持仓录入的股票代码口径。"""

import pytest

from family_app.market.codes import InvalidStockCode, exchange_of, normalize_stock_code


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("600519", "600519"),
        (" 600519 ", "600519"),
        ("sh600519", "600519"),
        ("SH600519", "600519"),
        ("600519.SH", "600519"),
        ("600519.ss", "600519"),
        ("000001.SZ", "000001"),
        ("sz300750", "300750"),
        ("688981", "688981"),
        ("301269", "301269"),
        ("003816", "003816"),
    ],
)
def test_accepts_shanghai_and_shenzhen_stocks(raw, expected):
    assert normalize_stock_code(raw) == expected


@pytest.mark.parametrize(
    "raw,reason",
    [
        ("", "请输入"),
        ("   ", "请输入"),
        (None, "请输入"),
        ("00700", "港股"),
        ("0700.HK", "港股"),
        ("AAPL", "不是 A 股代码"),
        ("60051", "港股"),          # 5 位
        ("6005190", "不是有效"),     # 7 位
        ("920001", "北交所"),
        ("830799", "北交所"),
        ("430047", "北交所"),
        ("510300", "不支持基金"),    # ETF
        ("159915", "不支持基金"),    # 深市 ETF
        ("113050", "不支持基金"),    # 可转债
        ("123456", "不支持基金"),    # 可转债号段
        ("../etc", "不是"),
    ],
)
def test_rejects_with_chinese_reason(raw, reason):
    with pytest.raises(InvalidStockCode, match=reason):
        normalize_stock_code(raw)


def test_invalid_code_is_a_value_error():
    # 调用方可以统一 except ValueError
    assert issubclass(InvalidStockCode, ValueError)


@pytest.mark.parametrize("code,ex", [("600519", "sh"), ("688981", "sh"), ("000001", "sz"), ("300750", "sz")])
def test_exchange_of(code, ex):
    assert exchange_of(code) == ex
