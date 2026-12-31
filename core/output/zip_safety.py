"""ZIP/OOXML/ODF 上传的压缩包安全上限。

拒绝压缩炸弹、异常多的条目以及缺少已知入口的 ZIP；调用方负责把
``ZipSafetyError`` 转成业务错误。
"""

from __future__ import annotations

import io
import zipfile

MAX_ZIP_UNCOMPRESSED = 60 * 1024 * 1024
MAX_ZIP_RATIO = 120
MAX_ZIP_ENTRIES = 5000


class ZipSafetyError(ValueError):
    """压缩包结构异常或超过安全上限。"""


def check_zip_safety(
    data: bytes | None,
    *,
    max_uncompressed: int = MAX_ZIP_UNCOMPRESSED,
    max_ratio: float = MAX_ZIP_RATIO,
    max_entries: int = MAX_ZIP_ENTRIES,
    required: tuple[str, ...] = (),
) -> None:
    """校验 ZIP 结构、条目数、总解压体积与压缩比。"""
    if not data:
        raise ZipSafetyError("文件为空")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > max_entries:
                raise ZipSafetyError("ZIP 条目数量异常")
            names = {info.filename for info in infos}
            for name in required:
                if name not in names:
                    raise ZipSafetyError("ZIP 缺少必要文件：%s" % name)
            total = sum(max(0, info.file_size) for info in infos)
            compressed = max(1, sum(max(0, info.compress_size) for info in infos))
            if total > max_uncompressed:
                raise ZipSafetyError("ZIP 解压体积超过上限")
            if total / compressed > max_ratio:
                raise ZipSafetyError("ZIP 压缩比异常")
    except ZipSafetyError:
        raise
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        raise ZipSafetyError("文件不是有效的 ZIP 文档") from exc
