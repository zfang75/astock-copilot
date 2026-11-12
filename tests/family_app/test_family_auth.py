"""family_app.auth：密码哈希、登录锁定、权限、会话失效、管理命令。"""

from datetime import datetime, timedelta, timezone

import pytest
from argon2 import PasswordHasher, Type
from typer.testing import CliRunner

from family_app.auth import passwords as pw
from family_app.auth.service import (
    LOCK_MINUTES,
    MAX_FAILED_LOGINS,
    AuthError,
    AuthService,
    PermissionDenied,
    SessionExpired,
)
from family_app.database import repositories as repo
from family_app.database.session import Database

# 测试用轻量参数；生产参数单独有一个测试把关
FAST = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
ADMIN_PW = "family-admin-2026"
MOM_PW = "mom-secret-pass"


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 12, 1, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def db(tmp_path):
    d = Database.from_url(f"sqlite:///{(tmp_path / 'family.db').as_posix()}")
    d.create_all()
    return d


@pytest.fixture
def svc(db, clock):
    return AuthService(db, hasher=FAST, clock=clock)


@pytest.fixture
def admin(svc):
    return svc.bootstrap_admin("dad", "爸爸", ADMIN_PW)


@pytest.fixture
def mom(svc, admin, clock):
    svc.create_user(admin, "mom", "妈妈", MOM_PW)
    clock.advance(seconds=1)
    return svc.authenticate("mom", MOM_PW)


# ---------------------------------------------------------------------------
# 密码哈希
# ---------------------------------------------------------------------------


def test_hash_is_argon2id_and_salted():
    h1, h2 = pw.hash_password("same-password-1", FAST), pw.hash_password("same-password-1", FAST)
    assert h1.startswith("$argon2id$")
    assert h1 != h2  # 随机盐
    assert "same-password-1" not in h1


def test_verify_true_false_and_garbage():
    h = pw.hash_password("correct-horse", FAST)
    assert pw.verify_password(h, "correct-horse", FAST)
    assert not pw.verify_password(h, "Correct-horse", FAST)
    assert not pw.verify_password("not-a-hash", "correct-horse", FAST)
    assert not pw.verify_password("", "correct-horse", FAST)
    assert not pw.verify_password(h, None, FAST)
    assert not pw.verify_password(h, "x" * (pw.MAX_PASSWORD_LENGTH + 1), FAST)


def test_production_defaults_meet_owasp_minimum():
    params = pw.default_hasher()
    assert params.type is Type.ID
    assert params.memory_cost >= 19 * 1024  # KiB
    assert params.time_cost >= 2


def test_needs_rehash_when_params_upgrade():
    weak = pw.hash_password("upgrade-me-123", FAST)
    assert pw.needs_rehash(weak, pw.default_hasher())
    assert not pw.needs_rehash(weak, FAST)


@pytest.mark.parametrize(
    "password,reason",
    [
        ("short", "至少需要"),
        ("x" * 129, "不能超过"),
        ("        ", "全是空格"),
        ("12345678", "太常见"),
        ("88888888", "太常见"),
        ("Password", "太常见"),
        ("aaaaaaaaaa", "太常见"),
        ("grandpa_wu", "不能和用户名相同"),
    ],
)
def test_password_policy(password, reason):
    with pytest.raises(pw.WeakPassword, match=reason):
        pw.check_password_policy(password, username="grandpa_wu")


def test_long_chinese_passphrase_is_fine():
    pw.check_password_policy("我家小区门口有棵大槐树")


# ---------------------------------------------------------------------------
# 初始化与建号
# ---------------------------------------------------------------------------


def test_bootstrap_only_when_empty(svc, admin):
    assert admin.is_admin
    with pytest.raises(PermissionDenied):
        svc.bootstrap_admin("eve", "夏娃", "eve-takes-over-1")


def test_plaintext_password_never_reaches_database(svc, admin, db, tmp_path):
    raw = (tmp_path / "family.db").read_bytes()
    assert ADMIN_PW.encode() not in raw
    with db.session() as s:
        assert repo.get_user_by_username(s, "dad").password_hash.startswith("$argon2id$")


