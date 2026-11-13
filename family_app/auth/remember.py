"""「保持登录」：刷新或重新打开网站后不用再输密码。

流程（浏览器里的脚本永远拿不到长期凭证）：

1. 登录页校验密码成功后，``issue_handoff`` 生成一个**一次性、2 分钟有效**的交接码，
   页面把浏览器带到 ``/family-auth/remember?code=…``（见 ``family_app/ui/asgi.py``）。
2. 那个服务端接口调 ``redeem_handoff`` 换出长期令牌，写进 **HttpOnly + Secure + SameSite=Lax**
   的 Cookie，再跳回首页。数据库里只存令牌的 SHA-256。
3. 之后每次打开页面，``restore`` 按 Cookie 恢复登录。失效条件：过期、已撤销、账户停用、
   令牌创建后改过密码——后两条与 ``AuthService`` 判断「登录是否还有效」用的是同一套规则。

交接码只放在进程内存里：Streamlit 页面与 ``/family-auth/*`` 接口跑在同一个进程（``st.App``），
服务重启时交接码作废，最多让人重新登录一次。
"""

from __future__ import annotations

import hashlib
import os
import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable

from family_app.auth.service import AuthService, CurrentUser, SessionExpired
from family_app.database import repositories as repo
from family_app.database.session import Database
from family_app.database.types import utcnow

COOKIE_NAME = "fa_remember"
HANDOFF_TTL_SECONDS = 120
DEFAULT_DAYS = 30
MAX_DAYS = 90


def remember_days(env=os.environ) -> int:
    """``FAMILY_REMEMBER_DAYS``：保持登录的天数。0 = 关闭此功能。非法值按默认 30。"""
    raw = (env.get("FAMILY_REMEMBER_DAYS") or "").strip()
    if not raw:
        return DEFAULT_DAYS
    try:
        days = int(raw)
    except ValueError:
        return DEFAULT_DAYS
    return max(0, min(days, MAX_DAYS))


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class _Handoff:
    user_id: int
    authenticated_at: datetime
    expires_at: datetime


class _HandoffStore:
    """进程内的一次性交接码。取出即删除，过期的顺带清掉。"""

    def __init__(self) -> None:
        self._items: dict[str, _Handoff] = {}
        self._lock = threading.Lock()

    def put(self, item: _Handoff) -> str:
        code = secrets.token_urlsafe(32)
        with self._lock:
            self._items[code] = item
        return code

    def take(self, code: str, now: datetime) -> _Handoff | None:
        with self._lock:
            for k in [k for k, v in self._items.items() if v.expires_at <= now]:
                del self._items[k]
            item = self._items.pop(code, None) if code else None
        return item if item is not None and item.expires_at > now else None


# 页面（Streamlit 脚本线程）和 /family-auth 接口（ASGI）共用同一个进程，所以共用这一个仓库
HANDOFFS = _HandoffStore()


class RememberService:
    def __init__(
        self,
        db: Database,
        auth: AuthService,
        *,
        days: int | None = None,
        clock: Callable[[], datetime] = utcnow,
        handoffs: _HandoffStore = HANDOFFS,
    ):
        self.db = db
        self.auth = auth
        self.days = remember_days() if days is None else days
        self.clock = clock
        self.handoffs = handoffs

    @property
    def enabled(self) -> bool:
        return self.days > 0

    @property
    def max_age_seconds(self) -> int:
        return self.days * 86400

    # ------------------------------------------------------------------ 登录时

    def issue_handoff(self, user: CurrentUser) -> str:
        if not self.enabled:
            raise RuntimeError("保持登录已关闭（FAMILY_REMEMBER_DAYS=0）")
        now = self.clock()
        return self.handoffs.put(_Handoff(user.id, user.authenticated_at, now + timedelta(seconds=HANDOFF_TTL_SECONDS)))

    def redeem_handoff(self, code: str, user_agent: str = "") -> str | None:
        """一次性交接码 → 长期令牌（原文只在这里出现一次，交给 Cookie）。无效返回 None。"""
        if not self.enabled:
            return None
        now = self.clock()
        item = self.handoffs.take(code, now)
        if item is None:
            return None
        try:  # 交接期间账户被停用 / 改了密码：不发令牌
            self.auth.resume(item.user_id, item.authenticated_at)
        except SessionExpired:
            return None
        raw = secrets.token_urlsafe(32)
        with self.db.session() as s:
            # 令牌的「登录时间」沿用这次输密码的时间：之后改密码就会让它失效
            row = repo.create_remember_token(
                s, item.user_id, token_hash=hash_token(raw), expires_at=now + timedelta(days=self.days),
                user_agent=user_agent)
            row.created_at = item.authenticated_at
        return raw

    # ------------------------------------------------------------------ 打开页面时

    def restore(self, raw: str | None) -> tuple[CurrentUser, datetime] | None:
        """有效时返回 (当前用户, 令牌到期时间)；任何失效情况返回 None。"""
        if not self.enabled or not isinstance(raw, str) or not raw or len(raw) > 200:
            return None
        now = self.clock()
        with self.db.session() as s:
            row = repo.get_remember_token(s, hash_token(raw))
            if row is None or row.revoked_at is not None or row.expires_at <= now:
                return None
            user_id, created_at, expires_at = row.user_id, row.created_at, row.expires_at
            row.last_used_at = now
        try:
            user = self.auth.resume(user_id, created_at)
        except SessionExpired:
            self.revoke(raw)  # 账户停用 / 改过密码：顺手作废，下次不再查
            return None
        return user, expires_at

    # ------------------------------------------------------------------ 退出时

    def revoke(self, raw: str | None) -> bool:
        if not isinstance(raw, str) or not raw or len(raw) > 200:
            return False
        with self.db.session() as s:
            return repo.revoke_remember_token(s, hash_token(raw), self.clock())

    def revoke_all(self, user_id: int) -> int:
        with self.db.session() as s:
            return repo.revoke_user_remember_tokens(s, user_id, self.clock())

    def active_count(self, user_id: int) -> int:
        with self.db.session() as s:
            return repo.count_active_remember_tokens(s, user_id, self.clock())
