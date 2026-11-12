"""family_app.risk：阈值设置、集中度、浮亏、压力情景、中文解释。预期值手算为字面量。"""

from datetime import datetime
from decimal import Decimal

import pytest

from family_app.database import repositories as repo
from family_app.database.session import Database
from family_app.market.industry import Industry
from family_app.market.quotes import Quote, QuoteStatus
from family_app.market.session import BEIJING
from family_app.portfolio.calculations import PositionInput, fmt_money, fmt_pct, value_portfolio
from family_app.risk import explain
from family_app.risk.rules import Level, assess
from family_app.risk.settings import DEFAULTS, InvalidRiskSettings, build_settings

D = Decimal
T = datetime(2026, 11, 12, 13, 27, tzinfo=BEIJING)


def q(code, price, name=""):
    return Quote(code, name, D(price), None, None, T, "腾讯财经", QuoteStatus.LIVE, "", T)


def ind(code, level1):
    return Industry(code, level1, "", "", "东方财富行业分类", T)


POSITIONS = [
    PositionInput("600519", "贵州茅台", 100, D("1400.5")),
    PositionInput("000001", "平安银行", 2000, D("12.345")),
    PositionInput("300750", "宁德时代", 300, D("200")),
]
QUOTES = {"600519": q("600519", "1408.01", "贵州茅台"), "000001": q("000001", "11.79", "平安银行"),
          "300750": q("300750", "242.03", "宁德时代")}
INDUSTRIES = {"600519": ind("600519", "食品饮料"), "000001": ind("000001", "金融"),
              "300750": ind("300750", "电气设备")}


@pytest.fixture
def report():
    return assess(value_portfolio(POSITIONS, QUOTES), INDUSTRIES)


def kinds(r):
    return [(f.kind, f.codes) for f in r.findings]


# ---------------------------------------------------------------------------
# 阈值设置
# ---------------------------------------------------------------------------


def test_defaults():
    assert (DEFAULTS.max_single_weight, DEFAULTS.max_industry_weight) == (D("0.30"), D("0.50"))
    assert (DEFAULTS.scenario_market_drop, DEFAULTS.scenario_top_drop, DEFAULTS.scenario_industry_drop) == (
        D("0.10"), D("0.20"), D("0.15"))


@pytest.mark.parametrize("raw", ["25", "25%", " 25 ", 25, D("25")])
def test_build_from_percent_input(raw):
    s = build_settings(percent=True, max_single_weight=raw)
    assert s.max_single_weight == D("0.25") and s.max_industry_weight == DEFAULTS.max_industry_weight


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("max_single_weight", "4", "5% 到 100% 之间，收到 4%"),
        ("max_single_weight", "101", "收到 101%"),
        ("position_loss_alert", "95", "1% 到 90% 之间"),
        ("scenario_market_drop", "0", "收到 0%"),
        ("scenario_top_drop", "abc", "需要填写数字"),
        ("scenario_top_drop", "", "需要填写数字"),
        ("scenario_top_drop", True, "需要填写数字"),
        ("scenario_top_drop", "NaN", "需要填写数字"),
    ],
)
def test_invalid_settings(field, value, reason):
    with pytest.raises(InvalidRiskSettings, match=reason):
        build_settings(percent=True, **{field: value})


def test_unknown_setting_rejected():
    with pytest.raises(InvalidRiskSettings, match="未知"):
        build_settings(stop_loss=10)


# ---------------------------------------------------------------------------
# 集中度（默认阈值）
# ---------------------------------------------------------------------------


def test_findings_for_example_portfolio(report):
    assert kinds(report) == [
        ("single_stock", ("600519",)),     # 59.41% ≥ 30%
        ("single_stock", ("300750",)),     # 30.64% ≥ 30%
        ("industry", ("600519",)),         # 食品饮料 59.41% ≥ 50%
    ]
    assert all(f.level is Level.WARNING for f in report.findings)
    first = report.findings[0]
    assert "59.41%" in first.title and "上限 30.00%" in first.title
    assert "5.94%" in first.detail  # 它涨跌 10%，组合跟着约 5.94%


