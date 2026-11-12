"""family_app.settings：数据目录、数据库地址、每用户目录。"""

from pathlib import Path

import pytest

from family_app import settings as s


def test_defaults_live_inside_project_family_data():
    cfg = s.load_settings(env={})

    assert cfg.data_dir == (s.PROJECT_ROOT / "family_data").resolve()
    assert cfg.database_url == f"sqlite:///{(cfg.data_dir / 'family.db').as_posix()}"


def test_default_sqlite_url_uses_forward_slashes():
    # Windows 反斜杠路径会让 SQLAlchemy 解析失败
    cfg = s.load_settings(env={})
    assert "\\" not in cfg.database_url


def test_data_dir_env_override(tmp_path):
    cfg = s.load_settings(env={s.ENV_DATA_DIR: str(tmp_path / "fam")})

    assert cfg.data_dir == (tmp_path / "fam").resolve()
    assert cfg.database_url.endswith("/fam/family.db")


def test_blank_env_values_fall_back_to_defaults():
    cfg = s.load_settings(env={s.ENV_DATA_DIR: "   ", s.ENV_DATABASE_URL: ""})
    assert cfg.data_dir == s.DEFAULT_DATA_DIR.resolve()
    assert cfg.database_url.startswith("sqlite:///")


def test_database_url_env_override_wins():
    url = "postgresql+psycopg://family@localhost/family"
    cfg = s.load_settings(env={s.ENV_DATABASE_URL: url})
    assert cfg.database_url == url


def test_user_dir_is_keyed_by_numeric_id(tmp_path):
    cfg = s.load_settings(env={s.ENV_DATA_DIR: str(tmp_path)})
    assert cfg.user_dir(7) == cfg.users_dir / "7"


@pytest.mark.parametrize("bad", [0, -1, True, False, "1", "../admin", 1.0, None])
def test_user_dir_rejects_anything_but_positive_int(bad):
    cfg = s.load_settings(env={})
    with pytest.raises(ValueError):
        cfg.user_dir(bad)


def test_loading_settings_creates_no_files(tmp_path):
    target = tmp_path / "not_yet"
    s.load_settings(env={s.ENV_DATA_DIR: str(target)})
    assert not target.exists()


def test_ensure_dirs_creates_users_dir(tmp_path):
    cfg = s.load_settings(env={s.ENV_DATA_DIR: str(tmp_path / "fam")})
    cfg.ensure_dirs()
    cfg.ensure_dirs()  # 重复调用不报错
    assert cfg.users_dir.is_dir()


def test_family_data_is_gitignored():
    """真实用户数据（数据库、持仓、报告）绝不能被提交。"""
    gitignore = (s.PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "family_data/" in gitignore.splitlines()
