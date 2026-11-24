"""基于已保存报告的追问，以及组合风险的 AI 解释。

两条硬规则（写在系统提示词里，也有测试检查提示词内容）：
1. 只依据给定材料回答；材料里没有的，明确说没有，不编造数字。
2. 不给买卖指令。引擎输出的评级要说明是未经验证的模型意见。

LLM 调用通过 ``LLMInvoke`` 注入，测试用假实现，不消耗 API 额度。
"""

from __future__ import annotations

from typing import Any, Callable

from family_app.portfolio.calculations import PortfolioSummary, fmt_money, fmt_pct
from family_app.research.config import ModelChoice
from family_app.risk.rules import RiskReport

# messages: [("system", ...), ("human", ...)] → 回复文本
LLMInvoke = Callable[[list[tuple[str, str]]], str]

MAX_SECTION_CHARS = 6000
MAX_CONTEXT_CHARS = 48000

# (state 字段, 中文标题)。嵌套字段用 "a.b"。
REPORT_SECTIONS: tuple[tuple[str, str], ...] = (
    ("final_trade_decision", "最终决策（投资组合经理）"),
    ("investment_plan", "研究经理结论（多空辩论裁决）"),
    ("fundamentals_report", "基本面分析"),
    ("market_report", "技术面分析"),
    ("news_report", "新闻舆情"),
    ("policy_report", "政策分析"),
    ("sentiment_report", "市场情绪"),
    ("hot_money_report", "游资追踪"),
    ("lockup_report", "解禁与减持"),
    ("investment_debate_state.bull_history", "看多观点"),
    ("investment_debate_state.bear_history", "看空观点"),
    ("risk_debate_state.judge_decision", "风控评估结论"),
    ("trader_investment_decision", "交易员计划"),
)

REPORT_SYSTEM_PROMPT = """你是专业投研平台里的 A 股研究助手，回答对象是有经验的个人投资者，熟悉估值、财务报表和常见技术指标。

必须遵守：
1. 只根据下面提供的「研究报告」内容回答。报告里没有的信息，直接说「报告中没有提到」，不要猜测，不要编造任何数字、日期或事件。
2. 不要给出买入、卖出、加仓、减仓、止损、补仓等交易指令，也不要给目标价。可以解释报告里的观点和风险。
3. 报告里的评级是英文，回答时一律换成中文说法：Buy=积极，Overweight=偏积极，Hold=中性，Underweight=偏谨慎，Sell=谨慎；不要写英文评级词。提到评级时必须同时说明：这是多智能体模型的研究意见，未经充分验证，不能直接作为交易依据。
4. 报告里的数据有时间点。涉及价格、估值等数字时，注明它来自报告、截至报告的分析日期。
5. 用简体中文，先给结论，再给依据：引用报告里的具体数据和推理，并指出主要的不确定性、报告中相互矛盾的地方。可以直接使用专业术语，不必解释基础概念；语言简洁，不说套话。报告里的英文小标题（如 Executive Summary）也用中文表述。
"""

RISK_SYSTEM_PROMPT = """你是专业投研平台里的组合风险解读助手，回答对象是有经验的个人投资者。

下面的数字全部由程序精确计算，你的任务是解读这些数字：指出最主要的风险来源、它们之间的关系，以及哪些结论因数据缺失而不完整。

必须遵守：
1. 只能引用下面给出的数字，不要自己计算新的数字，不要估算概率，不要预测涨跌。
2. 压力情景是假设，不是预测，解释时要说明这一点。
3. 不要给出买入、卖出、加仓、减仓、止损、补仓等交易指令。可以提出值得思考的问题，例如「这样的集中程度是否符合你的风险承受能力」。
4. 如果数据有缺失（例如有股票没有价格、行业未知），要提醒结论因此不完整。
5. 用简体中文，控制在 400 字以内，先一句话总结，再分点说明；直接使用专业术语，不做概念科普。
"""


def _get(state: dict, dotted: str) -> str:
    cur: Any = state
    for part in dotted.split("."):
        if not isinstance(cur, dict):
            return ""
        cur = cur.get(part)
    return cur if isinstance(cur, str) else ""


