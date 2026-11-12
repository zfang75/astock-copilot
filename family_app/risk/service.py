"""某个用户的组合风险：持仓快照 + 行业分类 + 本人的阈值 → 风险报告。"""

from __future__ import annotations

from dataclasses import dataclass

from family_app.database import repositories as repo
from family_app.database.session import Database
from family_app.market.industry import IndustryService
from family_app.portfolio.service import PortfolioService, PortfolioSnapshot
from family_app.risk.rules import RiskReport, assess


@dataclass(frozen=True)
class RiskAssessment:
    snapshot: PortfolioSnapshot
    report: RiskReport


class RiskService:
    def __init__(self, db: Database, portfolio: PortfolioService, industries: IndustryService):
        self.db = db
        self.portfolio = portfolio
        self.industries = industries

    def assess_user(self, user_id: int) -> RiskAssessment:
        snapshot = self.portfolio.snapshot(user_id)
        with self.db.session() as s:
            settings = repo.get_risk_settings(s, user_id)
        priced_codes = [p.code for p in snapshot.summary.positions if p.has_price]
        inds = self.industries.get_industries(priced_codes) if priced_codes else {}
        return RiskAssessment(snapshot=snapshot, report=assess(snapshot.summary, inds, settings))
