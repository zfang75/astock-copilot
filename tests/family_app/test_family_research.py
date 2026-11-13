"""family_app.research：引擎配置、研究队列、入库、报错、追问。引擎与 LLM 全部模拟。"""

import time
from datetime import date, datetime
from decimal import Decimal

import pytest

from family_app.database import repositories as repo
from family_app.database.session import Database
from family_app.market.quotes import Quote, QuoteStatus
from family_app.market.session import BEIJING
from family_app.research import followup
from family_app.research.config import ModelChoice, build_engine_config, load_model_choice
from family_app.research.runner import RATING_DISCLAIMER, ResearchError, ResearchRunner, friendly_error
from family_app.settings import load_settings

NOW = datetime(2026, 11, 12, 14, 0, tzinfo=BEIJING)
MODELS = ModelChoice("openai", "gpt-5.4", "gpt-5.4-mini", None)
# 600519 事故里被改写过的原话：入库后必须一字不差
RAW_DECISION = "**Rating**: Underweight\n\n对600519 的短期动量转弱的最终判断偏向低配。"


def final_state(**over):
    s = {
        "company_of_interest": "600519",
        "trade_date": "2026-11-12",
        "market_report": "技术面：跌破10日均线",
        "sentiment_report": "情绪中性",
        "news_report": "业绩说明会",
        "fundamentals_report": "现金流强",
        "policy_report": "政策中性",
        "hot_money_report": "无龙虎榜",
        "lockup_report": "无解禁",
        "data_quality_summary": "数据基本完整",
        "investment_debate_state": {"bull_history": "多头：护城河", "bear_history": "空头：估值", "history": "",
                                    "current_response": "", "judge_decision": "研究经理：偏谨慎"},
        "investment_plan": "研究经理：偏谨慎",
        "trader_investment_plan": "Hold",
        "risk_debate_state": {"aggressive_history": "", "conservative_history": "", "neutral_history": "",
                              "history": "", "judge_decision": "风控：低配"},
        "final_trade_decision": RAW_DECISION,
        "missing_data_tasks": [{"status": "active"}, {"status": "resolved"}, {"status": "active"}],
    }
    s.update(over)
    return s


class FakeEngine:
    instances = []

    def __init__(self, config, callbacks, *, chunks=None, fail=None, rating="Underweight"):
        self.config, self.callbacks = config, callbacks
        self._chunks = chunks if chunks is not None else [
            {"market_report": "技术面：跌破10日均线"},
            {**final_state(final_trade_decision="", risk_debate_state={})},
            final_state(),
        ]
        self._fail, self._rating = fail, rating
        self.log_states_dict = {}
        self.closed = False
        self.prepared = None
        FakeEngine.instances.append(self)
        engine = self

        class G:
            def stream(self, init, **args):
                for i, c in enumerate(engine._chunks):
                    if engine._fail and i == 1:
                        raise engine._fail
                    yield c

        self.graph = G()

    def prepare_graph_run(self, code, trade_date, callbacks=None):
        self.prepared = (code, trade_date)
        return {"init": True}, {"stream_mode": "values"}, None

    def finalize_graph_run(self, code, trade_date, state):
        # 与 TradingAgentsGraph._log_state 一样：写出一份可 JSON 化的子集
        self.log_states_dict[trade_date] = {k: v for k, v in state.items()}
        return self._rating

    def close_graph_run(self):
        self.closed = True


class FakeQuotes:
    def __init__(self):
        self.calls = []

    def get_quote(self, code):
        self.calls.append(code)
        return Quote(code, "贵州茅台", Decimal("1407.01"), Decimal("1402.30"), Decimal("0.33"),
                     datetime(2026, 11, 12, 13, 59, 58, tzinfo=BEIJING), "腾讯财经", QuoteStatus.LIVE,
                     "行情时间 2026-11-12 13:59:58。", NOW)


@pytest.fixture
def env(tmp_path):
    settings = load_settings(env={"FAMILY_DATA_DIR": str(tmp_path / "fam")})
    db = Database.from_url(settings.database_url)
    db.create_all()
    with db.session() as s:
        repo.create_user(s, username="alice", display_name="A", password_hash="x")
        repo.create_user(s, username="bob", display_name="B", password_hash="x")
    FakeEngine.instances = []
    return settings, db


