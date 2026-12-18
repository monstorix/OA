"""口令哈希兼容层：旧 bcrypt($2a$) 与遗留无盐 MD5。

新口令统一由 Django 默认 `PBKDF2PasswordHasher` 生成；本模块只负责把历史
口令格式接入 Django 校验流程：

- ``bcrypt_2a$`` + 原始 ``$2a$...`` 串（旧 G3Crypto 产物）；
- ``legacy_md5$`` + 32 位十六进制串（旧站无盐 MD5，大小写不敏感）。

旧算法不是首选算法，Django 在登录校验成功后会把口令惰性升级为 PBKDF2。
"""

from __future__ import annotations

import hashlib

from django.contrib.auth.hashers import BasePasswordHasher
from django.utils.crypto import constant_time_compare


class BCrypt2aPasswordHasher(BasePasswordHasher):
    """兼容旧 bcrypt ``$2a$`` 串；编码形式为 ``bcrypt_2a$<raw>``。"""

    algorithm = "bcrypt_2a"
    library = ("bcrypt", "bcrypt")
    rounds = 10

    def encode(self, password, salt):
        bcrypt = self._load_library()
        data = bcrypt.hashpw(password.encode("utf-8"), salt.encode("ascii")).decode("ascii")
        # 旧站按 $2a$ 判定，bcrypt 库默认可能输出 $2b$，保持同算法前缀。
        if data.startswith("$2b$"):
            data = "$2a$" + data[4:]
        return "%s$%s" % (self.algorithm, data)

    def verify(self, password, encoded):
        prefix = self.algorithm + "$"
        if not encoded.startswith(prefix):
            return False
        raw = encoded[len(prefix):]
        bcrypt = self._load_library()
        try:
            return bcrypt.checkpw(password.encode("utf-8"), raw.encode("ascii"))
        except ValueError:
            return False

    def safe_summary(self, encoded):
        raw = encoded[len(self.algorithm) + 1:]
        return {
            "algorithm": self.algorithm,
            "salt": raw[:29],
            "checksum": raw[29:],
        }

    def must_update(self, encoded):
        return False

    def harden_runtime(self, password, encoded):
        return None


class LegacyMD5PasswordHasher(BasePasswordHasher):
    """兼容旧站无盐大写 MD5 口令；编码形式为 ``legacy_md5$<hex>``。"""

    algorithm = "legacy_md5"

    def encode(self, password, salt):
        digest = hashlib.md5(password.encode("utf-8")).hexdigest().upper()
        return "%s$%s" % (self.algorithm, digest)

    def verify(self, password, encoded):
        prefix = self.algorithm + "$"
        if not encoded.startswith(prefix):
            return False
        expected = encoded[len(prefix):].upper()
        actual = hashlib.md5(password.encode("utf-8")).hexdigest().upper()
        return constant_time_compare(actual, expected)

    def safe_summary(self, encoded):
        raw = encoded[len(self.algorithm) + 1:]
        return {"algorithm": self.algorithm, "checksum": raw[:8] + "…"}

    def must_update(self, encoded):
        return True

    def harden_runtime(self, password, encoded):
        return None