def test_industry_breakdown(report):
    assert [(e.industry, fmt_pct(e.weight), fmt_money(e.market_value)) for e in report.industries] == [
        ("食品饮料", "59.41%", "140,801.00"),
        ("电气设备", "30.64%", "72,609.00"),
        ("金融", "9.95%", "23,580.00"),
    ]
    assert report.unknown_industry is None


def test_concentration_limit_is_exclusive():
    # 上限语义：正好等于上限不提醒，超过才提醒
    two = [PositionInput("600519", "", 1, D("1")), PositionInput("000001", "", 1, D("1"))]
    r = assess(value_portfolio(two, {"600519": q("600519", "10"), "000001": q("000001", "10")}),
               {}, build_settings(percent=True, max_single_weight=50))
    assert not any(f.kind == "single_stock" for f in r.findings)
    r = assess(value_portfolio(two, {"600519": q("600519", "10.01"), "000001": q("000001", "10")}),
               {}, build_settings(percent=True, max_single_weight=50))
    assert [f.codes for f in r.findings if f.kind == "single_stock"] == [("600519",)]


def test_limit_100_percent_turns_concentration_alert_off():
    one = [PositionInput("600519", "", 1, D("1"))]
    r = assess(value_portfolio(one, {"600519": q("600519", "10")}), {"600519": ind("600519", "食品饮料")},
               build_settings(percent=True, max_single_weight=100, max_industry_weight=100))
    assert not any(f.kind in ("single_stock", "industry") for f in r.findings)


def test_single_stock_portfolio_flagged_by_default():
    one = [PositionInput("600519", "", 1, D("1"))]
    r = assess(value_portfolio(one, {"600519": q("600519", "10")}), {})
    assert "只有这一只股票" in r.findings[0].detail


def test_loss_alert_line_is_inclusive():
    pos = [PositionInput("600000", "", 100, D("10"))]
    r = assess(value_portfolio(pos, {"600000": q("600000", "8.50")}), {},   # 正好 -15%
               build_settings(percent=True, max_single_weight=100))
    assert any(f.kind == "position_loss" for f in r.findings)


def test_custom_thresholds_change_findings():
    s = build_settings(percent=True, max_single_weight=60, max_industry_weight=60)
    r = assess(value_portfolio(POSITIONS, QUOTES), INDUSTRIES, s)
    assert r.findings == ()


def test_same_industry_two_stocks_combined():
    inds = {**INDUSTRIES, "000001": ind("000001", "电气设备")}
    r = assess(value_portfolio(POSITIONS, QUOTES), inds, build_settings(percent=True, max_single_weight=100))
    elec = next(e for e in r.industries if e.industry == "电气设备")
    assert fmt_pct(elec.weight) == "40.59%"          # (72609 + 23580) / 236990
    assert set(elec.codes) == {"300750", "000001"}


def test_unknown_industry_reported_separately():
    r = assess(value_portfolio(POSITIONS, QUOTES), {k: v for k, v in INDUSTRIES.items() if k != "300750"})
    assert r.unknown_industry.codes == ("300750",) and fmt_pct(r.unknown_industry.weight) == "30.64%"
    assert "电气设备" not in [e.industry for e in r.industries]
    assert any("查不到行业" in n and "300750" in n for n in r.data_notes)
    assert not any(s.key == "industry:行业未知" for s in r.scenarios)


# ---------------------------------------------------------------------------
# 浮亏
# ---------------------------------------------------------------------------


