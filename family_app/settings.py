"""家庭版运行配置：数据目录、数据库地址、每用户目录。

所有配置都从环境变量读取，有安全的默认值，不需要配置文件：

- ``FAMILY_DATA_DIR``：家庭版数据根目录。默认是项目根目录下的 ``family_data/``
  （已在 .gitignore 中排除，真实用户数据不会进仓库）。
- ``FAMILY_DATABASE_URL``：SQLAlchemy 连接串。默认是数据目录里的
  ``family.db``（SQLite）。以后迁移 PostgreSQL 只需要改这个变量。

这里只放「和部署环境有关」的配置。风险阈值等「和投资者有关」的配置属于
每个用户自己的设置，放在数据库里，不放这里。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "family_data"

ENV_DATA_DIR = "FAMILY_DATA_DIR"
ENV_DATABASE_URL = "FAMILY_DATABASE_URL"


@dataclass(frozen=True)
class FamilySettings:
    """一次进程内不可变的配置快照。"""

    data_dir: Path
    database_url: str

    @property
    def users_dir(self) -> Path:
        return self.data_dir / "users"

    def user_dir(self, user_id: int) -> Path:
        """某个用户的私有目录（研究结果、记忆日志等）。

        只接受正整数 ID：目录名来自数据库主键，而不是用户名或任何用户输入，
        这样从结构上杜绝 ``../`` 之类的路径穿越。``bool`` 是 ``int`` 的子类，
        这里单独拒绝，免得 ``True`` 被当成用户 1。
        """
        if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
            raise ValueError(f"user_id 必须是正整数，收到: {user_id!r}")
        return self.users_dir / str(user_id)

    def ensure_dirs(self) -> None:
        """创建数据目录。只在应用启动时调用，导入本模块不会产生任何文件。"""
        self.users_dir.mkdir(parents=True, exist_ok=True)


def _default_database_url(data_dir: Path) -> str:
    # SQLAlchemy 的 SQLite 地址要求正斜杠；Windows 路径用 as_posix() 转换。
    return f"sqlite:///{(data_dir / 'family.db').as_posix()}"


def load_settings(env: Mapping[str, str] | None = None) -> FamilySettings:
    """从环境变量构造配置。``env`` 参数只供测试注入，正常调用不用传。"""
    env = os.environ if env is None else env

    raw_dir = (env.get(ENV_DATA_DIR) or "").strip()
    data_dir = Path(raw_dir).expanduser() if raw_dir else DEFAULT_DATA_DIR
    data_dir = data_dir.resolve()

    database_url = (env.get(ENV_DATABASE_URL) or "").strip() or _default_database_url(data_dir)

    return FamilySettings(data_dir=data_dir, database_url=database_url)
