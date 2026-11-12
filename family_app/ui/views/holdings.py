"""我的持仓：录入、修改、删除、盈亏统计、仓位分布。"""

from __future__ import annotations

from decimal import Decimal

import pandas as pd
import streamlit as st

from family_app.database import repositories as repo
from family_app.market.session import describe_market_phase
from family_app.portfolio.calculations import (
    COST_NOTE,
    DILUTED_COST_HINT,
    REALIZED_NOTE,
    PortfolioSummary,
    fmt_money,
    fmt_pct,
)
from family_app.ui import services as svc
from family_app.ui import style
from family_app.ui.components import bj_time, resolve_stock_input, safe_page, status_badge


def summary_metrics(summary: PortfolioSummary) -> None:
    pnl, pct = summary.total_unrealized_pnl, summary.total_unrealized_pnl_pct
    style.tiles(
        [
            style.Tile("总市值（元）", fmt_money(summary.total_market_value)),
            style.Tile("持仓成本（元）", fmt_money(summary.total_cost_basis)),
            style.Tile(
                "浮动盈亏（元）",
                fmt_money(pnl, signed=True),
                style.change_html(fmt_pct(pct, signed=True), pct) if pct is not None else "",
                tone=style.direction(pnl),
            ),
        ]
    )
    for w in summary.warnings:
        st.warning(w)


def compact_table(summary: PortfolioSummary):
    """手机一屏能看完的四列。涨跌带 ▲▼ 与正负号，颜色只是辅助。"""
    df = pd.DataFrame(
        [
            {
                "股票": p.name or p.code,
                "浮动盈亏": style.change_plain(fmt_money(p.unrealized_pnl, signed=True), p.unrealized_pnl),
                "收益率": style.change_plain(fmt_pct(p.unrealized_pnl_pct, signed=True), p.unrealized_pnl_pct),
                "仓位": fmt_pct(p.weight),
            }
            for p in summary.positions
        ]
    )
    return style.style_change_columns(df, ["浮动盈亏", "收益率"])


def holdings_table(summary: PortfolioSummary) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "股票": f"{p.name}（{p.code}）" if p.name else p.code,
                "股数": f"{p.shares:,}",
                "成本价": f"{p.avg_cost:,.4f}".rstrip("0").rstrip("."),
                "现价": f"{p.price:,.2f}" if p.price is not None else "—",
                "行情": status_badge(p.price_status, p.price_status_label),
                "行情时间": bj_time(p.quote_time, "%m-%d %H:%M:%S"),
                "持仓成本": fmt_money(p.cost_basis),
                "市值": fmt_money(p.market_value),
                "浮动盈亏": style.change_plain(fmt_money(p.unrealized_pnl, signed=True), p.unrealized_pnl),
                "收益率": style.change_plain(fmt_pct(p.unrealized_pnl_pct, signed=True), p.unrealized_pnl_pct),
                "仓位": fmt_pct(p.weight),
            }
            for p in summary.positions
        ]
    )


def _add_form(user_id: int) -> None:
    with st.expander("➕ 添加持仓", expanded=False):
        st.caption(DILUTED_COST_HINT)
        with st.form("add_holding", clear_on_submit=True):
            raw = st.text_input("股票代码或名称", placeholder="例如 600519 或 贵州茅台")
            c1, c2 = st.columns(2)
            shares = c1.number_input("持有股数", min_value=1, step=100, value=100)
            cost = c2.text_input("持仓均价（元）", placeholder="例如 1400.50")
            buy_date = st.date_input("买入日期（可选）", value=None)
            note = st.text_input("备注（可选）", max_chars=200)
            ok = st.form_submit_button("保存", type="primary")
        if ok:
            _save(user_id, None, raw, shares, cost, buy_date, note, name="")


