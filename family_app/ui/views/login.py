"""登录页。没有公开注册：账户由家庭管理员创建。"""

from __future__ import annotations

import streamlit as st

from family_app.auth.service import AuthError
from family_app.ui import services as svc
from family_app.ui.auth_routes import REMEMBER_PATH
from family_app.ui.components import SITE_DISCLAIMER, blessing, browser_go, client_source, login_blessing_text

INIT_ADMIN_COMMAND = "python -m family_app.auth.cli init-admin"


def render() -> None:
    # 用 div 而不是 p：Streamlit 对 Markdown 段落的字号规则优先级更高，会盖掉这里的样式
    st.markdown('<div class="fa-brand">家投研 <span>AI</span></div>', unsafe_allow_html=True)
    st.caption("家庭内部的 A 股研究与组合风险分析助手")
    blessing(login_blessing_text())

    notice = st.session_state.pop(svc.SESSION_NOTICE, None)
    if notice:
        st.warning(notice)

    auth = svc.services().auth
    if not auth.has_any_user():
        # 第一个管理员只能在服务器上创建：网页上开放初始化，等于谁先打开网站谁就是管理员
        st.info("系统还没有管理员账户。请家庭管理员在服务器上运行下面的命令创建：")
        st.code(INIT_ADMIN_COMMAND, language="bash")
        return

    remember = svc.services().remember
    with st.form("login"):
        username = st.text_input("用户名")
        password = st.text_input("密码", type="password")
        keep = st.checkbox(f"在这台设备上保持登录（{remember.days} 天）", value=True) if remember.enabled else False
        ok = st.form_submit_button("登录", type="primary", width="stretch")
    if remember.enabled:
        st.caption("公用电脑或别人的手机上请取消勾选。退出登录后这台设备就不再保持登录。")
    if ok:
        try:
            user = auth.authenticate(username, password, source=client_source())
        except AuthError as e:
            st.error(str(e))
        else:
            svc.login(user)
            if keep:
                # 长期凭证只能由服务端写进 HttpOnly Cookie：带一次性交接码整页跳过去
                code = remember.issue_handoff(user)
                browser_go(f"{REMEMBER_PATH}?code={code}", "登录")
                st.stop()
            st.rerun()
    st.caption("忘记密码请联系家庭管理员重置。")
    st.divider()
    st.caption(SITE_DISCLAIMER)
