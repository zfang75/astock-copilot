"""HTTP 日 K：新浪失败重试一次 → 腾讯备用；腾讯成交量按板块换算成「股」。

数据形状取自 2026-11-13 的真实返回（价格逐日与新浪一致，成交量主板 / 创业板是手、科创板是股）。
"""

import json

import pytest
import requests

from tradingagents.dataflows import a_stock

SINA_600519 = [
    {"day": "2026-11-12", "open": "1395.130", "high": "1411.000", "low": "1388.110", "close": "1410.270", "volume": "3237294"},
    {"day": "2026-11-13", "open": "1404.000", "high": "1437.690", "low": "1394.000", "close": "1435.260", "volume": "4177984"},
]
TENCENT = {
    "sh600519": [["2026-11-12", "1395.130", "1410.270", "1411.000", "1388.110", "32373.000"],
                 ["2026-11-13", "1404.000", "1435.260", "1437.690", "1394.000", "41780.000"]],
    "sh688981": [["2026-11-13", "111.720", "110.500", "116.280", "108.700", "60681953.000"]],
    "sz300750": [["2026-11-13", "240.000", "237.700", "242.380", "236.660", "302995.000"]],
}


class Resp:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass

    def json(self):
        return json.loads(self.text)


class Router:
    """按 URL 区分新浪 / 腾讯；sina_plan 依次决定每次新浪请求的结果。"""

    def __init__(self, sina_plan, tencent_ok=True):
        self.sina_plan, self.tencent_ok = list(sina_plan), tencent_ok
        self.calls = []

    def __call__(self, url, params=None, **kw):
        if "sina" in url:
            self.calls.append("sina")
            step = self.sina_plan.pop(0)
            if isinstance(step, Exception):
                raise step
            return Resp(json.dumps(step))
        self.calls.append("tencent")
        if not self.tencent_ok:
            raise requests.exceptions.ConnectionError("tencent down")
        sym = params["param"].split(",")[0]
        return Resp(json.dumps({"code": 0, "data": {sym: {"day": TENCENT.get(sym, [])}}}))


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(a_stock.time, "sleep", lambda s: None)


def use(monkeypatch, router):
    monkeypatch.setattr(a_stock._requests, "get", router)
    return router


@pytest.mark.unit
def test_sina_first_try(monkeypatch):
    r = use(monkeypatch, Router([SINA_600519]))
    df = a_stock._sina_kline_fallback("600519")
    assert r.calls == ["sina"] and df.attrs["source"] == "sina" and df["Volume"].tolist() == [3237294, 4177984]


@pytest.mark.unit
def test_sina_retry_once(monkeypatch):
    r = use(monkeypatch, Router([requests.exceptions.ReadTimeout("slow"), SINA_600519]))
    df = a_stock._sina_kline_fallback("600519")
    assert r.calls == ["sina", "sina"] and df.attrs["source"] == "sina" and len(df) == 2


@pytest.mark.unit
def test_falls_back_to_tencent_and_matches_sina(monkeypatch):
    err = requests.exceptions.ConnectionError("reset")
    r = use(monkeypatch, Router([err, err]))
    df = a_stock._sina_kline_fallback("600519")
    assert r.calls == ["sina", "sina", "tencent"] and df.attrs["source"] == "tencent"
    # 与新浪同一天的数据逐项一致（成交量「手」×100 ≈ 新浪的「股」，差在四舍五入到手）
    assert df["Close"].tolist() == [1410.27, 1435.26]
    assert df["Open"].tolist() == [1395.13, 1404.0] and df["High"].tolist() == [1411.0, 1437.69]
    assert df["Volume"].tolist() == [3237300, 4178000]
    assert list(df.columns) == ["Date", "Open", "High", "Low", "Close", "Volume"]


@pytest.mark.unit
@pytest.mark.parametrize("code,volume", [("688981", 60681953), ("300750", 30299500), ("600519", 4178000)])
def test_tencent_volume_units_per_board(monkeypatch, code, volume):
    use(monkeypatch, Router([[], []]))  # 新浪返回空也算失败
    df = a_stock._sina_kline_fallback(code)
    assert df.attrs["source"] == "tencent" and df["Volume"].iloc[-1] == volume  # 科创板本来就是股，不能再 ×100


@pytest.mark.unit
def test_date_filter_and_all_sources_down(monkeypatch):
    err = requests.exceptions.ConnectionError("reset")
    use(monkeypatch, Router([err, err]))
    df = a_stock._sina_kline_fallback("600519", start_date="2026-11-13", end_date="2026-11-13")
    assert df["Date"].dt.strftime("%Y-%m-%d").tolist() == ["2026-11-13"] and df.attrs["source"] == "tencent"

    use(monkeypatch, Router([err, err], tencent_ok=False))
    with pytest.raises(requests.exceptions.ConnectionError):
        a_stock._sina_kline_fallback("600519")


@pytest.mark.unit
def test_get_stock_data_names_tencent_source(monkeypatch, tmp_path):
    from tradingagents.dataflows import config as dconfig

    monkeypatch.setattr(dconfig, "_config", {**(dconfig._config or {}), "data_cache_dir": str(tmp_path)})
    monkeypatch.setattr(a_stock, "_mootdx_disabled_reason", "测试")
    monkeypatch.setattr(a_stock, "_mootdx_client", None)
    err = requests.exceptions.ConnectionError("reset")
    use(monkeypatch, Router([err, err, err, err]))
    out = a_stock.get_stock_data("600519", "2026-11-12", "2026-11-13")
    assert "tencent HTTP (fallback)" in out and "1435.26" in out

    use(monkeypatch, Router([err] * 6, tencent_ok=False))
    out = a_stock.get_stock_data("600519", "2026-11-12", "2026-11-13")
    assert "mootdx、新浪和腾讯备用源均不可用" in out