def make_runner(env, engine_kwargs=None, **kw):
    settings, db = env
    return ResearchRunner(
        db, settings, quotes=FakeQuotes(), models=MODELS,
        engine_factory=lambda cfg, cb: FakeEngine(cfg, cb, **(engine_kwargs or {})),
        clock=lambda: NOW, start_worker=False, **kw,
    )


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------


def test_model_choice_from_env():
    assert load_model_choice(env={}) == ModelChoice("openai", "gpt-5.4", "gpt-5.4-mini", None)
    m = load_model_choice(env={"FAMILY_LLM_PROVIDER": " DeepSeek ", "FAMILY_DEEP_MODEL": "deepseek-chat",
                               "FAMILY_QUICK_MODEL": "deepseek-chat", "BACKEND_URL": "https://relay/v1"})
    assert m == ModelChoice("deepseek", "deepseek-chat", "deepseek-chat", "https://relay/v1")


def test_model_choice_deepseek_thinking(monkeypatch):
    m = load_model_choice(env={"FAMILY_DEEPSEEK_QUICK_THINKING": " Disabled "})
    assert (m.quick_thinking, m.deep_thinking) == ("disabled", None)
    with pytest.raises(ValueError):
        load_model_choice(env={"FAMILY_DEEPSEEK_DEEP_THINKING": "off"})


def test_engine_config_carries_thinking(env):
    cfg = build_engine_config(env[0], 1, ModelChoice("deepseek", "d", "q", None, "disabled", None))
    assert (cfg["deepseek_quick_thinking"], cfg["deepseek_deep_thinking"]) == ("disabled", None)
    assert build_engine_config(env[0], 1, MODELS)["deepseek_quick_thinking"] is None


def test_skip_mootdx_probe(monkeypatch):
    from family_app.research.runner import skip_mootdx_probe
    from tradingagents.dataflows import a_stock

    monkeypatch.setattr(a_stock, "_mootdx_disabled_reason", None)
    monkeypatch.setattr(a_stock, "_mootdx_client", None)
    monkeypatch.delenv("FAMILY_SKIP_MOOTDX", raising=False)
    skip_mootdx_probe()
    assert a_stock._mootdx_disabled_reason is None
    monkeypatch.setenv("FAMILY_SKIP_MOOTDX", "1")
    skip_mootdx_probe()

    def no_probe(*a, **k):
        raise AssertionError("停用后不应再探测通达信服务器")

    monkeypatch.setattr(a_stock, "_reachable_tdx_servers", no_probe)
    with pytest.raises(RuntimeError, match="已停用.*FAMILY_SKIP_MOOTDX"):
        a_stock._get_mootdx_client()
    a_stock.reset_mootdx_client()  # 取数出错时会调它；不能把停用一起清掉
    with pytest.raises(RuntimeError, match="已停用"):
        a_stock._get_mootdx_client()
    # 东财备用源也取不到时：报错说明通达信是按配置停用的，而不是「检查网络」（测试不联网）
    def em_down(*a, **k):
        raise ConnectionError("eastmoney blocked")

    monkeypatch.setattr(a_stock, "_eastmoney_datacenter", em_down)
    msg = a_stock.get_insider_transactions("600519")
    assert "已停用" in msg and "检查网络" not in msg and "东财数据中心备用源也不可用" in msg


def test_engine_config_isolates_users(env):
    settings, _ = env
    a, b = build_engine_config(settings, 1, MODELS), build_engine_config(settings, 2, MODELS)
    assert a["results_dir"] != b["results_dir"] and a["memory_log_path"] != b["memory_log_path"]
    assert a["results_dir"].startswith(str(settings.user_dir(1)))
    assert a["checkpoint_enabled"] is False
    assert a["output_language"] == "Chinese" and a["data_vendors"]["core_stock_apis"] == "a_stock"
    assert (a["llm_provider"], a["deep_think_llm"], a["quick_think_llm"]) == ("openai", "gpt-5.4", "gpt-5.4-mini")
    assert a["data_cache_dir"] == b["data_cache_dir"]  # 公开行情缓存可共享


def test_engine_config_rejects_bad_user_id(env):
    with pytest.raises(ValueError):
        build_engine_config(env[0], "../1", MODELS)


# ---------------------------------------------------------------------------
# 成功路径
# ---------------------------------------------------------------------------


