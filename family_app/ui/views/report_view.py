"""研究报告展示：股票研究页与历史报告页共用。"""

from __future__ import annotations

import streamlit as st

from family_app.database import repositories as repo
from family_app.database.models import ResearchReport
from family_app.research.followup import REPORT_SECTIONS, _get, ask_about_report
from family_app.research.terms import localize
from family_app.research.modes import get_mode
from family_app.research.runner import RATING_DISCLAIMER, friendly_error
from family_app.ui import services as svc
from family_app.ui import style
from family_app import quotas
from family_app.ui.views.charts_view import render_charts
from family_app.ui.views.masters_view import render_masters
from family_app.ui.components import SITE_DISCLAIMER, bj_time, rating_text, safe_markdown, status_badge

AI_NOTE = "以下内容由多智能体 AI 根据公开数据自动生成，可能有错误或遗漏，请结合其它信息自行判断。"

DATA_SOURCES = (
    "行情：腾讯财经实时报价，取不到时用新浪财经日K收盘价",
    "K 线与技术指标：通达信（mootdx），不可用时用新浪财经",
    "财务报表：新浪财经（按已公布日期截断，不使用分析日之后才公布的财报）",
    "估值与市值：腾讯财经；一致预期：同花顺",
    "新闻：东方财富个股新闻、财联社快讯",
    "资金流、龙虎榜、限售解禁、板块：东方财富",
)

# (标签页, 若干 (state 字段, 小标题))
TABS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("综合结论", (("final_trade_decision", "最终研究结论"), ("investment_plan", "研究经理的判断"))),
    ("基本面", (("fundamentals_report", "基本面与财务"),)),
    ("技术面", (("market_report", "技术面分析"),)),
    ("新闻与政策", (("news_report", "新闻舆情"), ("policy_report", "政策分析"), ("sentiment_report", "市场情绪"))),
    ("多空观点", (("investment_debate_state.bull_history", "看多理由"), ("investment_debate_state.bear_history", "看空理由"))),
    ("风险评估", (
        ("risk_debate_state.judge_decision", "风控结论"),
        ("lockup_report", "限售解禁与减持"),
        ("hot_money_report", "游资与资金面"),
        ("trader_investment_decision", "交易员视角（仅供参考）"),
    )),
)


def _header(report: ResearchReport, meta: dict) -> None:
    name = report.stock_name or meta.get("stock_name") or ""
    title = f"{name}（{report.code}）" if name else report.code
    q = meta.get("quote") or {}
    if q.get("price"):
        quote = (
            f'<div style="font-size:1.5rem;font-weight:600;margin:4px 0">{style.esc(q["price"])} 元</div>'
            f'<div>{style.esc(status_badge(q.get("status", ""), q.get("status_label", "")))}'
            f' <span class="fa-muted">行情时间 {style.esc(q.get("quote_time") or "未知")} · 来源 {style.esc(q.get("source") or "未知")}</span></div>'
            + (f'<div class="fa-muted">{style.esc(q["note"])}</div>' if q.get("note") else "")
        )
    elif report.status == "completed":
        quote = '<div class="fa-muted">研究开始时的行情：暂时没有取到</div>'
    else:
        # 没完成的研究不保存当时的行情，不显示这一栏，免得看起来像行情出错
        quote = ""
    quote_block = f'<div style="margin-top:8px" class="fa-muted">研究开始时的行情</div>{quote}' if quote else ""
    style.card(
        title,
        f'<div class="fa-muted">分析日期 {style.esc(report.trade_date.isoformat())} · '
        f'生成于 {style.esc(bj_time(report.completed_at or report.created_at))}（北京时间） · '
        f'{style.esc(get_mode(meta.get("mode")).label)} · 模型 {style.esc(report.deep_model)} / {style.esc(report.quick_model)}</div>{quote_block}',
    )


def _rating(report: ResearchReport) -> None:
    # 评级标签用中性色：不按看多看空换红绿，免得读起来像买卖信号
    st.markdown(
        f'<div class="fa-card">{style.pill("模型研究意见", "")}{style.pill(rating_text(report.rating), "blue")}'
        f'<div class="fa-muted" style="margin-top:8px">{style.esc(RATING_DISCLAIMER)}</div></div>',
        unsafe_allow_html=True,
    )


