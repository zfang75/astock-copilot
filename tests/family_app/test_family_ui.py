"""family_app.ui：用 Streamlit AppTest 驱动真实页面。服务全部模拟，不联网、不耗额度。"""

from datetime import datetime
from decimal import Decimal

import pytest
from argon2 import PasswordHasher
from streamlit.testing.v1 import AppTest

from family_app.auth.service import AuthService
from family_app.database import repositories as repo
from family_app.database.session import Database
from family_app.market.industry import Industry
from family_app.market.quotes import Quote, QuoteStatus
from family_app.market.session import BEIJING
from family_app.portfolio.service import PortfolioService
from family_app.research.config import ModelChoice
from family_app.research.followup import ask_about_report
from family_app.research.runner import ResearchRunner
from family_app.risk.service import RiskService
from family_app.settings import load_settings
from family_app.ui import services as svc

FAST = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
NOW = datetime(2026, 11, 12, 14, 0, tzinfo=BEIJING)
APP = str(load_settings(env={}).data_dir.parent / "family_app" / "ui" / "app.py")
TIMEOUT = 60

PRICES = {"600519": ("贵州茅台", "1408.01"), "000001": ("平安银行", "11.79"), "300750": ("宁德时代", "242.03")}
INDS = {"600519": "食品饮料", "000001": "金融", "300750": "电气设备"}


class FakeQuotes:
    def get_quote(self, code):
        return self.get_quotes([code])[code]

    def get_quotes(self, codes):
        out = {}
        for c in codes:
            name, price = PRICES.get(c, ("", None))
            out[c] = Quote(c, name, Decimal(price) if price else None, None, Decimal("0.33") if price else None,
                           NOW if price else None, "腾讯财经" if price else "",
                           QuoteStatus.LIVE if price else QuoteStatus.UNAVAILABLE, "测试行情", NOW)
        return out


class FakeIndustries:
    def get_industries(self, codes):
        return {c: Industry(c, INDS[c], "", "", "东方财富行业分类", NOW) if c in INDS else None for c in codes}


class FakeEngine:
    def __init__(self, config, callbacks):
        self.log_states_dict = {}
        final = {
            "company_of_interest": "600519", "trade_date": "2026-11-12",
            "market_report": "技术面正文", "sentiment_report": "", "news_report": "新闻正文",
            "fundamentals_report": "基本面正文：现金流强", "policy_report": "", "hot_money_report": "",
            "lockup_report": "", "data_quality_summary": "数据基本完整",
            "investment_debate_state": {"bull_history": "看多：品牌", "bear_history": "看空：估值", "judge_decision": "研究经理：中性"},
            "investment_plan": "研究经理：中性", "trader_investment_plan": "持有观察",
            "risk_debate_state": {"judge_decision": "风控：中性"},
            "final_trade_decision": "**Rating**: Hold\n\n对600519 维持中性。", "missing_data_tasks": [],
        }

        class G:
            def stream(self, init, **args):
                yield final

        self.graph = G()

    def prepare_graph_run(self, code, trade_date, callbacks=None):
        return {}, {}, None

    def finalize_graph_run(self, code, trade_date, state):
        self.log_states_dict[trade_date] = dict(state)
        return "Hold"

    def close_graph_run(self):
        pass


@pytest.fixture
def fake(tmp_path, monkeypatch):
    settings = load_settings(env={"FAMILY_DATA_DIR": str(tmp_path / "fam")})
    settings.ensure_dirs()
    db = Database.from_settings(settings)
    db.create_all()
    quotes, industries = FakeQuotes(), FakeIndustries()
    portfolio = PortfolioService(db, quotes)
    models = ModelChoice("openai", "gpt-5.4", "gpt-5.4-mini", None)
    asked = []

    def llm(messages):
        asked.append(messages)
        return "AI 回答：报告中提到估值偏高。"

    services = svc.Services(
        settings=settings, db=db, auth=AuthService(db, hasher=FAST), quotes=quotes, industries=industries,
        portfolio=portfolio, risk=RiskService(db, portfolio, industries),
        research=ResearchRunner(db, settings, quotes=quotes, models=models,
                                engine_factory=lambda c, cb: FakeEngine(c, cb), clock=lambda: NOW, start_worker=False,
                                answer_question=lambda stored, q: ask_about_report(llm, stored, q)),
        models=models, llm=llm,
    )
    services.asked = asked
    monkeypatch.setattr(svc, "_factory", lambda: services)
    svc.reset_services()
    yield services
    svc.reset_services()


