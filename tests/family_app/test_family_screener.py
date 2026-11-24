"""family_app.screener（自定义选股器）：策略校验、筛选与打分（手算）、保存隔离、页面。全部离线。"""

import pytest

from family_app.database import repositories as repo
from family_app.picks.universe import Stock, Universe
from family_app.screener import model
from family_app.screener.model import InvalidStrategy, Strategy, Weight, build_strategy, run, template
from tests.family_app.test_family_ui import family, fake, logged_in, run_view, texts  # noqa: F401 — 夹具


def mk(code, *, name=None, industry="银行Ⅱ", price=10.0, pe=10.0, pb=1.0, cap=1e10, roe=10.0, rev=5.0, profit=5.0,
       chg=0.0):
    return Stock(code, name or f"公司{code}", industry, price, chg, pe, pb, cap, roe, rev, profit, "2026-09-30")


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------


def test_build_strategy_normalizes():
    st = build_strategy(ranges={"pe_ttm": (0, 30), "pb": (None, None), "market_cap": ("", "500")},
                        weights=[{"factor": "roe", "direction": 1, "weight": 40}], industries=[" 银行Ⅱ ", "银行Ⅱ"],
                        limit="20")
    assert st.ranges == {"pe_ttm": (0.0, 30.0), "market_cap": (None, 500.0)}   # 两头都空的条件不保存
    assert st.weights == (Weight("roe", 1, 40.0),) and st.industries == ("银行Ⅱ",) and st.limit == 20
    assert Strategy.from_json(st.to_json()) == st


@pytest.mark.parametrize("kwargs, msg", [
    ({"ranges": {"evil": (1, 2)}}, "未知的筛选条件"),
    ({"ranges": {"pe_ttm": (30, 10)}}, "下限不能大于上限"),
    ({"ranges": {"pe_ttm": ("abc", None)}}, "必须是数字"),
    ({"ranges": {"pe_ttm": ("inf", None)}}, "有限的数字"),
    ({"weights": [{"factor": "roe", "direction": 2, "weight": 10}]}, "打分方向"),
    ({"weights": [{"factor": "roe", "direction": 1, "weight": 0}]}, "1～100"),
    ({"weights": [{"factor": "roe", "direction": 1, "weight": 5}, {"factor": "roe", "direction": -1, "weight": 5}]}, "重复"),
    ({"weights": [{"factor": "__class__", "direction": 1, "weight": 5}]}, "未知的打分因子"),
    ({"limit": 0}, "1～200"),
    ({"limit": "x"}, "整数"),
])
def test_build_strategy_rejects(kwargs, msg):
    with pytest.raises(InvalidStrategy, match=msg):
        build_strategy(**kwargs)


def test_clean_name():
    assert model.clean_name("  低估值高 ROE ") == "低估值高 ROE"
    with pytest.raises(InvalidStrategy):
        model.clean_name("   ")
    with pytest.raises(InvalidStrategy):
        model.clean_name("很" * 21)


def test_templates_reuse_daily_watch_weights():
    t = template("balanced")
    assert [(w.factor, w.direction, w.weight) for w in t.weights] == [
        ("roe", 1, 35.0), ("pe_ttm", -1, 25.0), ("profit_yoy", 1, 20.0), ("market_cap", 1, 20.0)]
    assert t.ranges == {"pe_ttm": (0.0, None)}
    assert template("growth").ranges == {"revenue_yoy": (0.0, None), "profit_yoy": (0.0, None)}


# ---------------------------------------------------------------------------
# 筛选与打分（预期值手算）
# ---------------------------------------------------------------------------

