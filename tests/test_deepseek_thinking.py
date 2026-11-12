"""DeepSeek 思考模式按档开关（deepseek_quick_thinking / deepseek_deep_thinking）。

默认 None = 不往请求里加任何字段，完全维持原行为。设了才把
``extra_body={"thinking": {"type": ...}}`` 交给对应那一档的客户端，且只对 deepseek 生效。
"""

from unittest.mock import Mock, patch

import pytest

from tradingagents.dataflows import config as _dataflows_config
from tradingagents.default_config import DEFAULT_CONFIG
from tradingagents.graph import trading_graph as tg
from tradingagents.llm_clients.openai_client import OpenAIClient


@pytest.fixture(autouse=True)
def _restore_global_config():
    saved = None if _dataflows_config._config is None else dict(_dataflows_config._config)
    try:
        yield
    finally:
        _dataflows_config._config = saved


def _clients(tmp_path, **overrides):
    """真的建图，按 model 返回每个客户端的 create_llm_client 入参。"""
    seen = []

    def fake_create(**kw):
        seen.append(kw)
        return Mock(get_llm=Mock(return_value=Mock()))

    config = dict(DEFAULT_CONFIG)
    config.update({
        "data_cache_dir": str(tmp_path / "cache"),
        "results_dir": str(tmp_path / "results"),
        "llm_provider": "deepseek",
        "deep_think_llm": "deep-m",
        "quick_think_llm": "quick-m",
    })
    config.update(overrides)
    with patch.object(tg, "create_llm_client", fake_create):
        tg.TradingAgentsGraph(selected_analysts=["market"], debug=False, config=config)
    return {kw["model"]: kw for kw in seen}


@pytest.mark.unit
def test_default_sends_nothing(tmp_path):
    c = _clients(tmp_path)
    assert "extra_body" not in c["deep-m"] and "extra_body" not in c["quick-m"]


@pytest.mark.unit
def test_each_tier_set_independently(tmp_path):
    c = _clients(tmp_path, deepseek_quick_thinking="disabled")
    assert c["quick-m"]["extra_body"] == {"thinking": {"type": "disabled"}}
    assert "extra_body" not in c["deep-m"]

    c = _clients(tmp_path, deepseek_quick_thinking="disabled", deepseek_deep_thinking="enabled")
    assert c["deep-m"]["extra_body"] == {"thinking": {"type": "enabled"}}


@pytest.mark.unit
def test_ignored_for_other_providers(tmp_path):
    c = _clients(tmp_path, llm_provider="qwen", deepseek_quick_thinking="disabled")
    assert "extra_body" not in c["quick-m"]


@pytest.mark.unit
def test_bad_value_rejected(tmp_path):
    with pytest.raises(ValueError, match="deepseek_quick_thinking"):
        _clients(tmp_path, deepseek_quick_thinking="off")


@pytest.mark.unit
def test_extra_body_reaches_chat_model(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-not-used")
    llm = OpenAIClient("deepseek-flash", provider="deepseek",
                       extra_body={"thinking": {"type": "disabled"}}).get_llm()
    assert llm.extra_body == {"thinking": {"type": "disabled"}}
