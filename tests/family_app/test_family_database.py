"""family_app.database：表结构、金额精度、持仓 CRUD、用户数据隔离。"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from family_app.database import repositories as repo
from family_app.database.models import Holding
from family_app.database.session import Database


@pytest.fixture
def db(tmp_path):
    d = Database.from_url(f"sqlite:///{(tmp_path / 'family.db').as_posix()}")
    d.create_all()
    return d


@pytest.fixture
def two_users(db):
    with db.session() as s:
        a = repo.create_user(s, username="alice", display_name="爱丽丝", password_hash="x")
        b = repo.create_user(s, username="bob", display_name="鲍勃", password_hash="x")
        return a.id, b.id


def _h(**over):
    fields = dict(code="600519", name="贵州茅台", shares=100, avg_cost="1400.5")
    fields.update(over)
    return repo.parse_holding_input(**fields)


# ---------------------------------------------------------------------------
# 基础设施
# ---------------------------------------------------------------------------


def test_create_all_is_idempotent(db):
    db.create_all()
    db.create_all()


def test_database_file_and_parent_dir_are_created(tmp_path):
    target = tmp_path / "nested" / "dir" / "family.db"
    d = Database.from_url(f"sqlite:///{target.as_posix()}")
    d.create_all()
    assert target.exists()


def test_sqlite_foreign_keys_are_enforced(db):
    with pytest.raises(IntegrityError):
        with db.session() as s:
            s.add(Holding(user_id=999, code="600519", shares=1, avg_cost=Decimal("1")))
            s.flush()


def test_session_rolls_back_on_error(db, two_users):
    a, _ = two_users
    with pytest.raises(RuntimeError):
        with db.session() as s:
            repo.add_holding(s, a, _h())
            raise RuntimeError("boom")
    with db.session() as s:
        assert repo.list_holdings(s, a) == []


def test_deleting_user_cascades_to_their_data(db, two_users):
    a, b = two_users
    with db.session() as s:
        repo.add_holding(s, a, _h())
        repo.add_holding(s, b, _h())
    with db.session() as s:
        s.delete(repo.get_user(s, a))
    with db.session() as s:
        assert s.execute(text("select count(*) from holdings")).scalar() == 1


# ---------------------------------------------------------------------------
# 金额精度
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("cost", ["12.34", "0.0001", "1400.5", "8.6000", "999999.9999"])
def test_cost_round_trips_exactly(db, two_users, cost):
    a, _ = two_users
    with db.session() as s:
        hid = repo.add_holding(s, a, _h(avg_cost=cost)).id
    with db.session() as s:
        got = repo.get_holding(s, a, hid).avg_cost
    assert isinstance(got, Decimal)
    assert got == Decimal(cost)


def test_cost_stored_as_plain_decimal_string(db, two_users):
    a, _ = two_users
    with db.session() as s:
        repo.add_holding(s, a, _h(avg_cost="12.34"))
    with db.session() as s:
        raw = s.execute(text("select avg_cost from holdings")).scalar()
    assert raw == "12.34"


def test_float_cannot_be_written_directly(db, two_users):
    a, _ = two_users
    with pytest.raises(Exception):
        with db.session() as s:
            s.add(Holding(user_id=a, code="600519", shares=1, avg_cost=12.34))
            s.flush()


def test_timestamps_are_timezone_aware_utc(db, two_users):
    a, _ = two_users
    with db.session() as s:
        hid = repo.add_holding(s, a, _h()).id
    with db.session() as s:
        created = repo.get_holding(s, a, hid).created_at
    assert created.tzinfo == timezone.utc


# ---------------------------------------------------------------------------
# 持仓录入校验
# ---------------------------------------------------------------------------


def test_float_cost_from_form_keeps_typed_value():
    assert _h(avg_cost=12.34).avg_cost == Decimal("12.34")


def test_cost_with_thousands_separator():
    assert _h(avg_cost="1,400.50").avg_cost == Decimal("1400.50")


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("code", "510300", "不支持基金"),
        ("code", "00700", "港股"),
        ("shares", 0, "大于 0"),
        ("shares", -100, "大于 0"),
        ("shares", 100.5, "整数"),
        ("shares", "1e3", "正整数"),
        ("shares", True, "整数"),
        ("shares", 10**11, "合理范围"),
        ("avg_cost", "0", "大于 0"),
        ("avg_cost", "-1", "大于 0"),
        ("avg_cost", "abc", "必须是数字"),
        ("avg_cost", "", "请填写"),
        ("avg_cost", "NaN", "大于 0"),
        ("avg_cost", "12.34567", "最多保留 4 位小数"),
        ("avg_cost", "2000000", "合理范围"),
        ("name", "名" * 41, "40"),
    ],
)
def test_invalid_holding_input_has_chinese_reason(field, value, reason):
    with pytest.raises(repo.InputError, match=reason):
        _h(**{field: value})


def test_future_buy_date_rejected():
    with pytest.raises(repo.InputError, match="不能晚于今天"):
        _h(buy_date=date.today() + timedelta(days=3))


def test_shares_string_with_commas_ok():
    assert _h(shares="1,000").shares == 1000


# ---------------------------------------------------------------------------
# 持仓 CRUD
# ---------------------------------------------------------------------------


def test_holding_crud(db, two_users):
    a, _ = two_users
    with db.session() as s:
        hid = repo.add_holding(s, a, _h(buy_date=date(2026, 1, 5), note="长期")).id
    with db.session() as s:
        h = repo.get_holding(s, a, hid)
        assert (h.code, h.shares, h.avg_cost, h.buy_date, h.note) == (
            "600519", 100, Decimal("1400.5"), date(2026, 1, 5), "长期"
        )
        repo.update_holding(s, a, hid, _h(shares=200, avg_cost="1380"))
    with db.session() as s:
        h = repo.get_holding(s, a, hid)
        assert (h.shares, h.avg_cost) == (200, Decimal("1380"))
        repo.delete_holding(s, a, hid)
    with db.session() as s:
        assert repo.list_holdings(s, a) == []


def test_duplicate_holding_rejected_without_losing_other_work(db, two_users):
    a, _ = two_users
    with db.session() as s:
        repo.add_holding(s, a, _h())
    with db.session() as s:
        repo.add_holding(s, a, _h(code="000001", name="平安银行", avg_cost="11"))
        with pytest.raises(repo.Duplicate, match="已经录入过 600519"):
            repo.add_holding(s, a, _h())
    with db.session() as s:
        # 同一会话里先加的 000001 不能被连带回滚
        assert [h.code for h in repo.list_holdings(s, a)] == ["000001", "600519"]


def test_update_to_existing_code_rejected(db, two_users):
    a, _ = two_users
    with db.session() as s:
        repo.add_holding(s, a, _h())
        other = repo.add_holding(s, a, _h(code="000001", avg_cost="11")).id
    with db.session() as s:
        with pytest.raises(repo.Duplicate):
            repo.update_holding(s, a, other, _h())


def test_update_same_holding_keeping_code_ok(db, two_users):
    a, _ = two_users
    with db.session() as s:
        hid = repo.add_holding(s, a, _h()).id
    with db.session() as s:
        repo.update_holding(s, a, hid, _h(shares=300))


def test_two_users_can_hold_same_stock(db, two_users):
    a, b = two_users
    with db.session() as s:
        repo.add_holding(s, a, _h())
        repo.add_holding(s, b, _h())


# ---------------------------------------------------------------------------
# 用户数据隔离：A 不能读、改、删 B 的任何数据
# ---------------------------------------------------------------------------


@pytest.fixture
def bob_data(db, two_users):
    _, b = two_users
    with db.session() as s:
        hid = repo.add_holding(s, b, _h(avg_cost="1234.5")).id
        wid = repo.add_watch(s, b, "000001", "平安银行").id
        rid = repo.create_report(s, b, code="600519", trade_date=date(2026, 11, 11)).id
    return {"holding": hid, "watch": wid, "report": rid}


def test_alice_lists_see_nothing_of_bob(db, two_users, bob_data):
    a, _ = two_users
    with db.session() as s:
        assert repo.list_holdings(s, a) == []
        assert repo.list_watchlist(s, a) == []
        assert repo.list_reports(s, a) == []


@pytest.mark.parametrize(
    "action",
    [
        lambda s, a, ids: repo.get_holding(s, a, ids["holding"]),
        lambda s, a, ids: repo.update_holding(s, a, ids["holding"], _h(shares=1)),
        lambda s, a, ids: repo.delete_holding(s, a, ids["holding"]),
        lambda s, a, ids: repo.remove_watch(s, a, ids["watch"]),
        lambda s, a, ids: repo.get_report(s, a, ids["report"]),
        lambda s, a, ids: repo.complete_report(s, a, ids["report"], state={}, rating="Buy"),
        lambda s, a, ids: repo.fail_report(s, a, ids["report"], error_message="x"),
    ],
    ids=["get_holding", "update_holding", "delete_holding", "remove_watch",
         "get_report", "complete_report", "fail_report"],
)
def test_alice_cannot_touch_bob_records(db, two_users, bob_data, action):
    a, b = two_users
    with db.session() as s:
        with pytest.raises(repo.NotFound):
            action(s, a, bob_data)

    with db.session() as s:  # Bob 的数据原封不动
        h = repo.get_holding(s, b, bob_data["holding"])
        assert (h.shares, h.avg_cost) == (100, Decimal("1234.5"))
        assert len(repo.list_watchlist(s, b)) == 1
        r = repo.get_report(s, b, bob_data["report"])
        assert (r.status, r.rating) == ("running", None)


def test_not_found_message_does_not_reveal_ownership(db, two_users, bob_data):
    a, _ = two_users
    with db.session() as s:
        with pytest.raises(repo.NotFound) as foreign:
            repo.get_holding(s, a, bob_data["holding"])
        with pytest.raises(repo.NotFound) as missing:
            repo.get_holding(s, a, 987654)
    assert str(foreign.value) == str(missing.value)


@pytest.mark.parametrize("bad", [0, -1, None, "1", True, 1.0])
def test_repositories_reject_non_positive_int_user_id(db, bad):
    with db.session() as s:
        with pytest.raises(ValueError, match="user_id"):
            repo.list_holdings(s, bad)


# ---------------------------------------------------------------------------
# 自选股与报告
# ---------------------------------------------------------------------------


def test_watchlist_add_duplicate_and_invalid(db, two_users):
    a, _ = two_users
    with db.session() as s:
        repo.add_watch(s, a, "sh600519", "贵州茅台")
        with pytest.raises(repo.Duplicate):
            repo.add_watch(s, a, "600519")
        with pytest.raises(repo.InputError, match="港股"):
            repo.add_watch(s, a, "00700")
    with db.session() as s:
        assert [w.code for w in repo.list_watchlist(s, a)] == ["600519"]


def test_report_lifecycle_keeps_state_verbatim(db, two_users):
    a, _ = two_users
    state = {"final_trade_decision": "**Rating**: Hold\n600519 的判断", "nested": {"k": [1, 2]}}
    with db.session() as s:
        rid = repo.create_report(
            s, a, code="600519", stock_name="贵州茅台", trade_date=date(2026, 11, 12),
            question="主要风险？", llm_provider="openai", deep_model="gpt-5.4", quick_model="gpt-5.4-mini",
        ).id
    with db.session() as s:
        repo.complete_report(s, a, rid, state=state, rating="Hold", missing_data_count=2)
    with db.session() as s:
        r = repo.get_report(s, a, rid)
        assert (r.status, r.rating, r.missing_data_count) == ("completed", "Hold", 2)
        assert r.completed_at is not None
        assert repo.report_state(r) == state


def test_failed_report(db, two_users):
    a, _ = two_users
    with db.session() as s:
        rid = repo.create_report(s, a, code="600519", trade_date=date(2026, 11, 12)).id
        repo.fail_report(s, a, rid, error_message="行情数据暂时无法获取")
    with db.session() as s:
        r = repo.get_report(s, a, rid)
        assert (r.status, r.error_message, repo.report_state(r)) == ("failed", "行情数据暂时无法获取", None)


def test_reports_listed_newest_first(db, two_users):
    a, _ = two_users
    with db.session() as s:
        ids = [repo.create_report(s, a, code="600519", trade_date=date(2026, 11, d)).id for d in (10, 11, 12)]
    with db.session() as s:
        assert [r.id for r in repo.list_reports(s, a)] == ids[::-1]


def test_report_rejects_invalid_code(db, two_users):
    a, _ = two_users
    with db.session() as s:
        with pytest.raises(ValueError):
            repo.create_report(s, a, code="00700", trade_date=date(2026, 11, 12))


def test_duplicate_username_rejected(db, two_users):
    with db.session() as s:
        with pytest.raises(repo.Duplicate, match="alice"):
            repo.create_user(s, username="alice", display_name="另一个", password_hash="x")