STOCKS = [
    mk("600001", roe=20.0, pe=8.0, cap=5e10),
    mk("600002", roe=15.0, pe=12.0, cap=3e10, industry="白酒Ⅱ"),
    mk("600003", roe=10.0, pe=20.0, cap=2e10),
    mk("600004", roe=5.0, pe=40.0, cap=1e10, industry="白酒Ⅱ"),
    mk("600005", name="*ST某某", roe=30.0),
    mk("300001", roe=25.0),
    mk("830001", roe=25.0),                       # 北交所：原项目不支持
    mk("600006", roe=None),                       # 缺 ROE
    mk("600007", price=None),
]


def test_filters():
    st = build_strategy(ranges={"market_cap": (150, None)}, exclude_growth_boards=True)
    passed, res = run(STOCKS, st, held={"600001"})
    # 市值 ≥150 亿：600001(持有，排除)、600002、600003；无权重 → 按市值排序
    assert passed == 2 and [r.stock.code for r in res] == ["600002", "600003"] and res[0].score is None
    st = build_strategy(ranges={"roe": (12, None)}, exclude_st=False, exclude_held=False)
    assert [r.stock.code for r in run(STOCKS, st)[1]] == ["600001", "600002", "300001", "600005"]  # 缺 ROE 的不放进来；同市值按代码
    st = build_strategy(industries=["白酒Ⅱ"], exclude_industries=["银行Ⅱ"])
    assert {r.stock.code for r in run(STOCKS, st)[1]} == {"600002", "600004"}


def test_weighted_score_literal():
    st = build_strategy(ranges={"pe_ttm": (0, None)}, exclude_growth_boards=True,
                        weights=[{"factor": "roe", "direction": 1, "weight": 60},
                                 {"factor": "pe_ttm", "direction": -1, "weight": 40}])
    passed, res = run(STOCKS[:4], st)
    # 4 只的 ROE 与 PE 同序：百分位 1, 2/3, 1/3, 0 → 得分 100, 66.67, 33.33, 0
    assert passed == 4
    assert [(r.stock.code, r.score) for r in res] == [("600001", 100.0), ("600002", 66.67), ("600003", 33.33), ("600004", 0.0)]
    assert res[1].parts == {"roe": pytest.approx(2 / 3), "pe_ttm": pytest.approx(2 / 3)}


def test_one_per_industry_and_limit():
    st = build_strategy(weights=[{"factor": "roe", "direction": 1, "weight": 10}], one_per_industry=True, limit=5)
    assert [r.stock.code for r in run(STOCKS[:4], st)[1]] == ["600001", "600002"]
    st = build_strategy(weights=[{"factor": "roe", "direction": 1, "weight": 10}], limit=1)
    assert [r.stock.code for r in run(STOCKS[:4], st)[1]] == ["600001"]


def test_negative_pe_is_not_cheap():
    st = build_strategy(weights=[{"factor": "pe_ttm", "direction": -1, "weight": 10}])
    res = run([mk("600001", pe=-5.0), mk("600002", pe=10.0), mk("600003", pe=30.0)], st)[1]
    # 亏损的负 PE 不参与排名（记 0.5），不会被当成最便宜
    assert [(r.stock.code, r.score) for r in res] == [("600002", 100.0), ("600001", 50.0), ("600003", 0.0)]


def test_empty():
    assert run([], build_strategy()) == (0, [])


# ---------------------------------------------------------------------------
# 保存：按用户隔离
# ---------------------------------------------------------------------------


def test_strategies_isolated_and_limited(family, monkeypatch):
    mom = logged_in(family, "mom", "mom-secret-pass")
    dad = logged_in(family, "dad", "family-admin-2026")
    cfg = template("steady").to_json()
    with family.db.session() as s:
        a = repo.save_strategy(s, mom.id, "低估值", cfg).id
        repo.save_strategy(s, mom.id, "低估值", template("growth").to_json())   # 同名覆盖
        assert [r.name for r in repo.list_strategies(s, mom.id)] == ["低估值"]
        assert Strategy.from_json(repo.get_strategy(s, mom.id, a).config_json) == template("growth")
        assert repo.list_strategies(s, dad.id) == []
        with pytest.raises(repo.NotFound):
            repo.get_strategy(s, dad.id, a)
        with pytest.raises(repo.NotFound):
            repo.delete_strategy(s, dad.id, a)
    monkeypatch.setattr(model, "MAX_STRATEGIES", 2)
    with family.db.session() as s:
        repo.save_strategy(s, mom.id, "第二个", cfg)
        with pytest.raises(repo.InputError, match="最多保存 2 个"):
            repo.save_strategy(s, mom.id, "第三个", cfg)
        repo.delete_strategy(s, mom.id, a)
        assert [r.name for r in repo.list_strategies(s, mom.id)] == ["第二个"]


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------


