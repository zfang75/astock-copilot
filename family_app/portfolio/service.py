"""组合快照：数据库持仓 + 行情 → 估值结果。只做组装，计算都在 calculations.py。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from family_app.database import repositories as repo
from family_app.database.session import Database
from family_app.market.quotes import QuoteService
from family_app.market.session import beijing_now
from family_app.portfolio.calculations import PortfolioSummary, PositionInput, value_portfolio


@dataclass(frozen=True)
class PortfolioSnapshot:
    summary: PortfolioSummary
    holding_ids: dict[str, int]  # 代码 → 持仓记录 ID，供页面修改/删除
    as_of: datetime              # 生成快照的北京时间


class PortfolioService:
    def __init__(self, db: Database, quotes: QuoteService):
        self.db = db
        self.quotes = quotes

    def snapshot(self, user_id: int) -> PortfolioSnapshot:
        with self.db.session() as s:
            holdings = repo.list_holdings(s, user_id)
            positions = [
                PositionInput(code=h.code, name=h.name, shares=h.shares, avg_cost=h.avg_cost)
                for h in holdings
            ]
            ids = {h.code: h.id for h in holdings}
        quotes = self.quotes.get_quotes([p.code for p in positions]) if positions else {}
        return PortfolioSnapshot(
            summary=value_portfolio(positions, quotes),
            holding_ids=ids,
            as_of=beijing_now(),
        )
