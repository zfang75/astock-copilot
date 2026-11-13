"""保持登录：交接码一次性、令牌只存哈希、各种失效条件、Cookie 属性、页面恢复与退出。"""

from datetime import datetime, timedelta, timezone

import pytest
from argon2 import PasswordHasher
from starlette.applications import Starlette
from starlette.testclient import TestClient

from family_app.auth import remember as rm
from family_app.auth.service import AuthService
from family_app.database import repositories as repo
from family_app.database.session import Database
from family_app.settings import load_settings
from family_app.ui import auth_routes

FAST = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 13, 6, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


@pytest.fixture
def env(tmp_path):
    settings = load_settings(env={"FAMILY_DATA_DIR": str(tmp_path / "fam")})
    settings.ensure_dirs()
    db = Database.from_settings(settings)
    db.create_all()
    clock = Clock()
    auth = AuthService(db, hasher=FAST, clock=clock)
    admin = auth.bootstrap_admin("dad", "爸爸", "family-admin-2026")
    auth.create_user(admin, "mom", "妈妈", "mom-secret-pass")
    store = rm._HandoffStore()
    svc = rm.RememberService(db, auth, days=30, clock=clock, handoffs=store)
    return db, auth, svc, clock


def login(auth, clock, name="mom", pw="mom-secret-pass"):
    clock.now += timedelta(seconds=1)
    return auth.authenticate(name, pw)


# ---------------------------------------------------------------------------
# 服务
# ---------------------------------------------------------------------------


def test_roundtrip_and_only_hash_is_stored(env):
    db, auth, svc, clock = env
    mom = login(auth, clock)
    raw = svc.redeem_handoff(svc.issue_handoff(mom), user_agent="iPhone Safari")
    assert raw and len(raw) >= 40
    with db.session() as s:
        rows = s.scalars(repo.select(repo.RememberToken)).all()
    assert len(rows) == 1 and rows[0].token_hash == rm.hash_token(raw) and raw not in rows[0].token_hash
    assert rows[0].user_agent == "iPhone Safari"
    user, expires = svc.restore(raw)
    assert user.username == "mom" and expires == clock.now + timedelta(days=30)
    assert user.authenticated_at == mom.authenticated_at  # 「登录时间」沿用输密码那一刻


def test_handoff_is_single_use_and_expires(env):
    _, auth, svc, clock = env
    mom = login(auth, clock)
    code = svc.issue_handoff(mom)
    assert svc.redeem_handoff(code) is not None
    assert svc.redeem_handoff(code) is None  # 用过一次就没了
    late = svc.issue_handoff(mom)
    clock.now += timedelta(seconds=rm.HANDOFF_TTL_SECONDS + 1)
    assert svc.redeem_handoff(late) is None
    assert svc.redeem_handoff("") is None and svc.redeem_handoff("guess") is None


def test_token_expiry_and_revoke(env):
    _, auth, svc, clock = env
    raw = svc.redeem_handoff(svc.issue_handoff(login(auth, clock)))
    other = svc.redeem_handoff(svc.issue_handoff(login(auth, clock)))
    assert svc.active_count(2) == 2
    assert svc.revoke(raw) and svc.restore(raw) is None
    assert svc.restore(other) is not None
    clock.now += timedelta(days=30, seconds=1)
    assert svc.restore(other) is None  # 到期
    assert svc.restore(None) is None and svc.restore("x" * 500) is None


def test_revoke_all_only_affects_that_user(env):
    _, auth, svc, clock = env
    m1 = svc.redeem_handoff(svc.issue_handoff(login(auth, clock)))
    m2 = svc.redeem_handoff(svc.issue_handoff(login(auth, clock)))
    d = svc.redeem_handoff(svc.issue_handoff(login(auth, clock, "dad", "family-admin-2026")))
    assert svc.revoke_all(2) == 2
    assert svc.restore(m1) is None and svc.restore(m2) is None
    assert svc.restore(d) is not None


