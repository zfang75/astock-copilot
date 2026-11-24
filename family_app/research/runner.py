"""研究队列：调用原项目的 TradingAgentsGraph，结果按用户保存到数据库。

执行方式与原版 Web（web/runner.py）相同：``prepare_graph_run`` → 逐块
``graph.stream`` → ``finalize_graph_run``。区别：

- **全局只跑一个研究**，其余排队。原项目的数据层配置是进程级全局变量
  （dataflows/config.py），并发研究会互相覆盖；串行也避免东财限流被打爆、控制 LLM 费用。
- **每人同一时间最多一个研究**（排队中或进行中）。
- **不改写引擎输出**：不调用 web/stock_display.normalize_report_state_mentions。
  股票名称来自行情数据源，单独存一列。
- 报错只给家人看通俗中文，技术细节进服务端日志。

保存到 ``ResearchReport.state_json`` 的结构::

    {"engine": <finalize_graph_run 写出的同一份状态，见 TradingAgentsGraph._log_state>,
     "meta":   {code, stock_name, trade_date, question, quote, models, stats, started_at, finished_at}}
"""

from __future__ import annotations

import logging
import os
import queue
import threading
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Callable

from family_app.database import repositories as repo
from family_app.database.session import Database
from family_app.database.types import utcnow
from family_app.market.codes import normalize_stock_code
from family_app.market.quotes import QuoteService
from family_app.market.session import beijing_now
from family_app.research.config import ModelChoice, build_engine_config, load_model_choice
from family_app.research.modes import ALL_ANALYSTS, DEFAULT_MODE, MODES, ResearchMode, get_mode, models_for
from family_app.settings import FamilySettings

logger = logging.getLogger(__name__)

MAX_QUEUE = 5
KEEP_FINISHED_JOBS = 50

RATING_DISCLAIMER = (
    "评级（积极 / 偏积极 / 中性 / 偏谨慎 / 谨慎）是多智能体模型的研究意见，"
    "未经充分验证，不能直接作为交易指令。"
)

EngineFactory = Callable[[dict, list], Any]


class ResearchError(Exception):
    """提交研究失败。消息可直接展示给用户。"""


CANCELLED_MESSAGE = "你取消了这次研究。"
CANCELLED_RUNNING_NOTE = "已经调用过的模型费用不会退回。"


class ResearchCancelled(Exception):
    """用户取消了正在进行的研究。由引擎回调在下一次模型 / 工具调用前抛出。"""


def _cancel_check(job: "ResearchJob"):
    """LangChain 回调：每次调用模型或数据工具之前检查是否已请求取消。

    ``raise_error = True`` 让回调里抛的异常真正中断引擎（默认会被 LangChain 吞掉只记日志）。
    工具节点可能把工具里的异常转成文字交回模型，所以模型调用前也要查——两处都查，取消在几秒内生效。
    """
    from langchain_core.callbacks import BaseCallbackHandler

    class CancelCheck(BaseCallbackHandler):
        raise_error = True
        run_inline = True

        def _check(self) -> None:
            if job.cancel_requested:
                raise ResearchCancelled()

        def on_llm_start(self, *args, **kwargs):
            self._check()

        def on_chat_model_start(self, *args, **kwargs):
            self._check()

        def on_tool_start(self, *args, **kwargs):
            self._check()

    return CancelCheck()


@dataclass
class ResearchJob:
    report_id: int
    user_id: int
    code: str
    stock_name: str
    trade_date: date
    question: str
    tracker: Any  # web.progress.ProgressTracker
    submitted_at: datetime
    status: str = "queued"  # queued / running / completed / failed
    error: str = ""
    meta: dict = field(default_factory=dict)
    cancel_requested: bool = False
    mode: str = "deep"  # quick / deep，见 family_app/research/modes.py