_GENERIC_MISSING_HINT = "这次没有返回结果，下次研究可能就能取到。"
_UNREACHABLE_HINT = "数据源暂时无法访问。"


def _missing_hint(task: dict) -> str:
    """给家人看的一句原因。只有能从报错确认原因时才说具体原因，其余用稳妥的说法。"""
    message = str(task.get("message") or "")
    if task.get("tool_name") == "get_insider_transactions" and "已停用" in message:
        return "服务器所在网络连不上通达信，暂时取不到。"
    if any(k in message for k in ("Connection aborted", "RemoteDisconnected", "Connection reset", "timed out",
                                  "Max retries exceeded", "ConnectionError")):
        return _UNREACHABLE_HINT
    return _GENERIC_MISSING_HINT


def group_missing(engine: dict) -> list[tuple[str, list[str], str]]:
    """把缺失数据按数据源合并：[(数据名称, [用到它的分析环节], 原因)]。

    同一个数据源会被多位分析师分别调用，每失败一次引擎就记一条；逐条列出来像缺了一大堆，
    其实通常只是一两个来源取不到（2026-11-13 统计：7 份报告缺失全部来自 4 个来源）。
    """
    groups: dict[str, dict] = {}
    for t in engine.get("missing_data_tasks") or []:
        if not isinstance(t, dict) or t.get("status") != "active":
            continue
        label = t.get("tool_label") or t.get("tool_name") or "未知数据"
        g = groups.setdefault(label, {"stages": [], "hint": _missing_hint(t)})
        stage = t.get("stage_label") or ""
        if stage and stage not in g["stages"]:
            g["stages"].append(stage)
        if g["hint"] == _GENERIC_MISSING_HINT:  # 同一来源只要有一条能说清原因，就用那条
            g["hint"] = _missing_hint(t)
    return [(label, g["stages"], g["hint"]) for label, g in groups.items()]


def missing_data_summary(engine: dict) -> str:
    """主界面只显示一行：缺了哪几类。原因放进默认收起的「查看原因」。"""
    groups = group_missing(engine)
    if not groups:
        return ""
    return f"部分数据未取到：{'、'.join(label for label, _, _ in groups)}，相关分析仅供参考。"


def missing_data_details(engine: dict) -> list[str]:
    lines = []
    for label, stages, hint in group_missing(engine):
        used = f"（{'、'.join(stages)}）" if stages else ""
        lines.append(f"**{label}**{used}：{hint}")
    return lines


def _missing_data(engine: dict) -> None:
    summary = missing_data_summary(engine)
    if not summary:
        return
    st.warning(summary, icon="⚠️")
    with st.expander("查看原因", expanded=False):
        for line in missing_data_details(engine):
            st.markdown(line)


def to_markdown(report: ResearchReport, stored: dict) -> str:
    engine, meta = stored.get("engine") or {}, stored.get("meta") or {}
    q = meta.get("quote") or {}
    name = report.stock_name or meta.get("stock_name") or ""
    lines = [
        f"# {name}（{report.code}）研究报告",
        "",
        f"- 分析日期：{report.trade_date.isoformat()}",
        f"- 分析模式：{get_mode(meta.get('mode')).label}",
        f"- 生成时间：{bj_time(report.completed_at or report.created_at)}（北京时间）",
        f"- 研究开始时的行情：{q.get('price') or '未取到'} 元（{q.get('status_label', '')}，"
        f"行情时间 {q.get('quote_time') or '未知'}，来源 {q.get('source') or '未知'}）",
        f"- 模型研究意见：{rating_text(report.rating)}",
        "",
        f"> {RATING_DISCLAIMER}",
        f"> {SITE_DISCLAIMER}",
        "",
    ]
    for key, title in REPORT_SECTIONS:
        text = _get(engine, key).strip()
        if text:
            lines += [f"## {title}", "", localize(text), ""]
    return "\n".join(lines)


