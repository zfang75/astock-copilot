"""个股图表组件：「个股看板」页与报告页的「图表」标签共用。数据是公开行情，不含任何用户数据，可以全站共用缓存。"""

from __future__ import annotations

import logging
from datetime import date

import pandas as pd
import streamlit as st

from family_app.charts import data as cdata
from family_app.charts import figures
from family_app.market.session import beijing_now
from family_app.ui import services as svc
from family_app.ui import style
from family_app.picks.universe import industry_label

logger = logging.getLogger(__name__)

UNAVAILABLE = "暂时取不到数据，稍后刷新再试。"


@st.cache_data(ttl=600, show_spinner=False)
def _ohlc(code: str, today: date) -> list:
    return cdata.fetch_ohlc(code, max(cdata.RANGES.values()), today=today)


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _valuation(code: str, today: date) -> list:
    return cdata.fetch_valuation(code, today=today)


@st.cache_data(ttl=12 * 3600, show_spinner=False)
def _years(code: str, today: date) -> tuple:
    return cdata.fetch_years(code, now=beijing_now())


def _load(fn, code: str, what: str):
    try:
        return fn(code, beijing_now().date())
    except Exception as e:  # noqa: BLE001 — 只在页面上说取不到，细节进日志
        logger.warning("图表「%s」取数失败（%s）：%s", what, code, type(e).__name__)
        return None


def pos_phrase(pos: float) -> str:
    return "处于近 5 年最低的 1% 以内" if pos < 0.01 else f"处于近 5 年 {pos:.0%} 分位"


def _table(df: pd.DataFrame, label: str = "数据表") -> None:
    with st.expander(label):
        st.dataframe(df, hide_index=True, width="stretch")


def _market(code: str, key: str) -> None:
    bars = _load(_ohlc, code, "日K")
    if not bars:
        st.warning(UNAVAILABLE, icon="⚠️")
        return
    span = st.radio("区间", list(cdata.RANGES), index=list(cdata.RANGES).index(cdata.DEFAULT_RANGE),
                    horizontal=True, key=f"chart_range_{key}")
    df = figures.ohlc_frame(bars, cdata.RANGES[span])
    price, volume = figures.kline(df, figures.candle_width(len(df)))
    st.altair_chart(price, theme=None, width="stretch")
    st.altair_chart(volume, theme=None, width="stretch")
    last = df.iloc[-1]
    chg = last["涨跌幅"]
    st.markdown(
        f'<span class="fa-muted">{last["日期"]:%Y-%m-%d} 收盘 {last["收盘"]:,.2f} 元</span> '
        + (style.change_html(f"{chg:+.2f}%", chg) if pd.notna(chg) else ""),
        unsafe_allow_html=True)
    st.caption("腾讯财经前复权日 K。阳线（收盘高于开盘）为空心红框，阴线为实心绿；MA20 蓝实线、MA60 灰虚线。")
    _table(df.sort_values("日期", ascending=False))


def _finance(code: str) -> None:
    years = _load(_years, code, "年报")
    if not years:
        st.warning(UNAVAILABLE, icon="⚠️")
        return
    df = figures.finance_frame(years)
    charts = figures.finance_small_multiples(df)
    for i in range(0, len(charts), 3):
        for col, chart in zip(st.columns(3), charts[i:i + 3]):
            col.altair_chart(chart, theme=None, width="stretch")
    st.caption("东方财富数据中心年报数据（合并口径）。金融企业没有毛利率；单位不同的指标分开画，不共用坐标轴。")
    _table(df)


def _valuation_tab(code: str) -> None:
    points = _load(_valuation, code, "估值")
    if not points:
        st.warning(UNAVAILABLE, icon="⚠️")
        return
    for metric, name in (("pe", "市盈率 PE(TTM)"), ("pb", "市净率 PB(MRQ)")):
        df = figures.valuation_frame(points, metric)
        vals = [v for v in df.iloc[:, 1].tolist() if pd.notna(v)]
        if not vals:
            st.caption(f"{name}：近 5 年没有正值（亏损或数据缺失），不画分位。")
            continue
        lines = cdata.percentile_lines(vals)
        current = df.iloc[-1, 1]
        pos = cdata.position(vals, current if pd.notna(current) else None)
        title = name + (f"：当前 {current:.2f}，{pos_phrase(pos)}" if pos is not None else "：当前为负或缺失")
        cap = figures.value_cap(vals)
        st.altair_chart(figures.valuation_chart(df, lines, title, cap), theme=None, width="stretch")
        notes = ["虚线为 30% / 50% / 70% 分位：" + " / ".join(f"{v:.2f}" for _, v in sorted(lines.items()))]
        if cap:
            notes.append(f"纵轴截断在 {cap:.0f}（最高 {max(vals):.0f}），以免个别极端值压扁其余走势")
        if len(vals) < len(df):
            notes.append("折线断开处为亏损或缺数据的交易日")
        st.caption("；".join(notes) + "。")
    latest = points[-1]
    if latest.pe is not None and latest.pe <= 0:
        st.caption("当前市盈率为负（亏损），分位只统计 PE 为正的交易日。")
    st.caption("东方财富数据中心逐日估值；分位 = 近 5 年中估值不高于该值的交易日比例（只统计正值）。")
    _table(pd.DataFrame([{"日期": p.day.isoformat(), "PE(TTM)": p.pe, "PB(MRQ)": p.pb} for p in reversed(points)]))


def _peers(code: str) -> None:
    picks = svc.services().picks
    industry, group = cdata.peers(picks.universe if picks else None, code)
    if not group:
        st.caption("这只股票不在市值前 1500 的候选范围里（或候选数据还没准备好），暂时没有同行对比。")
        return
    rows = [{
        "": "▶" if s.code == code else "",
        "股票": f"{s.name}（{s.code}）",
        "总市值（亿）": None if s.market_cap is None else round(s.market_cap / 1e8),
        "PE(TTM)": None if s.pe_ttm is None else round(s.pe_ttm, 1),
        "PB": None if s.pb is None else round(s.pb, 2),
        "ROE %": s.roe,
        "营收同比 %": None if s.revenue_yoy is None else round(s.revenue_yoy, 1),
        "净利同比 %": None if s.profit_yoy is None else round(s.profit_yoy, 1),
    } for s in group]
    st.markdown(f"**{industry_label(industry)}**：按总市值取前 {len(group)} 家（▶ 为本股）")
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    u = picks.universe
    st.caption(f"数据：{u.source}，{u.trade_date} 收盘；ROE 与同比为各公司最新一期报告（多为季度累计），报告期可能不同。")


def render_charts(code: str, *, key: str) -> None:
    tabs = st.tabs(["行情", "财务", "估值", "同行"])
    with tabs[0]:
        _market(code, key)
    with tabs[1]:
        _finance(code)
    with tabs[2]:
        _valuation_tab(code)
    with tabs[3]:
        _peers(code)
