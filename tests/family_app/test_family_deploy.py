"""部署相关：数据库备份恢复、会话超时、容器配置的安全约束。"""

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from argon2 import PasswordHasher
from streamlit.testing.v1 import AppTest

from family_app.auth.service import AuthService
from family_app.database import repositories as repo
from family_app.database.session import Database
from family_app.ops import backup as bk
from family_app.settings import PROJECT_ROOT, load_settings
from family_app.ui import services as svc

FAST = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)


# ---------------------------------------------------------------------------
# 备份与恢复
# ---------------------------------------------------------------------------


@pytest.fixture
def env(tmp_path):
    settings = load_settings(env={"FAMILY_DATA_DIR": str(tmp_path / "fam")})
    db = Database.from_settings(settings)
    db.create_all()
    with db.session() as s:
        uid = repo.create_user(s, username="mom", display_name="妈妈", password_hash="x").id
        repo.add_holding(s, uid, repo.parse_holding_input(code="600519", shares=100, avg_cost="1400.5"))
    return settings, db, uid


def holdings(db, uid):
    with db.session() as s:
        return [(h.code, h.shares) for h in repo.list_holdings(s, uid)]


def test_backup_is_consistent_and_verified(env):
    settings, db, uid = env
    path = bk.create_backup(settings)
    assert path.parent == settings.data_dir / "backups" and path.name.startswith("family-")
    assert bk.integrity_ok(path)
    con = sqlite3.connect(path)
    assert con.execute("select code, shares from holdings").fetchall() == [("600519", 100)]
    con.close()


def test_backup_while_app_holds_a_connection(env):
    settings, db, uid = env
    with db.session() as s:  # 模拟网站正在使用数据库
        repo.add_holding(s, uid, repo.parse_holding_input(code="000001", shares=1, avg_cost="1"))
        path = bk.create_backup(settings)
    assert bk.integrity_ok(path)


def test_retention_keeps_newest(env):
    settings, _, _ = env
    base = datetime(2026, 11, 1, tzinfo=timezone.utc)
    for i in range(5):
        bk.create_backup(settings, keep=3, now=base + timedelta(days=i))
    names = [b.path.name for b in bk.list_backups(settings)]
    assert names == ["family-20261105-000000.db", "family-20261104-000000.db", "family-20261103-000000.db"]


def test_restore_round_trip_and_safety_copy(env):
    settings, db, uid = env
    name = bk.create_backup(settings).name
    with db.session() as s:
        for h in repo.list_holdings(s, uid):
            repo.delete_holding(s, uid, h.id)
    assert holdings(db, uid) == []

    db.engine.dispose()  # 恢复前要停止网站（释放连接）
    restored = bk.restore_backup(name, settings)
    assert holdings(Database.from_settings(settings), uid) == [("600519", 100)]
    assert list(restored.parent.glob("family.before-restore-*.db"))  # 恢复前的数据另存了一份


@pytest.mark.parametrize("bad", ["../family.db", "C:/x/family-1.db", "family.db", "evil.db", "family-x.db/../../a"])
def test_restore_rejects_paths(env, bad):
    with pytest.raises(bk.BackupError):
        bk.restore_backup(bad, env[0])


def test_restore_refuses_corrupt_backup(env):
    settings, _, _ = env
    out = bk.backups_dir(settings)
    out.mkdir(parents=True)
    (out / "family-20260101-000000.db").write_bytes(b"not a database")
    with pytest.raises(Exception):
        bk.restore_backup("family-20260101-000000.db", settings)


def test_non_sqlite_rejected(tmp_path):
    s = load_settings(env={"FAMILY_DATA_DIR": str(tmp_path), "FAMILY_DATABASE_URL": "postgresql://x@y/z"})
    with pytest.raises(bk.BackupError, match="pg_dump"):
        bk.create_backup(s)


def test_cli(env, monkeypatch, capsys):
    settings, _, _ = env
    monkeypatch.setenv("FAMILY_DATA_DIR", str(settings.data_dir))
    assert bk._main(["create"]) == 0
    assert bk._main(["list"]) == 0
    assert "family-" in capsys.readouterr().out
    assert bk._main(["restore", "../x.db"]) == 1
    assert bk._main([]) == 2


