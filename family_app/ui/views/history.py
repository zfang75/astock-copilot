"""历史报告：本人的研究记录。"""

from __future__ import annotations

import streamlit as st

from family_app.database import repositories as repo
from family_app.ui import services as svc
from family_app.ui.components import bj_time, rating_text, safe_page
from family_app.ui.views.report_view import render_report

SELECTED_KEY = "history_selected_report_id"
STATUS_CN = {"running": "进行中", "completed": "已完成", "failed": "未完成"}


@safe_page
def render() -> None:
    user = svc.require_user()
    st.title("🗂️ 历史报告")
    with svc.services().db.session() as sess:
        reports = list(repo.list_reports(sess, user.id, limit=200))
    if not reports:
        st.info("还没有研究记录。去「股票研究」开始第一次分析。")
        return

    labels = {
        r.id: (
            f"{bj_time(r.created_at, '%Y-%m-%d %H:%M')} · {r.stock_name or r.code}（{r.code}） · "
            f"{STATUS_CN.get(r.status, r.status)}" + (f" · {rating_text(r.rating)}" if r.rating else "")
        )
        for r in reports
    }
    ids = list(labels)
    selected = st.session_state.get(SELECTED_KEY)
    index = ids.index(selected) if selected in ids else 0
    rid = st.selectbox(f"共 {len(ids)} 份报告，选择要查看的一份", options=ids, index=index, format_func=labels.get)
    st.session_state[SELECTED_KEY] = rid
    st.divider()
    render_report(user.id, rid)
