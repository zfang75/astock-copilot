"""密码哈希与密码规则。

算法：Argon2id（OWASP 密码存储首选），用 ``argon2-cffi`` 的 ``PasswordHasher``。
它生成的编码串自带算法、参数和随机盐，例如
``$argon2id$v=19$m=65536,t=3,p=4$<盐>$<哈希>``，数据库只存这一串，永远不存明文。

默认参数是库自带的 RFC 9106 低内存档（64 MiB、3 轮、4 并行），高于 OWASP 的
最低建议（19 MiB、2 轮）。测试可以传入更轻的 hasher 以加快速度，生产代码不要改。

密码规则参考 NIST SP 800-63B：只限长度、拦常见弱密码，不强制「必须含大写和符号」
——那类规则对家里长辈很不友好，也没有让密码更安全。
"""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_PASSWORD_LENGTH = 8
# 上限防止超长输入拖慢哈希（拒绝服务）
MAX_PASSWORD_LENGTH = 128

# 常见弱密码（含国内常见的数字组合）。只是兜底，不是完整字典。
_COMMON_PASSWORDS = frozenset(
    {
        "12345678", "123456789", "1234567890", "87654321", "11111111", "00000000",
        "88888888", "66666666", "99999999", "12341234", "11223344", "123123123",
        "password", "password1", "passw0rd", "qwertyui", "qwerty123", "abc12345",
        "abcd1234", "a1234567", "1qaz2wsx", "iloveyou", "woaini1314", "5201314520",
        "admin123", "admin1234", "letmein1", "welcome1", "zhang123", "wang1234",
    }
)


class WeakPassword(ValueError):
    """密码不符合规则。消息可直接展示给用户。"""


def default_hasher() -> PasswordHasher:
    return PasswordHasher()


def check_password_policy(password: str, *, username: str = "") -> None:
    if not isinstance(password, str):
        raise WeakPassword("密码格式不正确。")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise WeakPassword(f"密码至少需要 {MIN_PASSWORD_LENGTH} 个字符。")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise WeakPassword(f"密码不能超过 {MAX_PASSWORD_LENGTH} 个字符。")
    if not password.strip():
        raise WeakPassword("密码不能全是空格。")
    lowered = password.lower()
    if lowered in _COMMON_PASSWORDS or len(set(password)) == 1:
        raise WeakPassword("这个密码太常见，很容易被猜到，请换一个。")
    if username and lowered == username.lower():
        raise WeakPassword("密码不能和用户名相同。")


def hash_password(password: str, hasher: PasswordHasher | None = None) -> str:
    return (hasher or default_hasher()).hash(password)


def verify_password(stored_hash: str, password: str, hasher: PasswordHasher | None = None) -> bool:
    """校验密码。任何异常（哈希损坏、格式不对）都按「不匹配」处理，不向上抛。"""
    if not stored_hash or not isinstance(password, str) or len(password) > MAX_PASSWORD_LENGTH:
        return False
    try:
        return (hasher or default_hasher()).verify(stored_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(stored_hash: str, hasher: PasswordHasher | None = None) -> bool:
    """参数升级后，旧哈希在用户下次登录成功时自动重算。"""
    try:
        return (hasher or default_hasher()).check_needs_rehash(stored_hash)
    except InvalidHashError:
        return True