def build_report_context(stored: dict) -> str:
    """把保存的报告（runner 写入的 {"engine": ..., "meta": ...}）整理成给模型看的材料。"""
    engine = stored.get("engine") or {}
    meta = stored.get("meta") or {}
    head = [
        f"股票：{meta.get('stock_name') or ''}（{meta.get('code') or engine.get('company_of_interest', '')}）",
        f"分析日期：{meta.get('trade_date') or engine.get('trade_date', '')}",
    ]
    quote = meta.get("quote") or {}
    if quote.get("price"):
        head.append(
            f"研究开始时的行情：{quote['price']} 元（{quote.get('status_label', '')}，"
            f"行情时间 {quote.get('quote_time', '未知')}，来源 {quote.get('source', '')}）"
        )
    parts = ["\n".join(head)]
    used = len(parts[0])
    for key, title in REPORT_SECTIONS:
        text = _get(engine, key).strip()
        if not text:
            continue
        if len(text) > MAX_SECTION_CHARS:
            text = text[:MAX_SECTION_CHARS] + "\n……（本节过长，后文省略）"
        block = f"## {title}\n{text}"
        if used + len(block) > MAX_CONTEXT_CHARS:
            parts.append("（其余章节因篇幅省略）")
            break
        parts.append(block)
        used += len(block)
    return "\n\n".join(parts)


def ask_about_report(invoke: LLMInvoke, stored: dict, question: str) -> str:
    from family_app.database.repositories import MAX_QUESTION_LENGTH

    question = (question or "").strip()
    if not question:
        raise ValueError("问题不能为空")
    # 必须在调用模型之前检查：入库时再检查，费用已经产生了
    if len(question) > MAX_QUESTION_LENGTH:
        raise ValueError(f"问题不能超过 {MAX_QUESTION_LENGTH} 个字。")
    messages = [
        ("system", REPORT_SYSTEM_PROMPT),
        ("human", f"# 研究报告\n\n{build_report_context(stored)}\n\n# 用户的问题\n\n{question}"),
    ]
    return invoke(messages).strip()


def build_risk_facts(summary: PortfolioSummary, report: RiskReport) -> str:
    lines = [
        f"组合总市值：{fmt_money(summary.total_market_value)} 元；持仓成本：{fmt_money(summary.priced_cost_basis)} 元；"
        f"浮动盈亏：{fmt_money(summary.total_unrealized_pnl, signed=True)} 元（{fmt_pct(summary.total_unrealized_pnl_pct, signed=True)}）",
        "持仓：",
    ]
    for p in summary.positions:
        if p.has_price:
            lines.append(
                f"- {p.name}（{p.code}）：仓位 {fmt_pct(p.weight)}，浮动盈亏 {fmt_pct(p.unrealized_pnl_pct, signed=True)}，"
                f"价格状态 {p.price_status_label}"
            )
        else:
            lines.append(f"- {p.name}（{p.code}）：暂无价格，未计入")
    if report.industries or report.unknown_industry:
        lines.append("行业分布：")
        for e in report.industries:
            lines.append(f"- {e.industry}：{fmt_pct(e.weight)}")
        if report.unknown_industry:
            lines.append(f"- 行业未知：{fmt_pct(report.unknown_industry.weight)}")
    lines.append("触发的提醒：" if report.warnings else "触发的提醒：无")
    for f in report.warnings:
        lines.append(f"- {f.title}")
    lines.append("压力情景（假设）：")
    for s in report.scenarios:
        lines.append(f"- {s.title}：账面损失约 {fmt_money(s.loss)} 元，占组合 {fmt_pct(s.loss_pct_of_portfolio)}")
    if report.data_notes:
        lines.append("数据说明：")
        lines.extend(f"- {n}" for n in report.data_notes)
    return "\n".join(lines)


def explain_risk_with_ai(invoke: LLMInvoke, summary: PortfolioSummary, report: RiskReport) -> str:
    messages = [
        ("system", RISK_SYSTEM_PROMPT),
        ("human", f"# 程序计算的组合风险数据\n\n{build_risk_facts(summary, report)}\n\n请解释这些风险对我意味着什么。"),
    ]
    return invoke(messages).strip()


def make_llm_invoke(models: ModelChoice) -> LLMInvoke:
    """用原项目的 LLM 客户端工厂创建快速模型。追问不需要深度模型。"""
    from tradingagents.llm_clients.factory import create_llm_client

    llm = create_llm_client(models.provider, models.quick_model, models.backend_url).get_llm()

    def invoke(messages: list[tuple[str, str]]) -> str:
        return str(llm.invoke(messages).content)

    return invoke
