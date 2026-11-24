"""family_app.track（AI 历史准确率）：取价解析、入场 / 出场口径、统计、后台结算与页面。全部离线，预期值手算。"""

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from family_app.database import repositories as repo
from family_app.market.session import BEIJING
from family_app.track import outcomes, prices
from family_app.track.outcomes import Decision, settle, summarize
from family_app.track.service import REFRESH_SECONDS, TrackRecordService
from tests.family_app.test_family_ui import family, fake, logged_in, run_view, texts  # noqa: F401 — 夹具

# 2026-11-02（周一）起的 15 个交易日
DAYS = [date(2026, 11, 2) + timedelta(days=i) for i in range(19) if (date(2026, 11, 2) + timedelta(days=i)).weekday() < 5]


def bj(y, m, d, h, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=BEIJING)


def series(start=10.0, step=1.0, days=DAYS):
    return {d: start + i * step for i, d in enumerate(days)}


# ---------------------------------------------------------------------------
# 取价
# ---------------------------------------------------------------------------


def test_parse_bars_prefers_adjusted_and_skips_bad_rows():
    payload = {"data": {"sh600519": {"qfqday": [["2026-06-25", "1180", "1184.076", "1", "1", "1"],
                                                ["2026-06-26", "1170", "1168.630", "1", "1", "1"],
                                                ["bad"], ["2026-06-29", "x", "0", "1", "1", "1"]],
                                     "day": [["2026-06-25", "1", "1212.1", "1", "1", "1"]]}}}
    assert prices.parse_bars(payload, "sh600519") == {date(2026, 6, 25): 1184.076, date(2026, 6, 26): 1168.63}
    assert prices.parse_bars({"data": {"sh000300": {"day": [["2026-11-23", "1", "3958.29", "1", "1", "1"]]}}},
                             "sh000300") == {date(2026, 11, 23): 3958.29}
    assert prices.parse_bars({}, "sh600519") == {}


def test_symbol_and_fetch_params():
    assert [prices.symbol(c) for c in ("600519", "688981", "000001", "300750")] == [
        "sh600519", "sh688981", "sz000001", "sz300750"]
    seen = {}

    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": {"sz000001": {"qfqday": [["2026-11-20", "1", "11.5", "1", "1", "1"]]}}}

    def get(url, params=None, headers=None, timeout=None):
        seen.update(url=url, **params)
        return R()

    got = prices.fetch_closes("sz000001", date(2026, 11, 1), date(2026, 11, 23), get=get)
    assert got == {date(2026, 11, 20): 11.5}
    assert seen == {"url": prices.URL, "param": "sz000001,day,2026-11-01,2026-11-23,640,qfq"}


# ---------------------------------------------------------------------------
# 入场 / 出场口径
# ---------------------------------------------------------------------------


def dec(trade_date, completed, rating="Buy"):
    return Decision(1, 1, "600519", rating, trade_date, completed.astimezone(timezone.utc))


@pytest.mark.parametrize("trade_date, completed, expected", [
    (date(2026, 11, 3), bj(2026, 11, 3, 14, 59), date(2026, 11, 3)),   # 收盘前完成：当天收盘入场
    (date(2026, 11, 3), bj(2026, 11, 3, 15, 0), date(2026, 11, 4)),    # 收盘后完成：下一个交易日
    (date(2026, 11, 7), bj(2026, 11, 7, 10, 0), date(2026, 11, 9)),    # 周六研究：下周一
    (date(2026, 11, 3), bj(2026, 11, 5, 10, 0), date(2026, 11, 4)),    # 事后复盘分析日：分析日之后第一天
    (date(2026, 11, 20), bj(2026, 11, 20, 20, 0), None),               # 还没有下一个交易日
])
def test_entry_date(trade_date, completed, expected):
    assert outcomes.entry_date(dec(trade_date, completed), DAYS) == expected