def test_research_completes_and_stores_engine_output_verbatim(env):
    settings, db = env
    runner = make_runner(env)
    job = runner.submit(1, "sh600519")
    assert (job.code, job.stock_name, job.trade_date, job.status) == ("600519", "贵州茅台", date(2026, 11, 12), "queued")

    runner.run_job(job)

    engine = FakeEngine.instances[0]
    assert engine.prepared == ("600519", "2026-11-12") and engine.closed
    assert engine.config["results_dir"].startswith(str(settings.user_dir(1)))

    with db.session() as s:
        r = repo.get_report(s, 1, job.report_id)
        stored = repo.report_state(r)
    assert (r.status, r.rating, r.stock_name, r.missing_data_count) == ("completed", "Underweight", "贵州茅台", 2)
    assert stored["engine"]["final_trade_decision"] == RAW_DECISION   # 一字不差
    meta = stored["meta"]
    assert meta["quote"] == {
        "price": "1407.01", "status": "live", "status_label": "实时",
        "quote_time": "2026-11-12 13:59:58", "source": "腾讯财经", "note": "行情时间 2026-11-12 13:59:58。",
    }
    assert meta["models"] == {"provider": "openai", "deep": "gpt-5.4", "quick": "gpt-5.4-mini",
                              "quick_thinking": None, "deep_thinking": None}
    assert meta["rating_disclaimer"] == RATING_DISCLAIMER and "未经充分验证" in RATING_DISCLAIMER
    assert {"started_at", "finished_at", "stats"} <= set(meta)
    assert meta["data_quality_summary"] == "数据基本完整"

    assert job.status == "completed" and job.tracker.is_complete
    assert job.tracker.completed_stages[0] == "market"  # 第一块只有技术面
    assert set(job.tracker.completed_stages) == {
        "market", "social", "news", "fundamentals", "policy", "hot_money", "lockup",
        "quality_gate", "debate", "trader", "risk", "pm"}


def test_default_trade_date_is_beijing_date(env):
    # 芝加哥 11-11 晚上 = 北京 11-12 白天
    from datetime import timedelta, timezone

    chicago_evening = datetime(2026, 11, 11, 23, 0, tzinfo=timezone(timedelta(hours=-6)))
    runner = make_runner(env)
    runner.clock = lambda: chicago_evening.astimezone(BEIJING)
    assert runner.submit(1, "600519").trade_date == date(2026, 11, 12)


def test_question_answered_after_research(env):
    _, db = env
    seen = {}

    def answer(stored, q):
        seen["q"], seen["decision"] = q, stored["engine"]["final_trade_decision"]
        return "报告中提到的主要风险是估值偏高。"

    runner = make_runner(env, answer_question=answer)
    job = runner.submit(1, "600519", question="  主要风险是什么？ ")
    runner.run_job(job)
    assert seen == {"q": "主要风险是什么？", "decision": RAW_DECISION}
    with db.session() as s:
        qs = repo.list_questions(s, 1, job.report_id)
    assert [(q.question, q.answer, q.model) for q in qs] == [("主要风险是什么？", "报告中提到的主要风险是估值偏高。", "gpt-5.4-mini")]


def test_question_failure_does_not_fail_report(env):
    _, db = env

    def boom(stored, q):
        raise TimeoutError()

    runner = make_runner(env, answer_question=boom)
    job = runner.submit(1, "600519", question="风险？")
    runner.run_job(job)
    with db.session() as s:
        assert repo.get_report(s, 1, job.report_id).status == "completed"
        assert "可以在报告页重新提问" in repo.list_questions(s, 1, job.report_id)[0].answer


# ---------------------------------------------------------------------------
# 排队与隔离
# ---------------------------------------------------------------------------


def test_one_active_research_per_user(env):
    runner = make_runner(env)
    runner.submit(1, "600519")
    with pytest.raises(ResearchError, match="已经有一个研究"):
        runner.submit(1, "000001")
    runner.submit(2, "000001")  # 别人不受影响


def test_new_research_allowed_after_previous_finishes(env):
    runner = make_runner(env)
    runner.run_job(runner.submit(1, "600519"))
    runner.submit(1, "000001")


def test_queue_limit(env):
    runner = make_runner(env, max_queue=1)
    runner.submit(1, "600519")
    with pytest.raises(ResearchError, match="排队的研究比较多"):
        runner.submit(2, "000001")


def test_queue_position(env):
    runner = make_runner(env)
    a, b = runner.submit(1, "600519"), runner.submit(2, "000001")
    assert (runner.queue_position(a), runner.queue_position(b)) == (0, 1)
    runner.run_job(a)
    assert (runner.queue_position(a), runner.queue_position(b)) == (-1, 0)


