"""family_app.portfolio：持仓估值。预期值均为手算后以字面量写入，不由被测代码反推。"""

from datetime import date, datetime
from decimal import Decimal

import pytest

from family_app.database import repositories as repo
from family_app.database.session import Database
from family_app.market.quotes import Quote, QuoteService, QuoteStatus
from family_app.market.session import BEIJING
from family_app.portfolio.calculations import (
    PositionInput,
    fmt_money,
    fmt_pct,
    round_money,
    round_pct,
    value_portfolio,
)
from family_app.portfolio.service import PortfolioService

D = Decimal
T = datetime(2026, 11, 12, 13, 27, 49, tzinfo=BEIJING)


def q(code, price, status=QuoteStatus.LIVE, name=""):
    labels = {QuoteStatus.LIVE: "实时", QuoteStatus.CLOSED: "最近收盘价", QuoteStatus.STALE: "可能已过期",
              QuoteStatus.SUSPENDED: "疑似停牌", QuoteStatus.UNAVAILABLE: "暂无行情"}
    return Quote(
        code=code, name=name, price=D(price) if price is not None else None, prev_close=None,
        change_pct=None, quote_time=T if price is not None else None,
        source="腾讯财经" if price is not None else "", status=status, note="测试", fetched_at=T,
    )


POSITIONS = [
    PositionInput("600519", "贵州茅台", 100, D("1400.5")),
    PositionInput("000001", "平安银行", 2000, D("12.345")),
    PositionInput("300750", "宁德时代", 300, D("200")),
]
QUOTES = {"600519": q("600519", "1408.01"), "000001": q("000001", "11.79"), "300750": q("300750", "242.03")}


@pytest.fixture
def summary():
    return value_portfolio(POSITIONS, QUOTES)


def by_code(summary):
    return {p.code: p for p in summary.positions}


# ---------------------------------------------------------------------------
# 单只持仓（手算）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "code,cost,mv,pnl,pct",
    [
        ("600519", "140,050.00", "140,801.00", "+751.00", "+0.54%"),
        ("000001", "24,690.00", "23,580.00", "-1,110.00", "-4.50%"),
        ("300750", "60,000.00", "72,609.00", "+12,609.00", "+21.02%"),   # 21.015% 四舍五入
    ],
)
def test_position_values_hand_calculated(summary, code, cost, mv, pnl, pct):
    p = by_code(summary)[code]
    assert fmt_money(p.cost_basis) == cost
    assert fmt_money(p.market_value) == mv
    assert fmt_money(p.unrealized_pnl, signed=True) == pnl
    assert fmt_pct(p.unrealized_pnl_pct, signed=True) == pct


def test_exact_values_are_not_prematurely_rounded(summary):
    p = by_code(summary)["000001"]
    assert p.cost_basis == D("24690.000")            # 2000 × 12.345，精确
    assert p.unrealized_pnl == D("-1110.000")
    assert p.unrealized_pnl_pct == D("-1110") / D("24690")


@pytest.mark.parametrize("code,weight", [("600519", "59.41%"), ("000001", "9.95%"), ("300750", "30.64%")])
def test_weights_hand_calculated(summary, code, weight):
    assert fmt_pct(by_code(summary)[code].weight) == weight


def test_weights_sum_to_one(summary):
    total = sum(p.weight for p in summary.positions)
    assert abs(total - 1) < D("1e-20")


# ---------------------------------------------------------------------------
# 组合汇总（手算）
# ---------------------------------------------------------------------------


def test_portfolio_totals_hand_calculated(summary):
    assert fmt_money(summary.total_cost_basis) == "224,740.00"
    assert fmt_money(summary.total_market_value) == "236,990.00"
    assert fmt_money(summary.total_unrealized_pnl, signed=True) == "+12,250.00"
    assert fmt_pct(summary.total_unrealized_pnl_pct, signed=True) == "+5.45%"
    assert summary.is_complete and summary.all_realtime and summary.warnings == ()


def test_total_pnl_equals_sum_of_position_pnl(summary):
    assert summary.total_unrealized_pnl == sum(p.unrealized_pnl for p in summary.positions)


def test_total_pct_is_cost_weighted_not_simple_average(summary):
    # 简单平均 (0.54 − 4.50 + 21.02) / 3 ≈ 5.69%，正确的是按成本加权的 5.45%
    assert fmt_pct(summary.total_unrealized_pnl_pct) == "5.45%"


# ---------------------------------------------------------------------------
# 缺价、非实时、停牌
# ---------------------------------------------------------------------------


def test_missing_price_is_excluded_not_zero():
    quotes = {**QUOTES, "000001": q("000001", None, QuoteStatus.UNAVAILABLE)}
    s = value_portfolio(POSITIONS, quotes)
    p = by_code(s)["000001"]
    assert (p.price, p.market_value, p.unrealized_pnl, p.weight) == (None, None, None, None)
    assert p.price_status_label == "暂无行情"

    # 全部成本仍然列出，但盈亏只按有价格的部分算
    assert fmt_money(s.total_cost_basis) == "224,740.00"
    assert fmt_money(s.priced_cost_basis) == "200,050.00"       # 140050 + 60000
    assert fmt_money(s.total_market_value) == "213,410.00"      # 140801 + 72609
    assert fmt_money(s.total_unrealized_pnl, signed=True) == "+13,360.00"
    assert fmt_pct(s.total_unrealized_pnl_pct) == "6.68%"       # 13360 / 200050
    assert fmt_pct(by_code(s)["600519"].weight) == "65.98%"     # 140801 / 213410

    assert s.unpriced_codes == ("000001",) and not s.is_complete and not s.all_realtime
    assert any("000001" in w and "没有计入" in w for w in s.warnings)