@pytest.mark.parametrize(
    "username,display,password,reason",
    [
        ("ab", "名", "long-enough-1", "3~32"),
        ("Bad Name", "名", "long-enough-1", "小写字母"),
        ("../root", "名", "long-enough-1", "小写字母"),
        ("valid_user", "", "long-enough-1", "1~20"),
        ("valid_user", "名" * 21, "long-enough-1", "1~20"),
        ("valid_user", "名", "123", "至少需要"),
        ("dad", "另一个", "long-enough-1", "已被使用"),
    ],
)
def test_create_user_validation(svc, admin, username, display, password, reason):
    with pytest.raises(AuthError, match=reason):
        svc.create_user(admin, username, display, password)


def test_username_is_case_insensitive(svc, admin):
    svc.create_user(admin, "  Grandma ", "奶奶", "grandma-pass-1")
    assert svc.authenticate("GRANDMA", "grandma-pass-1").username == "grandma"


def test_member_cannot_create_or_list_users(svc, mom):
    with pytest.raises(PermissionDenied):
        svc.create_user(mom, "kid", "孩子", "kid-password-1")
    with pytest.raises(PermissionDenied):
        svc.list_users(mom)
    with pytest.raises(PermissionDenied):
        svc.reset_password(mom, 1, "hijack-admin-1")
    with pytest.raises(PermissionDenied):
        svc.set_active(mom, 1, False)


def test_user_summaries_have_no_password_fields(svc, admin, mom):
    users = svc.list_users(admin)
    assert [u.username for u in users] == ["dad", "mom"]
    for u in users:
        assert not any("password" in f or "hash" in f for f in vars(u))


# ---------------------------------------------------------------------------
# 登录与锁定
# ---------------------------------------------------------------------------


def test_login_success_records_time(svc, admin, clock, db):
    user = svc.authenticate("dad", ADMIN_PW)
    assert user.authenticated_at == clock.now
    with db.session() as s:
        assert repo.get_user_by_username(s, "dad").last_login_at == clock.now


def test_wrong_password_and_unknown_user_look_identical(svc, admin):
    with pytest.raises(AuthError) as wrong:
        svc.authenticate("dad", "not-the-password")
    with pytest.raises(AuthError) as unknown:
        svc.authenticate("nobody", "not-the-password")
    with pytest.raises(AuthError) as malformed:
        svc.authenticate("!!", "not-the-password")
    assert str(wrong.value) == str(unknown.value) == str(malformed.value) == "用户名或密码错误。"


def test_failed_attempts_are_persisted_and_lock_account(svc, admin, clock, db):
    for _ in range(MAX_FAILED_LOGINS - 1):
        with pytest.raises(AuthError, match="用户名或密码错误"):
            svc.authenticate("dad", "wrong-guess")
    with db.session() as s:
        # 计数真的写进了数据库（不是在异常回滚里丢掉）
        assert repo.get_user_by_username(s, "dad").failed_login_count == MAX_FAILED_LOGINS - 1

    with pytest.raises(AuthError, match="已锁定"):
        svc.authenticate("dad", "wrong-guess")
    # 锁定期间即使密码正确也拒绝
    with pytest.raises(AuthError, match="分钟后再试"):
        svc.authenticate("dad", ADMIN_PW)

    clock.advance(minutes=LOCK_MINUTES, seconds=1)
    assert svc.authenticate("dad", ADMIN_PW).username == "dad"


def test_success_resets_failure_count(svc, admin, db):
    for _ in range(MAX_FAILED_LOGINS - 1):
        with pytest.raises(AuthError):
            svc.authenticate("dad", "wrong-guess")
    svc.authenticate("dad", ADMIN_PW)
    with db.session() as s:
        assert repo.get_user_by_username(s, "dad").failed_login_count == 0


def test_inactive_user_message_only_after_correct_password(svc, admin, mom):
    svc.set_active(admin, mom.id, False)
    with pytest.raises(AuthError, match="用户名或密码错误"):
        svc.authenticate("mom", "wrong-guess")
    with pytest.raises(AuthError, match="已被停用"):
        svc.authenticate("mom", MOM_PW)


def test_admin_cannot_deactivate_self(svc, admin):
    with pytest.raises(AuthError, match="不能停用自己"):
        svc.set_active(admin, admin.id, False)


