"""投资大师视角的展示：报告页「大师视角」标签页与首页「今日关注」共用。"""

from __future__ import annotations

from datetime import datetime

import streamlit as st

from family_app import quotas
from family_app.masters.judge import MastersResult
from family_app.masters.principles import BY_KEY, DISCLAIMER, MASTERS, STATUS_ICON, STATUS_TEXT
from family_app.ui import services as svc
from family_app.ui import style
from family_app.ui.components import bj_time

INTRO = (
    f"按{'、'.join(m.name for m in MASTERS)}公开阐述的投资原则，对这家公司逐条对照检查。"
    "🔢 的条目由程序按固定口径计算，📝 的条目由 AI 对照资料判断，资料里没有的会标「信息不足」。"
    "这是原则对照，不是买卖建议，也不代表他们本人的观点。"
)
NO_REPORT_NOTE = "这里只有财务数据和公司简介，护城河、企业文化等条目只能浅看；想看得更深，可以先做一次研究，再在报告的「大师视角」里生成。"


def _master_html(m) -> str:
    master = BY_KEY.get(m.key)
    rows = []
    for it in m.items:
        mark = "🔢" if it.kind == "quant" else "📝"
        basis = ""
        if master is not None:
            try:
                basis = master.item(it.key).basis
            except StopIteration:
                basis = ""
        rows.append(
            f'<li style="margin:4px 0">{STATUS_ICON.get(it.status, "❓")} <b>{style.esc(it.label)}</b>'
            f' <span class="fa-muted">{mark} {style.esc(STATUS_TEXT.get(it.status, "信息不足"))}</span><br>'
            f'{style.esc(it.evidence)}'
            + (f'<br><span class="fa-muted">原则出处：{style.esc(basis)}</span>' if basis else "")
            + "</li>"
        )
    summary = f"<div>{style.esc(m.summary)}</div>" if m.summary else ""
    return (
        f'<div class="fa-card"><h4>{style.esc(m.emoji)} {style.esc(m.name)}视角</h4>'
        f'<div class="fa-muted">{style.esc(DISCLAIMER)}</div>'
        f'<div style="margin:6px 0">符合他所关注特征的程度：<b>{style.esc(m.level_text)}</b></div>{summary}'
        f'<ul style="margin:6px 0 0 1.1em;padding:0;list-style:none">{"".join(rows)}</ul></div>'
    )


def _show(result: MastersResult, day: str) -> None:
    for m in result.masters:
        st.markdown(_master_html(m), unsafe_allow_html=True)
    st.caption(result.source_note)
    if result.missing:
        st.caption(f"这次没有取到：{'、'.join(result.missing)}，相关条目可能标为「信息不足」。")
    st.caption(f"生成于 {bj_time(datetime.fromisoformat(result.generated_at), '%m-%d %H:%M')}。")


@st.fragment(run_every=3)
def _wait(user_id: int, code: str, report_id: int | None) -> None:
    pending, _ = svc.services().masters.state(user_id, code, report_id)
    if pending:
        st.info("正在生成大师视角：取资料约半分钟，AI 对照约半分钟到 1 分钟。可以先去看别的，回来再看。")
    else:
        st.rerun()


def render_masters(user_id: int, code: str, *, report_id: int | None = None, stored: dict | None = None,
                   key: str) -> None:
    ms = svc.services().masters
    if ms is None:
        return
    st.caption(INTRO)
    if report_id is None:
        st.caption(NO_REPORT_NOTE)
    pending, error = ms.state(user_id, code, report_id)
    if pending:
        _wait(user_id, code, report_id)
        return
    got = ms.saved(user_id, code, report_id)
    if got is not None:
        result, day = got
        if day != ms.today():
            st.caption(f"下面是 {day} 生成的结果，财务和估值数据可能已有变化。")
        _show(result, day)
    if error:
        st.error(error)
    if got is not None and got[1] == ms.today():
        return  # 今天已经生成过：直接显示，不再花钱
    used, limit = quotas.usage_today(ms.db, user_id, "masters")
    label = "按今天的数据重新生成" if got is not None else "生成大师视角"
    if st.button(label, key=f"masters_go_{key}"):
        try:
            ms.start(user_id, code, report_id=report_id, stored=stored)
        except quotas.QuotaExceeded as e:
            st.error(str(e))
            return
        st.rerun()
    st.caption(f"一次生成三位，约 1～2 分钟；今天已用 {used}/{limit} 次。")
