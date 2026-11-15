"""每人每天的用量上限：防止模型费用失控（误操作、多开标签页、账户被盗用）。

| 操作 | 环境变量 | 默认 |
|---|---|---|
| 发起研究 | ``FAMILY_DAILY_RESEARCH_LIMIT`` | 5 |
| 追问 | ``FAMILY_DAILY_QUESTION_LIMIT`` | 30 |
| AI 风险解释 | ``FAMILY_DAILY_RISK_EXPLAIN_LIMIT`` | 10 |
| 投资大师视角（一次生成 3 位） | ``FAMILY_DAILY_MASTERS_LIMIT`` | 10 |

按北京时间零点重置。记录的是「尝试次数」：调用失败也算一次，避免反复重试刷费用。
这里只是应用内的第一道防线，模型供应商控制台里的预算上限仍然要设置。
"""

from __future__ import annotations

import os
import threading
from datetime import datetime, time, timezone

from family_app.database import repositories as repo
from family_app.database.session import Database
from family_app.market.session import BEIJING

KINDS: dict[str, tuple[str, int, str]] = {
    "research": ("FAMILY_DAILY_RESEARCH_LIMIT", 5, "发起研究"),
    "question": ("FAMILY_DAILY_QUESTION_LIMIT", 30, "追问"),
    "risk_explain": ("FAMILY_DAILY_RISK_EXPLAIN_LIMIT", 10, "AI 风险解释"),
    "masters": ("FAMILY_DAILY_MASTERS_LIMIT", 10, "大师视角"),
}

# 单进程部署：一把锁让「查次数 → 记一次」不可分割，多开标签页同时点也绕不过上限
_lock = threading.Lock()


class QuotaExceeded(ValueError):
    """消息可直接展示给用户。"""


def daily_limit(kind: str) -> int:
    env, default, _ = KINDS[kind]
    try:
        value = int(os.environ.get(env, "") or default)
    except ValueError:
        return default
    return value if value >= 0 else default


def day_start_utc(now: datetime) -> datetime:
    """``now`` 所在北京日期的零点（转成 UTC）。"""
    bj = now.astimezone(BEIJING)
    return datetime.combine(bj.date(), time(0, 0), tzinfo=BEIJING).astimezone(timezone.utc)


def usage_today(db: Database, user_id: int, kind: str, now: datetime | None = None) -> tuple[int, int]:
    now = now or datetime.now(timezone.utc)
    with db.session() as s:
        used = repo.count_usage_since(s, user_id, kind, day_start_utc(now))
    return used, daily_limit(kind)


def consume(db: Database, user_id: int, kind: str, now: datetime | None = None) -> None:
    """记一次使用；今天已达上限则抛 :class:`QuotaExceeded`（不记录）。"""
    if kind not in KINDS:
        raise ValueError(f"未知的用量类型：{kind}")
    now = now or datetime.now(timezone.utc)
    limit = daily_limit(kind)
    label = KINDS[kind][2]
    with _lock, db.session() as s:
        used = repo.count_usage_since(s, user_id, kind, day_start_utc(now))
        if used >= limit:
            raise QuotaExceeded(
                f"今天的{label}次数已经用完（每天 {limit} 次），明天再试；如果确实需要，请联系家庭管理员调高上限。"
            )
        repo.record_usage(s, user_id, kind, at=now)
