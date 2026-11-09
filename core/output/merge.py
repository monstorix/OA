"""把多份已渲染的 DOCX 合并为一篇连续文档。

模板填充仍由 ``core.output.docx`` 负责；本模块只拼接渲染结果，供串联单、
稿件批量导出复用。合并保持每份文档从新页开始，正文/表格按原样追加。

限制：不使用外部合并库，不复制图片关系、页眉页脚与多节页面设置；
当前系统生成的文档以文字/表格为主，且同一批导出使用同一套模板，
这些差异不影响正文。若后续模板大量使用图片，再引入专用合并库。
"""

from __future__ import annotations

import copy
import io

from docx import Document
from docx.oxml.ns import qn


def merge_docx(datas: list[bytes], page_break: bool = True) -> bytes:
    """按顺序合并 DOCX 字节；每份文档另起一页。单份时原样返回。"""
    if not datas:
        raise ValueError("没有可合并的文档")
    if len(datas) == 1:
        return datas[0]

    base = Document(io.BytesIO(datas[0]))
    for data in datas[1:]:
        if page_break:
            base.add_page_break()
        source = Document(io.BytesIO(data))
        body = base.element.body
        section = getattr(body, "sectPr", None)
        for child in list(source.element.body.iterchildren()):
            if child.tag == qn("w:sectPr"):
                continue
            node = copy.deepcopy(child)
            if section is not None:
                section.addprevious(node)
            else:
                body.append(node)

    stream = io.BytesIO()
    base.save(stream)
    return stream.getvalue()