def skip_mootdx_probe() -> None:
    """``FAMILY_SKIP_MOOTDX=1`` 时，研究开始前把通达信标记为不可用，直接走新浪等 HTTP 数据源。

    通达信（TCP 7709）在海外等网络下连不上时，原项目每次都要逐台探测十几台服务器
    （本机实测 144～176 秒）才降级；探测结果只缓存 5 分钟，所以几乎每次研究都要重探。
    能直连通达信的服务器（例如国内）不要开：通达信还提供财务快照、股东数据等新浪没有的内容。
    """
    if os.environ.get("FAMILY_SKIP_MOOTDX") != "1":
        return
    from tradingagents.dataflows import a_stock

    a_stock.disable_mootdx("服务器所在网络连不上通达信协议，部署时设置了 FAMILY_SKIP_MOOTDX=1")


ANALYSTS_KEY = "family_selected_analysts"


def default_engine_factory(config: dict, callbacks: list) -> Any:
    from tradingagents.graph.trading_graph import TradingAgentsGraph

    config = dict(config)
    analysts = config.pop(ANALYSTS_KEY, None) or list(ALL_ANALYSTS)
    return TradingAgentsGraph(selected_analysts=analysts, debug=False, config=config, callbacks=callbacks)


def friendly_error(exc: BaseException) -> str:
    """把异常翻译成家人看得懂的话。不暴露 key、路径、堆栈。"""
    name = type(exc).__name__
    text = str(exc)
    if "API Key" in text or ("api_key" in text.lower() and "not" in text.lower()):
        return "模型服务还没有配置好（缺少 API Key），请联系管理员。"
    if name in ("AuthenticationError", "PermissionDeniedError"):
        return "模型服务的 API Key 无效或没有权限，请联系管理员。"
    if name == "RateLimitError" or "insufficient_quota" in text:
        return "模型服务额度不足或请求太频繁，请稍后再试，或联系管理员。"
    if name in ("APITimeoutError", "Timeout", "ReadTimeout", "TimeoutError", "_SDKTimeout"):
        return "模型服务响应超时，请稍后重试。"
    if name in ("APIConnectionError", "ConnectionError", "ConnectError"):
        return "网络连接失败，暂时无法完成研究，请稍后重试。"
    if name == "NotFoundError" or "model_not_found" in text:
        return "配置的模型不可用，请联系管理员检查模型名称。"
    return "研究过程中出现问题，没有生成报告。请稍后重试；如果一直失败，请联系管理员。"


def _stage_texts(chunk: dict) -> dict[str, str]:
    """从一块完整状态里取出各阶段的产出（与 web/progress.PIPELINE_STAGES 对应）。"""
    out = {}
    for stage_id, key in (
        ("market", "market_report"),
        ("social", "sentiment_report"),
        ("news", "news_report"),
        ("fundamentals", "fundamentals_report"),
        ("policy", "policy_report"),
        ("hot_money", "hot_money_report"),
        ("lockup", "lockup_report"),
        ("quality_gate", "data_quality_summary"),
        ("trader", "trader_investment_plan"),
        ("pm", "final_trade_decision"),
    ):
        v = chunk.get(key)
        if isinstance(v, str) and v.strip():
            out[stage_id] = v
    for stage_id, key in (("debate", "investment_debate_state"), ("risk", "risk_debate_state")):
        d = chunk.get(key)
        if isinstance(d, dict) and isinstance(d.get("judge_decision"), str) and d["judge_decision"].strip():
            out[stage_id] = d["judge_decision"]
    return out


def _active_missing_count(engine_state: dict) -> int:
    tasks = engine_state.get("missing_data_tasks") or []
    return sum(1 for t in tasks if isinstance(t, dict) and t.get("status") == "active")


