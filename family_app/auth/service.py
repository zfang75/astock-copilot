"""账户服务：登录、建号、改密、停用，以及每次访问时的服务端权限核验。

UI 层只拿到 :class:`CurrentUser`（不可变、不含密码哈希），存在 Streamlit 的
``session_state`` 里。每次渲染页面都应调用 :meth:`AuthService.refresh` 重新从
数据库核验：账户被停用、权限被收回、密码被管理员重置后，旧的登录立即失效。

所有 ``AuthError`` 的消息都可以直接展示给用户。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable

from argon2 import PasswordHasher

from family_app.auth.passwords import (
    check_password_policy,
    default_hasher,
    hash_password,
    needs_rehash,
    verify_password,
)
from family_app.database import repositories as repo
from family_app.database.models import User
from family_app.database.session import Database
from family_app.database.types import utcnow

MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15

_USERNAME_RE = re.compile(r"^[a-z0-9_]{3,32}$")
_GENERIC_LOGIN_ERROR = "用户名或密码错误。"


class AuthError(Exception):
    """登录或账户操作失败。消息可直接展示给用户。"""


class PermissionDenied(AuthError):
    pass


class SessionExpired(AuthError):
    """登录状态已失效（账户停用、密码被重置、账户被删除），需要重新登录。"""


@dataclass(frozen=True)
class CurrentUser:
    id: int
    username: str
    display_name: str
    is_admin: bool
    authenticated_at: datetime


@dataclass(frozen=True)
class UserSummary:
    """管理员页面用的用户列表项，不含任何密码信息。"""

    id: int
    username: str
    display_name: str
    is_admin: bool
    is_active: bool
    last_login_at: datetime | None
    locked: bool


def normalize_username(raw: str) -> str:
    name = (raw or "").strip().lower()
    if not _USERNAME_RE.fullmatch(name):
        raise AuthError("用户名需要 3~32 个字符，只能用小写字母、数字和下划线。")
    return name


def normalize_display_name(raw: str) -> str:
    name = "".join(ch for ch in (raw or "") if ch.isprintable()).strip()
    if not 1 <= len(name) <= 20:
        raise AuthError("显示名称需要 1~20 个字。")
    return name


class AuthService:
    def __init__(
        self,
        db: Database,
        *,
        hasher: PasswordHasher | None = None,
        clock: Callable[[], datetime] = utcnow,
    ):
        self.db = db
        self.hasher = hasher or default_hasher()
        self.clock = clock
        # 用户名不存在时也做一次同等耗时的校验，避免靠响应快慢判断用户名是否存在
        self._dummy_hash = self.hasher.hash("family-app-timing-equalizer")

    # ------------------------------------------------------------------ helpers

    def _to_current(self, user: User, authenticated_at: datetime) -> CurrentUser:
        return CurrentUser(
            id=user.id,
            username=user.username,
            display_name=user.display_name,
            is_admin=user.is_admin,
            authenticated_at=authenticated_at,
        )

    def _check_new_password(self, password: str, username: str) -> str:
        try:
            check_password_policy(password, username=username)
        except ValueError as e:
            raise AuthError(str(e)) from None
        return hash_password(password, self.hasher)

    def _load_actor(self, s, actor: CurrentUser) -> User:
        user = repo.get_user(s, actor.id)
        if user is None or not user.is_active or user.password_changed_at > actor.authenticated_at:
            raise SessionExpired("登录状态已失效，请重新登录。")
        return user

    def _require_admin(self, s, actor: CurrentUser) -> User:
        user = self._load_actor(s, actor)
        if not user.is_admin:
            raise PermissionDenied("只有管理员可以进行这个操作。")
        return user

    def _create(self, s, username: str, display_name: str, password: str, is_admin: bool) -> User:
        username = normalize_username(username)
        display_name = normalize_display_name(display_name)
        pw_hash = self._check_new_password(password, username)
        try:
            user = repo.create_user(
                s, username=username, display_name=display_name, password_hash=pw_hash, is_admin=is_admin
            )
        except repo.Duplicate as e:
            raise AuthError(str(e)) from None
        user.password_changed_at = self.clock()
        s.flush()
        return user

    # ------------------------------------------------------------------ public

    def has_any_user(self) -> bool:
        with self.db.session() as s:
            return repo.count_users(s) > 0

    def bootstrap_admin(self, username: str, display_name: str, password: str) -> CurrentUser:
        """创建第一个管理员。系统里已有任何用户时拒绝，避免被用来夺权。"""
        with self.db.session() as s:
            if repo.count_users(s) > 0:
                raise PermissionDenied("系统已经有用户了，不能再初始化管理员。")
            user = self._create(s, username, display_name, password, is_admin=True)
            return self._to_current(user, self.clock())

    def create_user_as_operator(
        self, username: str, display_name: str, password: str, *, is_admin: bool = False
    ) -> UserSummary:
        """服务器命令行使用：能执行命令行的人本来就能直接读写数据库，等同管理员。"""
        with self.db.session() as s:
            return self._summary(self._create(s, username, display_name, password, is_admin))

    def authenticate(self, username: str, password: str) -> CurrentUser:
        now = self.clock()
        try:
            name = normalize_username(username)
        except AuthError:
            verify_password(self._dummy_hash, password or "", self.hasher)
            raise AuthError(_GENERIC_LOGIN_ERROR) from None

        # 失败计数必须提交后再报错：在会话里直接 raise 会触发回滚，计数永远存不进去，
        # 锁定就形同虚设。所以先记下要报的错，退出会话（提交）之后再抛。
        error: str | None = None
        result: CurrentUser | None = None
        with self.db.session() as s:
            user = repo.get_user_by_username(s, name)
            if user is None:
                verify_password(self._dummy_hash, password or "", self.hasher)
                error = _GENERIC_LOGIN_ERROR
            elif user.locked_until is not None and user.locked_until > now:
                minutes = max(1, int((user.locked_until - now).total_seconds() // 60) + 1)
                error = f"密码输错次数过多，请 {minutes} 分钟后再试。"
            elif not verify_password(user.password_hash, password or "", self.hasher):
                user.failed_login_count += 1
                if user.failed_login_count >= MAX_FAILED_LOGINS:
                    user.failed_login_count = 0
                    user.locked_until = now + timedelta(minutes=LOCK_MINUTES)
                    error = f"密码输错次数过多，账户已锁定 {LOCK_MINUTES} 分钟。"
                else:
                    error = _GENERIC_LOGIN_ERROR
            elif not user.is_active:
                # 密码正确后才说明「已停用」：猜密码的人看不到这条信息
                error = "这个账户已被停用，请联系家庭管理员。"
            else:
                user.failed_login_count = 0
                user.locked_until = None
                user.last_login_at = now
                if needs_rehash(user.password_hash, self.hasher):
                    user.password_hash = hash_password(password, self.hasher)
                result = self._to_current(user, now)

        if error is not None:
            raise AuthError(error)
        assert result is not None
        return result

    def refresh(self, actor: CurrentUser) -> CurrentUser:
        """每次渲染页面时调用：从数据库重新核验身份和权限。"""
        with self.db.session() as s:
            user = self._load_actor(s, actor)
            return self._to_current(user, actor.authenticated_at)

    def change_password(self, actor: CurrentUser, old_password: str, new_password: str) -> CurrentUser:
        """本人改密。返回新的 CurrentUser，调用方要用它替换会话里的旧值。"""
        with self.db.session() as s:
            user = self._load_actor(s, actor)
            if not verify_password(user.password_hash, old_password or "", self.hasher):
                raise AuthError("原密码不正确。")
            if verify_password(user.password_hash, new_password or "", self.hasher):
                raise AuthError("新密码不能和原密码相同。")
            user.password_hash = self._check_new_password(new_password, user.username)
            now = self.clock()
            user.password_changed_at = now
            s.flush()
            return self._to_current(user, now)

    def create_user(
        self, actor: CurrentUser, username: str, display_name: str, password: str, *, is_admin: bool = False
    ) -> UserSummary:
        with self.db.session() as s:
            self._require_admin(s, actor)
            return self._summary(self._create(s, username, display_name, password, is_admin))

    def list_users(self, actor: CurrentUser) -> list[UserSummary]:
        with self.db.session() as s:
            self._require_admin(s, actor)
            return [self._summary(u) for u in repo.list_users(s)]

    def reset_password(self, actor: CurrentUser, target_user_id: int, new_password: str) -> None:
        """管理员重置他人密码。对方已有的登录会失效。"""
        with self.db.session() as s:
            self._require_admin(s, actor)
            target = repo.get_user(s, target_user_id)
            if target is None:
                raise AuthError("找不到这个用户。")
            target.password_hash = self._check_new_password(new_password, target.username)
            target.password_changed_at = self.clock()
            target.failed_login_count = 0
            target.locked_until = None
            s.flush()

    def set_active(self, actor: CurrentUser, target_user_id: int, active: bool) -> None:
        with self.db.session() as s:
            admin = self._require_admin(s, actor)
            if target_user_id == admin.id and not active:
                raise AuthError("不能停用自己的账户。")
            target = repo.get_user(s, target_user_id)
            if target is None:
                raise AuthError("找不到这个用户。")
            target.is_active = bool(active)
            s.flush()

    def operator_reset_password(self, username: str, new_password: str) -> None:
        """服务器命令行使用：管理员忘记密码时的救援通道。"""
        with self.db.session() as s:
            user = repo.get_user_by_username(s, normalize_username(username))
            if user is None:
                raise AuthError("找不到这个用户。")
            user.password_hash = self._check_new_password(new_password, user.username)
            user.password_changed_at = self.clock()
            user.failed_login_count = 0
            user.locked_until = None
            s.flush()

    def operator_list_users(self) -> list[UserSummary]:
        with self.db.session() as s:
            return [self._summary(u) for u in repo.list_users(s)]

    def _summary(self, u: User) -> UserSummary:
        return UserSummary(
            id=u.id,
            username=u.username,
            display_name=u.display_name,
            is_admin=u.is_admin,
            is_active=u.is_active,
            last_login_at=u.last_login_at,
            locked=u.locked_until is not None and u.locked_until > self.clock(),
        )
