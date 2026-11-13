"""资金流：东财出错 → 新浪；股东数据：通达信不可用 → 东财数据中心。全部离线（打桩）。

数据形状取自 2026-11-13 香港服务器上的真实返回。
"""

import json

import pytest
import requests

from tradingagents.dataflows import a_stock

TODAY = a_stock._market_today().isoformat()

SINA_ROWS = [  # 新浪：新的在前
    {"opendate": TODAY, "trade": "1434.52", "netamount": "741446243.01",
     "r0_net": "570462077.59", "r1_net": "167089706.53", "r2_net": "3937472.29", "r3_net": "-43013.40"},
    {"opendate": "2026-11-12", "trade": "1410.27", "netamount": "34227168.92",
     "r0_net": "112248665.57", "r1_net": "-68813908.25", "r2_net": "-9207588.40", "r3_net": "0.0000"},
]


class Resp:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass

    def json(self):
        return json.loads(self.text)


@pytest.fixture
def em_blocked(monkeypatch):
    def blocked(url, params=None, timeout=10, **kw):
        raise requests.exceptions.ConnectionError("Remote end closed connection without response")

    monkeypatch.setattr(a_stock, "_em_get", blocked)


def sina_ok(monkeypatch, rows=SINA_ROWS):
    seen = {}

    def fake_get(url, params=None, **kw):
        assert "MoneyFlow.ssl_qsfx_lscjfb" in url
        seen.update(params)
        return Resp(json.dumps(rows))

    monkeypatch.setattr(a_stock._requests, "get", fake_get)
    return seen


# ---------------------------------------------------------------- 资金流


@pytest.mark.unit
def test_em_blocked_falls_back_to_sina_with_caliber_warning(em_blocked, monkeypatch):
    seen = sina_ok(monkeypatch)
    out = a_stock.get_fund_flow("600519", TODAY)
    assert seen["daima"] == "sh600519"
    assert "新浪财经逐日资金流（东财不可用时的备用源）" in out
    assert "规则不同" in out and "来源 新浪" in out
    assert "东财实时分钟资金流暂时取不到" in out
    # 主力 = 特大单 + 大单；按日期从旧到新
    i12, i13 = out.index("2026-11-12 |"), out.index(f"{TODAY} |")
    assert i12 < i13
    assert f"{TODAY} | main=73755 | large=16709 | mid=394 | small=-4 | super=57046" in out
    assert not out.startswith("Error")


@pytest.mark.unit
def test_sina_history_respects_analysis_date(em_blocked, monkeypatch):
    sina_ok(monkeypatch)
    out = a_stock.get_fund_flow("600519", "2026-11-12")
    if a_stock._is_historical("2026-11-12"):
        assert f"{TODAY} |" not in out or TODAY == "2026-11-12"  # 分析日之后的行不能出现（未来函数）
        assert "2026-11-12 |" in out


@pytest.mark.unit
def test_both_sources_down_is_an_error(em_blocked, monkeypatch):
    def down(url, params=None, **kw):
        raise requests.exceptions.ReadTimeout("sina slow")

    monkeypatch.setattr(a_stock._requests, "get", down)
    out = a_stock.get_fund_flow("600519", TODAY)
    assert out.startswith("Error fetching fund flow for 600519") and "新浪备用源也不可用" in out


@pytest.mark.unit
def test_em_empty_history_does_not_switch_source(monkeypatch):
    """东财正常返回空数据不是故障：不切新浪（也不联网），照常走原来的说明。"""
    class R:
        def json(self):
            return {"data": {"klines": []}}

    monkeypatch.setattr(a_stock, "_em_get", lambda *a, **k: R())
    monkeypatch.setattr(a_stock._requests, "get", lambda *a, **k: pytest.fail("不该去请求新浪"))
    out = a_stock.get_fund_flow("600519", TODAY)
    assert "新浪" not in out


# ---------------------------------------------------------------- 股东数据

DC = {
    "RPT_HOLDERNUM_DET": [
        {"END_DATE": "2026-09-30 00:00:00", "HOLDER_NUM": 278364, "HOLDER_NUM_RATIO": -6.086, "AVG_HOLD_NUM": 4490.8},
        {"END_DATE": "2026-06-30 00:00:00", "HOLDER_NUM": 296404, "HOLDER_NUM_RATIO": 3.2, "AVG_HOLD_NUM": 4217.4},
    ],
    "RPT_F10_EH_FREEHOLDERS": [
        {"END_DATE": "2026-09-30 00:00:00", "HOLDER_RANK": 2, "HOLDER_NAME": "香港中央结算有限公司",
         "HOLD_NUM": 77000000, "FREE_HOLDNUM_RATIO": 6.16, "HOLD_NUM_CHANGE": "-120000"},
        {"END_DATE": "2026-09-30 00:00:00", "HOLDER_RANK": 1, "HOLDER_NAME": "中国贵州茅台酒厂(集团)有限责任公司",
         "HOLD_NUM": 681282935, "FREE_HOLDNUM_RATIO": 54.4991, "HOLD_NUM_CHANGE": "不变"},
        {"END_DATE": "2026-06-30 00:00:00", "HOLDER_RANK": 1, "HOLDER_NAME": "上一期的股东", "HOLD_NUM": 1},
    ],
    "RPT_SHARE_HOLDER_INCREASE": [
        {"NOTICE_DATE": "2025-12-30 00:00:00", "HOLDER_NAME": "中国贵州茅台酒厂(集团)有限责任公司", "DIRECTION": "增持",
         "CHANGE_NUM": 127.4234, "CHANGE_RATE": 0.1018, "START_DATE": "2025-09-01 00:00:00", "END_DATE": "2025-12-26 00:00:00"},
    ],
    "RPT_EXECUTIVE_HOLD_DETAILS": [],
}


def fake_dc(report_name, columns="ALL", filter_str="", page_size=50, sort_columns="", sort_types="-1"):
    assert "600519" in filter_str
    return DC[report_name]


@pytest.mark.unit
def test_shareholder_fallback_when_mootdx_disabled(monkeypatch):
    monkeypatch.setattr(a_stock, "_mootdx_disabled_reason", "测试环境")
    monkeypatch.setattr(a_stock, "_mootdx_client", None)
    monkeypatch.setattr(a_stock, "_eastmoney_datacenter", fake_dc)
    out = a_stock.get_insider_transactions("600519")
    assert "东财数据中心（通达信不可用时的备用源）" in out and "获取时最新披露" in out
    assert "2026-09-30: 278364 户，较上期 -6.09%" in out
    lines = out.splitlines()
    first = next(i for i, l in enumerate(lines) if "1. 中国贵州茅台酒厂" in l)
    second = next(i for i, l in enumerate(lines) if "2. 香港中央结算" in l)
    assert first < second and "上一期的股东" not in out  # 只列最新一期，按名次排序
    assert "增持 127.4234 万股" in out
    assert "没有董监高持股变动记录" in out


@pytest.mark.unit
def test_shareholder_fallback_all_empty_is_error(monkeypatch):
    monkeypatch.setattr(a_stock, "_mootdx_disabled_reason", "测试环境")
    monkeypatch.setattr(a_stock, "_mootdx_client", None)
    monkeypatch.setattr(a_stock, "_eastmoney_datacenter", lambda *a, **k: [])
    out = a_stock.get_insider_transactions("600519")
    assert out.startswith("Error retrieving insider/shareholder data") and "四项股东数据均为空" in out