def test_position_and_portfolio_loss():
    pos = [PositionInput("600000", "浦发银行", 1000, D("12.00"))]
    r = assess(value_portfolio(pos, {"600000": q("600000", "10.19", "浦发银行")}), {},
               build_settings(percent=True, max_single_weight=100))
    assert kinds(r) == [("position_loss", ("600000",)), ("portfolio_loss", ("600000",))]
    assert "15.08%" in r.findings[0].title and "1,810.00" in r.findings[0].title
    # 不给买卖指令
    assert "不说明应该卖出" in r.findings[0].detail and "补仓" in r.findings[0].detail


def test_loss_just_below_threshold_not_flagged():
    pos = [PositionInput("600000", "", 100, D("10"))]
    r = assess(value_portfolio(pos, {"600000": q("600000", "8.51")}), {},   # -14.9%
               build_settings(percent=True, max_single_weight=100))
    assert not any(f.kind == "position_loss" for f in r.findings)


def test_example_portfolio_has_no_loss_findings(report):
    # 000001 浮亏 4.50%，没到 15%
    assert not any(f.kind in ("position_loss", "portfolio_loss") for f in report.findings)


# ---------------------------------------------------------------------------
# 压力情景（手算）
# ---------------------------------------------------------------------------


def scen(report, key):
    return next(s for s in report.scenarios if s.key == key)


def test_scenario_market(report):
    s = scen(report, "market")
    assert (fmt_money(s.loss), fmt_pct(s.loss_pct_of_portfolio), fmt_money(s.value_after)) == (
        "23,699.00", "10.00%", "213,291.00")
    assert (fmt_money(s.pnl_after, signed=True), fmt_pct(s.pnl_after_pct, signed=True)) == ("-11,449.00", "-5.09%")


def test_scenario_top_position(report):
    s = scen(report, "top")
    assert s.affected_codes == ("600519",) and "贵州茅台" in s.title
    assert (fmt_money(s.loss), fmt_pct(s.loss_pct_of_portfolio), fmt_money(s.value_after)) == (
        "28,160.20", "11.88%", "208,829.80")
    assert (fmt_money(s.pnl_after, signed=True), fmt_pct(s.pnl_after_pct, signed=True)) == ("-15,910.20", "-7.08%")


def test_scenario_each_industry(report):
    rows = [(s.key, fmt_money(s.loss), fmt_pct(s.loss_pct_of_portfolio))
            for s in report.scenarios if s.key.startswith("industry:")]
    assert rows == [
        ("industry:食品饮料", "21,120.15", "8.91%"),
        ("industry:电气设备", "10,891.35", "4.60%"),
        ("industry:金融", "3,537.00", "1.49%"),
    ]
    food = scen(report, "industry:食品饮料")
    assert (fmt_money(food.value_after), fmt_money(food.pnl_after, signed=True), fmt_pct(food.pnl_after_pct, signed=True)) == (
        "215,869.85", "-8,870.15", "-3.95%")


def test_scenario_uses_custom_drop():
    r = assess(value_portfolio(POSITIONS, QUOTES), INDUSTRIES, build_settings(percent=True, scenario_market_drop=30))
    assert fmt_money(scen(r, "market").loss) == "71,097.00"   # 236990 × 30%


# ---------------------------------------------------------------------------
# 数据不完整
# ---------------------------------------------------------------------------


def test_unpriced_positions_excluded_and_noted():
    quotes = {k: v for k, v in QUOTES.items() if k != "000001"}
    r = assess(value_portfolio(POSITIONS, quotes), INDUSTRIES)
    assert fmt_money(scen(r, "market").loss) == "21,341.00"   # (140801 + 72609) × 10%
    assert "金融" not in [e.industry for e in r.industries]
    assert any("没有价格" in n for n in r.data_notes)


def test_no_prices_at_all():
    r = assess(value_portfolio(POSITIONS, {}), INDUSTRIES)
    assert r.is_empty and r.findings == () and r.scenarios == ()
    assert "无法计算风险" in explain.summarize(r)


def test_empty_portfolio():
    r = assess(value_portfolio([], {}), {})
    assert r.is_empty and "还没有录入持仓" in explain.summarize(r)


