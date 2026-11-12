"""通达信（mootdx）名称表不可用时的股票名称处理。

背景：海外/公司网络常拦 TCP 7709，``_build_name_code_map()`` 直接抛错。
1. ``resolve_ticker('贵州茅台')`` 因此失败 → 改用腾讯 smartbox 搜索兜底。
2. Web 显示层拿不到名称时从 LLM 正文里猜，曾把「短期动量转弱」当成 600519 的
   名称，并经 ``normalize_report_state_mentions()`` 写回磁盘上的原始报告。
全部 monkeypatch，不发真实网络请求。
"""

import pytest

from tradingagents.dataflows import a_stock
from web import stock_display


def _smartbox(body: str) -> str:
    """按真实响应格式构造：纯 ASCII、中文为 \\uXXXX 转义。"""
    escaped = body.encode("unicode_escape").decode("ascii")
    return f'v_hint="{escaped}";'


class _Resp:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


@pytest.fixture
def mootdx_down(monkeypatch):
    def boom():
        raise ValueError("无法通过 mootdx 解析股票名称（通达信服务暂时不可达）")

    monkeypatch.setattr(a_stock, "_build_name_code_map", boom)


@pytest.fixture
def smartbox(monkeypatch):
    """设置腾讯搜索返回的内容，并记录请求。"""
    calls = []
    state = {"text": 'v_hint="N";'}

    def fake_get(url, params=None, **kwargs):
        calls.append((url, params))
        if isinstance(state["text"], Exception):
            raise state["text"]
        return _Resp(state["text"])

    monkeypatch.setattr(a_stock._requests, "get", fake_get)

    def set_body(body):
        state["text"] = body if isinstance(body, Exception) else _smartbox(body)

    set_body.calls = calls
    return set_body


# ---------------------------------------------------------------------------
# resolve_ticker：腾讯兜底
# ---------------------------------------------------------------------------


def test_exact_name_resolves_via_tencent(mootdx_down, smartbox):
    smartbox("sh~600519~贵州茅台~gzmt~GP-A")
    assert a_stock.resolve_ticker("贵州茅台") == "600519"
    assert smartbox.calls[0][1]["q"] == "贵州茅台"


def test_unique_fuzzy_name_resolves_via_tencent(mootdx_down, smartbox):
    smartbox("sh~600519~贵州茅台~gzmt~GP-A")
    assert a_stock.resolve_ticker("茅台") == "600519"


def test_star_market_type_is_accepted(mootdx_down, smartbox):
    smartbox("sh~688981~中芯国际~zxgj~GP-A-KCB")
    assert a_stock.resolve_ticker("中芯国际") == "688981"


def test_multiple_matches_are_reported(mootdx_down, smartbox):
    smartbox(
        "sz~000001~平安银行~payh~GP-A^sz~001359~平安电工~padg~GP-A"
        "^sh~601318~中国平安~zgpa~GP-A"
    )
    with pytest.raises(ValueError, match="匹配到多只股票") as exc:
        a_stock.resolve_ticker("平安")
    assert "000001" in str(exc.value) and "601318" in str(exc.value)


def test_funds_and_reits_are_filtered_out(mootdx_down, smartbox):
    # 真实「平安」搜索里混着 REIT / LOF，不能被当成股票
    smartbox(
        "sz~000001~平安银行~payh~GP-A^sz~180201~平安广州广河REIT~pagzghreit~FJ"
        "^sz~167002~平安鼎越混合(LOF)A~padyhhlofa~LOF"
    )
    assert a_stock.resolve_ticker("平安") == "000001"


def test_non_a_share_code_is_filtered_out(mootdx_down, smartbox):
    # 类型标了 GP-A 但代码不是 [036] 开头 6 位，同样不收
    smartbox("hk~00700~腾讯控股~txkg~GP-A")
    with pytest.raises(ValueError, match="找不到股票"):
        a_stock.resolve_ticker("腾讯控股")


def test_no_result_keeps_existing_not_found_message(mootdx_down, smartbox):
    smartbox("N")
    with pytest.raises(ValueError, match="找不到股票 '白酒'"):
        a_stock.resolve_ticker("白酒")


def test_both_sources_down_says_so(mootdx_down, smartbox):
    smartbox(ConnectionError("timeout"))
    with pytest.raises(ValueError, match="腾讯备用搜索也失败"):
        a_stock.resolve_ticker("贵州茅台")


def test_tencent_not_called_when_mootdx_works(monkeypatch, smartbox):
    monkeypatch.setattr(
        a_stock, "_build_name_code_map", lambda: ({"贵州茅台": "600519"}, {"600519": "贵州茅台"})
    )
    assert a_stock.resolve_ticker("贵州茅台") == "600519"
    assert smartbox.calls == []


def test_code_input_never_hits_name_lookup(mootdx_down, smartbox):
    assert a_stock.resolve_ticker("600519") == "600519"
    assert smartbox.calls == []


# ---------------------------------------------------------------------------
# Web 显示层：名称兜底与「不改写原始报告」
# ---------------------------------------------------------------------------


@pytest.fixture
def fresh_display_cache():
    stock_display.resolve_stock_name.cache_clear()
    stock_display._resolve_display_code.cache_clear()
    yield
    stock_display.resolve_stock_name.cache_clear()
    stock_display._resolve_display_code.cache_clear()


def test_display_name_falls_back_to_tencent_quote(monkeypatch, mootdx_down, fresh_display_cache):
    monkeypatch.setattr(a_stock, "_tencent_quote", lambda codes: {"600519": {"name": "贵州茅台"}})
    assert stock_display.resolve_stock_name("600519") == "贵州茅台"
    assert stock_display.stock_display_label("600519") == "600519 贵州茅台"


def test_display_name_none_when_both_sources_down(monkeypatch, mootdx_down, fresh_display_cache):
    def boom(codes):
        raise OSError("down")

    monkeypatch.setattr(a_stock, "_tencent_quote", boom)
    assert stock_display.resolve_stock_name("600519") is None


@pytest.mark.parametrize(
    "text",
    [
        "600519 短期动量转弱，跌破10日均线",
        "600519 跌破均线支撑",
        "600519 的估值并不便宜",
        "600519 震荡走势延续",
    ],
)
def test_descriptive_phrases_are_not_stock_names(text):
    assert stock_display._extract_stock_name_from_text("600519", text) is None


def test_real_name_in_report_still_extracted():
    # 原有能力保留：报告里「代码 名称」的写法仍能读出名称用于标题显示
    assert stock_display._extract_stock_name_from_text("600602", "**标的：600602 云赛智联**") == "云赛智联"


def test_guessed_name_is_never_written_back_into_report(monkeypatch):
    """复现 600519 事故：拿不到可信名称时，落盘前的归一化不得改写正文。"""
    monkeypatch.setattr(stock_display, "resolve_stock_name", lambda ticker: None)
    original = "对600519 的判断偏向低配。600519 云赛智联 只是举例。"
    state = {
        "company_of_interest": "600519",
        "final_trade_decision": original,
        "market_report": "600519 云赛智联 技术面",
    }

    stock_display.normalize_report_state_mentions(state, "600519")

    assert state["final_trade_decision"] == original
    assert state["market_report"] == "600519 云赛智联 技术面"


def test_explicit_input_name_is_trusted_for_rewrite(monkeypatch):
    monkeypatch.setattr(stock_display, "resolve_stock_name", lambda ticker: None)
    out = stock_display.normalize_stock_mentions(
        "600370 风险较高", "600370", {"stock_input": "退市博元"}
    )
    assert out == "600370 退市博元 风险较高"
