"""family_app.picks（每日关注）：偏好校验、规则筛选打分、取数解析、缓存、后台刷新与页面。全部离线。"""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from family_app.database import repositories as repo
from family_app.database.models import PickPreferencesRow
from family_app.market.industry import Industry
from family_app.market.session import BEIJING
from family_app.picks import universe as uni
from family_app.picks.preferences import DEFAULT_PREFERENCES, InvalidPreferences, Preferences, build_preferences
from family_app.picks.scoring import board_of, eligible, percentiles, rank
from family_app.picks.service import PicksService, blocked_from_report, expected_trade_date
from family_app.picks.universe import Stock, Universe
from family_app.risk.rules import IndustryExposure
from family_app.risk.settings import RiskSettings
from tests.family_app.test_family_ui import NOW, family, fake, logged_in, run_view, texts  # noqa: F401 — 夹具

D = Decimal


def mk(code, *, name=None, industry="行业A", price=10.0, pe=15.0, pb=1.5, cap=1e10, roe=10.0,
       rev=5.0, profit=5.0, report="2026-09-30"):
    return Stock(code=code, name=name or f"公司{code}", industry=industry, price=price, change_pct=0.5,
                 pe_ttm=pe, pb=pb, market_cap=cap, roe=roe, revenue_yoy=rev, profit_yoy=profit,
                 report_date=report)


# ---------------------------------------------------------------------------
# 偏好
# ---------------------------------------------------------------------------


def test_defaults_exclude_st_not_growth_boards():
    p = DEFAULT_PREFERENCES
    assert (p.risk_profile, p.exclude_st, p.exclude_loss, p.exclude_growth_boards, p.pick_count) == (
        "balanced", True, True, False, 3)
    assert p.max_lot_amount is None and p.industries == () and p.risk_label == "平衡"


def test_build_preferences_normalizes():
    p = build_preferences(risk_profile="growth", industries=[" 白酒Ⅱ ", "白酒Ⅱ", "", "银行Ⅱ"],
                          max_lot_amount="20,000", pick_count="5", exclude_st=0)
    assert p.industries == ("白酒Ⅱ", "银行Ⅱ")
    assert p.max_lot_amount == D("20000") and p.pick_count == 5 and p.exclude_st is False
    assert build_preferences(max_lot_amount=0).max_lot_amount is None
    assert build_preferences(max_lot_amount="").max_lot_amount is None


@pytest.mark.parametrize("kwargs, msg", [
    ({"risk_profile": "yolo"}, "稳健、平衡或进取"),
    ({"pick_count": 4}, "3 或 5"),
    ({"pick_count": "abc"}, "3 或 5"),
    ({"max_lot_amount": "-1"}, "负数"),
    ({"max_lot_amount": "abc"}, "数字"),
    ({"max_lot_amount": "NaN"}, "负数"),
    ({"max_lot_amount": "99999999"}, "合理范围"),
    ({"industries": ["很" * 21]}, "太长"),
    ({"industries": [f"行业{i}" for i in range(21)]}, "最多选 20"),
])
def test_build_preferences_rejects(kwargs, msg):
    with pytest.raises(InvalidPreferences, match=msg):
        build_preferences(**kwargs)


# ---------------------------------------------------------------------------
# 偏好存取：按 user_id 隔离
# ---------------------------------------------------------------------------