def test_login_upgrades_weak_hash(db, clock):
    AuthService(db, hasher=FAST, clock=clock).bootstrap_admin("dad", "爸爸", ADMIN_PW)
    stronger = PasswordHasher(time_cost=2, memory_cost=16, parallelism=1)
    AuthService(db, hasher=stronger, clock=clock).authenticate("dad", ADMIN_PW)
    with db.session() as s:
        assert not pw.needs_rehash(repo.get_user_by_username(s, "dad").password_hash, stronger)


# ---------------------------------------------------------------------------
# 服务端会话核验
# ---------------------------------------------------------------------------


def test_refresh_keeps_valid_session(svc, mom):
    assert svc.refresh(mom) == mom


def test_deactivation_kills_existing_session(svc, admin, mom):
    svc.set_active(admin, mom.id, False)
    with pytest.raises(SessionExpired):
        svc.refresh(mom)


def test_admin_reset_kills_existing_session(svc, admin, mom, clock):
    clock.advance(minutes=5)
    svc.reset_password(admin, mom.id, "new-mom-pass-1")
    with pytest.raises(SessionExpired):
        svc.refresh(mom)
    clock.advance(seconds=1)
    assert svc.authenticate("mom", "new-mom-pass-1").id == mom.id


def test_admin_reset_also_unlocks(svc, admin, mom, clock):
    for _ in range(MAX_FAILED_LOGINS):
        with pytest.raises(AuthError):
            svc.authenticate("mom", "wrong-guess")
    clock.advance(seconds=1)
    svc.reset_password(admin, mom.id, "new-mom-pass-1")
    clock.advance(seconds=1)
    svc.authenticate("mom", "new-mom-pass-1")


def test_self_password_change(svc, mom, clock):
    clock.advance(minutes=1)
    with pytest.raises(AuthError, match="原密码不正确"):
        svc.change_password(mom, "wrong-old", "brand-new-pass-1")
    with pytest.raises(AuthError, match="不能和原密码相同"):
        svc.change_password(mom, MOM_PW, MOM_PW)
    updated = svc.change_password(mom, MOM_PW, "brand-new-pass-1")

    assert svc.refresh(updated) == updated  # 新会话有效
    clock.advance(seconds=1)
    with pytest.raises(SessionExpired):
        svc.refresh(mom)  # 改密前的旧会话失效（例如另一台手机上的登录）
    with pytest.raises(AuthError):
        svc.authenticate("mom", MOM_PW)


def test_demoted_or_deleted_admin_loses_power(svc, admin, db, mom):
    with db.session() as s:
        repo.get_user(s, admin.id).is_admin = False
    with pytest.raises(PermissionDenied):
        svc.list_users(admin)
    with db.session() as s:
        s.delete(repo.get_user(s, mom.id))
    with pytest.raises(SessionExpired):
        svc.refresh(mom)


# ---------------------------------------------------------------------------
# 管理命令
# ---------------------------------------------------------------------------


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv("FAMILY_DATA_DIR", str(tmp_path / "fam"))
    monkeypatch.delenv("FAMILY_DATABASE_URL", raising=False)
    from family_app.auth.cli import app

    runner = CliRunner()
    return lambda args, input="": runner.invoke(app, args, input=input)


def test_cli_full_flow(cli, tmp_path):
    r = cli(["init-admin"], input="dad\n爸爸\nfamily-admin-2026\nfamily-admin-2026\n")
    assert r.exit_code == 0, r.output
    assert "已创建管理员 dad" in r.output
    assert "family-admin-2026" not in r.output  # 密码不回显

    r = cli(["init-admin"], input="eve\n夏娃\nanother-pass-1\nanother-pass-1\n")
    assert r.exit_code == 1

    r = cli(["create-user"], input="mom\n妈妈\nmom-secret-pass\nmom-secret-pass\n")
    assert r.exit_code == 0, r.output

    r = cli(["create-user"], input="kid\n孩子\n123\n123\n")
    assert r.exit_code == 1 and "至少需要" in r.output

    r = cli(["reset-password"], input="mom\nreset-mom-pass-1\nreset-mom-pass-1\n")
    assert r.exit_code == 0, r.output

    r = cli(["list-users"])
    assert "dad" in r.output and "mom" in r.output and "管理员" in r.output
    assert "$argon2" not in r.output

    db = Database.from_url(f"sqlite:///{(tmp_path / 'fam' / 'family.db').as_posix()}")
    AuthService(db).authenticate("mom", "reset-mom-pass-1")