def test_job_lookup_is_user_scoped(env):
    runner = make_runner(env)
    job = runner.submit(1, "600519")
    assert runner.job_for(1, job.report_id) is job
    assert runner.job_for(2, job.report_id) is None
    assert runner.active_job(2) is None


@pytest.mark.parametrize("code,reason", [("00700", "港股"), ("510300", "不支持基金"), ("", "请输入")])
def test_invalid_code_rejected_before_anything_runs(env, code, reason):
    runner = make_runner(env)
    with pytest.raises(ResearchError, match=reason):
        runner.submit(1, code)
    assert runner.quotes.calls == []


def test_question_too_long(env):
    with pytest.raises(ResearchError, match="不能超过"):
        make_runner(env).submit(1, "600519", question="问" * 501)


# ---------------------------------------------------------------------------
# 失败路径
# ---------------------------------------------------------------------------


class AuthenticationError(Exception):
    pass


class RateLimitError(Exception):
    pass


def test_engine_failure_marks_report_failed_with_friendly_text(env):
    _, db = env
    runner = make_runner(env, engine_kwargs={"fail": AuthenticationError("Incorrect API key provided: sk-abc123")})
    job = runner.submit(1, "600519")
    runner.run_job(job)
    with db.session() as s:
        r = repo.get_report(s, 1, job.report_id)
    assert r.status == "failed" and "API Key 无效" in r.error_message
    assert "sk-abc123" not in r.error_message
    assert job.status == "failed" and job.tracker.error == r.error_message
    assert FakeEngine.instances[0].closed       # 失败也要关闭引擎


def test_missing_final_decision_is_failure(env):
    _, db = env
    runner = make_runner(env, engine_kwargs={"chunks": [{"market_report": "x"}]})
    job = runner.submit(1, "600519")
    runner.run_job(job)
    with db.session() as s:
        assert repo.get_report(s, 1, job.report_id).status == "failed"


@pytest.mark.parametrize(
    "exc,expected",
    [
        (RuntimeError("未找到 openai 的 API Key。请在 .env 文件……"), "缺少 API Key"),
        (AuthenticationError("401"), "API Key 无效"),
        (RateLimitError("429"), "额度不足"),
        (RuntimeError("Error code: 429 insufficient_quota"), "额度不足"),
        (TimeoutError(), "超时"),
        (ConnectionError(), "网络连接失败"),
        (ValueError("weird"), "研究过程中出现问题"),
    ],
)
def test_friendly_error(exc, expected):
    assert expected in friendly_error(exc)


def test_worker_thread_runs_jobs(env):
    settings, db = env
    runner = ResearchRunner(db, settings, quotes=FakeQuotes(), models=MODELS,
                            engine_factory=lambda cfg, cb: FakeEngine(cfg, cb), clock=lambda: NOW)
    job = runner.submit(1, "600519")
    deadline = time.time() + 10
    while job.status in ("queued", "running") and time.time() < deadline:
        time.sleep(0.05)
    assert job.status == "completed"


def test_interrupted_reports_marked_failed_on_startup(env):
    _, db = env
    runner = make_runner(env)
    job = runner.submit(1, "600519")  # 没有执行，模拟进程退出
    with db.session() as s:
        assert repo.mark_interrupted_reports(s) == 1
    with db.session() as s:
        r = repo.get_report(s, 1, job.report_id)
    assert r.status == "failed" and "服务重启" in r.error_message


# ---------------------------------------------------------------------------
# 追问与 AI 风险解释（LLM 模拟）
# ---------------------------------------------------------------------------


STORED = {"engine": final_state(), "meta": {"code": "600519", "stock_name": "贵州茅台", "trade_date": "2026-11-12",
          "quote": {"price": "1407.01", "status_label": "实时", "quote_time": "2026-11-12 13:59:58", "source": "腾讯财经"}}}


def test_report_context_contains_sections_and_quote():
    ctx = followup.build_report_context(STORED)
    assert "贵州茅台（600519）" in ctx and "1407.01 元（实时" in ctx
    assert "## 最终决策" in ctx and RAW_DECISION in ctx
    assert "## 看多观点\n多头：护城河" in ctx and "## 看空观点\n空头：估值" in ctx
    assert ctx.index("最终决策") < ctx.index("基本面分析")


