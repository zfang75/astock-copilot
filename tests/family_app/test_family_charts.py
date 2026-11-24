"""family_app.charts（个股图表）：解析、均线 / 分位手算、图表结构（配色与比例尺）、页面。全部离线。"""

import json
from datetime import date, datetime, timedelta

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from family_app.charts import data as cdata
from family_app.charts import figures
from family_app.charts.data import Bar, ValuationPoint
from family_app.database import repositories as repo
from family_app.market.session import BEIJING
from family_app.masters.data import Year
from family_app.picks.universe import Stock, Universe
from family_app.ui import services as svc
from family_app.ui import style
from family_app.ui.views import charts_view
from tests.family_app.test_family_ui import family, fake, logged_in, run_view, texts  # noqa: F401 — 夹具


def bars(n=80, start=date(2026, 6, 1)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            i = len(out)
            o = 10 + i * 0.1
            c = o + (0.3 if i % 2 == 0 else -0.2)
            out.append(Bar(d, o, c, max(o, c) + 0.5, min(o, c) - 0.5, 10000 + i))
        d += timedelta(days=1)
    return out


# ---------------------------------------------------------------------------
# 解析与计算
# ---------------------------------------------------------------------------


def test_parse_ohlc_converts_star_volume_to_lots():
    row = ["2026-11-20", "10", "11", "12", "9", "5000"]
    main = cdata.parse_ohlc({"data": {"sh600519": {"qfqday": [row, ["bad"], ["2026-11-21", "0", "1", "1", "1", "1"]]}}},
                            "600519")
    star = cdata.parse_ohlc({"data": {"sh688981": {"qfqday": [row]}}}, "688981")
    assert main == [Bar(date(2026, 11, 20), 10.0, 11.0, 12.0, 9.0, 5000.0)]
    assert star[0].volume == 50.0          # 科创板腾讯给的是「股」，换成「手」


def test_fetch_ohlc_requests_extra_days_for_moving_averages():
    seen = {}

    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": {"sz000001": {"qfqday": []}}}

    def get(url, params=None, headers=None, timeout=None):
        seen.update(params)
        return R()

    cdata.fetch_ohlc("000001", 183, today=date(2026, 11, 23), get=get)
    start = date(2026, 11, 23) - timedelta(days=183 + 120)
    assert seen["param"] == f"sz000001,day,{start.isoformat()},2026-11-23,640,qfq"


def test_moving_average_literal():
    assert cdata.moving_average([1, 2, 3, 4, 5], 3) == [None, None, 2.0, 3.0, 4.0]
    assert cdata.moving_average([5.0], 2) == [None]


def test_percentiles_and_position_literal():
    vals = [float(v) for v in range(1, 11)] + [-3.0, None]
    # 最近秩：30% → 第 3 个、50% → 第 5 个、70% → 第 7 个
    assert cdata.percentile_lines(vals) == {0.3: 3.0, 0.5: 5.0, 0.7: 7.0}
    assert cdata.position(vals, 3.0) == 0.3 and cdata.position(vals, -1.0) is None and cdata.position([], 1) is None
    assert cdata.percentile_lines([]) == {}


def test_parse_valuation_and_frame_breaks_on_losses():
    pts = cdata.parse_valuation([{"TRADE_DATE": "2026-11-13 00:00:00", "PE_TTM": 21.8, "PB_MRQ": 7.1},
                                 {"TRADE_DATE": "2026-11-12", "PE_TTM": -5, "PB_MRQ": "-"},
                                 {"TRADE_DATE": "bad"}])
    assert pts == [ValuationPoint(date(2026, 11, 12), -5.0, None), ValuationPoint(date(2026, 11, 13), 21.8, 7.1)]
    df = figures.valuation_frame(pts, "pe")
    assert list(df["PE(TTM)"].isna()) == [True, False]   # 亏损日留空：折线在此断开


def test_value_cap():
    assert figures.value_cap([10.0] * 30) is None
    vals = [10.0] * 29 + [100.0]
    assert figures.value_cap(vals) == 15.0               # 95% 分位 10 × 1.5
    assert figures.value_cap([1.0, 100.0]) is None       # 样本太少不截断


def test_fetch_years_uses_four_tables(monkeypatch):
    calls = []

    class R:
        def __init__(self, rows):
            self.rows = rows

        def json(self):
            return {"success": True, "result": {"data": self.rows}}

    def get(url, params=None, timeout=None):
        calls.append(params["reportName"])
        if params["reportName"] == "RPT_LICO_FN_CPD":
            return R([{"REPORTDATE": "2025-12-31", "WEIGHTAVG_ROE": 20.0, "TOTAL_OPERATE_INCOME": 1e9}])
        if params["reportName"] == "RPT_DMSK_FN_BALANCE":
            raise ConnectionError("down")
        return R([])

    monkeypatch.setattr("family_app.masters.data.time.sleep", lambda s: None)
    ys = cdata.fetch_years("600519", now=datetime(2026, 11, 23, tzinfo=BEIJING), get=get)
    assert ys == (Year(2025, roe=20.0, revenue=1e9),)
    assert sorted(set(calls)) == ["RPT_DMSK_FN_BALANCE", "RPT_DMSK_FN_CASHFLOW", "RPT_DMSK_FN_INCOME", "RPT_LICO_FN_CPD"]


def stock(code, industry, cap):
    return Stock(code, f"公司{code}", industry, 10.0, 0.0, 15.0, 1.5, cap, 10.0, 5.0, 5.0, "2026-09-30")


def test_peers_keeps_self_when_outside_top():
    u = Universe("2026-11-20", "2026-11-20T16:30:00+08:00",
                 tuple([stock(f"6000{i:02d}", "银行Ⅱ", 1e12 - i * 1e9) for i in range(12)] + [stock("000001", "白酒Ⅱ", 1e9)]))
    industry, group = cdata.peers(u, "600011", limit=5)
    assert industry == "银行Ⅱ" and [s.code for s in group] == ["600000", "600001", "600002", "600003", "600011"]
    assert cdata.peers(u, "300750") == ("", []) and cdata.peers(None, "600000") == ("", [])


# ---------------------------------------------------------------------------
# 图表结构
# ---------------------------------------------------------------------------


def _scales(spec, channel):
    found = []

    def walk(node):
        if isinstance(node, dict):
            enc = node.get("encoding") or {}
            if channel in enc and isinstance(enc[channel], dict) and "scale" in enc[channel]:
                found.append(enc[channel]["scale"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(spec)
    return found


def test_kline_colors_scales_and_shape():
    df = figures.ohlc_frame(bars(), days_shown=60)
    assert set(df["方向"]) == {"涨", "跌"} and df["MA20"].notna().all() and "MA60" in df
    price, volume = figures.kline(df, figures.candle_width(len(df)))
    p, v = price.to_dict(), volume.to_dict()
    assert p["resolve"]["scale"]["color"] == "independent"       # 均线不会被涂成红绿
    ranges = [s.get("range") for s in _scales(p, "color")]
    assert [style.UP, style.DOWN, style.INK_MUTED] in ranges and list(figures.MA_COLORS) in ranges
    assert "#eb6834" not in json.dumps(p)                          # 橙色与 K 线红绿分不清，不用
    fills = [s.get("range") for s in _scales(p, "fill")]
    assert [style.SURFACE, style.DOWN, style.INK_MUTED] in fills    # 阳线空心
    assert p["width"] == "container" and v["width"] == "container"
    assert "vconcat" not in p and "layer" in p                      # 成交量单独一张图，不用双坐标轴


def test_candle_width_bounds():
    assert figures.candle_width(10) == 8.0 and figures.candle_width(10000) == 1.0


def test_finance_small_multiples_one_chart_per_available_metric():
    years = (Year(2025, roe=20.0, revenue=2e9, net_profit=-1e8), Year(2024, roe=18.0, revenue=1e9, net_profit=2e8))
    df = figures.finance_frame(years)
    assert list(df["年份"]) == ["2024", "2025"] and list(df["营收（亿元）"]) == [10.0, 20.0]
    charts = figures.finance_small_multiples(df)
    titles = [c.to_dict()["title"] for c in charts]
    assert [t["text"] for t in titles] == ["营收（亿元）", "归母净利（亿元）", "ROE（%）"]
    assert titles[1]["subtitle"] == "2025 年：-1.0"


def test_valuation_chart_spec():
    pts = [ValuationPoint(date(2026, 1, 1) + timedelta(days=i), float(10 + i % 7), 2.0) for i in range(40)]
    df = figures.valuation_frame(pts, "pe")
    spec = figures.valuation_chart(df, cdata.percentile_lines(df["PE(TTM)"].tolist()), "PE", cap=12.0).to_dict()
    text = json.dumps(spec)
    assert '"domainMax": 12.0' in text and "break-paths-show-domains" in text


def test_pos_phrase():
    assert charts_view.pos_phrase(0.004) == "处于近 5 年最低的 1% 以内"
    assert charts_view.pos_phrase(0.31) == "处于近 5 年 31% 分位"


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------


@pytest.fixture
def offline_charts(monkeypatch):
    vals = [ValuationPoint(date(2021, 11, 24) + timedelta(days=i), float(20 + (i % 50)), 3.0 + (i % 9) / 10)
            for i in range(0, 1800, 2)]
    monkeypatch.setattr(charts_view, "_ohlc", lambda code, today: bars(200))
    monkeypatch.setattr(charts_view, "_valuation", lambda code, today: vals)
    monkeypatch.setattr(charts_view, "_years", lambda code, today: (Year(2025, roe=30.0, revenue=1e11),
                                                                      Year(2024, roe=28.0, revenue=9e10)))


def test_stock_board_renders_all_tabs(family, offline_charts):
    mom = logged_in(family, "mom", "mom-secret-pass")
    at = AppTest.from_string("from family_app.ui.views import stock\nstock.render()\n", default_timeout=60)
    at.session_state[svc.SESSION_USER] = mom
    at.session_state["stock_board_prefill"] = "600519"
    at.run()
    assert not at.exception
    t = texts(at)
    assert "贵州茅台（600519）" in t and "阳线（收盘高于开盘）为空心红框" in t
    assert "虚线为 30% / 50% / 70% 分位" in t and "合并口径" in t
    assert "不在市值前 1500" in t                          # 测试夹具没有候选范围
    assert [tab.label for tab in at.tabs] == ["行情", "财务", "估值", "同行"]
    assert len(at.get("vega_lite_chart")) >= 5      # K 线、成交量、2 张财务、PE、PB


def test_stock_board_failures_show_warning(family, monkeypatch):
    mom = logged_in(family, "mom", "mom-secret-pass")

    def boom(code, today):
        raise ConnectionError("secret-host refused")

    for name in ("_ohlc", "_valuation", "_years"):
        monkeypatch.setattr(charts_view, name, boom)
    at = AppTest.from_string("from family_app.ui.views import stock\nstock.render()\n", default_timeout=60)
    at.session_state[svc.SESSION_USER] = mom
    at.session_state["stock_board_prefill"] = "600519"
    at.run()
    assert not at.exception
    t = texts(at)
    assert t.count(charts_view.UNAVAILABLE) == 3 and "secret" not in t


def test_report_page_has_chart_tab(family, offline_charts):
    mom = logged_in(family, "mom", "mom-secret-pass")
    with family.db.session() as s:
        r = repo.create_report(s, mom.id, code="600519", trade_date=date(2026, 11, 14), stock_name="贵州茅台")
        repo.complete_report(s, mom.id, r.id, state={"engine": {}, "meta": {}}, rating="Hold")
        rid = r.id
    at = AppTest.from_string(f"from family_app.ui.views import report_view\nreport_view.render_report({mom.id}, {rid})\n",
                             default_timeout=60)
    at.session_state[svc.SESSION_USER] = mom
    at.run()
    assert not at.exception and "图表" in [t.label for t in at.tabs]
    assert "不是报告分析日当时的数据" in texts(at)


def test_home_daily_watch_has_chart_button(family, tmp_path):
    from tests.family_app.test_family_picks import with_picks

    mom = logged_in(family, "mom", "mom-secret-pass")
    with_picks(family, tmp_path).ensure_fresh()
    at = run_view("home", mom, family)
    assert not at.exception and any(b.key == "watch_chart_600001" for b in at.button)
