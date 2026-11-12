"""页面对象登记处，供页面之间 st.switch_page 跳转。

存在各自的 session_state 里而不是模块全局变量：所有家人共用一个进程，
全局变量会让一个人拿到另一个人那次渲染的页面对象（管理员页只给管理员建）。
"""

from __future__ import annotations

from typing import Any

import streamlit as st

_KEY = "_family_pages"


def set_pages(pages: dict[str, Any]) -> None:
    st.session_state[_KEY] = pages


def page(name: str) -> Any:
    return st.session_state[_KEY][name]
