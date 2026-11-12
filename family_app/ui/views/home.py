"""首页：持仓总览、风险提醒、自选股、最近报告。"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from family_app.database import repositories as repo
from family_app.market.session import describe_market_phase
from family_app.portfolio.calculations import fmt_pct
from family_app.ui import nav
from family_app.ui import services as svc
from family_app.ui import style
from family_app.ui.components import bj_time, rating_text, resolve_stock_input, safe_page, status_badge
from family_app.ui.views.history import SELECTED_KEY
from family_app.ui.views.holdings import summary_metrics

STATUS_CN = {"running": "进行中", "completed": "已完成", "failed": "未完成"}


def _watchlist(user_id: int) -> None:
    s = svc.services()
    st.markdown("#### 自选股")
    with s.db.session() as sess:
        items = list(repo.list_watchlist(sess, user_id))
    if items:
        quotes = s.quotes.get_quotes([w.code for w in items])
        df = pd.DataFrame(
            [
                {
                    "股票": quotes[w.code].name or w.name or w.code,
                    "现价": f"{quotes[w.code].price:,.2f}" if quotes[w.code].price is not None else "—",
                    "涨跌幅": style.change_plain(f"{quotes[w.code].change_pct:+.2f}%", quotes[w.code].change_pct)
                    if quotes[w.code].change_pct is not None else "—",
                    "行情": status_badge(quotes[w.code].status, quotes[w.code].status_label),
                }
                for w in items
            ]
        )
        st.dataframe(style.style_change_columns(df, ["涨跌幅"]), hide_index=True, width="stretch")
    else:
        st.caption("还没有自选股。")

    with st.expander("管理自选股"):
        with st.form("add_watch", clear_on_submit=True):
            raw = st.text_input("添加自选股", placeholder="代码或名称，例如 000001 或 平安银行")
            ok = st.form_submit_button("添加")
        if ok:
            try:
                code = resolve_stock_input(raw)
                with s.db.session() as sess:
                    repo.add_watch(sess, user_id, code, s.quotes.get_quote(code).name)
            except ValueError as e:
                st.error(str(e))
            else:
                st.rerun()
        if items:
            labels = {w.id: f"{w.name}（{w.code}）" if w.name else w.code for w in items}
            wid = st.selectbox("移除自选股", options=list(labels), format_func=labels.get, index=None, placeholder="选择要移除的股票")
            if wid is not None and st.button("移除"):
                try:
                    with s.db.session() as sess:
                        repo.remove_watch(sess, user_id, wid)
                except repo.NotFound as e:
                    st.error(str(e))
                else:
                    st.rerun()


def _recent_reports(user_id: int) -> None:
    st.markdown("#### 最近的研究")
    with svc.services().db.session() as sess:
        reports = list(repo.list_reports(sess, user_id, limit=5))
    if not reports:
        st.caption("还没有研究记录。去「股票研究」开始第一次分析。")
        return
    for r in reports:
        label = (
            f"{bj_time(r.created_at, '%m-%d %H:%M')} · {r.stock_name or r.code}（{r.code}） · "
            f"{STATUS_CN.get(r.status, r.status)}" + (f" · {rating_text(r.rating)}" if r.rating else "")
        )
        if st.button(label, key=f"home_report_{r.id}", width="stretch"):
            st.session_state[SELECTED_KEY] = r.id
            st.switch_page(nav.page("history"))


@safe_page
def render() -> None:
    user = svc.require_user()
    s = svc.services()
    result = s.risk.assess_user(user.id)
    summary, report = result.snapshot.summary, result.report
    as_of = result.snapshot.as_of
    st.markdown(
        '<div class="fa-brand">家投研 <span>AI</span></div>'
        '<div class="fa-muted" style="margin:2px 0 10px">家庭 A 股研究与组合风险平台</div>'
        + style.pill(describe_market_phase(as_of), "blue")
        + f'<span class="fa-muted">北京时间 {style.esc(bj_time(as_of))} · {style.esc(user.display_name)}</span>',
        unsafe_allow_html=True,
    )

    st.markdown("#### 持仓总览")
    if summary.positions:
        summary_metrics(summary)
        st.caption(f"共 {len(summary.positions)} 只股票。详细列表见「我的持仓」。")
    else:
        st.info("还没有录入持仓。去「我的持仓」添加后，这里会显示总市值和浮动盈亏。")

    if report.warnings:
        st.markdown("#### 风险提醒")
        for f in report.warnings[:3]:
            st.warning(f.title, icon="⚠️")
        if len(report.warnings) > 3:
            st.caption(f"还有 {len(report.warnings) - 3} 项，见「风险分析」。")

    _watchlist(user.id)
    _recent_reports(user.id)