# ---------------------------------------------------------------------------
# 会话超时
# ---------------------------------------------------------------------------


@pytest.fixture
def ui(tmp_path, monkeypatch):
    settings = load_settings(env={"FAMILY_DATA_DIR": str(tmp_path / "ui")})
    db = Database.from_settings(settings)
    db.create_all()
    auth = AuthService(db, hasher=FAST)
    auth.bootstrap_admin("dad", "爸爸", "family-admin-2026")
    fake = svc.Services(settings=settings, db=db, auth=auth, quotes=None, industries=None, portfolio=None,
                        risk=None, research=None, models=None, llm=None)
    monkeypatch.setattr(svc, "_factory", lambda: fake)
    svc.reset_services()
    yield auth
    svc.reset_services()


SCRIPT = (
    "from family_app.ui import services as svc\n"
    "import streamlit as st\n"
    "u = svc.current_user()\n"
    "st.write('USER:' + (u.username if u else 'none'))\n"
    "st.write('NOTICE:' + str(st.session_state.get(svc.SESSION_NOTICE)))\n"
)


def run(at):
    at.run()
    return " ".join(str(m.value) for m in at.markdown)


def test_idle_timeout_logs_out(ui, monkeypatch):
    user = ui.authenticate("dad", "family-admin-2026")
    clock = [user.authenticated_at.timestamp()]
    monkeypatch.setattr(svc, "_now", lambda: clock[0])
    at = AppTest.from_string(SCRIPT, default_timeout=30)
    at.session_state[svc.SESSION_USER] = user
    at.session_state[svc.SESSION_LAST_SEEN] = clock[0]
    assert "USER:dad" in run(at)

    clock[0] += svc.IDLE_MINUTES * 60 - 5           # 还没到闲置上限，并刷新了活动时间
    assert "USER:dad" in run(at)
    clock[0] += svc.IDLE_MINUTES * 60 + 1           # 从上次活动起超时
    out = run(at)
    assert "USER:none" in out and "没有操作，已自动退出" in out


def test_max_session_lifetime(ui, monkeypatch):
    user = ui.authenticate("dad", "family-admin-2026")
    start = user.authenticated_at.timestamp()
    clock = [start]
    monkeypatch.setattr(svc, "_now", lambda: clock[0])
    at = AppTest.from_string(SCRIPT, default_timeout=30)
    at.session_state[svc.SESSION_USER] = user
    # 一直在活动（每小时操作一次），但总时长超过上限
    for _ in range(int(svc.MAX_SESSION_HOURS)):
        clock[0] += 3600
        at.session_state[svc.SESSION_LAST_SEEN] = clock[0] - 60
        out = run(at)
    clock[0] += 3600
    out = run(at)
    assert "USER:none" in out and "为了安全请重新登录" in out


def test_env_overrides_fall_back_on_bad_values(monkeypatch):
    monkeypatch.setenv("X_NUM", "abc")
    assert svc._env_number("X_NUM", 120) == 120
    monkeypatch.setenv("X_NUM", "-5")
    assert svc._env_number("X_NUM", 120) == 120
    monkeypatch.setenv("X_NUM", "30")
    assert svc._env_number("X_NUM", 120) == 30


# ---------------------------------------------------------------------------
# 容器配置的安全约束（防止以后被无意改坏）
# ---------------------------------------------------------------------------


def _lines(name):
    return [l.strip() for l in (PROJECT_ROOT / name).read_text(encoding="utf-8").splitlines()]


def test_dockerignore_keeps_user_data_and_secrets_out_of_image():
    lines = _lines(".dockerignore")
    for required in (".env", ".env.*", "family_data", "*.db", "offsite-backups", "backup.log"):
        assert required in lines, f".dockerignore 缺少 {required}"


def test_gitignore_keeps_secrets_data_and_backups_out_of_repo():
    """部署文档会让人把异地备份拷到项目目录下的 offsite-backups/，必须被忽略。"""
    lines = _lines(".gitignore")
    for required in (".env", ".env.*", "family_data/", "offsite-backups/", "backup.log"):
        assert required in lines, f".gitignore 缺少 {required}"
    assert "!.env.example" in lines


