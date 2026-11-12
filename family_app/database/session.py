"""数据库连接与会话。

用法::

    from family_app.database.session import Database
    db = Database.from_settings()      # 读 FAMILY_DATABASE_URL，默认 SQLite
    db.create_all()
    with db.session() as s:            # 正常结束自动提交，异常自动回滚
        ...
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import Session, sessionmaker

from family_app.database.models import Base
from family_app.settings import FamilySettings, load_settings


def _enable_sqlite_foreign_keys(dbapi_conn, _record) -> None:
    # SQLite 默认不检查外键，每个新连接都要打开，否则 ON DELETE CASCADE 等约束不生效
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


def make_engine(database_url: str) -> Engine:
    url = make_url(database_url)
    kwargs = {"future": True}
    if url.get_backend_name() == "sqlite":
        # Streamlit 在多个线程里执行脚本，SQLite 连接需要允许跨线程使用
        kwargs["connect_args"] = {"check_same_thread": False}
        if url.database and url.database != ":memory:":
            Path(url.database).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, **kwargs)
    if url.get_backend_name() == "sqlite":
        event.listen(engine, "connect", _enable_sqlite_foreign_keys)
    return engine


class Database:
    def __init__(self, engine: Engine):
        self.engine = engine
        # expire_on_commit=False：提交后对象属性仍可读，方便在会话外展示
        self._factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)

    @classmethod
    def from_url(cls, database_url: str) -> "Database":
        return cls(make_engine(database_url))

    @classmethod
    def from_settings(cls, settings: FamilySettings | None = None) -> "Database":
        settings = settings or load_settings()
        return cls.from_url(settings.database_url)

    def create_all(self) -> None:
        """建表（已存在的表不动）。第一版不做迁移；表结构变更时再引入 Alembic。"""
        Base.metadata.create_all(self.engine)

    @contextmanager
    def session(self) -> Iterator[Session]:
        s = self._factory()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()