def test_report_context_truncates_long_sections():
    long = {"engine": final_state(market_report="长" * 10000), "meta": {}}
    ctx = followup.build_report_context(long)
    assert "本节过长" in ctx and len(ctx) < followup.MAX_CONTEXT_CHARS + 1000


def test_ask_about_report_prompt_rules():
    seen = {}

    def invoke(messages):
        seen["messages"] = messages
        return "  回答  "

    assert followup.ask_about_report(invoke, STORED, "风险？") == "回答"
    system, human = seen["messages"][0][1], seen["messages"][1][1]
    assert "报告中没有提到" in system and "不要编造" in system
    assert "不要给出买入、卖出" in system and "未经充分验证" in system
    assert human.endswith("风险？") and RAW_DECISION in human


def test_ask_requires_question():
    with pytest.raises(ValueError):
        followup.ask_about_report(lambda m: "", STORED, "  ")


def test_explain_risk_passes_only_computed_numbers():
    from family_app.portfolio.calculations import PositionInput, value_portfolio
    from family_app.risk.rules import assess

    q = Quote("600519", "贵州茅台", Decimal("1408.01"), None, None, NOW, "腾讯财经", QuoteStatus.LIVE, "", NOW)
    summary = value_portfolio([PositionInput("600519", "贵州茅台", 100, Decimal("1400.5"))], {"600519": q})
    report = assess(summary, {})
    seen = {}

    def invoke(messages):
        seen["m"] = messages
        return "解释"

    assert followup.explain_risk_with_ai(invoke, summary, report) == "解释"
    system, facts = seen["m"][0][1], seen["m"][1][1]
    assert "不要自己计算新的数字" in system and "不是预测" in system and "不要给出买入" in system
    assert "140,801.00" in facts and "100.00%" in facts and "行业未知：100.00%" in facts
    assert "全部持仓下跌 10.00%：账面损失约 14,080.10 元" in facts


def test_add_question_is_user_scoped(env):
    _, db = env
    runner = make_runner(env)
    job = runner.submit(1, "600519")
    with db.session() as s:
        with pytest.raises(repo.NotFound):
            repo.add_question(s, 2, job.report_id, question="偷看", answer="x")
        with pytest.raises(repo.NotFound):
            repo.list_questions(s, 2, job.report_id)
        with pytest.raises(repo.InputError):
            repo.add_question(s, 1, job.report_id, question="  ", answer="x")


# ---------------------------------------------------------------------------
# 取消研究
# ---------------------------------------------------------------------------


def test_cancel_queued_job_never_calls_engine(env):
    from family_app.research.runner import CANCELLED_MESSAGE

    _, db = env
    runner = make_runner(env)
    job = runner.submit(1, "600519")
    assert runner.cancel(1, job.report_id) == "cancelled"
    runner.run_job(job)  # worker 之后取到它也不会执行
    assert FakeEngine.instances == []
    with db.session() as s:
        r = repo.get_report(s, 1, job.report_id)
    assert (r.status, r.error_message) == ("failed", CANCELLED_MESSAGE)
    assert runner.active_job(1) is None
    runner.submit(1, "000001")  # 取消后可以马上发起新的研究


def test_cancel_running_job_stops_before_next_step(env):
    from family_app.research.runner import CANCELLED_MESSAGE

    _, db = env
    holder = {}

    def factory(cfg, cb):
        engine = FakeEngine(cfg, cb)
        inner = engine.graph.stream

        def stream(init, **args):
            for i, chunk in enumerate(inner(init, **args)):
                yield chunk
                if i == 0:
                    assert holder["runner"].cancel(1, holder["job"].report_id) == "cancelling"

        engine.graph.stream = stream
        return engine

    settings, _ = env
    runner = ResearchRunner(db, settings, quotes=FakeQuotes(), models=MODELS, engine_factory=factory,
                            clock=lambda: NOW, start_worker=False)
    job = runner.submit(1, "600519")
    holder.update(runner=runner, job=job)
    runner.run_job(job)

    engine = FakeEngine.instances[0]
    assert engine.closed and engine.log_states_dict == {}  # 没有走到 finalize
    with db.session() as s:
        r = repo.get_report(s, 1, job.report_id)
    assert r.status == "failed" and r.error_message.startswith(CANCELLED_MESSAGE) and "不会退回" in r.error_message
    assert job.status == "failed" and runner.active_job(1) is None
    assert job.tracker.completed_stages == ["market"]


