"""输出归档：把多份产出打包成 ZIP。

放进公共输出域后，具体单据（串联单等）只负责生成条目内容，不再各自实现打包。
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass


@dataclass(frozen=True)
class ArchiveEntry:
    name: str
    data: bytes


def zip_entries(entries: list[ArchiveEntry]) -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for entry in entries:
            archive.writestr(entry.name, entry.data)
    return stream.getvalue()
