"""_em_get：复用连接被东财静默关闭时重试一次（香港服务器实测导致个股资金流整项缺失）。"""

import pytest
import requests

from tradingagents.dataflows import a_stock


class FakeSession:
    def __init__(self, failures):
        self.failures, self.calls = failures, 0

    def get(self, url, **kwargs):
        self.calls += 1
        if self.calls <= self.failures:
            raise requests.exceptions.ConnectionError("Remote end closed connection without response")
        return "ok"


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(a_stock, "_EM_MIN_INTERVAL", 0.0)
    monkeypatch.setattr(a_stock.time, "sleep", lambda s: None)


@pytest.mark.unit
def test_retries_once_after_stale_connection(monkeypatch):
    fake = FakeSession(failures=1)
    monkeypatch.setattr(a_stock, "_EM_SESSION", fake)
    assert a_stock._em_get("https://push2.eastmoney.com/x") == "ok"
    assert fake.calls == 2


@pytest.mark.unit
def test_second_failure_is_raised(monkeypatch):
    fake = FakeSession(failures=2)
    monkeypatch.setattr(a_stock, "_EM_SESSION", fake)
    with pytest.raises(requests.exceptions.ConnectionError):
        a_stock._em_get("https://push2.eastmoney.com/x")
    assert fake.calls == 2  # 只重试一次


@pytest.mark.unit
def test_timeout_is_not_retried(monkeypatch):
    class Slow(FakeSession):
        def get(self, url, **kwargs):
            self.calls += 1
            raise requests.exceptions.ReadTimeout("slow")

    fake = Slow(0)
    monkeypatch.setattr(a_stock, "_EM_SESSION", fake)
    with pytest.raises(requests.exceptions.ReadTimeout):
        a_stock._em_get("https://push2.eastmoney.com/x")
    assert fake.calls == 1  # 读超时不重试，免得把慢接口拖成两倍时间
