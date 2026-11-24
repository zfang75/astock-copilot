"""家庭版数据表：用户、持仓、自选股、研究报告。

隔离规则：除 ``users`` 外，每张表都有 ``user_id`` 外键。读写一律经过
``repositories.py``，那里的每个函数都要求传入 ``user_id`` 并按它过滤，
UI 层不直接写查询。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from family_app.database.types import DecimalString, UTCDateTime, utcnow


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 登录名：小写字母、数字、下划线。显示名可以是中文。
    username: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(40), nullable=False)
    # Argon2id 编码串（含算法、参数和盐），永远不存明文
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # 登录失败计数与临时锁定，防止暴力猜密码
    failed_login_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    password_changed_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)

    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class Holding(Base):
    """当前持仓。一个用户对同一只股票只有一行（合并后的持仓）。

    第一版只记当前持仓与平均成本，不记交易流水，所以只能算未实现盈亏。
    """

    __tablename__ = "holdings"
    __table_args__ = (
        UniqueConstraint("user_id", "code", name="uq_holding_user_code"),
        CheckConstraint("shares > 0", name="ck_holding_shares_positive"),
        Index("ix_holding_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    code: Mapped[str] = mapped_column(String(6), nullable=False)
    # 录入时的名称快照；显示时以行情数据源返回的名称为准
    name: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    shares: Mapped[int] = mapped_column(Integer, nullable=False)
    avg_cost: Mapped[Decimal] = mapped_column(DecimalString, nullable=False)
    buy_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str] = mapped_column(String(200), nullable=False, default="")

    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class WatchlistItem(Base):
    __tablename__ = "watchlist"
    __table_args__ = (
        UniqueConstraint("user_id", "code", name="uq_watch_user_code"),
        Index("ix_watch_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    code: Mapped[str] = mapped_column(String(6), nullable=False)
    name: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    note: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)


class ResearchReport(Base):
    """一次多智能体研究。``state_json`` 保存引擎原样输出，不做任何改写。"""

    __tablename__ = "research_reports"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'completed', 'failed')", name="ck_report_status"
        ),
        Index("ix_report_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    code: Mapped[str] = mapped_column(String(6), nullable=False)
    stock_name: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False, default="")

    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    # 引擎输出的 5 档评级（Buy/Overweight/Hold/Underweight/Sell），未经验证的模型意见
    rating: Mapped[str | None] = mapped_column(String(16), nullable=True)
    llm_provider: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    deep_model: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    quick_model: Mapped[str] = mapped_column(String(80), nullable=False, default="")

    state_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    missing_data_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 给用户看的错误说明；技术细节只进服务端日志
    error_message: Mapped[str] = mapped_column(Text, nullable=False, default="")

    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class RiskSettingsRow(Base):
    """用户自定义的风险阈值。没有这一行时使用 family_app.risk.settings.DEFAULTS。"""

    __tablename__ = "risk_settings"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    max_single_weight: Mapped[Decimal] = mapped_column(DecimalString, nullable=False)
    max_industry_weight: Mapped[Decimal] = mapped_column(DecimalString, nullable=False)
    position_loss_alert: Mapped[Decimal] = mapped_column(DecimalString, nullable=False)
    portfolio_loss_alert: Mapped[Decimal] = mapped_column(DecimalString, nullable=False)
    scenario_market_drop: Mapped[Decimal] = mapped_column(DecimalString, nullable=False)
    scenario_top_drop: Mapped[Decimal] = mapped_column(DecimalString, nullable=False)
    scenario_industry_drop: Mapped[Decimal] = mapped_column(DecimalString, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class ReportQuestion(Base):
    """对某份研究报告的追问与回答。"""

    __tablename__ = "report_questions"
    __table_args__ = (Index("ix_question_user_report", "user_id", "report_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    report_id: Mapped[int] = mapped_column(
        ForeignKey("research_reports.id", ondelete="CASCADE"), nullable=False
    )
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False, default="")
    model: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)


class UsageEvent(Base):
    """会花钱的操作（研究、追问、AI 解释）的使用记录，用于每日上限。"""

    __tablename__ = "usage_events"
    __table_args__ = (Index("ix_usage_user_kind_time", "user_id", "kind", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)


class RememberToken(Base):
    """「保持登录」凭证。浏览器里只有原始令牌（HttpOnly Cookie），这里只存它的 SHA-256。

    失效条件：过期、被撤销（退出登录 / 退出所有设备）、账户停用、创建后改过密码
    （后两条由 ``AuthService`` 按 ``created_at`` 与 ``password_changed_at`` 判断）。
    """

    __tablename__ = "remember_tokens"
    __table_args__ = (Index("ix_remember_user", "user_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    # 只为「我的账户」里显示是哪台设备，截断保存，不用于判断
    user_agent: Mapped[str] = mapped_column(String(120), nullable=False, default="")


class PickPreferencesRow(Base):
    """每日关注的个人偏好。没有这一行时使用 family_app.picks.preferences.DEFAULT_PREFERENCES。"""

    __tablename__ = "pick_preferences"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    risk_profile: Mapped[str] = mapped_column(String(16), nullable=False)
    industries_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    exclude_st: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    exclude_loss: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    exclude_growth_boards: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    max_lot_amount: Mapped[Decimal | None] = mapped_column(DecimalString, nullable=True)
    pick_count: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )



class MasterView(Base):
    """投资大师视角的生成结果（JSON）。按「本人 + 股票 + 报告 + 北京日期」查当天是否已生成。

    ``report_id`` 为空 = 从首页「今日关注」生成（只有财务数据与公司简介，没有研究报告）。
    """

    __tablename__ = "master_views"
    __table_args__ = (Index("ix_master_user_code", "user_id", "code", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    code: Mapped[str] = mapped_column(String(6), nullable=False)
    report_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_reports.id", ondelete="CASCADE"), nullable=True
    )
    view_date: Mapped[str] = mapped_column(String(10), nullable=False)  # 北京日期 YYYY-MM-DD
    result_json: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)


class ReportOutcome(Base):
    """一份研究报告的评级在固定持有期后的实际表现（已结算才写入）。

    只存数字，不存报告内容；全平台汇总统计时只读这张表的数字，不带股票代码和报告内容。
    """

    __tablename__ = "report_outcomes"
    __table_args__ = (
        UniqueConstraint("report_id", "horizon", name="uq_outcome_report_horizon"),
        Index("ix_outcome_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    report_id: Mapped[int] = mapped_column(
        ForeignKey("research_reports.id", ondelete="CASCADE"), nullable=False
    )
    horizon: Mapped[int] = mapped_column(Integer, nullable=False)      # 持有的交易日数
    code: Mapped[str] = mapped_column(String(6), nullable=False)
    rating: Mapped[str] = mapped_column(String(16), nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="deep")
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    entry_price: Mapped[Decimal] = mapped_column(DecimalString, nullable=False)   # 前复权收盘价
    exit_date: Mapped[date] = mapped_column(Date, nullable=False)
    exit_price: Mapped[Decimal] = mapped_column(DecimalString, nullable=False)
    raw_return: Mapped[Decimal] = mapped_column(DecimalString, nullable=False)    # 小数，0.05 = +5%
    bench_return: Mapped[Decimal] = mapped_column(DecimalString, nullable=False)  # 沪深 300 同期
    settled_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)


class ScreenerStrategy(Base):
    """自定义选股策略（条件与因子权重的 JSON，见 family_app.screener.model.Strategy）。"""

    __tablename__ = "screener_strategies"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_strategy_user_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(40), nullable=False)
    config_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)
