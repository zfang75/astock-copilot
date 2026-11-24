"""首页：持仓总览、风险提醒、今日关注、自选股、最近报告。"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from family_app.database import repositories as repo
from family_app.market.session import describe_market_phase
from family_app.picks.scoring import growth_note
from family_app.picks.service import blocked_from_report
from family_app.picks.universe import industry_label
from family_app.portfolio.calculations import fmt_pct
from family_app.ui import nav
from family_app.ui import services as svc
from family_app.ui import style
from family_app.ui.components import BRAND_HTML, TAGLINE, bj_time, rating_text, resolve_stock_input, safe_page, status_badge
from family_app.ui.views import research as research_view
from family_app.ui.views import stock as stock_view
from family_app.ui.views.history import SELECTED_KEY
from family_app.ui.views.masters_view import render_masters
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


DAILY_WATCH_NOTE = "按你的偏好，从市值前 1500 的公司里用规则筛出，是研究候选，不是买入建议。"


def _lot_text(price: float) -> str:
    amount = price * 100
    return f"{amount / 10000:.1f} 万元" if amount >= 10000 else f"{amount:,.0f} 元"


def _daily_watch(user_id: int, report) -> None:
    picks_svc = svc.services().picks
    if picks_svc is None:
        return
    st.markdown("#### 今日关注")
    picks_svc.ensure_fresh()
    res = picks_svc.picks_for(user_id, blocked_industries=blocked_from_report(report))
    if res.universe is None:
        if res.error and not res.building:
            st.caption(f"今天的数据还没取到（{res.error}），稍后会自动再试。")
        else:
            st.caption("正在准备今天的数据，大约需要 1 分钟，稍后刷新页面即可看到。")
        return

    u = res.universe
    if not res.picks:
        st.caption("按你现在的偏好没有筛到合适的公司。可以在「我的账户」里放宽条件，例如多选几个关注方向。")
    for p in res.picks:
        s = p.stock
        head = (
            f'<b>{style.esc(s.name)}</b>（{style.esc(s.code)}）'
            + (f' <span class="fa-muted">· {style.esc(industry_label(s.industry))}</span>' if s.industry else "")
        )
        price = (
            f'<div class="fa-muted">收盘 {s.price:,.2f} 元 · 一手约 {style.esc(_lot_text(s.price))}</div>'
            if s.price else ""
        )
        reasons = "".join(f"<li>{style.esc(r)}</li>" for r in p.reasons)
        note = growth_note(p)
        st.markdown(
            f'<div class="fa-card">{head}{price}'
            + (f'<ul style="margin:6px 0 0 1.1em;padding:0">{reasons}</ul>' if reasons else "")
            + (f'<div class="fa-muted" style="margin-top:4px">💡 {style.esc(note)}</div>' if note else "")
            + "</div>",
            unsafe_allow_html=True,
        )
        left, right = st.columns(2)
        if left.button(f"研究 {s.name}", key=f"watch_research_{s.code}", width="stretch"):
            st.session_state[research_view.PREFILL_KEY] = s.code
            st.switch_page(nav.page("research"))
        if right.button("看图表", key=f"watch_chart_{s.code}", width="stretch"):
            st.session_state[stock_view.PREFILL_KEY] = s.code
            st.switch_page(nav.page("stock"))
        if svc.services().masters is not None:
            with st.expander(f"🎓 {s.name} · 大师视角（巴菲特 · 段永平 · 芒格）"):
                render_masters(user_id, s.code, key=f"w{s.code}")

    note = f"{res.prefs.risk_label}型 · {DAILY_WATCH_NOTE}"
    if res.prefs.industries:
        note += f" 关注方向：{'、'.join(industry_label(i) for i in res.prefs.industries)}。"
    st.caption(note)
    st.caption(f"数据：{u.source}，{u.trade_date} 收盘。已排除你持有的股票，尽量分散到不同行业。偏好在「我的账户」里修改。")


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
        BRAND_HTML
        + f'<div class="fa-muted" style="margin:2px 0 10px">{style.esc(TAGLINE)}</div>'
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

    _daily_watch(user.id, report)
    _watchlist(user.id)
    _recent_reports(user.id)