def test_code_missing_from_quotes_dict_treated_as_unavailable():
    s = value_portfolio(POSITIONS, {k: v for k, v in QUOTES.items() if k != "300750"})
    assert by_code(s)["300750"].price is None and s.unpriced_codes == ("300750",)


def test_no_prices_at_all():
    s = value_portfolio(POSITIONS, {})
    assert s.total_market_value is None and s.total_unrealized_pnl is None
    assert all(p.weight is None for p in s.positions)
    assert fmt_money(s.total_cost_basis) == "224,740.00"


def test_non_realtime_prices_are_flagged():
    quotes = {**QUOTES, "600519": q("600519", "1402.30", QuoteStatus.CLOSED),
              "000001": q("000001", "11.71", QuoteStatus.SUSPENDED)}
    s = value_portfolio(POSITIONS, quotes)
    assert s.is_complete and not s.all_realtime
    assert s.non_realtime_codes == ("600519", "000001")
    assert by_code(s)["000001"].price_status_label == "疑似停牌"
    assert any("不是实时" in w for w in s.warnings)


def test_zero_or_negative_price_never_used():
    s = value_portfolio(POSITIONS[:1], {"600519": q("600519", "0")})
    assert by_code(s)["600519"].price is None


def test_quote_name_preferred_over_stored_name():
    s = value_portfolio([PositionInput("600519", "旧名", 1, D("1"))], {"600519": q("600519", "2", name="贵州茅台")})
    assert s.positions[0].name == "贵州茅台"


def test_empty_portfolio():
    s = value_portfolio([], {})
    assert s.positions == () and s.total_cost_basis == 0 and s.total_market_value is None
    assert s.is_complete and not s.all_realtime


def test_loss_position():
    s = value_portfolio([PositionInput("600000", "浦发银行", 1000, D("12.00"))], {"600000": q("600000", "10.19")})
    p = s.positions[0]
    assert fmt_money(p.unrealized_pnl, signed=True) == "-1,810.00"
    assert fmt_pct(p.unrealized_pnl_pct, signed=True) == "-15.08%"   # 1810/12000 = 15.0833%


# ---------------------------------------------------------------------------
# 输入防御
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "pos",
    [
        PositionInput("600519", "", 0, D("1")),
        PositionInput("600519", "", -1, D("1")),
        PositionInput("600519", "", True, D("1")),
        PositionInput("600519", "", 1, D("0")),
        PositionInput("600519", "", 1, 12.34),
        PositionInput("600519", "", 1, D("NaN")),
    ],
)
def test_invalid_positions_rejected(pos):
    with pytest.raises(ValueError):
        value_portfolio([pos], {})


def test_duplicate_codes_rejected():
    with pytest.raises(ValueError, match="合并"):
        value_portfolio([POSITIONS[0], POSITIONS[0]], {})


# ---------------------------------------------------------------------------
# 显示格式
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value,expected",
    [("0.005", "0.01"), ("0.004", "0.00"), ("-0.005", "-0.01"), ("2.675", "2.68"), ("1234567.891", "1234567.89")],
)
def test_round_money_half_up(value, expected):
    assert str(round_money(D(value))) == expected


def test_round_pct():
    assert round_pct(D("0.21015")) == D("21.02") and round_pct(D("-0.0449574")) == D("-4.50")


def test_fmt_edge_cases():
    assert fmt_money(None) == "—" and fmt_pct(None) == "—"
    assert fmt_money(D("-0.001")) == "0.00"            # 不显示 -0.00
    assert fmt_money(D("0"), signed=True) == "0.00"    # 0 不加正号
    assert fmt_pct(D("-0.00001")) == "0.00%"
    assert fmt_money(D("1234567.5")) == "1,234,567.50"


# ---------------------------------------------------------------------------
# PortfolioService：数据库 + 行情组装，用户隔离
# ---------------------------------------------------------------------------


class FakeQuotes(QuoteService):
    def __init__(self, quotes):
        self._quotes = quotes
        self.calls = []

    def get_quotes(self, codes):
        codes = list(codes)
        self.calls.append(codes)
        return {c: self._quotes[c] for c in codes if c in self._quotes}


@pytest.fixture
def db(tmp_path):
    d = Database.from_url(f"sqlite:///{(tmp_path / 'f.db').as_posix()}")
    d.create_all()
    return d


def test_service_snapshot_uses_only_own_holdings(db):
    with db.session() as s:
        a = repo.create_user(s, username="alice", display_name="A", password_hash="x").id
        b = repo.create_user(s, username="bob", display_name="B", password_hash="x").id
        for p in POSITIONS:
            repo.add_holding(s, a, repo.parse_holding_input(code=p.code, name=p.name, shares=p.shares, avg_cost=p.avg_cost))
        repo.add_holding(s, b, repo.parse_holding_input(code="601398", shares=10000, avg_cost="5"))

    fake = FakeQuotes(QUOTES)
    snap = PortfolioService(db, fake).snapshot(a)
    assert fmt_money(snap.summary.total_market_value) == "236,990.00"
    assert set(snap.holding_ids) == {"600519", "000001", "300750"}
    assert fake.calls == [["000001", "300750", "600519"]]  # 没有请求 Bob 的 601398


def test_service_empty_portfolio_makes_no_quote_request(db):
    with db.session() as s:
        a = repo.create_user(s, username="alice", display_name="A", password_hash="x").id
    fake = FakeQuotes({})
    snap = PortfolioService(db, fake).snapshot(a)
    assert snap.summary.positions == () and fake.calls == []
