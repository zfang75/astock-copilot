"""数据访问层。UI 和业务代码只通过这里读写数据库。

隔离规则（必须遵守）：
1. 持仓、自选股、报告的每个函数都要求 ``user_id``，查询一律带
   ``WHERE user_id = :user_id``。``user_id`` 只能来自服务端的登录会话，
   不能来自 URL、表单或任何用户输入。
2. 记录不存在、或存在但属于别人，抛同一个 :class:`NotFound`，提示文字也
   相同——不暴露「这条记录存在，只是不是你的」。
3. 用户表的函数不按用户过滤（建号、登录需要），权限检查在 ``auth/service.py``。
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Sequence

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from family_app.database.models import (
    MasterView,
    ReportOutcome,
    ScreenerStrategy,
    PickPreferencesRow,
    RememberToken,
    Holding,
    ReportQuestion,
    ResearchReport,
    RiskSettingsRow,
    UsageEvent,
    User,
    WatchlistItem,
)
from family_app.database.types import utcnow
from family_app.market.codes import normalize_stock_code

_BEIJING = timezone(timedelta(hours=8))

MAX_COST_DECIMALS = 4
MAX_COST = Decimal("1000000")
MAX_SHARES = 10_000_000_000


class NotFound(LookupError):
    """记录不存在或不属于当前用户。两种情况故意不区分。"""

    def __init__(self, what: str = "记录"):
        super().__init__(f"找不到这条{what}。")


class Duplicate(ValueError):
    """违反唯一约束，例如同一只股票重复录入持仓。消息可直接展示给用户。"""


class InputError(ValueError):
    """录入数据不合法。``str(e)`` 是给用户看的中文说明。"""


def _require_user_id(user_id: Any) -> int:
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise ValueError(f"user_id 必须是正整数，收到: {user_id!r}")
    return user_id


def _beijing_today() -> date:
    return datetime.now(_BEIJING).date()


def _first_error(e: ValidationError) -> str:
    err = e.errors()[0]
    msg = str(err.get("msg", "输入有误"))
    # pydantic 自定义校验器的消息形如 "Value error, xxx"
    return msg.removeprefix("Value error, ")


# ---------------------------------------------------------------------------
# 输入校验
# ---------------------------------------------------------------------------


class HoldingInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, frozen=True)

    code: str
    name: str = Field(default="", max_length=40)
    shares: int
    avg_cost: Decimal
    buy_date: date | None = None
    note: str = Field(default="", max_length=200)

    @field_validator("code")
    @classmethod
    def _code(cls, v: str) -> str:
        return normalize_stock_code(v)

    @field_validator("shares", mode="before")
    @classmethod
    def _shares(cls, v: Any) -> int:
        if isinstance(v, bool):
            raise ValueError("持有股数必须是整数。")
        if isinstance(v, float):
            if not v.is_integer():
                raise ValueError("持有股数必须是整数。")
            v = int(v)
        if isinstance(v, str):
            v = v.strip().replace(",", "")
            if not v.isdigit():
                raise ValueError("持有股数必须是正整数。")
            v = int(v)
        if not isinstance(v, int) or v <= 0:
            raise ValueError("持有股数必须大于 0。")
        if v > MAX_SHARES:
            raise ValueError("持有股数超出合理范围，请检查是否多输了位数。")
        return v

    @field_validator("avg_cost", mode="before")
    @classmethod
    def _cost(cls, v: Any) -> Decimal:
        if isinstance(v, bool) or v is None or v == "":
            raise ValueError("请填写平均买入成本。")
        try:
            # float 先转 str，避免 Decimal(12.34) 带出二进制误差
            d = Decimal(str(v).strip().replace(",", ""))
        except Exception:
            raise ValueError("平均买入成本必须是数字，例如 12.35。") from None
        if not d.is_finite() or d <= 0:
            raise ValueError("平均买入成本必须大于 0。")
        if d > MAX_COST:
            raise ValueError("平均买入成本超出合理范围，请检查。")
        if -d.as_tuple().exponent > MAX_COST_DECIMALS:
            # 不悄悄四舍五入：成本是用户的真实数据
            raise ValueError(f"平均买入成本最多保留 {MAX_COST_DECIMALS} 位小数。")
        return d

    @field_validator("buy_date")
    @classmethod
    def _buy_date(cls, v: date | None) -> date | None:
        if v is not None and v > _beijing_today():
            raise ValueError("买入日期不能晚于今天（北京时间）。")
        return v


def parse_holding_input(**fields: Any) -> HoldingInput:
    """把表单字段转成 :class:`HoldingInput`，校验失败抛 :class:`InputError`。"""
    try:
        return HoldingInput(**fields)
    except ValidationError as e:
        raise InputError(_first_error(e)) from None
    except ValueError as e:  # InvalidStockCode 等
        raise InputError(str(e)) from None


# ---------------------------------------------------------------------------
# 用户（不按用户过滤；权限在 auth/service.py）
# ---------------------------------------------------------------------------


def count_users(s: Session) -> int:
    return s.scalar(select(func.count()).select_from(User)) or 0


def get_user(s: Session, user_id: int) -> User | None:
    return s.get(User, _require_user_id(user_id))


def get_user_by_username(s: Session, username: str) -> User | None:
    return s.scalar(select(User).where(User.username == username))


def list_users(s: Session) -> Sequence[User]:
    return s.scalars(select(User).order_by(User.id)).all()


def create_user(
    s: Session, *, username: str, display_name: str, password_hash: str, is_admin: bool = False
) -> User:
    if get_user_by_username(s, username) is not None:
        raise Duplicate(f"用户名「{username}」已被使用。")
    user = User(
        username=username,
        display_name=display_name,
        password_hash=password_hash,
        is_admin=is_admin,
    )
    s.add(user)
    try:
        s.flush()
    except IntegrityError:
        s.rollback()
        raise Duplicate(f"用户名「{username}」已被使用。") from None
    return user


# ---------------------------------------------------------------------------
# 持仓
# ---------------------------------------------------------------------------


def list_holdings(s: Session, user_id: int) -> Sequence[Holding]:
    uid = _require_user_id(user_id)
    return s.scalars(select(Holding).where(Holding.user_id == uid).order_by(Holding.code)).all()


def get_holding(s: Session, user_id: int, holding_id: int) -> Holding:
    uid = _require_user_id(user_id)
    h = s.scalar(select(Holding).where(Holding.id == holding_id, Holding.user_id == uid))
    if h is None:
        raise NotFound("持仓")
    return h


def _duplicate_holding_message(code: str) -> str:
    return f"你已经录入过 {code} 的持仓，请直接修改原来那条。"


def _check_no_other_holding(s: Session, uid: int, code: str, exclude_id: int | None = None) -> None:
    # 先查再写：IntegrityError 之后只能整个会话回滚，会连带撤销同一会话里的其它操作。
    # 数据库唯一约束仍在，作为并发写入时的最后一道防线。
    q = select(Holding.id).where(Holding.user_id == uid, Holding.code == code)
    if exclude_id is not None:
        q = q.where(Holding.id != exclude_id)
    if s.scalar(q) is not None:
        raise Duplicate(_duplicate_holding_message(code))


def _flush_or_duplicate(s: Session, code: str) -> None:
    try:
        s.flush()
    except IntegrityError:
        s.rollback()
        raise Duplicate(_duplicate_holding_message(code)) from None


def add_holding(s: Session, user_id: int, data: HoldingInput) -> Holding:
    uid = _require_user_id(user_id)
    _check_no_other_holding(s, uid, data.code)
    h = Holding(
        user_id=uid,
        code=data.code,
        name=data.name,
        shares=data.shares,
        avg_cost=data.avg_cost,
        buy_date=data.buy_date,
        note=data.note,
    )
    s.add(h)
    _flush_or_duplicate(s, data.code)
    return h


def update_holding(s: Session, user_id: int, holding_id: int, data: HoldingInput) -> Holding:
    h = get_holding(s, user_id, holding_id)  # 不是自己的直接 NotFound
    _check_no_other_holding(s, h.user_id, data.code, exclude_id=h.id)
    h.code = data.code
    h.name = data.name
    h.shares = data.shares
    h.avg_cost = data.avg_cost
    h.buy_date = data.buy_date
    h.note = data.note
    _flush_or_duplicate(s, data.code)
    return h


def delete_holding(s: Session, user_id: int, holding_id: int) -> None:
    h = get_holding(s, user_id, holding_id)
    s.delete(h)
    s.flush()


# ---------------------------------------------------------------------------
# 自选股
# ---------------------------------------------------------------------------


def list_watchlist(s: Session, user_id: int) -> Sequence[WatchlistItem]:
    uid = _require_user_id(user_id)
    return s.scalars(
        select(WatchlistItem).where(WatchlistItem.user_id == uid).order_by(WatchlistItem.created_at)
    ).all()


def add_watch(s: Session, user_id: int, code: str, name: str = "", note: str = "") -> WatchlistItem:
    uid = _require_user_id(user_id)
    try:
        norm = normalize_stock_code(code)
    except ValueError as e:
        raise InputError(str(e)) from None
    if s.scalar(
        select(WatchlistItem.id).where(WatchlistItem.user_id == uid, WatchlistItem.code == norm)
    ) is not None:
        raise Duplicate(f"{norm} 已经在你的自选股里了。")
    item = WatchlistItem(user_id=uid, code=norm, name=name.strip()[:40], note=note.strip()[:200])
    s.add(item)
    try:
        s.flush()
    except IntegrityError:
        s.rollback()
        raise Duplicate(f"{norm} 已经在你的自选股里了。") from None
    return item


def remove_watch(s: Session, user_id: int, item_id: int) -> None:
    uid = _require_user_id(user_id)
    item = s.scalar(
        select(WatchlistItem).where(WatchlistItem.id == item_id, WatchlistItem.user_id == uid)
    )
    if item is None:
        raise NotFound("自选股")
    s.delete(item)
    s.flush()


# ---------------------------------------------------------------------------
# 研究报告
# ---------------------------------------------------------------------------


def create_report(
    s: Session,
    user_id: int,
    *,
    code: str,
    trade_date: date,
    stock_name: str = "",
    question: str = "",
    llm_provider: str = "",
    deep_model: str = "",
    quick_model: str = "",
) -> ResearchReport:
    uid = _require_user_id(user_id)
    r = ResearchReport(
        user_id=uid,
        code=normalize_stock_code(code),
        stock_name=stock_name[:40],
        trade_date=trade_date,
        question=question,
        status="running",
        llm_provider=llm_provider,
        deep_model=deep_model,
        quick_model=quick_model,
    )
    s.add(r)
    s.flush()
    return r


def get_report(s: Session, user_id: int, report_id: int) -> ResearchReport:
    uid = _require_user_id(user_id)
    r = s.scalar(
        select(ResearchReport).where(ResearchReport.id == report_id, ResearchReport.user_id == uid)
    )
    if r is None:
        raise NotFound("研究报告")
    return r


def list_reports(s: Session, user_id: int, limit: int = 50) -> Sequence[ResearchReport]:
    uid = _require_user_id(user_id)
    return s.scalars(
        select(ResearchReport)
        .where(ResearchReport.user_id == uid)
        .order_by(ResearchReport.created_at.desc(), ResearchReport.id.desc())
        .limit(limit)
    ).all()


def complete_report(
    s: Session,
    user_id: int,
    report_id: int,
    *,
    state: dict[str, Any],
    rating: str | None,
    missing_data_count: int = 0,
) -> ResearchReport:
    r = get_report(s, user_id, report_id)
    # ensure_ascii=False：中文原样保存，便于排查；内容不做任何改写
    r.state_json = json.dumps(state, ensure_ascii=False, default=str)
    r.rating = rating
    r.missing_data_count = missing_data_count
    r.status = "completed"
    r.completed_at = utcnow()
    s.flush()
    return r


def fail_report(s: Session, user_id: int, report_id: int, *, error_message: str) -> ResearchReport:
    r = get_report(s, user_id, report_id)
    r.status = "failed"
    r.error_message = error_message
    r.completed_at = utcnow()
    s.flush()
    return r


def report_state(r: ResearchReport) -> dict[str, Any] | None:
    return None if r.state_json is None else json.loads(r.state_json)


# ---------------------------------------------------------------------------
# 风险设置
# ---------------------------------------------------------------------------


def get_risk_settings(s: Session, user_id: int) -> "RiskSettings":
    """读取本人的风险设置；从未保存过时返回默认值。"""
    from family_app.risk.settings import DEFAULTS, RiskSettings

    uid = _require_user_id(user_id)
    row = s.get(RiskSettingsRow, uid)
    if row is None:
        return DEFAULTS
    return RiskSettings(**{name: getattr(row, name) for name in RiskSettings.__dataclass_fields__})


def save_risk_settings(s: Session, user_id: int, settings: "RiskSettings") -> None:
    """保存本人的风险设置。``settings`` 应来自 risk.settings.build_settings（已校验）。"""
    from family_app.risk.settings import as_dict

    uid = _require_user_id(user_id)
    row = s.get(RiskSettingsRow, uid)
    if row is None:
        row = RiskSettingsRow(user_id=uid, **as_dict(settings))
        s.add(row)
    else:
        for name, value in as_dict(settings).items():
            setattr(row, name, value)
    s.flush()


def reset_risk_settings(s: Session, user_id: int) -> None:
    uid = _require_user_id(user_id)
    row = s.get(RiskSettingsRow, uid)
    if row is not None:
        s.delete(row)
        s.flush()


# ---------------------------------------------------------------------------
# 报告追问
# ---------------------------------------------------------------------------

MAX_QUESTION_LENGTH = 500


def add_question(
    s: Session, user_id: int, report_id: int, *, question: str, answer: str, model: str = ""
) -> ReportQuestion:
    report = get_report(s, user_id, report_id)  # 不是自己的报告直接 NotFound
    question = (question or "").strip()
    if not question:
        raise InputError("请输入问题。")
    if len(question) > MAX_QUESTION_LENGTH:
        raise InputError(f"问题不能超过 {MAX_QUESTION_LENGTH} 个字。")
    row = ReportQuestion(
        user_id=report.user_id, report_id=report.id, question=question, answer=answer, model=model
    )
    s.add(row)
    s.flush()
    return row


def list_questions(s: Session, user_id: int, report_id: int) -> Sequence[ReportQuestion]:
    report = get_report(s, user_id, report_id)
    return s.scalars(
        select(ReportQuestion)
        .where(ReportQuestion.report_id == report.id, ReportQuestion.user_id == report.user_id)
        .order_by(ReportQuestion.created_at, ReportQuestion.id)
    ).all()


def mark_interrupted_reports(s: Session) -> int:
    """服务启动时调用：上次进程退出时还在进行中的研究，标记为失败。

    研究队列只在内存里，进程重启后这些任务不会再继续。不按用户过滤，
    只给服务启动流程使用。
    """
    rows = s.scalars(select(ResearchReport).where(ResearchReport.status == "running")).all()
    for r in rows:
        r.status = "failed"
        r.error_message = "服务重启，这次研究被中断了，请重新开始。"
        r.completed_at = utcnow()
    s.flush()
    return len(rows)


# ---------------------------------------------------------------------------
# 用量记录（每日上限）
# ---------------------------------------------------------------------------


def count_usage_since(s: Session, user_id: int, kind: str, since: datetime) -> int:
    uid = _require_user_id(user_id)
    return s.scalar(
        select(func.count())
        .select_from(UsageEvent)
        .where(UsageEvent.user_id == uid, UsageEvent.kind == kind, UsageEvent.created_at >= since)
    ) or 0


def record_usage(s: Session, user_id: int, kind: str, at: datetime | None = None) -> None:
    uid = _require_user_id(user_id)
    s.add(UsageEvent(user_id=uid, kind=kind, created_at=at or utcnow()))
    s.flush()


# ---------------------------------------------------------------------------
# 保持登录凭证（只按哈希查；按 user_id 撤销）
# ---------------------------------------------------------------------------


def create_remember_token(
    s: Session, user_id: int, *, token_hash: str, expires_at: datetime, user_agent: str = ""
) -> RememberToken:
    uid = _require_user_id(user_id)
    row = RememberToken(user_id=uid, token_hash=token_hash, expires_at=expires_at,
                        user_agent=(user_agent or "")[:120])
    s.add(row)
    s.flush()
    return row


def get_remember_token(s: Session, token_hash: str) -> RememberToken | None:
    """按哈希取凭证；是否有效由调用方判断（过期 / 撤销 / 账户状态）。"""
    return s.scalar(select(RememberToken).where(RememberToken.token_hash == token_hash))


def revoke_remember_token(s: Session, token_hash: str, at: datetime | None = None) -> bool:
    row = get_remember_token(s, token_hash)
    if row is None or row.revoked_at is not None:
        return False
    row.revoked_at = at or utcnow()
    s.flush()
    return True


def revoke_user_remember_tokens(s: Session, user_id: int, at: datetime | None = None) -> int:
    uid = _require_user_id(user_id)
    rows = s.scalars(select(RememberToken).where(
        RememberToken.user_id == uid, RememberToken.revoked_at.is_(None))).all()
    for r in rows:
        r.revoked_at = at or utcnow()
    s.flush()
    return len(rows)


def count_active_remember_tokens(s: Session, user_id: int, now: datetime | None = None) -> int:
    uid = _require_user_id(user_id)
    now = now or utcnow()
    return s.scalar(select(func.count()).select_from(RememberToken).where(
        RememberToken.user_id == uid, RememberToken.revoked_at.is_(None),
        RememberToken.expires_at > now)) or 0


# ---------------------------------------------------------------------------
# 每日关注偏好
# ---------------------------------------------------------------------------


def get_pick_preferences(s: Session, user_id: int) -> "Preferences":
    """读取本人的每日关注偏好；从未保存过时返回默认值。"""
    from family_app.picks.preferences import DEFAULT_PREFERENCES, InvalidPreferences, build_preferences

    uid = _require_user_id(user_id)
    row = s.get(PickPreferencesRow, uid)
    if row is None:
        return DEFAULT_PREFERENCES
    try:
        industries = [str(x) for x in json.loads(row.industries_json or "[]")]
    except (ValueError, TypeError):
        industries = []
    try:
        return build_preferences(
            risk_profile=row.risk_profile,
            industries=industries,
            exclude_st=row.exclude_st,
            exclude_loss=row.exclude_loss,
            exclude_growth_boards=row.exclude_growth_boards,
            max_lot_amount=row.max_lot_amount,
            pick_count=row.pick_count,
        )
    except InvalidPreferences:  # 库里的值被改坏：按默认值显示，不让首页出错
        return DEFAULT_PREFERENCES


def save_pick_preferences(s: Session, user_id: int, prefs: "Preferences") -> None:
    """保存本人的偏好。``prefs`` 应来自 picks.preferences.build_preferences（已校验）。"""
    uid = _require_user_id(user_id)
    values = dict(
        risk_profile=prefs.risk_profile,
        industries_json=json.dumps(list(prefs.industries), ensure_ascii=False),
        exclude_st=prefs.exclude_st,
        exclude_loss=prefs.exclude_loss,
        exclude_growth_boards=prefs.exclude_growth_boards,
        max_lot_amount=prefs.max_lot_amount,
        pick_count=prefs.pick_count,
    )
    row = s.get(PickPreferencesRow, uid)
    if row is None:
        s.add(PickPreferencesRow(user_id=uid, **values))
    else:
        for name, value in values.items():
            setattr(row, name, value)
    s.flush()



# ---------------------------------------------------------------------------
# 投资大师视角
# ---------------------------------------------------------------------------


def latest_master_view(s: Session, user_id: int, code: str, report_id: int | None = None) -> MasterView | None:
    """本人对这只股票最近一次的大师视角。``report_id`` 为空查「今日关注」入口生成的那一类。"""
    uid = _require_user_id(user_id)
    code = normalize_stock_code(code)
    q = select(MasterView).where(MasterView.user_id == uid, MasterView.code == code)
    if report_id is None:
        q = q.where(MasterView.report_id.is_(None))
    else:
        report = get_report(s, uid, report_id)  # 不是自己的报告直接 NotFound
        q = q.where(MasterView.report_id == report.id)
    return s.scalars(q.order_by(MasterView.created_at.desc(), MasterView.id.desc()).limit(1)).first()


def save_master_view(
    s: Session, user_id: int, code: str, *, report_id: int | None, view_date: str, result_json: str, model: str = ""
) -> MasterView:
    uid = _require_user_id(user_id)
    code = normalize_stock_code(code)
    if report_id is not None:
        report_id = get_report(s, uid, report_id).id
    date.fromisoformat(view_date)
    row = MasterView(user_id=uid, code=code, report_id=report_id, view_date=view_date,
                     result_json=result_json, model=model)
    s.add(row)
    s.flush()
    return row


# ---------------------------------------------------------------------------
# AI 历史准确率（报告评级的事后表现）
# ---------------------------------------------------------------------------


def list_decisions_for_settlement(s: Session, horizons: Sequence[int]) -> list[dict]:
    """全平台已完成、有评级、且还有持有期没结算的报告（后台结算用，不给页面直接显示）。

    跨用户读取只用于计算数字；返回的字段只有结算需要的这些，不含报告正文。
    """
    done = {}
    for rid, h in s.execute(select(ReportOutcome.report_id, ReportOutcome.horizon)):
        done.setdefault(rid, set()).add(h)
    rows = s.scalars(
        select(ResearchReport).where(ResearchReport.status == "completed", ResearchReport.rating.is_not(None))
        .order_by(ResearchReport.id)
    ).all()
    out = []
    for r in rows:
        missing = [h for h in horizons if h not in done.get(r.id, set())]
        if not missing:
            continue
        mode = "deep"
        try:
            mode = (json.loads(r.state_json or "{}").get("meta") or {}).get("mode") or "deep"
        except ValueError:
            pass
        out.append({"report_id": r.id, "user_id": r.user_id, "code": r.code, "rating": r.rating,
                    "trade_date": r.trade_date, "completed_at": r.completed_at, "mode": str(mode),
                    "horizons": missing})
    return out


def save_outcome(s: Session, *, report_id: int, user_id: int, horizon: int, code: str, rating: str, mode: str,
                 entry_date: date, entry_price: Decimal, exit_date: date, exit_price: Decimal,
                 raw_return: Decimal, bench_return: Decimal) -> None:
    uid = _require_user_id(user_id)
    report = get_report(s, uid, report_id)  # 报告必须属于这个用户
    exists = s.scalar(select(ReportOutcome.id).where(ReportOutcome.report_id == report.id,
                                                     ReportOutcome.horizon == horizon))
    if exists is not None:
        return
    s.add(ReportOutcome(user_id=uid, report_id=report.id, horizon=horizon, code=code, rating=rating, mode=mode,
                        entry_date=entry_date, entry_price=entry_price, exit_date=exit_date, exit_price=exit_price,
                        raw_return=raw_return, bench_return=bench_return))
    s.flush()


def platform_outcomes(s: Session, horizon: int) -> list[tuple[str, str, Decimal, Decimal]]:
    """全平台某持有期的已结算结果，只有 (评级, 模式, 收益, 基准收益)——不带用户、股票、报告。"""
    return [tuple(r) for r in s.execute(
        select(ReportOutcome.rating, ReportOutcome.mode, ReportOutcome.raw_return, ReportOutcome.bench_return)
        .where(ReportOutcome.horizon == horizon))]


def list_my_outcomes(s: Session, user_id: int, horizon: int) -> list[tuple[ReportOutcome, ResearchReport]]:
    uid = _require_user_id(user_id)
    return list(s.execute(
        select(ReportOutcome, ResearchReport)
        .join(ResearchReport, ResearchReport.id == ReportOutcome.report_id)
        .where(ReportOutcome.user_id == uid, ResearchReport.user_id == uid, ReportOutcome.horizon == horizon)
        .order_by(ReportOutcome.entry_date.desc(), ReportOutcome.id.desc())).all())


def count_my_pending_decisions(s: Session, user_id: int, horizon: int) -> int:
    """本人有评级、但这个持有期还没结算的报告数。"""
    uid = _require_user_id(user_id)
    settled = select(ReportOutcome.report_id).where(ReportOutcome.user_id == uid, ReportOutcome.horizon == horizon)
    return s.scalar(select(func.count()).select_from(ResearchReport).where(
        ResearchReport.user_id == uid, ResearchReport.status == "completed", ResearchReport.rating.is_not(None),
        ResearchReport.id.not_in(settled))) or 0


# ---------------------------------------------------------------------------
# 自定义选股策略
# ---------------------------------------------------------------------------


def list_strategies(s: Session, user_id: int) -> Sequence[ScreenerStrategy]:
    uid = _require_user_id(user_id)
    return s.scalars(select(ScreenerStrategy).where(ScreenerStrategy.user_id == uid)
                     .order_by(ScreenerStrategy.updated_at.desc(), ScreenerStrategy.id.desc())).all()


def get_strategy(s: Session, user_id: int, strategy_id: int) -> ScreenerStrategy:
    uid = _require_user_id(user_id)
    row = s.scalar(select(ScreenerStrategy).where(ScreenerStrategy.id == strategy_id, ScreenerStrategy.user_id == uid))
    if row is None:
        raise NotFound("选股策略")
    return row


def save_strategy(s: Session, user_id: int, name: str, config_json: str) -> ScreenerStrategy:
    """同名覆盖，否则新建（每人最多 MAX_STRATEGIES 个）。``name`` / ``config_json`` 应已校验。"""
    from family_app.screener.model import MAX_STRATEGIES

    uid = _require_user_id(user_id)
    row = s.scalar(select(ScreenerStrategy).where(ScreenerStrategy.user_id == uid, ScreenerStrategy.name == name))
    if row is None:
        count = s.scalar(select(func.count()).select_from(ScreenerStrategy).where(ScreenerStrategy.user_id == uid)) or 0
        if count >= MAX_STRATEGIES:
            raise InputError(f"每人最多保存 {MAX_STRATEGIES} 个策略，请先删除不用的。")
        row = ScreenerStrategy(user_id=uid, name=name, config_json=config_json)
        s.add(row)
    else:
        row.config_json = config_json
        row.updated_at = utcnow()
    s.flush()
    return row


def delete_strategy(s: Session, user_id: int, strategy_id: int) -> None:
    s.delete(get_strategy(s, user_id, strategy_id))
    s.flush()
