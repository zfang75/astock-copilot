"""把风险结果翻译成没有金融背景的家人也能看懂的中文。全部是模板，不调用 LLM。"""

from __future__ import annotations

from family_app.portfolio.calculations import fmt_money, fmt_pct
from family_app.risk.rules import SCENARIO_DISCLAIMER, RiskReport, Scenario

GLOSSARY: dict[str, str] = {
    "仓位占比": "这只股票的市值占你全部股票市值的比例。比例越高，它涨跌对你影响越大。",
    "集中度": "钱是不是都押在少数几只股票或同一个行业上。越集中，单一事件的冲击越大。",
    "浮动盈亏": "按现在的价格算，如果全部卖出会赚或亏多少。没卖出之前，这只是账面数字。",
    "持仓成本": "股数 × 买入均价，也就是买这些股票一共花了多少钱（不含手续费）。",
    "压力情景": "假设出现某种下跌，账面会损失多少。用来提前了解最坏情况，不是预测。",
    "行业未知": "暂时没有查到这只股票属于哪个行业，所以没有计入行业集中度。",
}


def summarize(report: RiskReport) -> str:
    """一段话总结。"""
    if report.is_empty:
        if report.data_notes:
            return report.data_notes[-1]
        return "你还没有录入持仓，录入后这里会显示组合风险。"

    n = len(report.warnings)
    if n == 0:
        head = "按你设定的提醒线，目前没有需要特别留意的集中度或浮亏问题。"
    else:
        kinds = []
        for kind, word in (
            ("single_stock", "单只股票仓位偏高"),
            ("industry", "行业过于集中"),
            ("position_loss", "个股浮亏较大"),
            ("portfolio_loss", "组合整体浮亏较大"),
        ):
            if any(f.kind == kind for f in report.warnings):
                kinds.append(word)
        head = f"发现 {n} 项需要留意：{'、'.join(kinds)}。"

    market = next((s for s in report.scenarios if s.key == "market"), None)
    tail = ""
    if market is not None:
        tail = (
            f"作为参考，假如全部持仓下跌 {fmt_pct(market.drop)}，"
            f"账面会减少约 {fmt_money(market.loss)} 元。"
        )
    return head + tail + "这些是风险提示，不是买卖建议。"


def describe_scenario(s: Scenario) -> str:
    after = "盈利" if s.pnl_after > 0 else ("亏损" if s.pnl_after < 0 else "持平")
    return (
        f"{s.assumption}涉及市值 {fmt_money(s.affected_value)} 元，"
        f"账面损失约 {fmt_money(s.loss)} 元，相当于组合的 {fmt_pct(s.loss_pct_of_portfolio)}。"
        f"之后组合市值约 {fmt_money(s.value_after)} 元，"
        f"相对持仓成本{after} {fmt_money(abs(s.pnl_after))} 元（{fmt_pct(abs(s.pnl_after_pct))}）。"
    )


def scenario_disclaimer() -> str:
    return SCENARIO_DISCLAIMER
