"""SQLite 数据库备份与恢复。

    python -m family_app.ops.backup create            # 生成一份备份并做完整性校验
    python -m family_app.ops.backup list              # 列出已有备份
    python -m family_app.ops.backup restore <文件名>   # 用某份备份覆盖当前数据库（需先停止网站）

为什么用 SQLite 的在线备份接口而不是直接复制文件：网站运行中数据库可能正在写入，
直接复制可能得到一个写了一半、打不开的文件。``sqlite3.Connection.backup`` 会得到
一致的快照。

备份放在数据目录的 ``backups/`` 下，默认保留最近 14 份（``FAMILY_BACKUP_KEEP``）。
⚠️ 备份和数据库在同一台机器上，只能防误操作和文件损坏，防不了整台服务器丢失——
部署后还要把 ``backups/`` 定期复制到另一处（另一台机器或对象存储）。

只支持 SQLite。迁移 PostgreSQL 后改用 ``pg_dump``。
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.engine.url import make_url

from family_app.settings import FamilySettings, load_settings

BACKUP_PREFIX = "family-"
BACKUP_SUFFIX = ".db"
DEFAULT_KEEP = 14


class BackupError(RuntimeError):
    pass


@dataclass(frozen=True)
class BackupInfo:
    path: Path
    size_bytes: int
    created_at: datetime


def sqlite_path(settings: FamilySettings) -> Path:
    url = make_url(settings.database_url)
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        raise BackupError("当前数据库不是 SQLite 文件，请改用对应数据库的备份工具（例如 pg_dump）。")
    return Path(url.database)


def backups_dir(settings: FamilySettings) -> Path:
    return settings.data_dir / "backups"


def integrity_ok(path: Path) -> bool:
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        return con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        con.close()


def create_backup(settings: FamilySettings | None = None, *, keep: int | None = None,
                  now: datetime | None = None) -> Path:
    settings = settings or load_settings()
    src = sqlite_path(settings)
    if not src.exists():
        raise BackupError(f"找不到数据库文件：{src}")
    out_dir = backups_dir(settings)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%d-%H%M%S")
    dest = out_dir / f"{BACKUP_PREFIX}{stamp}{BACKUP_SUFFIX}"
    tmp = dest.with_suffix(".tmp")

    source = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
    target = sqlite3.connect(tmp)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()

    if not integrity_ok(tmp):
        tmp.unlink(missing_ok=True)
        raise BackupError("备份文件完整性校验失败，已丢弃。原数据库没有被修改。")
    os.replace(tmp, dest)
    prune(settings, keep=keep)
    return dest


def list_backups(settings: FamilySettings | None = None) -> list[BackupInfo]:
    settings = settings or load_settings()
    out_dir = backups_dir(settings)
    if not out_dir.exists():
        return []
    items = []
    for p in out_dir.glob(f"{BACKUP_PREFIX}*{BACKUP_SUFFIX}"):
        stat = p.stat()
        items.append(BackupInfo(p, stat.st_size, datetime.fromtimestamp(stat.st_mtime, timezone.utc)))
    return sorted(items, key=lambda b: b.path.name, reverse=True)


def prune(settings: FamilySettings, *, keep: int | None = None) -> list[Path]:
    keep = keep if keep is not None else int(os.environ.get("FAMILY_BACKUP_KEEP", DEFAULT_KEEP))
    if keep < 1:
        raise BackupError("至少要保留 1 份备份。")
    removed = []
    for info in list_backups(settings)[keep:]:
        info.path.unlink()
        removed.append(info.path)
    return removed


def restore_backup(name: str, settings: FamilySettings | None = None) -> Path:
    """用备份覆盖当前数据库。覆盖前把当前数据库另存一份，以防恢复错了。

    ⚠️ 必须先停止网站：运行中的进程还持有旧的数据库连接。
    """
    settings = settings or load_settings()
    # 只接受备份目录里的文件名，不接受任意路径
    if Path(name).name != name or not (name.startswith(BACKUP_PREFIX) and name.endswith(BACKUP_SUFFIX)):
        raise BackupError(f"请填写 list 命令列出的备份文件名，例如 {BACKUP_PREFIX}20261112-063000{BACKUP_SUFFIX}")
    src = backups_dir(settings) / name
    if not src.exists():
        raise BackupError(f"找不到备份：{name}")
    if not integrity_ok(src):
        raise BackupError("这份备份没有通过完整性校验，没有恢复。")

    db = sqlite_path(settings)
    if db.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        shutil.copy2(db, db.with_name(f"{db.stem}.before-restore-{stamp}{db.suffix}"))
    for extra in (db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
        extra.unlink(missing_ok=True)
    shutil.copy2(src, db)
    return db


def _main(argv: list[str]) -> int:
    cmd = argv[0] if argv else ""
    try:
        if cmd == "create":
            path = create_backup()
            print(f"已备份：{path}")
        elif cmd == "list":
            items = list_backups()
            if not items:
                print("还没有备份。")
            for b in items:
                print(f"{b.path.name}  {b.size_bytes / 1024:.0f} KB")
        elif cmd == "restore" and len(argv) == 2:
            db = restore_backup(argv[1])
            print(f"已恢复到 {db}。原数据库已另存为 *.before-restore-*.db。请重新启动网站。")
        else:
            print(__doc__)
            return 2
    except BackupError as e:
        print(f"失败：{e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