@pytest.fixture
def family(fake):
    admin = fake.auth.bootstrap_admin("dad", "爸爸", "family-admin-2026")
    fake.auth.create_user(admin, "mom", "妈妈", "mom-secret-pass")
    return fake


def logged_in(fake, username, password):
    return fake.auth.authenticate(username, password)


def run_view(view: str, user, fake):
    """单独渲染一个页面（跳过导航），会话里放好登录身份。"""
    at = AppTest.from_string(
        f"from family_app.ui.views import {view}\n{view}.render()\n", default_timeout=TIMEOUT
    )
    at.session_state[svc.SESSION_USER] = user
    return at.run()


def texts(at) -> str:
    parts = []
    for kind in ("title", "markdown", "caption", "info", "warning", "error", "success", "subheader", "metric", "code"):
        for el in getattr(at, kind):
            parts.append(str(getattr(el, "value", "")) + " " + str(getattr(el, "label", "")))
    for df in at.dataframe:
        parts.append(df.value.to_string())
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# 登录
# ---------------------------------------------------------------------------


def test_no_users_shows_cli_bootstrap_only(fake):
    at = AppTest.from_file(APP, default_timeout=TIMEOUT).run()
    assert not at.exception
    assert "init-admin" in texts(at)
    assert len(at.text_input) == 0  # 网页上没有任何初始化入口


def test_login_wrong_then_right(family):
    at = AppTest.from_file(APP, default_timeout=TIMEOUT).run()
    at.text_input[0].input("mom")
    at.text_input[1].input("wrong-password")
    at.button[0].click().run()
    assert "用户名或密码错误" in texts(at)

    at.text_input[0].input("mom")
    at.text_input[1].input("mom-secret-pass")
    at.checkbox[0].uncheck()  # 不保持登录：直接进首页
    at.button[0].click().run()
    assert not at.exception
    t = texts(at)
    assert "家投研" in t and "家庭 A 股研究与组合风险平台" in t and "妈妈" in t
    assert not at.get("html") or not any("family-auth" in str(h.proto) for h in at.get("html"))


def test_login_with_remember_redirects_to_cookie_endpoint(family):
    from family_app.auth import remember

    at = AppTest.from_file(APP, default_timeout=TIMEOUT).run()
    assert at.checkbox[0].value is True and "保持登录（30 天）" in at.checkbox[0].label  # 默认勾选
    at.text_input[0].input("mom")
    at.text_input[1].input("mom-secret-pass")
    at.button[0].click().run()
    assert not at.exception
    assert at.session_state[svc.SESSION_USER].username == "mom"  # 本次会话已登录
    html_blocks = " ".join(str(h.proto) for h in at.get("html"))
    assert "/family-auth/remember?code=" in html_blocks and "window.location.replace" in html_blocks
    code = html_blocks.split("code=", 1)[1].split('"', 1)[0].split("\\", 1)[0]
    assert len(code) >= 40
    # 交接码在仓库里（一次性）：浏览器跳过去时由服务端换成 Cookie
    assert remember.HANDOFFS.take(code, remember.utcnow()) is not None
    at.run()
    assert "家庭 A 股研究与组合风险平台" in texts(at)


