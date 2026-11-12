"""多用户同时提交研究：排队、串行执行、持久化、资源限制。

用真实的后台 worker 线程和真实的 SQLite 文件数据库，只把研究引擎换成一个会「运行一段时间」
的模拟版本（不调用模型、不联网）。
"""

import threading
import time
from datetime import datetime
from decimal import Decimal

import pytest

from family_app.database import repositories as repo
from family_app.database.session import Database
from family_app.market.quotes import Quote, QuoteStatus
from family_app.market.session import BEIJING
from family_app.research.config import ModelChoice
from family_app.research.runner import ResearchError, ResearchRunner
from family_app.settings import load_settings

NOW = datetime(2026, 11, 12, 10, tzinfo=BEIJING)


class Quotes:
    def get_quote(self, code):
        return Quote(code, "测试", Decimal("10"), None, None, NOW, "腾讯财经", QuoteStatus.LIVE, "", NOW)


class SlowEngine:
    """记录同时有几个研究在跑；每个研究运行 run_seconds。"""

    lock = threading.Lock()
    active = 0
    peak = 0
    order: list[str] = []
    run_seconds = 0.3

    def __init__(self, config, callbacks):
        self.config = config
        self.log_states_dict = {}
        engine = self

        class G:
            def stream(self, init, **args):
                with SlowEngine.lock:
                    SlowEngine.active += 1
                    SlowEngine.peak = max(SlowEngine.peak, SlowEngine.active)
                    SlowEngine.order.append(engine.code)
                time.sleep(SlowEngine.run_seconds)
                with SlowEngine.lock:
                    SlowEngine.active -= 1
                yield {"final_trade_decision": "**Rating**: Hold\n\n测试", "company_of_interest": engine.code}

        self.graph = G()

    def prepare_graph_run(self, code, trade_date, callbacks=None):
        self.code = code
        return {}, {}, None

    def finalize_graph_run(self, code, trade_date, state):
        self.log_states_dict[trade_date] = dict(state)
        return "Hold"

    def close_graph_run(self):
        pass


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("FAMILY_DAILY_RESEARCH_LIMIT", "50")
    SlowEngine.active = SlowEngine.peak = 0
    SlowEngine.order = []
    settings = load_settings(env={"FAMILY_DATA_DIR": str(tmp_path / "fam")})
    db = Database.from_settings(settings)
    db.create_all()
    with db.session() as s:
        ids = [repo.create_user(s, username=f"user{i}", display_name=f"成员{i}", password_hash="x").id for i in range(4)]
    return settings, db, ids


def make_runner(settings, db, **kw):
    return ResearchRunner(db, settings, quotes=Quotes(), models=ModelChoice("deepseek", "d", "q", None),
                          engine_factory=lambda c, cb: SlowEngine(c, cb), clock=lambda: NOW, **kw)


def wait_all(jobs, timeout=15):
    deadline = time.time() + timeout
    while any(j.status in ("queued", "running") for j in jobs) and time.time() < deadline:
        time.sleep(0.02)


def test_simultaneous_submissions_run_one_at_a_time_in_order(env):
    settings, db, ids = env
    runner = make_runner(settings, db)
    codes = ["600519", "000001", "300750"]
    jobs, errors, barrier = [None] * 3, [], threading.Barrier(3)

    def submit(i):
        barrier.wait()
        try:
            jobs[i] = runner.submit(ids[i], codes[i])
        except Exception as e:  # pragma: no cover - 失败时让断言给出原因
            errors.append(e)

    threads = [threading.Thread(target=submit, args=(i,)) for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []

    # 刚提交时：一个在跑或排第一，另外两个在排队
    positions = sorted(runner.queue_position(j) for j in jobs)
    assert positions == [0, 1, 2]

    wait_all(jobs)
    assert [j.status for j in jobs] == ["completed"] * 3
    assert SlowEngine.peak == 1                                   # 从不并发
    assert sorted(SlowEngine.order) == sorted(codes)
    # 执行顺序 = 提交顺序（以报告编号为准）
    by_id = sorted(jobs, key=lambda j: j.report_id)
    assert SlowEngine.order == [j.code for j in by_id]

    # 持久化：每个人的报告都已完成入库，且只属于自己
    with db.session() as s:
        for uid, job in zip(ids, jobs):
            r = repo.get_report(s, uid, job.report_id)
            assert (r.status, r.rating, r.code) == ("completed", "Hold", job.code)
            assert repo.report_state(r)["engine"]["company_of_interest"] == job.code
            assert len(repo.list_reports(s, uid)) == 1


def test_same_user_double_submit_from_two_tabs_creates_one_job(env):
    settings, db, ids = env
    runner = make_runner(settings, db, start_worker=False)
    results, barrier = [], threading.Barrier(5)

    def tab():
        barrier.wait()
        try:
            results.append(runner.submit(ids[0], "600519"))
        except ResearchError as e:
            results.append(e)

    threads = [threading.Thread(target=tab) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(not isinstance(r, Exception) for r in results) == 1
    with db.session() as s:
        assert len(repo.list_reports(s, ids[0])) == 1   # 没有留下多余的失败记录


def test_queue_limit_under_load(env):
    settings, db, ids = env
    runner = make_runner(settings, db, start_worker=False, max_queue=3)
    for uid in ids[:3]:
        runner.submit(uid, "600519")
    with pytest.raises(ResearchError, match="排队的研究比较多"):
        runner.submit(ids[3], "600519")


def test_restart_marks_queued_and_running_as_interrupted(env):
    settings, db, ids = env
    SlowEngine.run_seconds = 1.0
    try:
        runner = make_runner(settings, db)
        jobs = [runner.submit(uid, "600519") for uid in ids[:3]]
        deadline = time.time() + 5
        while jobs[0].status != "running" and time.time() < deadline:
            time.sleep(0.02)
        # 模拟进程被杀：新进程启动时调用 mark_interrupted_reports
        fresh = Database.from_settings(settings)
        with fresh.session() as s:
            n = repo.mark_interrupted_reports(s)
        assert n == 3
        with fresh.session() as s:
            for uid, job in zip(ids, jobs):
                r = repo.get_report(s, uid, job.report_id)
                assert r.status == "failed" and "服务重启" in r.error_message
    finally:
        SlowEngine.run_seconds = 0.3