def with_universe(family, tmp_path, stocks=STOCKS[:4]):
    from tests.family_app.test_family_picks import with_picks

    s = with_picks(family, tmp_path)
    s.ensure_fresh()
    s._universe = Universe("2026-11-20", "2026-11-20T16:30:00+08:00", tuple(stocks))
    return s


def test_page_without_universe(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    at = run_view("screener", mom, family)
    assert not at.exception and "候选数据暂时没有开启" in texts(at)


def test_page_runs_default_template_and_exports(family, tmp_path):
    mom = logged_in(family, "mom", "mom-secret-pass")
    with_universe(family, tmp_path)
    at = run_view("screener", mom, family)
    assert not at.exception
    t = texts(at)
    assert "4 家候选中有 4 家通过筛选" in t and "不是买入建议" in t and "2026-11-20 收盘" in t
    df = at.dataframe[0].value
    assert list(df["代码"]) == ["600001", "600002", "600003", "600004"] and "得分" in df
    assert any(b.label.startswith("导出 CSV") for b in at.get("download_button"))


def test_page_submit_save_load_delete(family, tmp_path):
    mom = logged_in(family, "mom", "mom-secret-pass")
    with_universe(family, tmp_path)
    at = run_view("screener", mom, family)
    next(n for n in at.number_input if n.label == "ROE最小").set_value(12.0)
    next(s for s in at.selectbox if s.label == "总市值打分").set_value("不参与")
    next(b for b in at.button if b.label == "筛选").click().run()
    assert not at.exception
    assert list(at.dataframe[0].value["代码"]) == ["600001", "600002"]

    next(t for t in at.text_input if t.label == "策略名称").input("高 ROE")
    next(b for b in at.button if b.label == "保存当前策略").click().run()
    assert "已保存「高 ROE」" in texts(at)
    with family.db.session() as s:
        (row,) = repo.list_strategies(s, mom.id)
        saved = Strategy.from_json(row.config_json)
    assert saved.ranges["roe"] == (12.0, None) and "market_cap" not in {w.factor for w in saved.weights}

    # 新会话：载入保存的策略，控件显示保存的值
    at2 = run_view("screener", mom, family)
    next(s for s in at2.selectbox if s.label == "从模板或已保存的策略开始").set_value("我的策略：高 ROE")
    next(b for b in at2.button if b.label == "载入").click().run()
    assert next(n for n in at2.number_input if n.label == "ROE最小").value == 12.0
    assert list(at2.dataframe[0].value["代码"]) == ["600001", "600002"]

    next(s for s in at2.selectbox if s.label == "删除策略").set_value(row.id)
    next(b for b in at2.button if b.label == "删除").click().run()
    with family.db.session() as s:
        assert repo.list_strategies(s, mom.id) == []


def test_page_rejects_bad_range(family, tmp_path):
    mom = logged_in(family, "mom", "mom-secret-pass")
    with_universe(family, tmp_path)
    at = run_view("screener", mom, family)
    next(n for n in at.number_input if n.label == "市盈率 TTM最小").set_value(50.0)
    next(n for n in at.number_input if n.label == "市盈率 TTM最大").set_value(10.0)
    next(b for b in at.button if b.label == "筛选").click().run()
    assert not at.exception and "下限不能大于上限" in texts(at)
