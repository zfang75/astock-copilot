"""家投研 AI 的 ASGI 入口：Streamlit 页面（app.py）+ 保持登录用的两个服务端接口。

    streamlit run family_app/ui/asgi.py        # python -m family_app 就是这样启动的

``streamlit run`` 会按变量名 ``app`` 自动识别 ``st.App``（Streamlit 1.67 起），启动参数照常生效。
页面本身不变，测试仍直接跑 app.py。
"""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import streamlit as st  # noqa: E402

from family_app.ui.auth_routes import routes  # noqa: E402

app = st.App(str(Path(__file__).resolve().with_name("app.py")), routes=routes)
