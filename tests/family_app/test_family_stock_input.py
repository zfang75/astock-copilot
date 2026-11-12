"""family_app.ui.components.resolve_stock_input：中文名先问腾讯，避免通达信探测卡住页面。"""

import pytest

from family_app.ui import components
from tradingagents.dataflows import a_stock


@pytest.fixture
def calls(monkeypatch):
    seen = {"tencent": [], "resolve": []}

    def tencent(clean, err):
        seen["tencent"].append(clean)
        return seen.get("tencent_result", {})

    def resolve(name):
        seen["resolve"].append(name)
        if isinstance(seen.get("resolve_result"), Exception):
            raise seen["resolve_result"]
        return seen.get("resolve_result", "600519")

    monkeypatch.setattr(a_stock, "_tencent_name_candidates", tencent)
    monkeypatch.setattr(a_stock, "resolve_ticker", resolve)
    return seen


@pytest.mark.parametrize("raw,code", [("600519", "600519"), ("sh600519", "600519"), (" 000001.SZ ", "000001")])
def test_codes_never_touch_network(calls, raw, code):
    assert components.resolve_stock_input(raw) == code
    assert calls["tencent"] == [] and calls["resolve"] == []


def test_name_resolved_by_tencent_without_slow_fallback(calls):
    calls["tencent_result"] = {"贵州茅台": "600519"}
    assert components.resolve_stock_input("贵州 茅台") == "600519"
    assert calls["tencent"] == ["贵州茅台"] and calls["resolve"] == []


def test_fuzzy_unique_and_ambiguous(calls):
    calls["tencent_result"] = {"贵州茅台": "600519"}
    assert components.resolve_stock_input("茅台") == "600519"
    calls["tencent_result"] = {"平安银行": "000001", "中国平安": "601318"}
    with pytest.raises(ValueError, match="匹配到多只股票"):
        components.resolve_stock_input("平安")
    assert calls["resolve"] == []


def test_falls_back_when_tencent_has_no_matching_name(calls):
    calls["tencent_result"] = {"某拼音命中": "600000"}
    calls["resolve_result"] = "601398"
    assert components.resolve_stock_input("工商银行") == "601398"
    assert calls["resolve"] == ["工商银行"]


def test_falls_back_when_tencent_fails(calls, monkeypatch):
    def down(clean, err):
        raise ValueError("腾讯备用搜索也失败")

    monkeypatch.setattr(a_stock, "_tencent_name_candidates", down)
    calls["resolve_result"] = "600519"
    assert components.resolve_stock_input("贵州茅台") == "600519"


def test_resolved_code_still_validated(calls):
    calls["tencent_result"] = {"某基金": "510300"}
    with pytest.raises(ValueError, match="不支持基金"):
        components.resolve_stock_input("某基金")


def test_empty_input():
    with pytest.raises(ValueError, match="请输入"):
        components.resolve_stock_input("  ")