def test_preferences_saved_per_user(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    dad = logged_in(family, "dad", "family-admin-2026")
    with family.db.session() as s:
        assert repo.get_pick_preferences(s, mom.id) == DEFAULT_PREFERENCES
        repo.save_pick_preferences(s, mom.id, build_preferences(risk_profile="steady", industries=["银行Ⅱ"],
                                                                 max_lot_amount="5000.50", pick_count=5))
    with family.db.session() as s:
        got = repo.get_pick_preferences(s, mom.id)
        assert got == Preferences("steady", ("银行Ⅱ",), True, True, False, D("5000.50"), 5)
        assert repo.get_pick_preferences(s, dad.id) == DEFAULT_PREFERENCES
        repo.save_pick_preferences(s, mom.id, build_preferences(risk_profile="growth"))  # 再存是更新
    with family.db.session() as s:
        assert repo.get_pick_preferences(s, mom.id).risk_profile == "growth"
        assert s.query(PickPreferencesRow).count() == 1


def test_corrupted_preferences_fall_back_to_defaults(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    with family.db.session() as s:
        repo.save_pick_preferences(s, mom.id, build_preferences())
        row = s.get(PickPreferencesRow, mom.id)
        row.risk_profile, row.industries_json = "hacked", "{not json"
    with family.db.session() as s:
        assert repo.get_pick_preferences(s, mom.id) == DEFAULT_PREFERENCES


def test_preferences_require_user_id(family):
    with family.db.session() as s, pytest.raises(Exception):
        repo.get_pick_preferences(s, None)


# ---------------------------------------------------------------------------
# 筛选
# ---------------------------------------------------------------------------


def test_board_of():
    assert [board_of(c) for c in ("600519", "000001", "300750", "301001", "688981", "689009", "830799", "920001")] \
        == ["主板", "主板", "创业板", "创业板", "科创板", "科创板", "北交所", "北交所"]


def test_eligible_exclusions():
    stocks = [
        mk("600001"),
        mk("600002", name="*ST某某"),
        mk("600003", pe=-5.0),                 # 亏损
        mk("600004", pe=None),                 # 没有 PE 也按亏损处理
        mk("300001"),
        mk("688001"),
        mk("600005", price=None),              # 没有价格
        mk("830001"),                          # 北交所：原项目不支持
        mk("600006", price=60.0),              # 一手 6000 元
        mk("600007", industry="行业B"),
        mk("600008"),                          # 本人持有
    ]
    held = {"600008"}
    p = build_preferences()
    assert [s.code for s in eligible(stocks, p, held)] == ["600001", "300001", "688001", "600006", "600007"]

    p = build_preferences(exclude_st=False, exclude_loss=False, exclude_growth_boards=True,
                          max_lot_amount=5000, industries=["行业A"])
    # 600003 / 600004 不排除亏损后，平衡型仍要求 0 < PE ≤ 60（规则见 _profile_ok）
    assert [s.code for s in eligible(stocks, p, held)] == ["600001", "600002"]


def test_profile_rules():
    stocks = [mk("600001", profit=-20.0), mk("600002", pe=80.0), mk("600003", rev=-1.0), mk("600004")]
    codes = lambda prof: [s.code for s in eligible(stocks, build_preferences(risk_profile=prof), set())]  # noqa: E731
    assert codes("steady") == ["600002", "600003", "600004"]   # 净利同比跌超 10% 的不要
    assert codes("balanced") == ["600001", "600003", "600004"]  # PE 超过 60 的不要
    assert codes("growth") == ["600002", "600004"]             # 营收和利润都要增长


def test_percentiles_skip_nonpositive_pe():
    stocks = [mk("1", pe=10.0), mk("2", pe=20.0), mk("3", pe=-5.0), mk("4", pe=30.0)]
    assert percentiles(stocks, "pe_ttm", -1) == {"1": 1.0, "2": 0.5, "3": 0.5, "4": 0.0}
    assert percentiles([mk("1")], "roe", 1) == {"1": 0.5}


# ---------------------------------------------------------------------------
# 打分（预期值手算）
# ---------------------------------------------------------------------------

# 四只指标完全同序：A 每项都最好、D 每项都最差。平衡型下 4 只的百分位为 1, 2/3, 1/3, 0
FOUR = [
    mk("600001", industry="甲", roe=30.0, pe=10.0, profit=20.0, cap=3e10),
    mk("600002", industry="甲", roe=25.0, pe=12.0, profit=10.0, cap=2e10),
    mk("600003", industry="乙", roe=10.0, pe=30.0, profit=5.0, cap=1e10),
    mk("600004", industry="丙", roe=5.0, pe=50.0, profit=-5.0, cap=5e9),
]


def test_rank_one_per_industry_with_reasons():
    picks = rank(FOUR, build_preferences(), set())
    assert [(p.stock.code, p.score) for p in picks] == [("600001", 1.0), ("600003", 0.333333), ("600004", 0.0)]
    assert picks[0].reasons == ("净资产收益率 30.0%（2026 三季报），高于候选中 100% 的公司",
                                "市盈率 10.0 倍，低于候选中 100% 的公司")


def test_rank_held_and_blocked():
    calls = []

    def blocked(cands):
        calls.append([c.code for c in cands])
        return {"600003"}

    picks = rank(FOUR, build_preferences(), {"600001"}, blocked=blocked)
    # 600001 持有被排除；剩 3 只重新排名：600002 1.0、600003 0.5、600004 0.0；600003 所在行业超限
    assert [(p.stock.code, p.score) for p in picks] == [("600002", 1.0), ("600004", 0.0)]
    assert calls == [["600002", "600003", "600004"]]


def test_rank_growth_reasons_and_count():
    stocks = [mk(f"6000{i:02d}", industry=f"行业{i}", rev=float(i), profit=float(i * 10)) for i in range(1, 8)]
    picks = rank(stocks, build_preferences(risk_profile="growth", pick_count=5), set())
    assert [p.stock.code for p in picks] == ["600007", "600006", "600005", "600004", "600003"]
    assert picks[0].reasons == ("净利润同比 +70.0%（2026 三季报）", "营收同比 +7.0%（2026 三季报）")


def test_rank_window_continues_past_blocked():
    stocks = [mk(f"600{i:03d}", industry=f"行业{i}", roe=float(100 - i)) for i in range(60)]
    picks = rank(stocks, build_preferences(), set(), blocked=lambda cands: {c.code for c in cands} - {"600045"})
    assert [p.stock.code for p in picks] == ["600045"]


def test_rank_empty():
    assert rank([], build_preferences(), set()) == []


# ---------------------------------------------------------------------------
# 取数解析
# ---------------------------------------------------------------------------


class FakeResp:
    def __init__(self, payload):
        self.payload = payload

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


def ok(rows, count=None):
    return {"success": True, "result": {"data": rows, "count": count or len(rows)}}


def val_row(code, cap, **kw):
    return {"SECURITY_CODE": code, "SECURITY_NAME_ABBR": f"公司{code}", "TRADE_DATE": "2026-11-12 00:00:00",
            "CLOSE_PRICE": 10.5, "CHANGE_RATE": -1.2, "PE_TTM": 15.3, "PB_MRQ": 1.8, "TOTAL_MARKET_CAP": cap,
            "BOARD_NAME": "银行Ⅱ", **kw}


def test_parse_rows():
    v = uni.parse_valuation_rows([val_row("600001", 1e11), val_row("600001", 1), val_row("BAD", 1),
                                  val_row("600002", 2e10, PE_TTM="-", CLOSE_PRICE=None)])
    assert list(v) == ["600001", "600002"]
    assert v["600001"]["price"] == 10.5 and v["600002"]["pe_ttm"] is None and v["600002"]["price"] is None
    perf = uni.parse_perf_rows([
        {"SECURITY_CODE": "600001", "REPORTDATE": "2026-06-30 00:00:00", "WEIGHTAVG_ROE": 5, "YSTZ": 1, "SJLTZ": 2},
        {"SECURITY_CODE": "600001", "REPORTDATE": "2026-09-30 00:00:00", "WEIGHTAVG_ROE": 8, "YSTZ": 3, "SJLTZ": 4},
        {"SECURITY_CODE": "600001", "REPORTDATE": "2026-03-31 00:00:00", "WEIGHTAVG_ROE": 1, "YSTZ": 0, "SJLTZ": 0},
    ])
    assert perf == {"600001": {"roe": 8.0, "revenue_yoy": 3.0, "profit_yoy": 4.0, "report_date": "2026-09-30"}}
    stocks = uni.merge(v, perf)
    assert stocks[0].roe == 8.0 and stocks[1].roe is None and stocks[1].report_date is None


class FakeDatacenter:
    """按 reportName 返回假数据，记录每次请求。"""

    def __init__(self, n=1200, fail_first=0):
        self.n, self.fail_first, self.calls = n, fail_first, []

    def __call__(self, url, params=None, timeout=None):
        assert url == uni.DATACENTER_URL
        self.calls.append(dict(params))
        if self.fail_first:
            self.fail_first -= 1
            return FakeResp(ValueError("not json"))
        if params["reportName"] == "RPT_VALUEANALYSIS_DET":
            if params["columns"] == "TRADE_DATE":
                return FakeResp(ok([{"TRADE_DATE": "2026-11-12 00:00:00"}]))
            assert params["filter"] == "(TRADE_DATE='2026-11-12')" and params["columns"] != "ALL"
            start = (params["pageNumber"] - 1) * params["pageSize"]
            rows = [val_row(f"{600000 + i}", 1e12 - i) for i in range(start, min(start + params["pageSize"], self.n))]
            return FakeResp(ok(rows, self.n))
        if params["reportName"] == "RPT_LICO_FN_CPD":
            codes = params["filter"].split("in (")[1].rstrip("))").replace('"', "").split(",")
            if codes[0] == "600100":
                return FakeResp({"success": False, "code": 9201, "message": "返回数据为空"})
            return FakeResp(ok([{"SECURITY_CODE": c, "REPORTDATE": "2026-09-30 00:00:00", "WEIGHTAVG_ROE": 9.1,
                                 "YSTZ": 2.5, "SJLTZ": -3.0} for c in codes]))
        raise AssertionError(params)


def test_fetch_universe(monkeypatch):
    monkeypatch.setattr(uni.time, "sleep", lambda s: None)
    get = FakeDatacenter(n=1200, fail_first=1)
    u = uni.fetch_universe(get, now=lambda: NOW, top_n=1000)
    assert u.trade_date == "2026-11-12" and u.fetched_at == "2026-11-12T14:00:00+08:00"
    assert len(u.stocks) == 1000 and u.stocks[0].code == "600000"
    assert u.stocks[0].roe == 9.1 and u.stocks[100].roe is None  # 9201 那一批是「没有数据」，不是故障
    val_pages = [c for c in get.calls if c.get("filter", "").startswith("(TRADE_DATE")]
    perf = [c for c in get.calls if c["reportName"] == "RPT_LICO_FN_CPD"]
    assert len(val_pages) == 2 and len(perf) == 10
    assert all(c["source"] == "WEB" for c in get.calls)


def test_fetch_universe_incomplete(monkeypatch):
    monkeypatch.setattr(uni.time, "sleep", lambda s: None)
    with pytest.raises(uni.UniverseError, match="只取到 300 只"):
        uni.fetch_universe(FakeDatacenter(n=300), now=lambda: NOW, top_n=1000)


def test_datacenter_gives_up_after_retries(monkeypatch):
    sleeps = []
    monkeypatch.setattr(uni.time, "sleep", sleeps.append)
    get = lambda *a, **k: FakeResp({"success": False, "code": 9701, "message": "服务器繁忙"})  # noqa: E731
    with pytest.raises(uni.UniverseError, match="9701"):
        uni.latest_trade_date(get)
    assert sleeps == [3, 3]


# ---------------------------------------------------------------------------
# 缓存
# ---------------------------------------------------------------------------


def small_universe(trade_date="2026-11-12", stocks=FOUR):
    return Universe(trade_date=trade_date, fetched_at="2026-11-12T16:30:00+08:00", stocks=tuple(stocks))


def test_cache_roundtrip_and_pruning(tmp_path):
    assert uni.load_latest_cached(tmp_path) is None
    for day in range(3, 11):
        uni.save_cached(tmp_path, small_universe(f"2026-11-{day:02d}"))
    names = sorted(p.name for p in tmp_path.glob("universe-*.json"))
    assert names == [f"universe-2026-11-{d:02d}.json" for d in range(6, 11)]
    (tmp_path / "universe-2026-11-11.json").write_text("{broken", encoding="utf-8")
    got = uni.load_latest_cached(tmp_path)
    assert got == small_universe("2026-11-10")
    assert got.industries() == ["甲", "丙", "乙"]


def test_cache_path_rejects_bad_dates(tmp_path):
    with pytest.raises(ValueError):
        uni.cache_path(tmp_path, "../../etc/passwd")


# ---------------------------------------------------------------------------
# 服务：后台刷新
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("now, expected", [
    (datetime(2026, 11, 13, 15, 59, tzinfo=BEIJING), "2026-11-12"),  # 周五收盘后、数据未出
    (datetime(2026, 11, 13, 16, 0, tzinfo=BEIJING), "2026-11-13"),
    (datetime(2026, 11, 14, 20, 0, tzinfo=BEIJING), "2026-11-13"),   # 周六
    (datetime(2026, 11, 16, 9, 0, tzinfo=BEIJING), "2026-11-13"),    # 周一早上
])
def test_expected_trade_date(now, expected):
    assert expected_trade_date(now).isoformat() == expected


class Clock:
    def __init__(self):
        self.now, self.mono = datetime(2026, 11, 13, 17, 0, tzinfo=BEIJING), 0.0


def make_service(family, tmp_path, *, latest="2026-11-13", fetch=None, industries=None):
    clock = Clock()
    calls = {"latest": 0, "fetch": 0}

    def _latest():
        calls["latest"] += 1
        if isinstance(latest, Exception):
            raise latest
        return latest

    def _fetch():
        calls["fetch"] += 1
        return fetch() if fetch else small_universe(latest)

    svc_ = PicksService(family.db, tmp_path / "picks", industries=industries, latest=_latest, fetch=_fetch,
                        clock=lambda: clock.now, monotonic=lambda: clock.mono, background=False)
    return svc_, clock, calls


def test_service_refreshes_once_and_caches(family, tmp_path):
    mom = logged_in(family, "mom", "mom-secret-pass")
    s, clock, calls = make_service(family, tmp_path)
    assert s.picks_for(mom.id).universe is None
    s.ensure_fresh()
    s.ensure_fresh()
    assert calls == {"latest": 1, "fetch": 1}
    res = s.picks_for(mom.id)
    assert res.universe.trade_date == "2026-11-13" and [p.stock.code for p in res.picks] == ["600001", "600003", "600004"]
    # 重启后直接读磁盘缓存，不再下载
    s2, _, calls2 = make_service(family, tmp_path)
    s2.ensure_fresh()
    assert s2.universe.trade_date == "2026-11-13" and calls2 == {"latest": 0, "fetch": 0}


def test_service_holiday_does_not_redownload(family, tmp_path):
    """节假日：期望今天有新数据，但数据源最新的还是手上那天 → 只查日期，不重新下载。"""
    uni.save_cached(tmp_path / "picks", small_universe("2026-11-12"))
    s, clock, calls = make_service(family, tmp_path, latest="2026-11-12")
    s.ensure_fresh()
    assert calls == {"latest": 1, "fetch": 0}
    s.ensure_fresh()  # 30 分钟内不再查
    assert calls["latest"] == 1
    clock.mono += 31 * 60
    s.ensure_fresh()
    assert calls["latest"] == 2


def test_service_error_is_reported_and_retried_later(family, tmp_path):
    mom = logged_in(family, "mom", "mom-secret-pass")
    s, clock, calls = make_service(family, tmp_path, latest=ConnectionError("secret-host:443 refused"))
    s.ensure_fresh()
    res = s.picks_for(mom.id)
    assert res.universe is None and not res.building and res.error == "数据源暂时没有响应"
    assert "secret" not in res.error  # 不把原始异常给家人看
    s.ensure_fresh()
    assert calls["latest"] == 1
    clock.mono += 30 * 60
    s.ensure_fresh()
    assert calls["latest"] == 2


def test_service_universe_error_message_shown(family, tmp_path):
    def boom():
        raise uni.UniverseError("估值数据不完整：只取到 3 只")

    mom = logged_in(family, "mom", "mom-secret-pass")
    s, _, _ = make_service(family, tmp_path, fetch=boom)
    s.ensure_fresh()
    assert s.picks_for(mom.id).error == "估值数据不完整：只取到 3 只"


class DictIndustries:
    def __init__(self, mapping):
        self.mapping, self.asked = mapping, []

    def get_industries(self, codes):
        self.asked.append(list(codes))
        return {c: Industry(c, self.mapping[c], "", "", "东方财富行业分类", NOW) if c in self.mapping else None
                for c in codes}


def test_service_uses_holdings_prefs_and_blocked_industries(family, tmp_path):
    mom = logged_in(family, "mom", "mom-secret-pass")
    dad = logged_in(family, "dad", "family-admin-2026")
    inds = DictIndustries({"600003": "食品饮料"})
    s, _, _ = make_service(family, tmp_path, industries=inds)
    s.ensure_fresh()
    with family.db.session() as sess:
        repo.add_holding(sess, mom.id, repo.parse_holding_input(code="600001", shares=100, avg_cost="10"))
        repo.save_pick_preferences(sess, mom.id, build_preferences(pick_count=5))
    res = s.picks_for(mom.id, blocked_industries={"食品饮料"})
    assert res.prefs.pick_count == 5
    assert [p.stock.code for p in res.picks] == ["600002", "600004"]   # 600001 持有、600003 行业超限
    assert [p.stock.code for p in s.picks_for(dad.id).picks] == ["600001", "600003", "600004"]
    assert len(inds.asked) == 1  # 没有超限行业时不查行业


def test_service_industry_lookup_failure_does_not_break(family, tmp_path):
    class Broken:
        def get_industries(self, codes):
            raise RuntimeError("down")

    mom = logged_in(family, "mom", "mom-secret-pass")
    s, _, _ = make_service(family, tmp_path, industries=Broken())
    s.ensure_fresh()
    assert len(s.picks_for(mom.id, blocked_industries={"食品饮料"}).picks) == 3


def test_blocked_from_report():
    def exp(name, w):
        return IndustryExposure(name, D("1"), D(w), ())

    report = SimpleNamespace(settings=replace(RiskSettings(), max_industry_weight=D("0.40")),
                             industries=(exp("食品饮料", "0.60"), exp("银行", "0.40"), exp("电力设备", "0.39")))
    assert blocked_from_report(report) == {"食品饮料", "银行"}


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------


def with_picks(family, tmp_path, industries=None):
    s, _, _ = make_service(family, tmp_path, latest="2026-11-12", industries=industries)
    family.picks = s
    return s


def test_home_without_picks_service_has_no_card(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    at = run_view("home", mom, family)
    assert not at.exception and "今日关注" not in texts(at)


def test_home_shows_daily_watch(family, tmp_path):
    mom = logged_in(family, "mom", "mom-secret-pass")
    # 妈妈持有 600519（食品饮料，占 100% 超过 50% 上限）→ 同为食品饮料的 600003 不出现
    with family.db.session() as sess:
        repo.add_holding(sess, mom.id, repo.parse_holding_input(code="600519", shares=100, avg_cost="1400"))
    with_picks(family, tmp_path, industries=DictIndustries({"600003": "食品饮料"}))
    at = run_view("home", mom, family)
    t = texts(at)
    assert not at.exception
    assert "今日关注" in t and "公司600001" in t and "公司600004" in t and "公司600003" not in t
    assert "收盘 10.00 元 · 一手约 1,000 元" in t
    assert "净资产收益率 30.0%（2026 三季报），高于候选中 100% 的公司" in t
    assert "不是买入建议" in t and "2026-11-12 收盘" in t and "平衡型" in t
    assert [b.label for b in at.button if b.label.startswith("研究 ")] == [
        "研究 公司600001", "研究 公司600004", "研究 公司600002"]  # 只剩 2 个行业：第 3 只从已选行业按分数补
    for word in ("买入", "卖出", "目标价"):
        assert word not in t.replace("不是买入建议", "")


def test_home_daily_watch_escapes_names(family, tmp_path):
    mom = logged_in(family, "mom", "mom-secret-pass")
    s = with_picks(family, tmp_path)
    s.ensure_fresh()
    s._universe = small_universe(stocks=[mk("600001", name="<img src=x onerror=alert(1)>")])
    at = run_view("home", mom, family)
    md = " ".join(m.value for m in at.markdown)
    assert "<img" not in md and "&lt;img" in md


def test_home_daily_watch_preparing_and_error(family, tmp_path):
    mom = logged_in(family, "mom", "mom-secret-pass")
    s = with_picks(family, tmp_path)
    s._background = True
    s._refresh = lambda: None  # 后台线程什么都不做：页面应显示「正在准备」
    assert "正在准备今天的数据" in texts(run_view("home", mom, family))

    s2, _, _ = make_service(family, tmp_path / "x", latest=ConnectionError("x"))
    family.picks = s2
    assert "今天的数据还没取到（数据源暂时没有响应）" in texts(run_view("home", mom, family))


def test_home_daily_watch_empty_hint(family, tmp_path):
    mom = logged_in(family, "mom", "mom-secret-pass")
    with family.db.session() as sess:
        repo.save_pick_preferences(sess, mom.id, build_preferences(industries=["不存在的行业"]))
    with_picks(family, tmp_path)
    t = texts(run_view("home", mom, family))
    assert "没有筛到合适的公司" in t and "关注方向：不存在的行业" in t


def test_account_saves_preferences(family, tmp_path):
    mom = logged_in(family, "mom", "mom-secret-pass")
    with_picks(family, tmp_path).ensure_fresh()
    at = run_view("account", mom, family)
    assert not at.exception and "每日关注偏好" in texts(at)
    risk = next(r for r in at.radio if r.label == "风险偏好")
    assert risk.value == "balanced"
    risk.set_value("growth")
    next(m for m in at.multiselect if m.label.startswith("关注方向")).set_value(["乙"])
    next(c for c in at.checkbox if c.label.startswith("排除创业板")).check()
    next(n for n in at.number_input if n.label.startswith("一手")).set_value(20000)
    next(r for r in at.radio if r.label == "每天关注几只").set_value(5)
    next(b for b in at.button if b.label == "保存偏好").click().run()
    assert not at.exception and "已保存" in texts(at)
    with family.db.session() as sess:
        assert repo.get_pick_preferences(sess, mom.id) == Preferences(
            "growth", ("乙",), True, True, True, D("20000"), 5)


def test_account_without_picks_service_hides_form(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    at = run_view("account", mom, family)
    assert not at.exception and "每日关注偏好" not in texts(at)


def test_research_prefill_from_daily_watch(family):
    from streamlit.testing.v1 import AppTest

    from family_app.ui import services as svc
    from family_app.ui.views import research

    mom = logged_in(family, "mom", "mom-secret-pass")
    at = AppTest.from_string("from family_app.ui.views import research\nresearch.render()\n", default_timeout=60)
    at.session_state[svc.SESSION_USER] = mom
    at.session_state[research.PREFILL_KEY] = "600519"
    at.run()
    assert not at.exception
    assert at.text_input(key=research.CODE_INPUT_KEY).value == "600519"
    assert research.PREFILL_KEY not in at.session_state


def test_industry_label_strips_level_marker():
    assert [uni.industry_label(n) for n in ("白酒Ⅱ", "证券Ⅱ", "白酒Ⅲ", "半导体", "Ⅱ", "")] == [
        "白酒", "证券", "白酒", "半导体", "Ⅱ", ""]


def test_pages_show_industry_without_level_marker(family, tmp_path):
    mom = logged_in(family, "mom", "mom-secret-pass")
    s = with_picks(family, tmp_path)
    s.ensure_fresh()
    s._universe = small_universe(stocks=[mk("600001", industry="白酒Ⅱ"), mk("600002", industry="银行Ⅱ")])
    with family.db.session() as sess:
        repo.save_pick_preferences(sess, mom.id, build_preferences(industries=["白酒Ⅱ"]))
    t = texts(run_view("home", mom, family))
    assert "· 白酒</span>" in t and "关注方向：白酒。" in t and "Ⅱ" not in t

    at = run_view("account", mom, family)
    ms = next(m for m in at.multiselect if m.label.startswith("关注方向"))
    assert ms.options == ["白酒", "银行"] and ms.value == ["白酒Ⅱ"]  # 显示去掉 Ⅱ，保存的仍是原名
    ms.set_value(["白酒Ⅱ", "银行Ⅱ"])
    next(b for b in at.button if b.label == "保存偏好").click().run()
    with family.db.session() as sess:
        assert repo.get_pick_preferences(sess, mom.id).industries == ("白酒Ⅱ", "银行Ⅱ")


def test_rank_fills_from_same_industry_when_too_few_industries():
    # 只关注「甲」：两只都是甲，不能因为「每个行业 1 只」只给 1 只
    picks = rank(FOUR, build_preferences(industries=["甲"]), set())
    assert [p.stock.code for p in picks] == ["600001", "600002"]
    # 不限行业、要 5 只但只有 3 个行业：先每个行业 1 只，再按分数补
    picks = rank(FOUR, build_preferences(pick_count=5), set())
    assert [p.stock.code for p in picks] == ["600001", "600003", "600004", "600002"]
    assert picks[3].reasons  # 补进来的也有理由


def test_rank_fill_never_uses_blocked():
    picks = rank(FOUR, build_preferences(pick_count=5), set(), blocked=lambda cands: {"600002"})
    assert [p.stock.code for p in picks] == ["600001", "600003", "600004"]


def test_account_industry_select_has_no_english_select_all(family, tmp_path):
    mom = logged_in(family, "mom", "mom-secret-pass")
    with_picks(family, tmp_path).ensure_fresh()
    at = run_view("account", mom, family)
    ms = next(m for m in at.multiselect if m.label.startswith("关注方向"))
    assert ms.proto.select_all == 0


def test_growth_note_only_for_shown_big_growth():
    from family_app.picks.scoring import Pick, growth_note

    s = mk("600001", profit=32399.9, rev=50.0)
    assert "上年同期基数很低" in growth_note(Pick(s, 1.0, ("净利润同比 +32399.9%（2026 三季报）",)))
    assert growth_note(Pick(mk("600001", rev=300.0), 1.0, ("营收同比 +300.0%",))) is not None
    assert growth_note(Pick(mk("600001", profit=299.9), 1.0, ("净利润同比 +299.9%",))) is None
    # 页面上没显示增速（稳健型的理由是市盈率、市值）就不提示
    assert growth_note(Pick(s, 1.0, ("市盈率 15.0 倍，低于候选中 90% 的公司",))) is None


def test_home_shows_growth_note(family, tmp_path):
    mom = logged_in(family, "mom", "mom-secret-pass")
    with family.db.session() as sess:
        repo.save_pick_preferences(sess, mom.id, build_preferences(risk_profile="growth"))
    s = with_picks(family, tmp_path)
    s.ensure_fresh()
    s._universe = small_universe(stocks=[mk("600001", industry="甲", profit=500.0, rev=20.0),
                                         mk("600002", industry="乙", profit=10.0, rev=5.0)])
    t = texts(run_view("home", mom, family))
    assert t.count("多半是因为上年同期基数很低") == 1