def test_password_change_and_deactivation_invalidate(env):
    db, auth, svc, clock = env
    mom = login(auth, clock)
    raw = svc.redeem_handoff(svc.issue_handoff(mom))
    clock.now += timedelta(minutes=5)
    auth.change_password(mom, "mom-secret-pass", "a-brand-new-pass-1")
    assert svc.restore(raw) is None
    with db.session() as s:  # 失效时顺手作废，下次不再查
        assert repo.get_remember_token(s, rm.hash_token(raw)).revoked_at is not None

    dad = login(auth, clock, "dad", "family-admin-2026")
    mom2 = login(auth, clock, "mom", "a-brand-new-pass-1")
    raw2 = svc.redeem_handoff(svc.issue_handoff(mom2))
    auth.set_active(dad, mom2.id, False)
    assert svc.restore(raw2) is None


def test_handoff_rejected_if_password_changed_in_between(env):
    _, auth, svc, clock = env
    mom = login(auth, clock)
    code = svc.issue_handoff(mom)
    clock.now += timedelta(seconds=10)
    auth.change_password(mom, "mom-secret-pass", "a-brand-new-pass-1")
    assert svc.redeem_handoff(code) is None


def test_disabled_when_days_zero(env):
    db, auth, _, clock = env
    off = rm.RememberService(db, auth, days=0, clock=clock, handoffs=rm._HandoffStore())
    assert not off.enabled
    with pytest.raises(RuntimeError):
        off.issue_handoff(login(auth, clock))
    assert off.restore("anything") is None


@pytest.mark.parametrize("raw,days", [("", 30), ("7", 7), ("0", 0), ("500", 90), ("-3", 0), ("abc", 30)])
def test_remember_days_from_env(raw, days):
    assert rm.remember_days({"FAMILY_REMEMBER_DAYS": raw}) == days


# ---------------------------------------------------------------------------
# 服务端接口：Cookie 属性
# ---------------------------------------------------------------------------


@pytest.fixture
def client(env):
    _, auth, svc, clock = env
    auth_routes.set_service(svc)
    try:
        yield TestClient(Starlette(routes=auth_routes.routes), base_url="https://jiatouyan.com"), svc, auth, clock
    finally:
        auth_routes.set_service(None)


def test_remember_endpoint_sets_hardened_cookie(client):
    c, svc, auth, clock = client
    code = svc.issue_handoff(login(auth, clock))
    r = c.get(f"/family-auth/remember?code={code}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert r.headers["cache-control"] == "no-store"
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"{rm.COOKIE_NAME}=")
    low = cookie.lower()
    assert "httponly" in low and "secure" in low and "samesite=lax" in low and "path=/" in low
    assert f"max-age={30 * 86400}" in low
    raw = cookie.split(";", 1)[0].split("=", 1)[1]
    assert svc.restore(raw)[0].username == "mom"


def test_remember_endpoint_with_bad_code_sets_nothing(client):
    c, *_ = client
    r = c.get("/family-auth/remember?code=forged", follow_redirects=False)
    assert r.status_code == 303 and "set-cookie" not in r.headers


def test_logout_endpoint_revokes_and_deletes(client):
    c, svc, auth, clock = client
    raw = svc.redeem_handoff(svc.issue_handoff(login(auth, clock)))
    c.cookies.set(rm.COOKIE_NAME, raw, domain="jiatouyan.com")
    r = c.get("/family-auth/logout", follow_redirects=False)
    assert r.status_code == 303 and svc.restore(raw) is None
    assert 'max-age=0' in r.headers["set-cookie"].lower() or "expires=" in r.headers["set-cookie"].lower()


def test_cookie_not_secure_only_on_localhost(client):
    c, svc, auth, clock = client
    local = TestClient(Starlette(routes=auth_routes.routes), base_url="http://localhost:8503")
    code = svc.issue_handoff(login(auth, clock))
    r = local.get(f"/family-auth/remember?code={code}", follow_redirects=False)
    assert "secure" not in r.headers["set-cookie"].lower() and "httponly" in r.headers["set-cookie"].lower()


def test_asgi_entry_is_discoverable():
    from pathlib import Path

    from streamlit.web.server.app_discovery import discover_asgi_app

    import family_app.ui as ui_pkg

    # 只做静态识别，不 import asgi.py：构造 st.App 会固定进程级的脚本目录，影响同进程的其它测试
    result = discover_asgi_app(Path(ui_pkg.__file__).with_name("asgi.py"))
    assert result.is_asgi_app and result.import_string.endswith(":app")