class ResearchRunner:
    def __init__(
        self,
        db: Database,
        settings: FamilySettings,
        *,
        quotes: QuoteService | None = None,
        models: ModelChoice | None = None,
        engine_factory: EngineFactory = default_engine_factory,
        answer_question: Callable[[dict, str], str] | None = None,
        clock: Callable[[], datetime] = beijing_now,
        max_queue: int = MAX_QUEUE,
        start_worker: bool = True,
    ):
        self.db = db
        self.settings = settings
        self.quotes = quotes or QuoteService()
        self.models = models or load_model_choice()
        self.engine_factory = engine_factory
        self.answer_question = answer_question
        self.clock = clock
        self.max_queue = max_queue
        self._jobs: dict[int, ResearchJob] = {}
        self._order: list[int] = []
        self._lock = threading.Lock()
        self._reserved: set[int] = set()  # 正在提交中的用户，防止连点产生两个研究
        self._queue: queue.Queue[int] = queue.Queue()
        self._worker: threading.Thread | None = None
        if start_worker:
            self._worker = threading.Thread(target=self._loop, name="family-research", daemon=True)
            self._worker.start()

    # ------------------------------------------------------------------ 提交与查询

    def submit(
        self, user_id: int, code: str, question: str = "", trade_date: date | None = None, mode: str = DEFAULT_MODE,
    ) -> ResearchJob:
        if mode not in MODES:
            raise ResearchError("请选择简单分析或深度分析。")
        try:
            code = normalize_stock_code(code)
        except ValueError as e:
            raise ResearchError(str(e)) from None
        question = (question or "").strip()
        if len(question) > repo.MAX_QUESTION_LENGTH:
            raise ResearchError(f"问题不能超过 {repo.MAX_QUESTION_LENGTH} 个字。")

        with self._lock:
            if user_id in self._reserved or self._active_for(user_id) is not None:
                raise ResearchError("你已经有一个研究在排队或进行中，请等它完成后再开始新的研究。")
            if self._pending_count() + len(self._reserved) >= self.max_queue:
                raise ResearchError("现在排队的研究比较多，请过几分钟再试。")
            self._reserved.add(user_id)
        try:
            return self._submit_reserved(user_id, code, question, trade_date, MODES[mode])
        finally:
            with self._lock:
                self._reserved.discard(user_id)

    def _submit_reserved(
        self, user_id: int, code: str, question: str, trade_date: date | None, mode: ResearchMode,
    ) -> ResearchJob:
        from web.progress import ProgressTracker

        from family_app import quotas

        try:
            quotas.consume(self.db, user_id, "research")
        except quotas.QuotaExceeded as e:
            raise ResearchError(str(e)) from None

        now = self.clock()
        # 默认按北京日期研究「今天」：原版 Web 用主机本地日期，海外晚上会误判成复盘历史
        trade_date = trade_date or now.date()
        quote = self.quotes.get_quote(code)
        models = models_for(mode, self.models)
        meta = {
            "code": code,
            "stock_name": quote.name,
            "trade_date": trade_date.isoformat(),
            "question": question,
            "quote": {
                "price": str(quote.price) if quote.price is not None else None,
                "status": quote.status.value,
                "status_label": quote.status_label,
                "quote_time": quote.quote_time.strftime("%Y-%m-%d %H:%M:%S") if quote.quote_time else None,
                "source": quote.source,
                "note": quote.note,
            },
            "mode": mode.key,
            "analysts": list(mode.analysts),
            "models": {
                "provider": models.provider,
                "deep": models.deep_model,
                "quick": models.quick_model,
                "quick_thinking": models.quick_thinking,
                "deep_thinking": models.deep_thinking,
            },
            "rating_disclaimer": RATING_DISCLAIMER,
        }

        with self.db.session() as s:
            report = repo.create_report(
                s,
                user_id,
                code=code,
                stock_name=quote.name,
                trade_date=trade_date,
                question=question,
                llm_provider=models.provider,
                deep_model=models.deep_model,
                quick_model=models.quick_model,
            )
            report_id = report.id

        tracker = ProgressTracker(ticker=code, trade_date=trade_date.isoformat())
        job = ResearchJob(
            report_id=report_id,
            user_id=user_id,
            code=code,
            stock_name=quote.name,
            trade_date=trade_date,
            question=question,
            tracker=tracker,
            submitted_at=now,
            meta=meta,
            mode=mode.key,
        )
        with self._lock:
            self._jobs[report_id] = job
            self._order.append(report_id)
            self._prune_finished()
        self._queue.put(report_id)
        return job

    def job_for(self, user_id: int, report_id: int) -> ResearchJob | None:
        """只返回本人的任务。别人的任务与不存在一样返回 None。"""
        with self._lock:
            job = self._jobs.get(report_id)
            return job if job is not None and job.user_id == user_id else None

    def active_job(self, user_id: int) -> ResearchJob | None:
        with self._lock:
            return self._active_for(user_id)

    def queue_position(self, job: ResearchJob) -> int:
        """0 = 正在进行；1 = 下一个；以此类推。已结束返回 -1。"""
        with self._lock:
            pending = [rid for rid in self._order if self._jobs[rid].status in ("queued", "running")]
            return pending.index(job.report_id) if job.report_id in pending else -1

    def cancel(self, user_id: int, report_id: int) -> str:
        """取消本人排队中或进行中的研究。

        返回 ``"cancelled"``（排队中，立即取消，不会调用模型）或 ``"cancelling"``（进行中，
        在下一次模型 / 数据工具调用前停止）。别人的任务、不存在、已结束的一律报同一个错误。
        取消的研究仍计入当天的研究次数。
        """
        with self._lock:
            job = self._jobs.get(report_id)
            if job is None or job.user_id != user_id or job.status not in ("queued", "running"):
                raise ResearchError("没有找到进行中的研究，可能已经结束了。")
            job.cancel_requested = True
            if job.status == "running":
                return "cancelling"
            job.status = "failed"
            job.error = CANCELLED_MESSAGE
        # 排队中：worker 取到它时看到状态不是 queued，会直接跳过
        with self.db.session() as s:
            repo.fail_report(s, user_id, report_id, error_message=CANCELLED_MESSAGE)
        job.tracker.mark_error(CANCELLED_MESSAGE)
        return "cancelled"

    def _active_for(self, user_id: int) -> ResearchJob | None:
        for rid in self._order:
            j = self._jobs[rid]
            if j.user_id == user_id and j.status in ("queued", "running"):
                return j
        return None

    def _pending_count(self) -> int:
        return sum(1 for j in self._jobs.values() if j.status in ("queued", "running"))

    # ------------------------------------------------------------------ 执行

    def _loop(self) -> None:
        while True:
            rid = self._queue.get()
            try:
                with self._lock:
                    job = self._jobs.get(rid)
                if job is not None and job.status == "queued":
                    if self._user_active(job.user_id):
                        self.run_job(job)
                    else:
                        self._cancel(job, "账户已停用，这次研究已取消。")
            except Exception:  # 兜底：worker 线程不能死
                logger.exception("研究 worker 未处理的异常（报告 #%s）", rid)
            finally:
                self._queue.task_done()

    def run_job(self, job: ResearchJob) -> None:
        """同步执行一个研究。worker 线程调用；测试可以直接调用。"""
        from cli.stats_handler import StatsCallbackHandler

        tracker = job.tracker
        with self._lock:
            if job.status != "queued":  # 排队期间被取消
                return
            job.status = "running"
        skip_mootdx_probe()
        tracker.is_running = True
        tracker.mark_stage_active("market")
        started = utcnow()
        stats = StatsCallbackHandler()
        callbacks = [stats, _cancel_check(job)]
        trade_date = job.trade_date.isoformat()

        try:
            mode = get_mode(job.mode)
            config = build_engine_config(self.settings, job.user_id, models_for(mode, self.models))
            # 交给 default_engine_factory 取出来作为 selected_analysts（不会传进引擎配置）
            config[ANALYSTS_KEY] = list(mode.analysts)
            graph = self.engine_factory(config, callbacks)
            init_state, args, _ = graph.prepare_graph_run(job.code, trade_date, callbacks=callbacks)
            try:
                last: dict = {}
                done: set[str] = set()
                for chunk in graph.graph.stream(init_state, **args):
                    if job.cancel_requested:
                        raise ResearchCancelled()
                    last = chunk
                    for stage_id, text in _stage_texts(chunk).items():
                        if stage_id not in done:
                            done.add(stage_id)
                            tracker.mark_stage_done(stage_id, text)
                    s = stats.get_stats()
                    tracker.update_stats(s["llm_calls"], s["tool_calls"], s["tokens_in"], s["tokens_out"])
                if not last.get("final_trade_decision"):
                    raise RuntimeError("引擎没有返回最终决策")
                rating = graph.finalize_graph_run(job.code, trade_date, last)
                engine_state = graph.log_states_dict[trade_date]
                # 原项目落盘的状态不含质量门控结论（见 TradingAgentsGraph._log_state），单独保留
                quality = last.get("data_quality_summary") or ""
            finally:
                graph.close_graph_run()
        except Exception as exc:
            if job.cancel_requested:
                # 取消后引擎里冒出来的任何异常都按取消处理（工具节点可能把取消包装成别的错误）
                message = f"{CANCELLED_MESSAGE}{CANCELLED_RUNNING_NOTE}"
                logger.info("研究已取消（报告 #%s）", job.report_id)
            else:
                message = friendly_error(exc)
                # 只记报告编号与异常类型，不记股票代码以外的个人信息
                logger.exception("研究失败（报告 #%s，%s）", job.report_id, type(exc).__name__)
            with self.db.session() as s:
                repo.fail_report(s, job.user_id, job.report_id, error_message=message)
            with self._lock:
                job.status = "failed"
                job.error = message
            tracker.mark_error(message)
            return

        meta = dict(job.meta)
        meta.update(
            {
                "started_at": started.isoformat(),
                "finished_at": utcnow().isoformat(),
                "stats": stats.get_stats(),
                "rating": rating,
                "data_quality_summary": quality,
            }
        )
        stored = {"engine": engine_state, "meta": meta}
        with self.db.session() as s:
            repo.complete_report(
                s,
                job.user_id,
                job.report_id,
                state=stored,
                rating=rating,
                missing_data_count=_active_missing_count(engine_state),
            )

        if job.question and self.answer_question is not None:
            try:
                answer = self.answer_question(stored, job.question)
            except Exception as exc:
                logger.warning("报告 #%s 的提问回答失败：%s", job.report_id, type(exc).__name__)
                answer = f"研究已完成，但回答你的问题时出了问题：{friendly_error(exc)}可以在报告页重新提问。"
            with self.db.session() as s:
                repo.add_question(
                    s, job.user_id, job.report_id, question=job.question, answer=answer,
                    model=self.models.quick_model,
                )

        with self._lock:
            job.status = "completed"
        tracker.mark_complete(stored, rating)

    def _user_active(self, user_id: int) -> bool:
        # 排队期间账户可能被停用：执行前再核验一次，停用的不再调用模型（不再计费）
        with self.db.session() as s:
            user = repo.get_user(s, user_id)
            return user is not None and user.is_active

    def _cancel(self, job: ResearchJob, message: str) -> None:
        with self.db.session() as s:
            repo.fail_report(s, job.user_id, job.report_id, error_message=message)
        with self._lock:
            job.status = "failed"
            job.error = message
        job.tracker.mark_error(message)

    def _prune_finished(self) -> None:
        """内存里只保留最近的已结束任务（报告本身在数据库里，不受影响）。调用方持锁。"""
        finished = [rid for rid in self._order if self._jobs[rid].status in ("completed", "failed")]
        for rid in finished[:-KEEP_FINISHED_JOBS] if len(finished) > KEEP_FINISHED_JOBS else []:
            self._order.remove(rid)
            del self._jobs[rid]
