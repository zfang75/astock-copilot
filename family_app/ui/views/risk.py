"""风险分析：集中度、浮亏、压力情景、AI 解释、个人阈值。"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from family_app.database import repositories as repo
from family_app.portfolio.calculations import fmt_money, fmt_pct
from family_app.research.followup import explain_risk_with_ai
from family_app.research.runner import friendly_error
from family_app.risk import explain
from family_app.risk.settings import DEFAULTS, LIMITS, InvalidRiskSettings, build_settings
from family_app.ui import services as svc
from family_app import quotas
from family_app.ui.components import bj_time, safe_markdown, safe_page


def _pct_value(d) -> float:
    return float(d * 100)


def _settings_form(user_id: int, current) -> None:
    with st.expander("⚙️ 我的提醒设置", expanded=False):
        st.caption(
            "下面的默认值只是通用起点，不是投资建议。能承受多集中、多大的亏损，"
            "和年龄、收入稳定性、这笔钱多久要用都有关系，请按自己的情况调整。"
        )
        with st.form("risk_settings"):
            values = {}
            for name, (lo, hi, label) in LIMITS.items():
                values[name] = st.number_input(
                    f"{label}（%）",
                    min_value=_pct_value(lo),
                    max_value=_pct_value(hi),
                    value=_pct_value(getattr(current, name)),
                    step=1.0,
                    key=f"rs_{name}",
                    help=f"默认 {fmt_pct(getattr(DEFAULTS, name))}",
                )
            c1, c2 = st.columns(2)
            save = c1.form_submit_button("保存设置", type="primary")
            reset = c2.form_submit_button("恢复默认")
        s = svc.services()
        if save:
            try:
                new = build_settings(percent=True, **{k: str(v) for k, v in values.items()})
            except InvalidRiskSettings as e:
                st.error(str(e))
                return
            with s.db.session() as sess:
                repo.save_risk_settings(sess, user_id, new)
            st.success("已保存。")
            st.rerun()
        if reset:
            with s.db.session() as sess:
                repo.reset_risk_settings(sess, user_id)
            for name in LIMITS:
                st.session_state.pop(f"rs_{name}", None)
            st.success("已恢复默认设置。")
            st.rerun()


AI_KEY = "risk_ai_explanation"


def _ai_explain(user_id: int, summary, report, as_of) -> None:
    st.markdown("#### AI 风险解释")
    st.caption("AI 只解释上面程序算出的数字，不会自己计算或预测。点击后会消耗少量模型额度。")
    # 不按「数据指纹」缓存：盘中价格每 30 秒就变，模型回答要十几秒以上，
    # 生成完再渲染时指纹早已对不上，解释就再也显示不出来。改为保存最近一次结果并注明时间。
    saved = st.session_state.get(AI_KEY)
    if saved:
        st.markdown(safe_markdown(saved["text"]))
        st.caption(f"这段解释基于 {bj_time(saved['as_of'], '%m-%d %H:%M')} 的持仓数据生成。价格变化较大时可以重新生成。")
    if st.button("重新生成" if saved else "让 AI 用通俗的话解释"):
        try:
            quotas.consume(svc.services().db, user_id, "risk_explain")
        except quotas.QuotaExceeded as e:
            st.error(str(e))
            return
        with st.spinner("AI 正在整理……"):
            try:
                text = explain_risk_with_ai(svc.services().llm, summary, report)
            except Exception as exc:
                st.error(friendly_error(exc))
                return
        st.session_state[AI_KEY] = {"text": text, "as_of": as_of}
        st.rerun()


@safe_page
def render() -> None:
    user = svc.require_user()
    st.title("风险分析")
    result = svc.services().risk.assess_user(user.id)
    summary, report = result.snapshot.summary, result.report

    st.markdown(f"**{explain.summarize(report)}**")

    if report.is_empty:
        for n in report.data_notes[:-1]:
            st.caption(n)
        _settings_form(user.id, report.settings)
        return

    st.markdown("#### 需要留意的地方")
    if report.warnings:
        for f in report.warnings:
            st.warning(f"**{f.title}**\n\n{f.detail}")
    else:
        st.success("按你目前的提醒设置，没有触发任何提醒。")

    st.markdown("#### 单只股票仓位")
    st.dataframe(
        pd.DataFrame(
            [
                {"股票": f"{p.name}（{p.code}）", "仓位": fmt_pct(p.weight), "浮动盈亏": fmt_pct(p.unrealized_pnl_pct, signed=True)}
                for p in sorted((p for p in summary.positions if p.has_price), key=lambda x: x.weight, reverse=True)
            ]
        ),
        hide_index=True,
        width="stretch",
    )
    st.caption(f"单只股票仓位上限：{fmt_pct(report.settings.max_single_weight)}（超过才提醒）")

    st.markdown("#### 行业分布")
    rows = [{"行业": e.industry, "仓位": fmt_pct(e.weight), "市值（元）": fmt_money(e.market_value), "股票数": len(e.codes)}
            for e in report.industries]
    if report.unknown_industry:
        u = report.unknown_industry
        rows.append({"行业": "行业未知", "仓位": fmt_pct(u.weight), "市值（元）": fmt_money(u.market_value), "股票数": len(u.codes)})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption(f"单个行业仓位上限：{fmt_pct(report.settings.max_industry_weight)}（超过才提醒）")

    st.markdown("#### 压力情景（假设）")
    st.info(explain.scenario_disclaimer())
    for sc in report.scenarios:
        with st.container(border=True):
            st.markdown(f"**{sc.title}**：账面损失约 **{fmt_money(sc.loss)} 元**（组合的 {fmt_pct(sc.loss_pct_of_portfolio)}）")
            st.caption(explain.describe_scenario(sc))

    _ai_explain(user.id, summary, report, result.snapshot.as_of)

    with st.expander("名词解释"):
        for k, v in explain.GLOSSARY.items():
            st.markdown(f"- **{k}**：{v}")
    for n in report.data_notes:
        st.caption(n)

    _settings_form(user.id, report.settings)
