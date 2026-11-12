"""数据库列类型。

为什么金额不用 ``sqlalchemy.Numeric``：SQLite 没有定点小数，``Numeric`` 在
SQLite 上实际存成浮点数，``12.34`` 读回来可能变成 ``12.339999999``，SQLAlchemy
还会为此打警告。持仓成本是用户录入的精确值，不能有这种误差。

做法：存规范化的十进制字符串，读回 ``Decimal``。迁移 PostgreSQL 时这一列可以
原样保留（TEXT），也可以改成 ``NUMERIC(18, 4)``，业务代码不受影响。
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import String
from sqlalchemy.types import DateTime, TypeDecorator


class DecimalString(TypeDecorator):
    """``Decimal`` ⇄ 十进制字符串。拒绝 float，避免精度在写入前就已丢失。"""

    impl = String(40)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, float):
            raise TypeError("金额字段不接受 float，请传 Decimal 或字符串，避免二进制浮点误差。")
        try:
            d = Decimal(value) if not isinstance(value, Decimal) else value
        except InvalidOperation as e:
            raise ValueError(f"不是有效的数字: {value!r}") from e
        if not d.is_finite():
            raise ValueError(f"金额必须是有限数值: {value!r}")
        # 'f' 格式避免 1E+2 这种科学计数法写进数据库
        return format(d, "f")

    def process_result_value(self, value, dialect):
        return None if value is None else Decimal(value)


class UTCDateTime(TypeDecorator):
    """一律存 UTC。SQLite 不保存时区，这里写入时转 UTC、读出时补回 UTC 时区。"""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("时间必须带时区，请用 family_app.database.types.utcnow()。")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        return None if value is None else value.replace(tzinfo=timezone.utc)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