def test_settle_literal():
    closes, bench = series(10.0, 1.0), series(100.0, 0.5)
    o = settle(dec(date(2026, 11, 3), bj(2026, 11, 3, 10)), closes, bench, 5)
    # 入场 11-03（第 2 天）11.0、出场第 7 天 11-10 收盘 16.0；基准 100.5 → 103.0
    assert (o.entry_date, o.entry_price, o.exit_date, o.exit_price) == (date(2026, 11, 3), 11.0, date(2026, 11, 10), 16.0)
    assert o.raw_return == pytest.approx(16 / 11 - 1) and o.bench_return == pytest.approx(103 / 100.5 - 1)
    assert o.alpha == pytest.approx(16 / 11 - 103 / 100.5)


def test_settle_waits_for_full_horizon_and_benchmark():
    closes, bench = series(), series(100.0, 0.5)
    d = dec(date(2026, 11, 16), bj(2026, 11, 16, 10))   # 第 11 天入场，再 5 天要到第 16 天，只有 15 天
    assert settle(d, closes, bench, 5) is None
    d = dec(date(2026, 11, 3), bj(2026, 11, 3, 10))
    short_bench = {k: v for k, v in bench.items() if k < date(2026, 11, 10)}
    assert settle(d, closes, short_bench, 5) is None     # 基准还没更新到出场日


def test_settle_suspension_counts_own_trading_days_and_bench_uses_previous_close():
    closes = {d: v for d, v in series().items() if d not in (date(2026, 11, 5), date(2026, 11, 6))}  # 停牌两天
    bench = {d: v for d, v in series(100.0, 1.0).items() if d != date(2026, 11, 12)}
    o = settle(dec(date(2026, 11, 3), bj(2026, 11, 3, 10)), closes, bench, 5)
    # 个股自己的第 5 个交易日：11-04,09,10,11,12 → 出场 11-12（收盘 18.0）；基准 11-12 缺 → 用 11-11（107）
    assert (o.exit_date, o.exit_price, o.bench_return) == (date(2026, 11, 12), 18.0, pytest.approx(107 / 101 - 1))


# ---------------------------------------------------------------------------
# 统计（口径与原项目 performance.py 一致）
# ---------------------------------------------------------------------------


def test_summarize_literal():
    rows = [
        ("Buy", "deep", 0.10, 0.02),        # 超额 +8%，看多跑赢 → 对
        ("Buy", "quick", 0.01, 0.03),       # 超额 -2% → 错
        ("Sell", "deep", -0.05, 0.01),      # 超额 -6%，看空跑输 → 对
        ("Hold", "deep", 0.02, 0.02),       # 无方向
    ]
    s = summarize(rows, 20)
    assert s.count == 4 and s.overall.directional_count == 3
    assert s.overall.direction_accuracy == pytest.approx(2 / 3)
    assert s.overall.avg_alpha == pytest.approx((0.08 - 0.02 - 0.06 + 0.0) / 4)
    assert s.overall.outperform_rate == pytest.approx(1 / 4)  # 只有 +8% 那条严格跑赢
    assert s.by_rating["Buy"].count == 2 and s.by_rating["Overweight"].count == 0
    assert s.by_mode["quick"].count == 1 and s.by_mode["deep"].count == 3
    assert s.monotonic is None and not s.meaningful   # 五档没齐；有方向的只有 3 条


def test_summarize_monotonic_when_all_tiers_present():
    tiers = ["Buy", "Overweight", "Hold", "Underweight", "Sell"]
    rows = [(r, "deep", 0.05 - 0.02 * i, 0.0) for i, r in enumerate(tiers)]
    assert summarize(rows, 5).monotonic is True
    rows[0] = ("Buy", "deep", -0.5, 0.0)
    assert summarize(rows, 5).monotonic is False
    assert summarize([("Buy", "deep", 0.1, 0.0)] * 20, 5).meaningful