# ---------------------------------------------------------------------------
# 中文解释
# ---------------------------------------------------------------------------


def test_summary_text(report):
    text = explain.summarize(report)
    assert text.startswith("发现 3 项需要留意：单只股票仓位偏高、行业过于集中。")
    assert "23,699.00" in text and "不是买卖建议" in text


def test_summary_when_nothing_flagged():
    r = assess(value_portfolio(POSITIONS, QUOTES), INDUSTRIES, build_settings(percent=True, max_single_weight=100, max_industry_weight=100))
    assert explain.summarize(r).startswith("按你设定的提醒线，目前没有需要特别留意")


def test_describe_scenario(report):
    text = explain.describe_scenario(scen(report, "top"))
    assert "28,160.20" in text and "11.88%" in text and "亏损 15,910.20" in text


def test_disclaimer_says_not_a_prediction():
    assert "不是对未来走势的预测" in explain.scenario_disclaimer()


@pytest.mark.parametrize("word", ["建议买入", "建议卖出", "建议补仓", "建议止损", "立即止损", "加仓", "清仓"])
def test_texts_never_give_trade_instructions(report, word):
    loss = assess(value_portfolio([PositionInput("600000", "", 1000, D("12"))], {"600000": q("600000", "8")}), {})
    texts = [explain.summarize(report), explain.summarize(loss)]
    texts += [f.title + f.detail for f in report.findings + loss.findings]
    texts += [explain.describe_scenario(s) for s in report.scenarios]
    assert not any(word in t for t in texts)


# ---------------------------------------------------------------------------
# 数据库：每人一份设置，互相隔离
# ---------------------------------------------------------------------------


@pytest.fixture
def db(tmp_path):
    d = Database.from_url(f"sqlite:///{(tmp_path / 'f.db').as_posix()}")
    d.create_all()
    with d.session() as s:
        repo.create_user(s, username="alice", display_name="A", password_hash="x")
        repo.create_user(s, username="bob", display_name="B", password_hash="x")
    return d


def test_risk_settings_default_save_reset_isolated(db):
    with db.session() as s:
        assert repo.get_risk_settings(s, 1) == DEFAULTS
        repo.save_risk_settings(s, 1, build_settings(percent=True, max_single_weight=20))
    with db.session() as s:
        assert repo.get_risk_settings(s, 1).max_single_weight == D("0.2")
        assert repo.get_risk_settings(s, 2) == DEFAULTS           # Bob 不受影响
        repo.save_risk_settings(s, 1, build_settings(percent=True, max_single_weight=25))
    with db.session() as s:
        assert repo.get_risk_settings(s, 1).max_single_weight == D("0.25")
        repo.reset_risk_settings(s, 1)
    with db.session() as s:
        assert repo.get_risk_settings(s, 1) == DEFAULTS


def test_risk_service_end_to_end(db):
    from family_app.portfolio.service import PortfolioService
    from family_app.risk.service import RiskService

    with db.session() as s:
        for p in POSITIONS:
            repo.add_holding(s, 1, repo.parse_holding_input(code=p.code, name=p.name, shares=p.shares, avg_cost=p.avg_cost))
        repo.save_risk_settings(s, 1, build_settings(percent=True, max_single_weight=60, max_industry_weight=60))

    class FakeQuotes:
        def get_quotes(self, codes):
            return {c: QUOTES[c] for c in codes}

    class FakeIndustries:
        def __init__(self):
            self.calls = []

        def get_industries(self, codes):
            self.calls.append(sorted(codes))
            return {c: INDUSTRIES[c] for c in codes}

    fi = FakeIndustries()
    result = RiskService(db, PortfolioService(db, FakeQuotes()), fi).assess_user(1)
    assert result.report.findings == ()      # 用了 Alice 自己的 60% 阈值
    assert fmt_money(scen(result.report, "market").loss) == "23,699.00"
    assert fi.calls == [["000001", "300750", "600519"]]