def test_member_has_no_admin_page_and_cannot_open_it(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    at = run_view("admin", mom, family)
    assert "只有管理员" in texts(at) and "家庭成员管理" not in texts(at)


def test_deactivated_user_is_logged_out_on_next_render(family):
    dad = logged_in(family, "dad", "family-admin-2026")
    mom = logged_in(family, "mom", "mom-secret-pass")
    family.auth.set_active(dad, mom.id, False)
    at = run_view("home", mom, family)
    assert "请先登录" in texts(at)
    assert svc.SESSION_USER not in at.session_state


def test_logout_clears_session(family):
    at = AppTest.from_file(APP, default_timeout=TIMEOUT)
    at.session_state[svc.SESSION_USER] = logged_in(family, "mom", "mom-secret-pass")
    at.session_state["history_selected_report_id"] = 123
    at.run()
    logout = next(b for b in at.sidebar.button if b.label == "退出登录")
    logout.click().run()
    assert svc.SESSION_USER not in at.session_state
    assert "history_selected_report_id" not in at.session_state
    assert "已退出登录" in texts(at)


# ---------------------------------------------------------------------------
# 持仓与隔离
# ---------------------------------------------------------------------------


def test_add_holding_through_form(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    at = run_view("holdings", mom, family)
    assert "还没有持仓" in texts(at)
    code_box = next(t for t in at.text_input if t.label == "股票代码或名称")
    cost_box = next(t for t in at.text_input if t.label == "持仓均价（元）")
    code_box.input("sh600519")
    cost_box.input("1400.5")
    next(n for n in at.number_input if n.label == "持有股数").set_value(100)
    next(b for b in at.button if b.label == "保存").click().run()
    assert not at.exception
    with family.db.session() as s:
        [h] = repo.list_holdings(s, mom.id)
    assert (h.code, h.name, h.shares, h.avg_cost) == ("600519", "贵州茅台", 100, Decimal("1400.5"))


def test_invalid_holding_shows_chinese_error(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    at = run_view("holdings", mom, family)
    next(t for t in at.text_input if t.label == "股票代码或名称").input("00700")
    next(t for t in at.text_input if t.label == "持仓均价（元）").input("300")
    next(b for b in at.button if b.label == "保存").click().run()
    assert "港股" in texts(at)


def test_holdings_and_home_are_isolated(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    dad = logged_in(family, "dad", "family-admin-2026")
    with family.db.session() as s:
        repo.add_holding(s, mom.id, repo.parse_holding_input(code="600519", shares=100, avg_cost="1400.5"))

    mom_view = texts(run_view("holdings", mom, family))
    assert "贵州茅台（600519）" in mom_view and "140,801.00" in mom_view

    dad_holdings = texts(run_view("holdings", dad, family))
    dad_home = texts(run_view("home", dad, family))
    assert "还没有持仓" in dad_holdings and "600519" not in dad_holdings and "140,801" not in dad_holdings
    assert "还没有录入持仓" in dad_home and "140,801" not in dad_home


def test_home_shows_totals_and_risk_alerts(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    with family.db.session() as s:
        for code, sh, cost in [("600519", 100, "1400.5"), ("000001", 2000, "12.345"), ("300750", 300, "200")]:
            repo.add_holding(s, mom.id, repo.parse_holding_input(code=code, shares=sh, avg_cost=cost))
    at = run_view("home", mom, family)
    t = texts(at)
    assert not at.exception
    assert "236,990.00" in t and "+12,250.00" in t
    assert "风险提醒" in t and "贵州茅台（600519） 仓位 59.41%" in t


# ---------------------------------------------------------------------------
# 风险页
# ---------------------------------------------------------------------------


def test_risk_page(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    with family.db.session() as s:
        for code, sh, cost in [("600519", 100, "1400.5"), ("000001", 2000, "12.345"), ("300750", 300, "200")]:
            repo.add_holding(s, mom.id, repo.parse_holding_input(code=code, shares=sh, avg_cost=cost))
    at = run_view("risk", mom, family)
    t = texts(at)
    assert not at.exception
    assert "不是对未来走势的预测" in t
    assert "23,699.00" in t and "28,160.20" in t           # 第 6 步手算过的情景损失
    assert "食品饮料" in t and "59.41%" in t

    next(b for b in at.button if b.label == "让 AI 用通俗的话解释").click().run()
    assert "AI 回答" in texts(at)
    assert "不要自己计算新的数字" in family.asked[-1][0][1]


def test_ai_explanation_survives_price_changes(family, monkeypatch):
    """盘中价格不停变化，生成好的解释不能因此「消失」。"""
    mom = logged_in(family, "mom", "mom-secret-pass")
    with family.db.session() as s:
        repo.add_holding(s, mom.id, repo.parse_holding_input(code="600519", shares=100, avg_cost="1400.5"))
    at = run_view("risk", mom, family)
    next(b for b in at.button if b.label == "让 AI 用通俗的话解释").click().run()
    monkeypatch.setitem(PRICES, "600519", ("贵州茅台", "1399.99"))   # 价格变了
    at.run()
    t = texts(at)
    assert "AI 回答" in t and "基于" in t
    assert any(b.label == "重新生成" for b in at.button)


def test_risk_settings_saved_per_user(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    at = run_view("risk", mom, family)
    next(n for n in at.number_input if n.label.startswith("单只股票仓位上限")).set_value(20.0)
    next(b for b in at.button if b.label == "保存设置").click().run()
    with family.db.session() as s:
        assert repo.get_risk_settings(s, mom.id).max_single_weight == Decimal("0.2")
        assert repo.get_risk_settings(s, 1).max_single_weight == Decimal("0.30")


# ---------------------------------------------------------------------------
# 研究与历史报告
# ---------------------------------------------------------------------------


def test_research_submit_progress_and_report(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    at = run_view("research", mom, family)
    next(t for t in at.text_input if t.label == "股票代码或名称").input("600519")
    next(t for t in at.text_area).input("主要风险是什么？")
    next(b for b in at.button if b.label == "开始 AI 分析").click().run()
    assert not at.exception
    job = family.research.active_job(mom.id)
    assert job is not None and job.question == "主要风险是什么？"

    family.research.run_job(job)
    at = run_view("research", mom, family)
    at.session_state["research_view_report_id"] = job.report_id
    at.run()
    t = texts(at)
    assert "贵州茅台（600519）" in t and "中性" in t and "未经充分验证" in t
    # 评级与英文小标题在显示时换成中文；数据库里保留引擎原文
    assert "Hold" not in t and "Rating" not in t and "研究评级" in t
    assert "1408.01 元" in t and "腾讯财经" in t
    assert "对600519 维持中性。" in t  # 引擎原文
    assert "AI 回答" in t              # 研究时提的问题已回答


def test_research_rejects_hk_code(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    at = run_view("research", mom, family)
    next(t for t in at.text_input if t.label == "股票代码或名称").input("00700")
    next(b for b in at.button if b.label == "开始 AI 分析").click().run()
    assert "港股" in texts(at) and family.research.active_job(mom.id) is None


def test_history_shows_only_own_reports(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    dad = logged_in(family, "dad", "family-admin-2026")
    job = family.research.submit(mom.id, "600519")
    family.research.run_job(job)

    assert "贵州茅台（600519）" in texts(run_view("history", mom, family))
    dad_view = run_view("history", dad, family)
    assert "还没有研究记录" in texts(dad_view)

    # 即使会话里被塞进别人的报告编号，也看不到内容
    at = AppTest.from_string(
        "from family_app.ui.views.report_view import render_report\n"
        f"render_report({dad.id}, {job.report_id})\n", default_timeout=TIMEOUT)
    at.session_state[svc.SESSION_USER] = dad
    at.run()
    assert "找不到这条研究报告" in texts(at) and "维持中性" not in texts(at)


# ---------------------------------------------------------------------------
# 管理员与账户
# ---------------------------------------------------------------------------


def test_admin_creates_member(family):
    dad = logged_in(family, "dad", "family-admin-2026")
    at = run_view("admin", dad, family)
    assert "mom" in texts(at)
    labels = {}
    for t in at.text_input:  # 「再输入一次」在建号与重置两个表单里都有，取第一个（建号表单）
        labels.setdefault(t.label, t)
    labels["用户名（登录用，小写字母、数字、下划线）"].input("grandma")
    labels["显示名称（例如：妈妈）"].input("奶奶")
    labels["初始密码"].input("grandma-pass-1")
    labels["再输入一次"].input("grandma-pass-1")
    next(b for b in at.button if b.label == "创建").click().run()
    assert "已创建 grandma" in texts(at)
    family.auth.authenticate("grandma", "grandma-pass-1")


def test_change_password_page(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    at = run_view("account", mom, family)
    boxes = {t.label: t for t in at.text_input}
    boxes["原密码"].input("mom-secret-pass")
    boxes["新密码"].input("brand-new-pass-1")
    boxes["再输入一次新密码"].input("brand-new-pass-1")
    next(b for b in at.button if b.label == "修改密码").click().run()
    assert "密码已修改" in texts(at)
    family.auth.authenticate("mom", "brand-new-pass-1")


# ---------------------------------------------------------------------------
# 出错时不暴露细节
# ---------------------------------------------------------------------------


def test_page_error_is_friendly_and_hides_details(family, monkeypatch):
    mom = logged_in(family, "mom", "mom-secret-pass")

    def boom(user_id):
        raise RuntimeError("secret-path C:\\server\\family.db sk-should-not-leak")

    monkeypatch.setattr(family.portfolio, "snapshot", boom)
    at = run_view("holdings", mom, family)
    t = texts(at)
    assert "页面出了点问题" in t
    assert "sk-should-not-leak" not in t and "family.db" not in t
    assert not at.exception


def test_startup_failure_shows_friendly_message_only(monkeypatch):
    """服务初始化失败（例如数据目录不可写）时，不能把异常和堆栈显示给家人。"""

    def broken():
        raise OSError(r"[WinError 123] C:\secret\family_data\users")

    monkeypatch.setattr(svc, "_factory", broken)
    svc.reset_services()
    try:
        at = AppTest.from_file(APP, default_timeout=TIMEOUT).run()
        t = texts(at)
        assert "系统暂时出了问题" in t
        assert "WinError" not in t and "secret" not in t
        assert not at.exception
    finally:
        svc.reset_services()


def test_research_progress_page_while_queued_and_running(family):
    """研究进行中时的进度页（曾因把 elapsed 属性当函数调用而崩溃，测试原先没覆盖这个状态）。"""
    mom = logged_in(family, "mom", "mom-secret-pass")
    dad = logged_in(family, "dad", "family-admin-2026")
    first = family.research.submit(dad.id, "000001")
    job = family.research.submit(mom.id, "600519")

    t = texts(run_view("research", mom, family))
    assert "正在排队" in t and "前面还有 1 个研究" in t

    family.research.run_job(first)
    job.status = "running"
    job.tracker.mark_stage_done("market", "x")
    job.tracker.mark_stage_active("social")
    at = run_view("research", mom, family)
    t = texts(at)
    assert not at.exception
    assert "正在研究 贵州茅台（600519）" in t and "页面出了点问题" not in t
    assert any("已完成 1/12" in str(p.value) or "已完成 1/12" in str(getattr(p, "text", "")) for p in at.get("progress")) or "已完成 1/12" in t


def test_research_cancel_button_needs_confirmation(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    dad = logged_in(family, "dad", "family-admin-2026")
    family.research.submit(dad.id, "000001")
    job = family.research.submit(mom.id, "600519")  # 排在爸爸后面

    at = run_view("research", mom, family)
    assert not at.exception
    next(b for b in at.button if b.label == "取消研究").click().run()
    assert not at.exception
    assert "确定要取消这次研究吗" in texts(at)
    assert job.status == "queued"  # 只点第一下不生效

    next(b for b in at.button if b.label == "继续研究").click().run()
    assert job.status == "queued" and any(b.label == "取消研究" for b in at.button)

    next(b for b in at.button if b.label == "取消研究").click().run()
    next(b for b in at.button if b.label == "确定取消").click().run()
    assert not at.exception
    assert job.status == "failed" and family.research.active_job(mom.id) is None
    t = texts(at)
    assert "你取消了这次研究" in t and any(b.label == "开始 AI 分析" for b in at.button)
    assert "暂时没有取到" not in "".join(str(m.value) for m in at.markdown)  # 没完成的研究不显示行情栏


def test_research_cancel_while_running_shows_cancelling(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    job = family.research.submit(mom.id, "600519")
    job.status = "running"
    job.tracker.mark_stage_active("market")
    at = run_view("research", mom, family)
    next(b for b in at.button if b.label == "取消研究").click().run()
    assert "已经调用过的模型费用不会退回" in texts(at)
    next(b for b in at.button if b.label == "确定取消").click().run()
    assert not at.exception and job.cancel_requested and job.status == "running"
    assert "正在取消" in texts(run_view("research", mom, family))


# ---------------------------------------------------------------------------
# 保持登录
# ---------------------------------------------------------------------------


def _remember_token(family, user):
    return family.remember.redeem_handoff(family.remember.issue_handoff(user))


def test_cookie_restores_login_and_outlives_24h(family, monkeypatch):
    mom = logged_in(family, "mom", "mom-secret-pass")
    raw = _remember_token(family, mom)
    monkeypatch.setattr(svc, "request_cookie", lambda: raw)

    at = AppTest.from_file(APP, default_timeout=TIMEOUT).run()  # 新会话（相当于刷新 / 重新打开）
    assert not at.exception
    assert "家庭 A 股研究与组合风险平台" in texts(at) and at.session_state[svc.SESSION_USER].username == "mom"

    real = svc._now
    monkeypatch.setattr(svc, "_now", lambda: real() + 25 * 3600)  # 超过 24 小时上限、也超过闲置时间
    at.run()
    assert at.session_state[svc.SESSION_USER].username == "mom"  # 令牌还有效：无感续上

    monkeypatch.setattr(svc, "_now", lambda: real() + 31 * 86400)  # 超过 30 天
    at.run()
    assert "家庭 A 股研究与组合风险平台" not in texts(at)


def test_bad_cookie_shows_login(family, monkeypatch):
    monkeypatch.setattr(svc, "request_cookie", lambda: "forged-token-value")
    at = AppTest.from_file(APP, default_timeout=TIMEOUT).run()
    assert not at.exception and any(t.label == "用户名" for t in at.text_input)


def test_logout_revokes_this_device(family, monkeypatch):
    mom = logged_in(family, "mom", "mom-secret-pass")
    raw = _remember_token(family, mom)
    other = _remember_token(family, mom)
    monkeypatch.setattr(svc, "request_cookie", lambda: raw)
    at = AppTest.from_file(APP, default_timeout=TIMEOUT).run()
    next(b for b in at.button if b.label == "退出登录").click().run()
    assert not at.exception
    assert family.remember.restore(raw) is None  # 本设备作废
    assert family.remember.restore(other) is not None  # 别的设备不受影响
    assert "/family-auth/logout" in " ".join(str(h.proto) for h in at.get("html"))  # 顺便删 Cookie


def test_logout_everywhere(family, monkeypatch):
    mom = logged_in(family, "mom", "mom-secret-pass")
    a, b = _remember_token(family, mom), _remember_token(family, mom)
    at = run_view("account", mom, family)
    assert "目前有 2 台设备保持登录" in texts(at)
    next(x for x in at.button if x.label == "退出所有设备（包括这台）").click().run()
    assert not at.exception
    assert family.remember.restore(a) is None and family.remember.restore(b) is None


def test_research_mode_selector_and_quick_progress(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    at = run_view("research", mom, family)
    radio = next(r for r in at.radio if r.label == "分析模式")
    assert radio.value == "deep" and set(radio.options) == {"简单分析 · 约 5 分钟", "深度分析 · 约 10 分钟"}
    t0 = texts(at)
    assert "4 位分析师" in t0 and "7 位分析师" in t0 and "可以关闭网页" in t0
    assert not any(w in t0 for w in ("费用", "额度", "研究次数"))  # 按要求不在这里提费用
    next(t for t in at.text_input if t.label == "股票代码或名称").input("600519")
    radio.set_value("quick")
    next(b for b in at.button if b.label == "开始 AI 分析").click().run()
    assert not at.exception
    job = family.research.active_job(mom.id)
    assert job.mode == "quick"

    job.status = "running"
    job.tracker.mark_stage_done("market", "x")
    t = texts(run_view("research", mom, family))
    assert "简单分析" in t and "政策分析" not in t and "解禁监控" not in t
