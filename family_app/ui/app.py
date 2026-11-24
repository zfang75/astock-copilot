"""多空研究台入口。

    streamlit run family_app/ui/app.py --server.port 8502

与原版 Web（web/app.py，8501 端口）互不影响，可以同时运行。
"""

from __future__ import annotations

import sys
from pathlib import Path

# 直接 `streamlit run family_app/ui/app.py` 时，项目根目录不一定在 sys.path 上
_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import logging  # noqa: E402

import streamlit as st  # noqa: E402

from family_app.ui import nav  # noqa: E402
from family_app.ui import services as svc  # noqa: E402
from family_app.ui.auth_routes import LOGOUT_PATH  # noqa: E402
from family_app.ui.components import BRAND_NAME, SITE_DISCLAIMER, _is_streamlit_control_flow, browser_go  # noqa: E402
from family_app.ui.style import inject_css  # noqa: E402
from family_app.ui.views import account, admin, history, holdings, home, login, research, risk, screener, stock, track  # noqa: E402

logger = logging.getLogger("family_app.ui")

# 无论用什么命令启动，都不把异常信息和堆栈显示给家人（细节只进服务端日志）。
# 注意：旧写法 false 在新版 Streamlit 里只隐藏错误消息、仍显示堆栈，必须用 "none"。
st.set_option("client.showErrorDetails", "none")
# 只保留最基本的菜单：「Deploy」等开发者按钮对家人没有意义，还容易误点
st.set_option("client.toolbarMode", "minimal")


def main() -> None:
    st.set_page_config(page_title=BRAND_NAME, page_icon="📈", layout="wide")
    inject_css()
    user = svc.current_user()

    if user is None:
        st.navigation([st.Page(login.render, title="登录", icon="🔐", url_path="login")], position="hidden").run()
        return

    pages = {
        "home": st.Page(home.render, title="首页", icon="🏠", url_path="home", default=True),
        "research": st.Page(research.render, title="股票研究", icon="🔍", url_path="research"),
        "stock": st.Page(stock.render, title="个股看板", icon="📊", url_path="stock"),
        "screener": st.Page(screener.render, title="选股器", icon="🧮", url_path="screener"),
        "holdings": st.Page(holdings.render, title="我的持仓", icon="💼", url_path="holdings"),
        "risk": st.Page(risk.render, title="风险分析", icon="🛡️", url_path="risk"),
        "history": st.Page(history.render, title="历史报告", icon="🗂️", url_path="history"),
        "track": st.Page(track.render, title="AI 准确率", icon="🎯", url_path="track"),
        "account": st.Page(account.render, title="我的账户", icon="👤", url_path="account"),
    }
    if user.is_admin:
        pages["admin"] = st.Page(admin.render, title="用户管理", icon="👥", url_path="admin")
    nav.set_pages(pages)

    with st.sidebar:
        st.markdown(f"**{user.display_name}**" + ("（管理员）" if user.is_admin else ""))
        if st.button("退出登录", width="stretch"):
            had_cookie = bool(svc.request_cookie())
            svc.forget_this_device()  # 先在服务端作废令牌：即使下面的跳转没发生，Cookie 也已失效
            svc.logout("已退出登录。")
            if had_cookie:
                browser_go(LOGOUT_PATH, "退出")  # 顺便删掉浏览器里的 Cookie
                st.stop()
            st.rerun()

    st.navigation(list(pages.values())).run()


try:
    main()
except Exception as exc:  # 页面函数自己有 safe_page；这里兜住启动失败、登录页等其余位置
    if _is_streamlit_control_flow(exc):
        raise
    logger.exception("多空研究台页面出错")
    st.error("系统暂时出了问题，请稍后刷新。如果一直出现，请联系管理员。")
    st.caption(SITE_DISCLAIMER)