def _save(user_id, holding_id, raw, shares, cost, buy_date, note, name) -> None:
    s = svc.services()
    try:
        code = resolve_stock_input(raw)
        if not name:
            name = s.quotes.get_quote(code).name
        data = repo.parse_holding_input(
            code=code, name=name, shares=int(shares), avg_cost=cost, buy_date=buy_date, note=note or ""
        )
        with s.db.session() as sess:
            if holding_id is None:
                repo.add_holding(sess, user_id, data)
            else:
                repo.update_holding(sess, user_id, holding_id, data)
    except (ValueError, repo.NotFound) as e:  # InputError / Duplicate / InvalidStockCode 都是 ValueError
        st.error(str(e))
        return
    st.success("已保存。")
    st.rerun()


def _edit_section(user_id: int) -> None:
    s = svc.services()
    with s.db.session() as sess:
        holdings = list(repo.list_holdings(sess, user_id))
    if not holdings:
        return
    with st.expander("✏️ 修改或删除持仓", expanded=False):
        labels = {h.id: f"{h.name}（{h.code}）" if h.name else h.code for h in holdings}
        hid = st.selectbox("选择持仓", options=list(labels), format_func=labels.get)
        h = next(x for x in holdings if x.id == hid)
        with st.form(f"edit_{hid}"):
            c1, c2 = st.columns(2)
            shares = c1.number_input("持有股数", min_value=1, step=100, value=int(h.shares))
            cost = c2.text_input("持仓均价（元）", value=format(h.avg_cost, "f"))
            buy_date = st.date_input("买入日期（可选）", value=h.buy_date)
            note = st.text_input("备注（可选）", value=h.note, max_chars=200)
            save = st.form_submit_button("保存修改", type="primary")
        if save:
            _save(user_id, hid, h.code, shares, cost, buy_date, note, name=h.name)

        confirm = st.checkbox(f"我确认要删除 {labels[hid]} 这条持仓", key=f"confirm_del_{hid}")
        if st.button("删除这条持仓", disabled=not confirm, key=f"del_{hid}"):
            try:
                with s.db.session() as sess:
                    repo.delete_holding(sess, user_id, hid)
            except repo.NotFound as e:
                st.error(str(e))
                return
            st.success("已删除。")
            st.rerun()


def distribution(summary: PortfolioSummary, max_single_weight: Decimal | None = None) -> None:
    priced = [p for p in summary.positions if p.weight is not None]
    if not priced:
        return
    st.markdown("#### 仓位分布")
    rows = [
        (p.name or p.code, float(p.weight * 100), f"{p.name or p.code}：仓位 {fmt_pct(p.weight)}，市值 {fmt_money(p.market_value)} 元")
        for p in priced
    ]
    limit = float(max_single_weight * 100) if max_single_weight is not None else None
    chart = style.share_bar_chart(rows, limit, f"单只上限 {fmt_pct(max_single_weight)}" if limit else "")
    described = "；".join(f"{name} {pct:.1f}%" for name, pct, _ in sorted(rows, key=lambda r: -r[1]))
    st.altair_chart(chart, width="stretch", theme=None, alt=f"仓位分布：{described}")


@safe_page
def render() -> None:
    user = svc.require_user()
    st.title("💼 我的持仓")
    snap = svc.services().portfolio.snapshot(user.id)
    summary = snap.summary
    st.caption(f"更新于 {bj_time(snap.as_of, '%Y-%m-%d %H:%M:%S')}（北京时间，{describe_market_phase(snap.as_of)}）")

    if not summary.positions:
        st.info("还没有持仓。点下面的「添加持仓」录入第一只股票。")
    else:
        summary_metrics(summary)
        st.dataframe(compact_table(summary), hide_index=True, width="stretch")
        with st.expander("查看完整明细（股数、成本价、现价、行情时间）"):
            st.dataframe(holdings_table(summary), hide_index=True, width="stretch")
        st.caption(f"{COST_NOTE}{REALIZED_NOTE}价格 30 秒内重复刷新会使用缓存。")
        if st.button("刷新行情"):
            st.rerun()
        with svc.services().db.session() as sess:
            limit = repo.get_risk_settings(sess, user.id).max_single_weight
        distribution(summary, limit)

    _add_form(user.id)
    _edit_section(user.id)
