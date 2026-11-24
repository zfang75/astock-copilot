"""用户管理（仅管理员）。邀请制：账户只能由管理员开通。"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from family_app.auth.service import AuthError
from family_app.ui import services as svc
from family_app.ui.components import bj_time, safe_page


@safe_page
def render() -> None:
    admin = svc.require_admin()
    auth = svc.services().auth
    st.title("👥 用户管理")

    try:
        users = auth.list_users(admin)
    except AuthError as e:
        st.error(str(e))
        return

    st.dataframe(
        pd.DataFrame(
            [
                {
                    "用户名": u.username,
                    "显示名称": u.display_name,
                    "角色": "管理员" if u.is_admin else "普通用户",
                    "状态": "已停用" if not u.is_active else ("已锁定" if u.locked else "正常"),
                    "上次登录": bj_time(u.last_login_at),
                }
                for u in users
            ]
        ),
        hide_index=True,
        width="stretch",
    )
    st.caption("管理员看不到任何用户的持仓、成本或研究报告。")

    with st.expander("➕ 开通新用户", expanded=False):
        with st.form("create_user", clear_on_submit=True):
            username = st.text_input("用户名（登录用，小写字母、数字、下划线）")
            display = st.text_input("显示名称（例如：张三）")
            pw = st.text_input("初始密码", type="password")
            pw2 = st.text_input("再输入一次", type="password")
            make_admin = st.checkbox("设为管理员")
            ok = st.form_submit_button("创建", type="primary")
        if ok:
            if pw != pw2:
                st.error("两次输入的密码不一致。")
            else:
                try:
                    u = auth.create_user(admin, username, display, pw, is_admin=make_admin)
                except AuthError as e:
                    st.error(str(e))
                else:
                    st.success(f"已创建 {u.username}（{u.display_name}）。请通过安全渠道把用户名和初始密码交给对方，并提醒对方登录后修改密码。")

    others = [u for u in users if u.id != admin.id]
    if not others:
        return
    labels = {u.id: f"{u.display_name}（{u.username}）" for u in others}

    with st.expander("🔑 重置密码", expanded=False):
        with st.form("reset_pw", clear_on_submit=True):
            target = st.selectbox("成员", options=list(labels), format_func=labels.get)
            pw = st.text_input("新密码", type="password")
            pw2 = st.text_input("再输入一次", type="password")
            ok = st.form_submit_button("重置")
        if ok:
            if pw != pw2:
                st.error("两次输入的密码不一致。")
            else:
                try:
                    auth.reset_password(admin, target, pw)
                except AuthError as e:
                    st.error(str(e))
                else:
                    st.success("已重置，同时解除了锁定。对方已登录的页面需要重新登录。")

    with st.expander("⏸️ 停用 / 启用账户", expanded=False):
        target = st.selectbox("成员", options=list(labels), format_func=labels.get, key="toggle_target")
        current = next(u for u in others if u.id == target)
        action = "启用" if not current.is_active else "停用"
        st.caption("停用后对方无法登录，已登录的页面会立即失效。数据会保留。")
        if st.button(f"{action} {labels[target]}"):
            try:
                auth.set_active(admin, target, not current.is_active)
            except AuthError as e:
                st.error(str(e))
            else:
                st.rerun()