@pytest.mark.parametrize("rating, alpha, hit", [
    ("Buy", 0.01, True), ("Overweight", -0.01, False), ("Hold", 0.5, None), ("Underweight", -0.01, True), ("Sell", 0.0, False),
])
def test_direction_hit(rating, alpha, hit):
    assert outcomes.direction_hit(rating, alpha) is hit if hit is not None else outcomes.direction_hit(rating, alpha) is None


# ---------------------------------------------------------------------------
# 后台结算与隔离
# ---------------------------------------------------------------------------


def add_report(family, user, code, trade_date, completed, rating="Buy", mode="deep", name=""):
    with family.db.session() as s:
        r = repo.create_report(s, user.id, code=code, trade_date=trade_date, stock_name=name or code)
        repo.complete_report(s, user.id, r.id, state={"engine": {}, "meta": {"mode": mode}}, rating=rating)
        r.completed_at = completed.astimezone(timezone.utc)
        return r.id


class FakeFetch:
    def __init__(self, data, fail=()):
        self.data, self.fail, self.calls = data, set(fail), []

    def __call__(self, sym, start, end, adjusted):
        self.calls.append((sym, start, end, adjusted))
        if sym in self.fail:
            raise ConnectionError("down")
        return dict(self.data[sym])


def make(family, data, now, fail=()):
    clock = {"now": now, "mono": 0.0}
    fetch = FakeFetch(data, fail)
    tr = TrackRecordService(family.db, fetch=fetch, clock=lambda: clock["now"], monotonic=lambda: clock["mono"],
                            background=False)
    return tr, fetch, clock


