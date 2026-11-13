"""disable_mootdx：部署方显式停用通达信后，K 线改走新浪，且不再探测通达信。"""

import pandas as pd
import pytest

from tradingagents.dataflows import a_stock


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.setattr(a_stock, "_mootdx_disabled_reason", None)
    monkeypatch.setattr(a_stock, "_mootdx_client", None)
    monkeypatch.setattr(a_stock, "_mootdx_unavailable_until", 0.0)
    monkeypatch.setattr(a_stock, "_reachable_tdx_servers",
                        lambda *a, **k: pytest.fail("停用后不应再探测通达信服务器"))


@pytest.mark.unit
def test_disabled_reason_in_error_and_survives_reset():
    a_stock.disable_mootdx("测试环境")
    for _ in range(2):
        with pytest.raises(RuntimeError, match="已停用：测试环境"):
            a_stock._get_mootdx_client()
        a_stock.reset_mootdx_client()


@pytest.mark.unit
def test_blank_reason_still_disables():
    a_stock.disable_mootdx("  ")
    with pytest.raises(RuntimeError, match="已按配置停用"):
        a_stock._get_mootdx_client()


@pytest.mark.unit
def test_kline_falls_back_to_sina(monkeypatch):
    a_stock.disable_mootdx("测试环境")
    df = pd.DataFrame({"Date": pd.to_datetime(["2026-11-11", "2026-11-12"]), "Open": [1.0, 2.0],
                       "High": [1.0, 2.0], "Low": [1.0, 2.0], "Close": [1.0, 2.0], "Volume": [10, 20]})
    calls = []

    def fake_sina(code, start_date=None, end_date=None):
        calls.append(code)
        return df

    monkeypatch.setattr(a_stock, "_sina_kline_fallback", fake_sina)
    out = a_stock.get_stock_data("600519", "2026-11-01", "2026-11-12")
    assert calls and "sina" in out.lower()
