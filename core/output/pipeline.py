"""输出流水线：把业务域的 Source 交给对应渲染器，业务视图不直接调用填充细节。"""

from __future__ import annotations

from core.output.contracts import merged_header
from core.output.docx import fill_docx
from core.output.sources import Source
from core.output.xlsx import fill_xlsx_docform, fill_xlsx_table


def render_docx(source: Source, template_data: bytes,
                reserve_policy: str = "keep",
                typography: str = "standard") -> bytes:
    return fill_docx(
        template_data, merged_header(source.header), source.items, reserve_policy,
        source.body, typography)


def render_xlsx_table(source: Source, path,
                       reserve_policy: str = "keep") -> bytes:
    return fill_xlsx_table(path, merged_header(source.header), source.items, reserve_policy)


def render_xlsx_docform(source: Source, path,
                        reserve_policy: str = "keep") -> bytes:
    return fill_xlsx_docform(path, merged_header(source.header), source.items, reserve_policy)