def test_cli_password_confirmation_mismatch_reprompts(cli):
    r = cli(["init-admin"], input="dad\n爸爸\nfamily-admin-2026\ntypo-pass-2026\nfamily-admin-2026\nfamily-admin-2026\n")
    assert r.exit_code == 0, r.output


# ---------------------------------------------------------------------------
# 安全审查发现的问题（上线前修复）
# ---------------------------------------------------------------------------


def test_parallel_wrong_passwords_still_lock_account(svc, admin, db, monkeypatch):
    """审查复现：20 个并发错误密码只记了 1 次失败、没有锁定。计数必须是原子的。"""
    import threading
    import time as _time

    from family_app.auth import service as auth_service

    # 生产参数下每次校验几十毫秒；测试用的轻量哈希太快，线程几乎不重叠，测不出竞争。
    # 人为放慢校验，保证并发请求真的同时读到旧计数。
    real = auth_service.verify_password
    monkeypatch.setattr(auth_service, "verify_password", lambda *a, **k: (_time.sleep(0.03), real(*a, **k))[1])
    barrier = threading.Barrier(20)

    def attempt():
        barrier.wait()
        try:
            svc.authenticate("dad", "wrong-guess")
        except AuthError:
            pass

    threads = [threading.Thread(target=attempt) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with db.session() as s:
        assert repo.get_user_by_username(s, "dad").locked_until is not None
    with pytest.raises(AuthError, match="分钟后再试"):
        svc.authenticate("dad", ADMIN_PW)


def test_password_checks_are_concurrency_limited(svc, admin, monkeypatch):
    import threading
    import time as _time

    from family_app.auth import service as auth_service

    active, peak, lock = [0], [0], threading.Lock()
    real = auth_service.verify_password

    def slow_verify(*a, **k):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        _time.sleep(0.05)
        with lock:
            active[0] -= 1
        return real(*a, **k)

    monkeypatch.setattr(auth_service, "verify_password", slow_verify)
    threads = [threading.Thread(target=lambda: _swallow(svc, "nobody", "x" * 8)) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert 1 <= peak[0] <= auth_service.LOGIN_CONCURRENCY


def _swallow(svc, u, p):
    try:
        svc.authenticate(u, p)
    except AuthError:
        pass


def test_unknown_username_locks_with_identical_messages(svc, admin):
    """锁定提示不能用来探测用户名是否存在：不存在的用户名也会按同样规则锁定。"""
    def messages(username):
        out = []
        for _ in range(MAX_FAILED_LOGINS + 1):
            with pytest.raises(AuthError) as e:
                svc.authenticate(username, "wrong-guess")
            out.append(str(e.value))
        return out

    real, ghost = messages("dad"), messages("ghost_user")
    assert real == ghost
    assert real[MAX_FAILED_LOGINS - 1].startswith("密码输错次数过多，账户已锁定")
    assert "分钟后再试" in real[-1]


def test_source_throttle(svc, admin, clock):
    from family_app.auth.service import MAX_FAILURES_PER_SOURCE

    for i in range(MAX_FAILURES_PER_SOURCE):
        with pytest.raises(AuthError):
            svc.authenticate(f"user{i:03d}", "wrong-guess", source="203.0.113.9")
    # 来源被封后，连正确密码也先拒绝（不暴露账户状态）；其它来源不受影响
    with pytest.raises(AuthError, match="尝试登录的次数太多"):
        svc.authenticate("dad", ADMIN_PW, source="203.0.113.9")
    assert svc.authenticate("dad", ADMIN_PW, source="198.51.100.7").username == "dad"
    clock.advance(minutes=LOCK_MINUTES, seconds=1)
    assert svc.authenticate("dad", ADMIN_PW, source="203.0.113.9").username == "dad"


def test_successful_logins_do_not_count_against_source(svc, admin):
    from family_app.auth.service import MAX_FAILURES_PER_SOURCE

    for _ in range(MAX_FAILURES_PER_SOURCE + 5):
        svc.authenticate("dad", ADMIN_PW, source="192.0.2.1")
