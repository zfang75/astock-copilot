"""股票研究：提交多智能体研究、显示进度、查看结果。"""

from __future__ import annotations

import streamlit as st

from family_app.research.modes import DEFAULT_MODE, MODES, get_mode
from family_app.research.runner import ResearchError
from family_app.ui import services as svc
from family_app.ui.components import resolve_stock_input, safe_page
from family_app.ui.views.report_view import render_report

VIEW_KEY = "research_view_report_id"
CONFIRM_KEY = "research_cancel_confirm"
PREFILL_KEY = "research_prefill_code"
CODE_INPUT_KEY = "research_code_input"


# 时间按 2026-11-13 实测（600519）：简单 255 秒，深度 498 秒，取整后写给家人看
MODE_OPTION_LABELS = {"quick": "简单分析 · 约 5 分钟", "deep": "深度分析 · 约 10 分钟"}
MODE_DESCRIPTIONS = {
    "quick": "4 位分析师从技术走势、市场情绪、新闻和公司基本面四个角度给出看法，适合日常快速了解一只股票。",
    "deep": "7 位分析师在此基础上再看政策动向、游资资金和限售解禁等 A 股特有因素，适合做重要决定前参考。",
}
LEAVE_PAGE_TIP = "💡 分析在后台进行，点开始后可以关闭网页或去做别的事，稍后在「历史报告」里查看结果。"


def _stage_list(tracker, stage_ids: list[str]) -> None:
    from web.progress import PIPELINE_STAGES

    lines = []
    for stage in [s for s in PIPELINE_STAGES if s["id"] in stage_ids]:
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
    if job.cancel_requested:
        st.warning(f"正在取消 **{name}** 的研究，当前这一步结束后就会停止，通常只需几秒。")
        return
    pos = runner.queue_position(job)
    if job.status == "queued" or pos > 0:
        st.info(f"**{name}** 正在排队，前面还有 {pos} 个研究。同一时间只运行一个研究，请稍候。")
        _cancel_controls(user_id, job, running=False)
        return

    t = job.tracker
    mode = get_mode(job.mode)
    stages = mode.stage_ids
    done = len([s for s in t.completed_stages if s in stages])
    st.markdown(f"**正在研究 {name}**（{mode.label} · 分析日期 {job.trade_date.isoformat()}）")
    st.progress(done / len(stages),
                text=f"已完成 {done}/{len(stages)} 个阶段 · 已用时 {int(t.elapsed // 60)} 分 {int(t.elapsed % 60)} 秒")
    _stage_list(t, stages)
    st.caption(f"模型调用 {t.llm_calls} 次 · 数据工具调用 {t.tool_calls} 次。可以关闭网页或去做别的事，完成后在「历史报告」里查看。")
    _cancel_controls(user_id, job, running=True)


def _cancel_controls(user_id: int, job, *, running: bool) -> None:
    """取消按钮。先点「取消研究」，再点「确定取消」才生效，防止误点。"""
    confirm = st.session_state.get(CONFIRM_KEY) == job.report_id
    if not confirm:
        if st.button("取消研究", key=f"cancel_{job.report_id}"):
            st.session_state[CONFIRM_KEY] = job.report_id
            st.rerun()
        return
    note = "已经调用过的模型费用不会退回，" if running else ""
    st.warning(f"确定要取消这次研究吗？{note}取消后仍计入今天的研究次数。")
    left, right = st.columns(2)
    if left.button("确定取消", key=f"cancel_yes_{job.report_id}", type="primary"):
        st.session_state.pop(CONFIRM_KEY, None)
        try:
            svc.services().research.cancel(user_id, job.report_id)
        except ResearchError as e:
            st.error(str(e))
            return
        st.session_state[VIEW_KEY] = job.report_id
        st.rerun(scope="app")
    if right.button("继续研究", key=f"cancel_no_{job.report_id}"):
        st.session_state.pop(CONFIRM_KEY, None)
        st.rerun()


def _form(user_id: int) -> None:
    if PREFILL_KEY in st.session_state:  # 从首页「今日关注」点过来：代码先填好，仍由本人点开始
        st.session_state[CODE_INPUT_KEY] = st.session_state.pop(PREFILL_KEY)
    with st.form("research_form"):
        raw = st.text_input("股票代码或名称", placeholder="例如 600519 或 贵州茅台", key=CODE_INPUT_KEY)
        question = st.text_area(
            "想重点了解的问题（可选）",
            placeholder="例如：这家公司目前有哪些主要风险？",
            max_chars=500,
        )
        mode_key = st.radio(
            "分析模式", options=list(MODES), index=list(MODES).index(DEFAULT_MODE), horizontal=True,
            format_func=MODE_OPTION_LABELS.get,
        )
        submitted = st.form_submit_button("开始 AI 分析", type="primary")
    for m in MODES.values():
        st.caption(f"**{m.label}**：{MODE_DESCRIPTIONS[m.key]}")
    st.caption(LEAVE_PAGE_TIP)
    if not submitted:
        return
    try:
        code = resolve_stock_input(raw)
    except ValueError as e:
        st.error(str(e))
        return
    try:
        job = svc.services().research.submit(user_id, code, question=question, mode=mode_key)
    except ResearchError as e:
        st.error(str(e))
        return
    st.session_state[VIEW_KEY] = job.report_id
    st.rerun()


@safe_page
def render() -> None:
    user = svc.require_user()
    st.title("🔍 股票研究")
    runner = svc.services().research

    if runner.active_job(user.id) is not None:
        _progress(user.id)
        return

    _form(user.id)

    report_id = st.session_state.get(VIEW_KEY)
    if report_id:
        st.divider()
        render_report(user.id, report_id)