def test_compose_binds_app_to_localhost_only():
    text = (PROJECT_ROOT / "docker-compose.family.yml").read_text(encoding="utf-8")
    assert '"127.0.0.1:8502:8502"' in text
    assert '"8502:8502"' not in text.replace('"127.0.0.1:8502:8502"', "")


def test_dockerfile_sets_data_dir_and_non_root_user():
    text = (PROJECT_ROOT / "Dockerfile.family").read_text(encoding="utf-8")
    assert "FAMILY_DATA_DIR=/data" in text
    assert "USER appuser" in text
    assert '"family-app"' in text  # 带上隐藏报错细节等参数的启动器


def test_caddy_sets_security_headers():
    text = (PROJECT_ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")
    for h in ("Strict-Transport-Security", "X-Frame-Options", "X-Content-Type-Options", "reverse_proxy family:8502"):
        assert h in text


def test_acme_email_is_optional_and_never_defaulted():
    """邮箱留空时 Caddyfile 必须仍可解析；也不能给邮箱设 admin@localhost 这类会被 Let's Encrypt 拒绝的默认值。"""
    compose = (PROJECT_ROOT / "docker-compose.family.yml").read_text(encoding="utf-8")
    caddy = (PROJECT_ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")
    assert "FAMILY_ACME_GLOBAL=${FAMILY_ACME_EMAIL:+email ${FAMILY_ACME_EMAIL}}" in compose
    assert "FAMILY_ACME_EMAIL:-" not in compose  # 不得给邮箱设默认值
    lines = [line.strip() for line in caddy.splitlines()]
    assert "{$FAMILY_ACME_GLOBAL}" in lines
    assert "email {$FAMILY_ACME_EMAIL}" not in lines  # 旧写法：邮箱留空时解析失败


def test_only_tcp_published_and_http3_off():
    """只开放 TCP：Docker 发布的端口绕过 UFW，所以 compose 里不能有 udp；Caddy 也不能广告 HTTP/3。"""
    compose = (PROJECT_ROOT / "docker-compose.family.yml").read_text(encoding="utf-8")
    caddy = (PROJECT_ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")
    assert "/udp\"" not in compose
    lines = [line.strip() for line in caddy.splitlines()]
    assert "protocols h1 h2" in lines


def test_ip_entry_is_optional_and_isolated():
    """备用 IP 入口：只在设置 FAMILY_PUBLIC_IP 时导入；IP 站点单独用 shortlived；Caddy 挂整个目录。"""
    compose = (PROJECT_ROOT / "docker-compose.family.yml").read_text(encoding="utf-8")
    caddy_lines = [l.strip() for l in (PROJECT_ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8").splitlines()]
    ip_lines = [l.strip() for l in (PROJECT_ROOT / "deploy" / "sites" / "ip-entry.caddy").read_text(encoding="utf-8").splitlines()]
    assert "- FAMILY_IP_GLOBAL=${FAMILY_PUBLIC_IP:+default_sni ${FAMILY_PUBLIC_IP}}" in compose
    assert "- FAMILY_IP_IMPORT=${FAMILY_PUBLIC_IP:+ip-entry}" in compose
    assert "{$FAMILY_IP_GLOBAL}" in caddy_lines
    assert "import /etc/caddy/sites/{$FAMILY_IP_IMPORT}.caddy*" in caddy_lines
    # 别用 {$VAR:默认值}：compose 总把变量设成空串，Caddy 对空串不用默认值，会导入整个目录形成循环
    assert not any(l.startswith("import") and ":" in l.split("{$", 1)[-1].split("}", 1)[0] for l in caddy_lines)
    assert "{$FAMILY_PUBLIC_IP} {" in ip_lines and "profile shortlived" in ip_lines
    assert "reverse_proxy family:8502" in ip_lines
    assert not any(l.startswith("Strict-Transport-Security") for l in ip_lines)  # 浏览器对 IP 忽略 HSTS
    # 单文件挂载绑的是 inode，部署解压换文件后 Caddy 一直读旧配置
    assert "- ./deploy:/etc/caddy:ro" in compose
    assert "./deploy/Caddyfile:/etc/caddy/Caddyfile" not in compose
