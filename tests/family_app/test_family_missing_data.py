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


def test_summary_is_one_line_and_details_are_separate():
    summary = rv.missing_data_summary(ENGINE)
    assert summary == "部分数据未取到：个股资金流、股东/内部人交易、技术指标，相关分析仅供参考。"
    assert "\n" not in summary
    details = rv.missing_data_details(ENGINE)
    assert len(details) == 3 and details[0] == "**个股资金流**（游资追踪、情绪分析）：数据源暂时无法访问。"
    resolved_only = {"missing_data_tasks": [task("基本面", "get_fundamentals", "基本面", "x", status="resolved")]}
    assert rv.missing_data_summary({}) == "" and rv.missing_data_summary(resolved_only) == ""
    assert rv.missing_data_details(resolved_only) == []


def test_reasons_are_collapsed_by_default():
    from streamlit.testing.v1 import AppTest

    def page():
        from family_app.ui.views import report_view as rv2
        from tests.family_app.test_family_missing_data import ENGINE as eng

        rv2._missing_data(eng)

    at = AppTest.from_function(page).run()
    assert not at.exception
    assert len(at.warning) == 1 and at.warning[0].value.startswith("部分数据未取到") and at.warning[0].icon == "⚠️"
    assert len(at.expander) == 1 and at.expander[0].label == "查看原因"
    assert "通达信" in " ".join(m.value for m in at.expander[0].markdown)


def test_hint_upgrades_when_a_later_task_explains_it():
    eng = {"missing_data_tasks": [
        task("游资追踪", "get_fund_flow", "个股资金流", "empty"),
        task("情绪分析", "get_fund_flow", "个股资金流", FUND),
    ]}
    assert rv.group_missing(eng)[0][2] == rv._UNREACHABLE_HINT
