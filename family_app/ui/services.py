"""页面共用的服务实例与登录状态。

服务实例进程内只建一次（``st.cache_resource``），所有家人共享：数据库连接、
行情缓存、研究队列。登录身份放在各自的 ``st.session_state`` 里，每次渲染都经
``AuthService.refresh`` 回数据库核验。

测试可以替换 ``_factory`` 注入模拟服务，然后调用 ``reset_services()``。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

import streamlit as st

from family_app.auth.service import AuthService, CurrentUser, SessionExpired
from family_app.database import repositories as repo
from family_app.database.session import Database
from family_app.market.industry import IndustryService
from family_app.market.quotes import QuoteService
from family_app.portfolio.service import PortfolioService
from family_app.research.config import ModelChoice, load_model_choice
from family_app.research.followup import LLMInvoke, ask_about_report, make_llm_invoke
from family_app.research.runner import ResearchRunner
from family_app.risk.service import RiskService
from family_app.settings import PROJECT_ROOT, FamilySettings, load_settings

logger = logging.getLogger(__name__)

SESSION_USER = "family_user"
SESSION_NOTICE = "family_login_notice"
SESSION_LAST_SEEN = "family_last_seen"


def _env_number(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, "") or default)
    except ValueError:
        return default
    return value if value > 0 else default


# 闲置超时与最长登录时长：手机落在别处、公共电脑忘了退出时，风险有上限
IDLE_MINUTES = _env_number("FAMILY_SESSION_IDLE_MINUTES", 120)
MAX_SESSION_HOURS = _env_number("FAMILY_SESSION_MAX_HOURS", 24)
_now: Callable[[], float] = time.time  # 测试可替换


class LazyLLM:
    """第一次用到时才创建 LLM 客户端：没配 API Key 也能正常打开网站。"""

    def __init__(self, models: ModelChoice):
        self.models = models
        self._invoke: LLMInvoke | None = None
        self._lock = threading.Lock()

    def __call__(self, messages: list[tuple[str, str]]) -> str:
        with self._lock:
            if self._invoke is None:
                self._invoke = make_llm_invoke(self.models)
        return self._invoke(messages)


@dataclass
class Services:
    settings: FamilySettings
    db: Database
    auth: AuthService
    quotes: QuoteService
    industries: IndustryService
    portfolio: PortfolioService
    risk: RiskService
    research: ResearchRunner
    models: ModelChoice
    llm: Callable[[list[tuple[str, str]]], str]


def build_services() -> Services:
    from dotenv import load_dotenv

    # override=False：服务器上真正的环境变量优先于 .env
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    settings = load_settings()
    settings.ensure_dirs()
    db = Database.from_settings(settings)
    db.create_all()
    with db.session() as s:
        n = repo.mark_interrupted_reports(s)
    if n:
        logger.info("启动时标记了 %d 个中断的研究", n)

    quotes = QuoteService()
    industries = IndustryService()
    portfolio = PortfolioService(db, quotes)
    models = load_model_choice()  # 配置错误（例如 FAMILY_DEEPSEEK_QUICK_THINKING 写错）在启动时就报出来
    llm = LazyLLM(models)
    research = ResearchRunner(
        db,
        settings,
        quotes=quotes,
        models=models,
        answer_question=lambda stored, q: ask_about_report(llm, stored, q),
    )
    return Services(
        settings=settings,
        db=db,
        auth=AuthService(db),
        quotes=quotes,
        industries=industries,
        portfolio=portfolio,
        risk=RiskService(db, portfolio, industries),
        research=research,
        models=models,
        llm=llm,
    )


_factory: Callable[[], Services] = build_services


@st.cache_resource(show_spinner=False)
def _cached_services() -> Services:
    return _factory()


def services() -> Services:
    return _cached_services()


def reset_services() -> None:
    _cached_services.clear()


# ---------------------------------------------------------------------------
# 登录状态
# ---------------------------------------------------------------------------


def login(user: CurrentUser) -> None:
    st.session_state[SESSION_USER] = user
    st.session_state[SESSION_LAST_SEEN] = _now()
    st.session_state.pop(SESSION_NOTICE, None)


def logout(notice: str | None = None) -> None:
    # 清掉整个会话，避免上一个人的页面状态（选中的报告、表单内容）留给下一个人
    for key in list(st.session_state.keys()):
        del st.session_state[key]
    if notice:
        st.session_state[SESSION_NOTICE] = notice


def current_user() -> CurrentUser | None:
    """当前登录用户；每次都回数据库核验，失效则自动退出。"""
    user = st.session_state.get(SESSION_USER)
    if not isinstance(user, CurrentUser):
        return None

    now = _now()
    last_seen = st.session_state.get(SESSION_LAST_SEEN, now)
    if now - last_seen > IDLE_MINUTES * 60:
        logout(f"超过 {IDLE_MINUTES:g} 分钟没有操作，已自动退出，请重新登录。")
        return None
    if now - user.authenticated_at.timestamp() > MAX_SESSION_HOURS * 3600:
        logout(f"登录已超过 {MAX_SESSION_HOURS:g} 小时，为了安全请重新登录。")
        return None
    st.session_state[SESSION_LAST_SEEN] = now

    try:
        fresh = services().auth.refresh(user)
    except SessionExpired as e:
        logout(str(e))
        return None
    st.session_state[SESSION_USER] = fresh
    return fresh


def require_user() -> CurrentUser:
    """页面函数开头调用。未登录时停止渲染（入口已做门禁，这里是第二道防线）。"""
    user = current_user()
    if user is None:
        st.warning("请先登录。")
        st.stop()
    return user


def require_admin() -> CurrentUser:
    user = require_user()
    if not user.is_admin:
        st.error("只有管理员可以打开这个页面。")
        st.stop()
    return user


def get(key: str, default: Any = None) -> Any:
    return st.session_state.get(key, default)
