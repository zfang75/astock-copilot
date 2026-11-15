"""大师视角服务：点「生成」后在后台取资料、调用一次模型、存库；页面轮询结果。

为什么放后台：取资料约半分钟（2026-11-15 香港服务器实测 26～39 秒）、模型约半分钟到 1 分钟。放在页面里同步跑，家人一点别的按钮，
Streamlit 就会中断这次渲染，结果丢失但额度已经扣了。

规则（2026-11-15 与用户确认）：点一次生成 3 位，计 1 次配额（每天 10 次）；同一只股票当天已生成过就直接显示，
不再花钱；第二天再点才重新生成。结果按「本人 + 股票 + 报告」保存，别人看不到。
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Callable

from family_app import quotas
from family_app.database import repositories as repo
from family_app.database.session import Database
from family_app.market.session import beijing_now
from family_app.masters import quant
from family_app.masters.data import Pack, PackError, fetch_pack
from family_app.masters.judge import MastersResult, assemble, build_messages, parse_reply, report_excerpt

logger = logging.getLogger(__name__)

LLMInvoke = Callable[[list[tuple[str, str]]], str]


class MastersService:
    def __init__(
        self,
        db: Database,
        llm: LLMInvoke,
        *,
        fetch: Callable[[str], Pack] = fetch_pack,
        clock: Callable[[], datetime] = beijing_now,
        model_name: str = "",
        background: bool = True,
    ):
        self.db = db
        self.llm = llm
        self._fetch = fetch
        self._clock = clock
        self.model_name = model_name
        self._background = background
        self._lock = threading.Lock()
        self._pending: set[tuple] = set()
        self._errors: dict[tuple, str] = {}

    @staticmethod
    def _key(user_id: int, code: str, report_id: int | None) -> tuple:
        return (int(user_id), code, report_id)

    def today(self) -> str:
        return self._clock().date().isoformat()

    def saved(self, user_id: int, code: str, report_id: int | None = None) -> tuple[MastersResult, str] | None:
        """(结果, 生成日期)；从没生成过返回 None。"""
        with self.db.session() as s:
            row = repo.latest_master_view(s, user_id, code, report_id)
            if row is None:
                return None
            text, day = row.result_json, row.view_date
        try:
            return MastersResult.from_json(text), day
        except Exception:  # noqa: BLE001 — 旧格式 / 损坏：当作没有，允许重新生成
            logger.warning("大师视角结果无法解析，已忽略")
            return None

    def state(self, user_id: int, code: str, report_id: int | None = None) -> tuple[bool, str]:
        k = self._key(user_id, code, report_id)
        with self._lock:
            return k in self._pending, self._errors.get(k, "")

    def start(self, user_id: int, code: str, *, report_id: int | None = None, stored: dict | None = None) -> bool:
        """开始生成。返回 False 表示不需要（正在生成，或今天已经生成过）。额度用完抛 QuotaExceeded。"""
        k = self._key(user_id, code, report_id)
        with self._lock:
            if k in self._pending:
                return False
        got = self.saved(user_id, code, report_id)
        if got is not None and got[1] == self.today():
            return False
        # 先扣额度再取数、调模型（CLAUDE.md：会花钱的操作先过配额）
        quotas.consume(self.db, user_id, "masters")
        with self._lock:
            if k in self._pending:
                return False
            self._pending.add(k)
            self._errors.pop(k, None)
        args = (k, user_id, code, report_id, report_excerpt(stored))
        if self._background:
            threading.Thread(target=self._run, args=args, name="family-masters", daemon=True).start()
        else:
            self._run(*args)
        return True

    def _run(self, k: tuple, user_id: int, code: str, report_id: int | None, report_text: str) -> None:
        try:
            result = self.generate(code, report_text, with_report=report_id is not None)
            with self.db.session() as s:
                repo.save_master_view(s, user_id, code, report_id=report_id, view_date=self.today(),
                                      result_json=result.to_json(), model=self.model_name)
        except Exception as e:  # noqa: BLE001 — 后台线程：记下给页面看的说明，不暴露细节
            logger.warning("大师视角生成失败：%s", type(e).__name__)
            msg = ("数据源暂时取不到这家公司的资料，请稍后再试。" if isinstance(e, PackError)
                   else "这次没有生成成功（模型或网络暂时出错），请稍后再试。")
            with self._lock:
                self._errors[k] = msg
        finally:
            with self._lock:
                self._pending.discard(k)

    def generate(self, code: str, report_text: str = "", *, with_report: bool = False) -> MastersResult:
        pack = self._fetch(code)
        verdicts = quant.evaluate(pack)
        reply = self.llm(build_messages(pack, verdicts, report_text))
        items, summaries = parse_reply(reply)
        basis = "研究报告 + 东方财富年报与公司资料" if with_report and report_text else "东方财富年报与公司资料（没有研究报告）"
        note = f"依据：{basis}；财务为年报数据，估值截至 {pack.pe_date or '未知'}，资料获取于 {pack.fetched_at[:16].replace('T', ' ')}。"
        return assemble(pack, verdicts, items, summaries,
                        generated_at=self._clock().isoformat(timespec="seconds"), source_note=note)
