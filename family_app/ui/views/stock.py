"""个股看板：输入代码或名称，看 K 线、财务趋势、估值分位和同行对比（不调用模型）。"""

from __future__ import annotations

import streamlit as st

from family_app.ui import services as svc
from family_app.ui.components import resolve_stock_input, safe_page
from family_app.ui.views.charts_view import render_charts

CODE_KEY = "stock_board_code"
PREFILL_KEY = "stock_board_prefill"


@safe_page
def render() -> None:
    svc.require_user()
    st.title("📊 个股看板")
    if PREFILL_KEY in st.session_state:  # 从其它页面点「看图表」过来
        st.session_state[CODE_KEY] = st.session_state.pop(PREFILL_KEY)
    with st.form("stock_board"):
        raw = st.text_input("股票代码或名称", placeholder="例如 600519 或 贵州茅台",
                            value=st.session_state.get(CODE_KEY, ""))
        ok = st.form_submit_button("查看", type="primary")
    if ok:
        try:
            st.session_state[CODE_KEY] = resolve_stock_input(raw)
        except ValueError as e:
            st.error(str(e))
            return
    code = st.session_state.get(CODE_KEY)
    if not code:
        st.caption("行情、年报和估值数据都来自公开数据源，查看不消耗模型额度。")
        return
    quote = svc.services().quotes.get_quote(code)
    st.subheader(f"{quote.name or code}（{code}）")
    render_charts(code, key=f"s{code}")
