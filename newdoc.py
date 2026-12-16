# -*- coding: utf-8 -*-
"""新建空白文档：返回可直接写入保险库的初始字节。

Office 格式使用随项目分发的空白模板（templates/），避免在运行时依赖
python-docx / python-pptx / openpyxl。纯文本和 Markdown 从空内容开始。
"""

import os

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
CREATABLE_EXTENSIONS = (".docx", ".xlsx", ".pptx", ".txt", ".md", ".markdown")
OFFICE_TEMPLATES = {
    ".docx": "blank.docx",
    ".xlsx": "blank.xlsx",
    ".pptx": "blank.pptx",
}
MAX_TEMPLATE_BYTES = 2 * 1024 * 1024


def is_creatable_extension(ext):
    return (ext or "").lower() in CREATABLE_EXTENSIONS


def new_document_bytes(ext):
    """返回指定扩展名的空白文档内容；不支持的类型抛出 ValueError。"""
    ext = (ext or "").lower()
    if ext not in CREATABLE_EXTENSIONS:
        raise ValueError("不支持新建该类型的文档：%s" % (ext or "无扩展名"))
    template = OFFICE_TEMPLATES.get(ext)
    if not template:
        return b""
    path = os.path.join(TEMPLATE_DIR, template)
    try:
        size = os.path.getsize(path)
    except OSError:
        raise ValueError("缺少新建文档模板：%s" % template)
    if size > MAX_TEMPLATE_BYTES:
        raise ValueError("新建文档模板过大：%s" % template)
    with open(path, "rb") as handle:
        return handle.read()
