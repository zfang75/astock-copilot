"""股票研究：提交多智能体研究、显示进度、查看结果。"""

from __future__ import annotations

import streamlit as st

from family_app.research.runner import ResearchError
from family_app.ui import services as svc
from family_app.ui.components import resolve_stock_input, safe_page
from family_app.ui.views.report_view import render_report

VIEW_KEY = "research_view_report_id"


def _stage_list(tracker) -> None:
    from web.progress import PIPELINE_STAGES

    lines = []
    for stage in PIPELINE_STAGES:
        status = tracker.stage_status(stage["id"])
        mark = {"done": "✅", "active": "⏳"}.get(status, "▫️")
        lines.append(f"{mark} {stage['name']}")
    half = (len(lines) + 1) // 2
    left, right = st.columns(2)
    left.markdown("  \n".join(lines[:half]))
    right.markdown("  \n".join(lines[half:]))


@st.fragment(run_every=3)
def _progress(user_id: int) -> None:
    runner = svc.services().research
    job = runner.active_job(user_id)
    if job is None:
        # 刚刚结束：切到报告
        st.rerun(scope="app")
        return

    name = f"{job.stock_name}（{job.code}）" if job.stock_name else job.code
    pos = runner.queue_position(job)
    if job.status == "queued" or pos > 0:
        st.info(f"**{name}** 正在排队，前面还有 {pos} 个研究。同一时间只运行一个研究，请稍候。")
        return

    t = job.tracker
    done = len(t.completed_stages)
    st.markdown(f"**正在研究 {name}**（分析日期 {job.trade_date.isoformat()}）")
    st.progress(done / 12, text=f"已完成 {done}/12 个阶段 · 已用时 {int(t.elapsed() // 60)} 分 {int(t.elapsed() % 60)} 秒")
    _stage_list(t)
    st.caption(f"模型调用 {t.llm_calls} 次 · 数据工具调用 {t.tool_calls} 次。完整研究一般需要 5～10 分钟，可以先去别的页面，回来再看。")


def _form(user_id: int) -> None:
    with st.form("research_form"):
        raw = st.text_input("股票代码或名称", placeholder="例如 600519 或 贵州茅台")
        question = st.text_area(
            "想重点了解的问题（可选）",
            placeholder="例如：这家公司目前有哪些主要风险？",
            max_chars=500,
        )
        submitted = st.form_submit_button("开始 AI 分析", type="primary")
    st.caption("研究会调用 7 位分析师、多空辩论和风控评估，大约需要 5～10 分钟，会消耗模型额度。")
    if not submitted:
        return
    try:
        code = resolve_stock_input(raw)
    except ValueError as e:
        st.error(str(e))
        return
    try:
        job = svc.services().research.submit(user_id, code, question=question)
    except ResearchError as e:
        st.error(str(e))
        return
    st.session_state[VIEW_KEY] = job.report_id
    st.rerun()


@safe_page
def render() -> None:
    user = svc.require_user()
    st.title("股票研究")
    runner = svc.services().research

    if runner.active_job(user.id) is not None:
        _progress(user.id)
        return

    _form(user.id)

    report_id = st.session_state.get(VIEW_KEY)
    if report_id:
        st.divider()
        render_report(user.id, report_id)
