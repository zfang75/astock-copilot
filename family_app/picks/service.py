"""每日关注服务：共用的候选范围（后台每日刷新、磁盘缓存）+ 每个人的偏好 → 今日关注列表。"""

from __future__ import annotations

import logging
import threading
import time as _time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from family_app.database import repositories as repo
from family_app.database.session import Database
from family_app.market.session import beijing_now
from family_app.picks.preferences import Preferences
from family_app.picks.scoring import Pick, rank
from family_app.picks.universe import (
    Stock,
    Universe,
    UniverseError,
    fetch_universe,
    latest_trade_date,
    load_latest_cached,
    save_cached,
)

logger = logging.getLogger(__name__)

# 收盘后多久认为当天的估值数据应该已经出来（实测当晚可取；保守取 16:00）
READY_AFTER = (16, 0)
RETRY_SECONDS = 30 * 60


def expected_trade_date(now: datetime) -> date:
    """此刻「应该已经有」的最近交易日（不认识节假日：节假日时数据源会更早，见 refresh）。"""
    d = now.date()
    if d.weekday() >= 5 or (now.hour, now.minute) < READY_AFTER:
        d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


@dataclass(frozen=True)
class PicksResult:
    universe: Universe | None
    picks: tuple[Pick, ...]
    prefs: Preferences
    building: bool
    error: str


class PicksService:
    def __init__(
        self,
        db: Database,
        cache_dir: Path,
        *,
        industries=None,
        latest: Callable[[], str] | None = None,
        fetch: Callable[[], Universe] | None = None,
        clock: Callable[[], datetime] = beijing_now,
        monotonic: Callable[[], float] = _time.monotonic,
        background: bool = True,
    ):
        self.db = db
        self.cache_dir = Path(cache_dir)
        self.industries = industries
        self._latest = latest or (lambda: latest_trade_date(_em_get()))
        self._fetch = fetch or (lambda: fetch_universe(_em_get()))
        self._clock = clock
        self._mono = monotonic
        self._background = background
        self._lock = threading.Lock()
        self._building = False
        self._last_attempt: float | None = None
        self._error = ""
        self._universe = load_latest_cached(self.cache_dir)

    # ------------------------------------------------------------------ 候选范围

    @property
    def universe(self) -> Universe | None:
        with self._lock:
            return self._universe

    def _needs_refresh(self) -> bool:
        if self._building:
            return False
        if self._last_attempt is not None and self._mono() - self._last_attempt < RETRY_SECONDS:
            return False
        u = self._universe
        return u is None or date.fromisoformat(u.trade_date) < expected_trade_date(self._clock())

    def ensure_fresh(self) -> None:
        """页面渲染时调用：需要时在后台刷新，立刻返回。"""
        with self._lock:
            if not self._needs_refresh():
                return
            self._building = True
            self._last_attempt = self._mono()
        if self._background:
            threading.Thread(target=self._refresh, name="family-picks", daemon=True).start()
        else:
            self._refresh()

    def _refresh(self) -> None:
        try:
            latest = self._latest()
            current = self.universe
            if current is not None and latest <= current.trade_date:
                # 节假日 / 数据还没出：数据源最新的就是手上这份，不重复下载
                with self._lock:
                    self._error = ""
                return
            u = self._fetch()
            save_cached(self.cache_dir, u)
            with self._lock:
                self._universe, self._error = u, ""
            logger.info("每日关注候选范围已更新：%s，%d 只", u.trade_date, len(u.stocks))
        except Exception as e:  # noqa: BLE001 — 后台线程不能死；失败 30 分钟后再试
            logger.warning("每日关注数据更新失败：%s", type(e).__name__)
            with self._lock:
                self._error = "数据源暂时没有响应" if not isinstance(e, UniverseError) else str(e)
        finally:
            with self._lock:
                self._building = False

    # ------------------------------------------------------------------ 每个人的列表

    def picks_for(self, user_id: int, *, blocked_industries: set[str] | None = None) -> PicksResult:
        """``blocked_industries``：本人已超过仓位上限的一级行业（来自风险报告，同为东财行业分类）。"""
        with self.db.session() as s:
            prefs = repo.get_pick_preferences(s, user_id)
            held = {h.code for h in repo.list_holdings(s, user_id)}
        with self._lock:
            u, building, error = self._universe, self._building, self._error
        if u is None:
            return PicksResult(None, (), prefs, building, error)

        def blocked(cands: list[Stock]) -> set[str]:
            if not blocked_industries or self.industries is None:
                return set()
            try:
                found = self.industries.get_industries([c.code for c in cands])
            except Exception:  # noqa: BLE001 — 查不到行业就不按行业剔除，不影响出列表
                return set()
            return {code for code, ind in found.items() if ind is not None and ind.level1 in blocked_industries}

        picks = rank(u.stocks, prefs, held, blocked=blocked)
        return PicksResult(u, tuple(picks), prefs, building, error)


def blocked_from_report(report) -> set[str]:
    """风险报告里已经达到 / 超过本人行业上限的一级行业。"""
    limit = report.settings.max_industry_weight
    return {e.industry for e in report.industries if e.weight >= limit}


def _em_get():
    from tradingagents.dataflows import a_stock

    return a_stock._em_get