def test_settle_pending_saves_each_matured_horizon_once(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    rid = add_report(family, mom, "600519", date(2026, 11, 3), bj(2026, 11, 3, 10), rating="Buy", mode="quick")
    add_report(family, mom, "000001", date(2026, 11, 3), bj(2026, 11, 3, 10), rating=None)  # 没有评级：不结算
    data = {"sh000300": series(100.0, 0.5), "sh600519": series(10.0, 1.0)}
    tr, fetch, _ = make(family, data, bj(2026, 11, 20, 16, 0))
    assert tr.settle_pending() == 1           # 只有 5 日持有期走完了（20、60 日还没到）
    assert fetch.calls[0][0] == "sh000300" and fetch.calls[0][3] is False and fetch.calls[1][3] is True
    assert fetch.calls[1][1] == date(2026, 11, 3) - timedelta(days=10)
    with family.db.session() as s:
        (o, r), = repo.list_my_outcomes(s, mom.id, 5)
        assert (r.id, o.mode, o.rating, float(o.entry_price), float(o.exit_price)) == (rid, "quick", "Buy", 11.0, 16.0)
        assert float(o.raw_return) == pytest.approx(round(16 / 11 - 1, 6))
        assert repo.count_my_pending_decisions(s, mom.id, 20) == 1
    assert tr.settle_pending() == 0           # 已结算的不重复写


def test_today_bar_ignored_before_close(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    add_report(family, mom, "600519", date(2026, 11, 12), bj(2026, 11, 12, 10))
    data = {"sh000300": series(100.0, 0.5), "sh600519": series(10.0, 1.0)}
    # 11-12 入场，第 5 个交易日是 11-19；11-19 盘中（15:00）当天的 K 线还没收盘，不能用
    tr, _, clock = make(family, data, bj(2026, 11, 19, 15, 0))
    assert tr.settle_pending() == 0
    clock["now"] = bj(2026, 11, 19, 15, 31)
    assert tr.settle_pending() == 1


def test_one_code_failing_does_not_block_others(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    add_report(family, mom, "600519", date(2026, 11, 3), bj(2026, 11, 3, 10))
    add_report(family, mom, "000001", date(2026, 11, 3), bj(2026, 11, 3, 10), rating="Sell")
    data = {"sh000300": series(100.0, 0.5), "sh600519": series(), "sz000001": series(20.0, -0.5)}
    tr, _, _ = make(family, data, bj(2026, 11, 20, 16), fail={"sh600519"})
    assert tr.settle_pending() == 1
    with family.db.session() as s:
        assert [r.code for _, r in repo.list_my_outcomes(s, mom.id, 5)] == ["000001"]


def test_ensure_fresh_throttles_and_reports_errors(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    add_report(family, mom, "600519", date(2026, 11, 3), bj(2026, 11, 3, 10))
    tr, fetch, clock = make(family, {"sh600519": series()}, bj(2026, 11, 20, 16), fail={"sh000300"})
    tr.ensure_fresh()
    assert tr.last_error == "行情数据暂时取不到，稍后会自动再试。" and len(fetch.calls) == 1
    tr.ensure_fresh()
    assert len(fetch.calls) == 1
    clock["mono"] += REFRESH_SECONDS
    tr.ensure_fresh()
    assert len(fetch.calls) == 2


def test_outcomes_isolated_and_platform_rows_have_no_identity(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    dad = logged_in(family, "dad", "family-admin-2026")
    rid = add_report(family, mom, "600519", date(2026, 11, 3), bj(2026, 11, 3, 10))
    tr, _, _ = make(family, {"sh000300": series(100.0, 0.5), "sh600519": series()}, bj(2026, 11, 20, 16))
    tr.settle_pending()
    with family.db.session() as s:
        assert repo.list_my_outcomes(s, dad.id, 5) == []
        rows = repo.platform_outcomes(s, 5)
        assert len(rows) == 1 and len(rows[0]) == 4 and rows[0][:2] == ("Buy", "deep")
        with pytest.raises(repo.NotFound):  # 结果只能挂在报告主人名下
            repo.save_outcome(s, report_id=rid, user_id=dad.id, horizon=20, code="600519", rating="Buy", mode="deep",
                              entry_date=date(2026, 11, 3), entry_price=1, exit_date=date(2026, 11, 4), exit_price=1,
                              raw_return=0, bench_return=0)


def test_mode_read_from_report_state(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    with family.db.session() as s:
        r = repo.create_report(s, mom.id, code="600519", trade_date=date(2026, 11, 3))
        repo.complete_report(s, mom.id, r.id, state={"engine": {}}, rating="Hold")  # 旧报告没有 meta.mode
        r.state_json = "{坏的"
    with family.db.session() as s:
        (t,) = repo.list_decisions_for_settlement(s, (5, 20))
        assert t["mode"] == "deep" and t["horizons"] == [5, 20]


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------


def test_track_page_without_service(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    at = run_view("track", mom, family)
    assert not at.exception and "这项统计暂时没有开启" in texts(at) and "不是回测" in texts(at)


def test_track_page_shows_platform_and_own_rows(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    dad = logged_in(family, "dad", "family-admin-2026")
    add_report(family, mom, "600519", date(2026, 11, 3), bj(2026, 11, 3, 10), rating="Buy", name="贵州茅台")
    add_report(family, dad, "000001", date(2026, 11, 3), bj(2026, 11, 3, 10), rating="Sell", name="平安银行")
    data = {"sh000300": series(100.0, 0.5), "sh600519": series(10.0, 1.0), "sz000001": series(20.0, -0.5)}
    family.track, _, _ = make(family, data, bj(2026, 11, 20, 16))
    at = run_view("track", mom, family)
    assert not at.exception
    next(r for r in at.radio if r.label == "持有期").set_value(5).run()
    t = texts(at)
    assert "全平台" in t and "已结算的研究" in t and "少于 20 条" in t
    # 平台汇总包含爸爸那条，但页面上只出现妈妈自己的股票
    assert "贵州茅台（600519）" in t and "平安银行" not in t and "000001" not in t
    assert "✅ 正确" in t and "11-03 11.00" in t and "+45.45%" in t    # 16/11 - 1
    assert "积极" in t and "谨慎" in t                                    # 按评级表：两档都有
