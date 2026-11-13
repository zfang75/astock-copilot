"""报告页的「数据没有取到」：按数据源合并，每类给一句有依据的原因。

任务形状取自 2026-11-13 香港服务器上的真实报告（宁德时代 #6）。
"""

from family_app.ui.views import report_view as rv


def task(stage, tool_name, label, message, status="active"):
    return {"stage_label": stage, "tool_name": tool_name, "tool_label": label, "status": status,
            "severity": "failed", "missing_items": ["接口返回失败或空数据"], "message": message}


FUND = "Error fetching fund flow for 300750: ('Connection aborted.', RemoteDisconnected('Remote end closed'))"
INSIDER = "Error retrieving insider/shareholder data for 300750: 通达信（mootdx）在本环境已停用：服务器所在网络连不上通达信协议"
ENGINE = {"missing_data_tasks": [
    task("游资追踪", "get_fund_flow", "个股资金流", FUND),
    task("游资追踪", "get_insider_transactions", "股东/内部人交易", INSIDER),
    task("解禁监控", "get_insider_transactions", "股东/内部人交易", INSIDER),
    task("技术分析", "get_indicators", "技术指标", "Error calculating close_10_ema for 300750: No OHLCV data"),
    task("情绪分析", "get_fund_flow", "个股资金流", FUND),
    task("基本面", "get_fundamentals", "基本面", "已解决", status="resolved"),
]}


def test_groups_by_source_with_stages_in_order():
    groups = rv.group_missing(ENGINE)
    assert [g[0] for g in groups] == ["个股资金流", "股东/内部人交易", "技术指标"]  # 5 条 → 3 类，已解决的不算
    stages = {label: s for label, s, _ in groups}
    assert stages["个股资金流"] == ["游资追踪", "情绪分析"]
    assert stages["股东/内部人交易"] == ["游资追踪", "解禁监控"]


def test_reasons_only_claim_what_the_error_shows():
    hints = {label: h for label, _, h in rv.group_missing(ENGINE)}
    assert "通达信" in hints["股东/内部人交易"]
    assert hints["个股资金流"] == rv._UNREACHABLE_HINT
    assert hints["技术指标"] == rv._GENERIC_MISSING_HINT  # 看不出原因就不乱说
    # 股东数据不是因为停用通达信而缺（例如通达信偶发超时）时，不能说成「连不上通达信」
    other = {"missing_data_tasks": [task("游资追踪", "get_insider_transactions", "股东/内部人交易", "timed out")]}
    assert "通达信" not in rv.group_missing(other)[0][2]


def test_text_and_empty():
    text = rv.missing_data_text(ENGINE)
    assert text.startswith("这次研究有 3 类数据没有取到")
    assert text.count("\n- ") == 3 and "（游资追踪、情绪分析用到）" in text
    assert rv.missing_data_text({}) == "" and rv.missing_data_text({"missing_data_tasks": [
        task("基本面", "get_fundamentals", "基本面", "x", status="resolved")]}) == ""


def test_hint_upgrades_when_a_later_task_explains_it():
    eng = {"missing_data_tasks": [
        task("游资追踪", "get_fund_flow", "个股资金流", "empty"),
        task("情绪分析", "get_fund_flow", "个股资金流", FUND),
    ]}
    assert rv.group_missing(eng)[0][2] == rv._UNREACHABLE_HINT