def _questions(user_id: int, report: ResearchReport, stored: dict) -> None:
    s = svc.services()
    with s.db.session() as sess:
        questions = repo.list_questions(sess, user_id, report.id)
    for q in questions:
        with st.chat_message("user"):
            st.markdown(q.question)
        with st.chat_message("assistant"):
            st.markdown(safe_markdown(localize(q.answer)))

    with st.form(key=f"ask_{report.id}", clear_on_submit=True):
        question = st.text_input(
            "对这份报告提问",
            placeholder="例如：这家公司的主要风险是什么？现金流怎么样？",
            max_chars=repo.MAX_QUESTION_LENGTH,
        )
        asked = st.form_submit_button("提问")
    used, limit = quotas.usage_today(s.db, user_id, "question")
    st.caption(f"今天已追问 {used}/{limit} 次。")
    if asked:
        if not question.strip():
            st.warning("请先输入问题。")
            return
        if len(question.strip()) > repo.MAX_QUESTION_LENGTH:
            st.error(f"问题不能超过 {repo.MAX_QUESTION_LENGTH} 个字。")
            return
        try:
            quotas.consume(s.db, user_id, "question")
        except quotas.QuotaExceeded as e:
            st.error(str(e))
            return
        with st.spinner("AI 正在阅读报告并回答……"):
            try:
                answer = ask_about_report(s.llm, stored, question)
            except Exception as exc:
                st.error(friendly_error(exc))
                return
        try:
            with s.db.session() as sess:
                repo.add_question(sess, user_id, report.id, question=question, answer=answer, model=s.models.quick_model)
        except repo.InputError as e:
            st.error(str(e))
            return
        st.rerun()


def render_report(user_id: int, report_id: int) -> None:
    """展示本人的一份报告。不是本人的报告会显示「找不到」。"""
    s = svc.services()
    try:
        with s.db.session() as sess:
            report = repo.get_report(sess, user_id, report_id)
            stored = repo.report_state(report) or {}
    except repo.NotFound as e:
        st.error(str(e))
        return

    meta = stored.get("meta") or {}
    _header(report, meta)

    if report.status == "failed":
        st.error(f"这次研究没有完成：{report.error_message}")
        return
    if report.status == "running":
        st.info("这份研究还在进行中。")
        return

    engine = stored.get("engine") or {}
    _rating(report)
    _missing_data(engine)
    if report.question:
        st.caption(f"研究时提出的问题：{report.question}（回答见「追问」）")

    tab_names = [t for t, _ in TABS] + ["图表", "大师视角", "数据质量", "追问"]
    tabs = st.tabs(tab_names)
    for tab, (_, sections) in zip(tabs, TABS):
        with tab:
            st.caption(AI_NOTE)
            shown = False
            for key, title in sections:
                text = _get(engine, key).strip()
                if text:
                    st.markdown(f"#### {title}")
                    st.markdown(safe_markdown(localize(text)))
                    shown = True
            if not shown:
                st.write("这部分没有生成内容。")
    with tabs[-4]:
        st.caption("图表是查看时的最新数据，不是报告分析日当时的数据。")
        render_charts(report.code, key=f"r{report.id}")
    with tabs[-3]:
        render_masters(user_id, report.code, report_id=report.id, stored=stored, key=f"r{report.id}")
    with tabs[-2]:
        quality = (meta.get("data_quality_summary") or _get(engine, "data_quality_summary")).strip()
        st.markdown(safe_markdown(localize(quality)) or "没有质量检查记录。")
        st.markdown("#### 数据来源")
        for line in DATA_SOURCES:
            st.markdown(f"- {line}")
        st.caption("各章节引用的具体数据，以章节正文中注明的来源和时间为准。")
    with tabs[-1]:
        _questions(user_id, report, stored)

    st.download_button(
        "下载报告（Markdown）",
        data=to_markdown(report, stored).encode("utf-8"),
        file_name=f"{report.code}_{report.trade_date.isoformat()}_研究报告.md",
        mime="text/markdown",
        key=f"dl_{report.id}",
    )
