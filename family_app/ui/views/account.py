"""我的账户：修改密码。"""

from __future__ import annotations

import streamlit as st

from family_app.auth.passwords import MIN_PASSWORD_LENGTH
from family_app.auth.service import AuthError
from family_app.ui import services as svc
from family_app.ui.components import safe_page


@safe_page
def render() -> None:
    user = svc.require_user()
    st.title("👤 我的账户")
    st.markdown(f"用户名：**{user.username}**　显示名称：**{user.display_name}**　{'（管理员）' if user.is_admin else ''}")

    st.markdown("#### 修改密码")
    st.caption(f"至少 {MIN_PASSWORD_LENGTH} 个字符。可以用一句好记的中文句子当密码，比纯数字更安全。")
    with st.form("change_password", clear_on_submit=True):
        old = st.text_input("原密码", type="password")
        new = st.text_input("新密码", type="password")
        again = st.text_input("再输入一次新密码", type="password")
        ok = st.form_submit_button("修改密码", type="primary")
    if ok:
        if new != again:
            st.error("两次输入的新密码不一致。")
            return
        try:
            updated = svc.services().auth.change_password(user, old, new)
        except AuthError as e:
            st.error(str(e))
            return
        svc.login(updated)
        st.success("密码已修改。其它设备上的登录需要用新密码重新登录。")
