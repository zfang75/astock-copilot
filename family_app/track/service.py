"""后台结算：打开「AI 准确率」页面时检查，最多每 6 小时跑一次，页面不等待。

已结算的结果写进 ``report_outcomes``，以后不再重复取数；只为还有持有期没走完的报告取日线。
"""

from __future__ import annotations

import logging
import threading
import time as _time
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Callable

from family_app.database import repositories as repo
from family_app.database.session import Database
from family_app.market.session import beijing_now
from family_app.track import prices
from family_app.track.outcomes import HORIZONS, Decision, settle

logger = logging.getLogger(__name__)

REFRESH_SECONDS = 6 * 3600
FINAL_AFTER = (15, 30)   # 这之前当天的日线还在变，不算收盘
LOOKBACK_DAYS = 10       # 入场日前多取几天，保证能找到分析日前后的交易日

Fetch = Callable[[str, date, date, bool], dict[date, float]]


def _default_fetch(sym: str, start: date, end: date, adjusted: bool) -> dict[date, float]:
    return prices.fetch_closes(sym, start, end, adjusted=adjusted)


def _dec(v: float, places: int = 6) -> Decimal:
    return Decimal(str(round(v, places)))


class TrackRecordService:
    def __init__(self, db: Database, *, fetch: Fetch = _default_fetch, clock: Callable[[], datetime] = beijing_now,
                 monotonic: Callable[[], float] = _time.monotonic, background: bool = True):
        self.db = db
        self._fetch = fetch
        self._clock = clock
        self._mono = monotonic
        self._background = background
        self._lock = threading.Lock()
        self._running = False
        self._last: float | None = None
        self.last_error = ""
        self.last_run_at: datetime | None = None

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    def ensure_fresh(self) -> None:
        with self._lock:
            if self._running or (self._last is not None and self._mono() - self._last < REFRESH_SECONDS):
                return
            self._running, self._last = True, self._mono()
        if self._background:
            threading.Thread(target=self._run, name="family-track", daemon=True).start()
        else:
            self._run()

    def _run(self) -> None:
        try:
            n = self.settle_pending()
            if n:
                logger.info("AI 准确率：新结算 %d 条", n)
            self.last_error = ""
        except Exception as e:  # noqa: BLE001 — 后台线程不能死；6 小时后再试
            logger.warning("AI 准确率结算失败：%s", type(e).__name__)
            self.last_error = "行情数据暂时取不到，稍后会自动再试。"
        finally:
            self.last_run_at = self._clock()
            with self._lock:
                self._running = False

    def _final(self, series: dict[date, float]) -> dict[date, float]:
        now = self._clock()
        if (now.hour, now.minute) < FINAL_AFTER:
            return {d: v for d, v in series.items() if d < now.date()}
        return {d: v for d, v in series.items() if d <= now.date()}

    def settle_pending(self) -> int:
        with self.db.session() as s:
            todo = repo.list_decisions_for_settlement(s, HORIZONS)
        if not todo:
            return 0
        today = self._clock().date()
        start = min(t["trade_date"] for t in todo) - timedelta(days=LOOKBACK_DAYS)
        bench = self._final(self._fetch(prices.BENCHMARK, start, today, False))
        if not bench:
            raise RuntimeError("基准指数没有数据")
        by_code: dict[str, list[dict]] = {}
        for t in todo:
            by_code.setdefault(t["code"], []).append(t)
        saved = 0
        for code, items in by_code.items():
            first = min(t["trade_date"] for t in items) - timedelta(days=LOOKBACK_DAYS)
            try:
                closes = self._final(self._fetch(prices.symbol(code), first, today, True))
            except Exception as e:  # noqa: BLE001 — 一只取不到不影响其它
                logger.warning("AI 准确率：%s 日线取数失败：%s", code, type(e).__name__)
                continue
            for t in items:
                d = Decision(t["report_id"], t["user_id"], code, t["rating"], t["trade_date"], t["completed_at"], t["mode"])
                for h in t["horizons"]:
                    o = settle(d, closes, bench, h)
                    if o is None:
                        continue
                    with self.db.session() as s:
                        repo.save_outcome(s, report_id=d.report_id, user_id=d.user_id, horizon=h, code=code,
                                          rating=d.rating, mode=d.mode, entry_date=o.entry_date,
                                          entry_price=_dec(o.entry_price, 4), exit_date=o.exit_date,
                                          exit_price=_dec(o.exit_price, 4), raw_return=_dec(o.raw_return),
                                          bench_return=_dec(o.bench_return))
                    saved += 1
        return saved