def test_cancel_check_callback_interrupts_model_call():
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    from family_app.research.runner import ResearchCancelled, ResearchJob, _cancel_check

    job = ResearchJob(1, 1, "600519", "", date(2026, 11, 12), "", tracker=None, submitted_at=NOW)
    llm = FakeListChatModel(responses=["ok", "ok"])
    cb = _cancel_check(job)
    assert llm.invoke("hi", config={"callbacks": [cb]}).content == "ok"
    job.cancel_requested = True
    with pytest.raises(ResearchCancelled):
        llm.invoke("hi", config={"callbacks": [cb]})


def test_cancel_only_own_active_job(env):
    runner = make_runner(env)
    job = runner.submit(1, "600519")
    with pytest.raises(ResearchError):
        runner.cancel(2, job.report_id)  # 别人的
    with pytest.raises(ResearchError):
        runner.cancel(1, 999)  # 不存在
    assert job.status == "queued" and not job.cancel_requested
    runner.run_job(job)
    with pytest.raises(ResearchError):
        runner.cancel(1, job.report_id)  # 已结束
    assert job.status == "completed"


# ---------------------------------------------------------------------------
# 简单 / 深度分析
# ---------------------------------------------------------------------------


def test_quick_mode_uses_core_analysts_and_quick_model(env):
    from family_app.research.runner import ANALYSTS_KEY

    _, db = env
    runner = make_runner(env)
    job = runner.submit(1, "600519", mode="quick")
    assert job.mode == "quick" and job.meta["mode"] == "quick"
    assert job.meta["analysts"] == ["market", "social", "news", "fundamentals"]
    assert job.meta["models"]["deep"] == "gpt-5.4-mini"  # 决策也用快速模型
    with db.session() as s:
        r = repo.get_report(s, 1, job.report_id)
    assert (r.deep_model, r.quick_model) == ("gpt-5.4-mini", "gpt-5.4-mini")
    runner.run_job(job)
    cfg = FakeEngine.instances[0].config
    assert cfg[ANALYSTS_KEY] == ["market", "social", "news", "fundamentals"]
    assert cfg["deep_think_llm"] == "gpt-5.4-mini"
    with db.session() as s:
        assert repo.get_report(s, 1, job.report_id).status == "completed"


def test_deep_mode_is_default_and_uses_all_analysts(env):
    from family_app.research.runner import ANALYSTS_KEY

    runner = make_runner(env)
    job = runner.submit(1, "600519")
    assert job.mode == "deep" and job.meta["models"]["deep"] == "gpt-5.4"
    runner.run_job(job)
    cfg = FakeEngine.instances[0].config
    assert len(cfg[ANALYSTS_KEY]) == 7 and cfg["deep_think_llm"] == "gpt-5.4"


def test_unknown_mode_rejected_without_consuming_quota(env):
    from family_app import quotas

    _, db = env
    runner = make_runner(env)
    with pytest.raises(ResearchError, match="简单分析或深度分析"):
        runner.submit(1, "600519", mode="turbo")
    assert quotas.usage_today(db, 1, "research")[0] == 0


def test_default_engine_factory_passes_selected_analysts(monkeypatch):
    from tradingagents.graph import trading_graph

    from family_app.research.runner import ANALYSTS_KEY, default_engine_factory

    seen = {}

    class Fake:
        def __init__(self, selected_analysts, debug, config, callbacks):
            seen.update(analysts=selected_analysts, config=config)

    monkeypatch.setattr(trading_graph, "TradingAgentsGraph", Fake)
    cfg = {"x": 1, ANALYSTS_KEY: ["market", "news"]}
    default_engine_factory(cfg, [])
    assert seen["analysts"] == ["market", "news"] and ANALYSTS_KEY not in seen["config"]
    assert ANALYSTS_KEY in cfg  # 不改调用方的字典
    default_engine_factory({"x": 1}, [])
    assert len(seen["analysts"]) == 7


def test_quick_mode_deep_thinking_follows_quick_tier():
    from family_app.research.modes import QUICK, DEEP, models_for

    m = ModelChoice("deepseek", "deepseek-v4-pro", "deepseek-flash", None, "disabled", None)
    q = models_for(QUICK, m)
    assert (q.deep_model, q.deep_thinking) == ("deepseek-flash", "disabled")
    assert models_for(DEEP, m) is m
