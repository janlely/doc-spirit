# -*- coding: utf-8 -*-
"""txt / docx / xlsx / pptx / Markdown 页面内预览：仅用标准库生成安全 HTML。

txt 保留空白并整体转义；
docx 提取正文段落、粗斜体、换行、简单表格和标题层级，图片标记为占位；
xlsx 读取共享字符串、工作表、基础数字/日期格式并渲染为表格；
pptx 读取幻灯片、文本、表格和常见位图，并按页渲染为 HTML 卡片；
Markdown 使用标准库实现的常用语法子集渲染，并提供轻量 LaTeX 数学公式。
所有文本均经过 HTML 转义，不执行文档中的任何内容。
"""

import base64
import datetime
import io
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from html import escape

from mathrender import render_math

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
MAX_DOCUMENT_XML = 30 * 1024 * 1024
MAX_PARAGRAPHS = 5000
MAX_XLSX_SHEET_XML = 30 * 1024 * 1024
MAX_XLSX_ROWS = 200
MAX_XLSX_COLS = 50
MAX_XLSX_SHEETS = 8
MAX_PPTX_XML = 30 * 1024 * 1024
MAX_PPTX_SLIDES = 60
MAX_PPTX_SHAPES = 400
MAX_PPTX_PARAGRAPHS = 600
MAX_PPTX_TABLE_ROWS = 50
MAX_PPTX_TABLE_COLS = 20
MAX_PPTX_IMAGES = 24
MAX_PPTX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_PPTX_IMAGE_TOTAL = 12 * 1024 * 1024
HEADING_RE = re.compile(r"^[一二三四五六七八九十百]+、")
SUBHEADING_RE = re.compile(r"^[（(][一二三四五六七八九十]+[）)]")
BUILTIN_DATE_FORMATS = {
    14: "date", 15: "date", 16: "date", 17: "date", 22: "datetime",
    27: "date", 28: "date", 29: "date", 30: "date", 31: "date",
    32: "date", 33: "date", 34: "date", 35: "date", 36: "date",
    50: "date", 51: "date", 52: "date", 53: "date", 54: "date",
    55: "date", 56: "date", 57: "date", 58: "date",
}
BUILTIN_TIME_FORMATS = {
    18: "time", 19: "time", 20: "time", 21: "time",
    45: "time", 46: "time", 47: "time",
}


class PreviewError(Exception):
    pass


def render_docx(data):
    """把 docx 字节流渲染为 HTML 片段。"""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > MAX_DOCUMENT_XML:
                raise PreviewError("文档体积过大，暂不支持页面内预览")
            document_xml = archive.read("word/document.xml")
            styles_xml = _read_optional(archive, "word/styles.xml")
    except (zipfile.BadZipFile, KeyError, OSError):
        raise PreviewError("不是有效的 docx 文件")

    try:
        root = ET.fromstring(document_xml)
    except ET.ParseError:
        raise PreviewError("docx 内容解析失败")
    body = root.find(W + "body")
    if body is None:
        raise PreviewError("docx 内容为空")

    styles = _style_names(styles_xml)
    parts = []
    count = 0
    has_content = False
    for child in body:
        if child.tag == W + "p":
            count += 1
            if count > MAX_PARAGRAPHS:
                parts.append('<p class="docx-note">（内容过长，预览已截断）</p>')
                break
            html = _paragraph(child, styles, allow_title=not has_content)
            if html:
                has_content = True
                parts.append(html)
        elif child.tag == W + "tbl":
            parts.append(_table(child, styles))

    html = "".join(parts)
    return html or '<p class="docx-note">（空文档）</p>'


def _read_optional(archive, name):
    try:
        return archive.read(name)
    except KeyError:
        return None


def _style_names(blob):
    if not blob:
        return {}
    try:
        root = ET.fromstring(blob)
    except ET.ParseError:
        return {}
    names = {}
    for style in root.iter(W + "style"):
        style_id = style.get(W + "styleId")
        name = style.find(W + "name")
        if style_id and name is not None:
            names[style_id] = name.get(W + "val") or ""
    return names


def _paragraph(paragraph, styles, allow_title=False):
    plain = _plain_text(paragraph).strip()
    if not plain:
        return ""

    tag = _heading_tag(paragraph, styles)
    if tag == "p":
        if allow_title and len(plain) <= 80 and not HEADING_RE.match(plain) and not SUBHEADING_RE.match(plain):
            tag = "h1"
        elif HEADING_RE.match(plain):
            tag = "h2"
        elif SUBHEADING_RE.match(plain):
            tag = "h3"

    prefix = ""
    if tag == "p" and paragraph.find(W + "pPr/" + W + "numPr") is not None:
        prefix = "• "

    return "<%s>%s%s</%s>" % (tag, prefix, _runs_html(paragraph), tag)


def _heading_tag(paragraph, styles):
    style = paragraph.find(W + "pPr/" + W + "pStyle")
    if style is not None:
        name = styles.get(style.get(W + "val"), "").lower()
        level = _heading_level(name)
        if level:
            return {1: "h2", 2: "h3", 3: "h4"}[level]
        if name in ("title", "标题"):
            return "h2"

    outline = paragraph.find(W + "pPr/" + W + "outlineLvl")
    if outline is not None:
        try:
            level = int(outline.get(W + "val")) + 1
        except (TypeError, ValueError):
            level = 0
        if level in (1, 2, 3):
            return {1: "h2", 2: "h3", 3: "h4"}[level]
    return "p"


def _heading_level(name):
    for token, level in (
        ("heading 1", 1),
        ("heading 2", 2),
        ("heading 3", 3),
        ("标题 1", 1),
        ("标题 2", 2),
        ("标题 3", 3),
    ):
        if token in name:
            return level
    return 1 if name == "title" else 0


def _plain_text(paragraph):
    pieces = []
    for node in paragraph.iter():
        if node.tag == W + "t":
            pieces.append(node.text or "")
        elif node.tag == W + "tab":
            pieces.append("\t")
        elif node.tag == W + "br":
            pieces.append("\n")
    return "".join(pieces)


def _runs_html(paragraph):
    output = []
    for run in paragraph.iter(W + "r"):
        chunks = []
        for node in run:
            if node.tag == W + "t":
                chunks.append(escape(node.text or ""))
            elif node.tag == W + "tab":
                chunks.append("&#9;")
            elif node.tag == W + "br":
                chunks.append("<br>")
            elif node.tag == W + "drawing":
                chunks.append('<span class="docx-image">[图片]</span>')
        if not chunks:
            continue
        inner = "".join(chunks)
        props = run.find(W + "rPr")
        if _flag(props, "b"):
            inner = "<strong>%s</strong>" % inner
        if _flag(props, "i"):
            inner = "<em>%s</em>" % inner
        output.append(inner)
    return "".join(output)


def _flag(parent, tag):
    if parent is None:
        return False
    node = parent.find(W + tag)
    if node is None:
        return False
    return node.get(W + "val") not in ("0", "false", "off")


def _table(table, styles):
    rows = []
    for row in table.findall(W + "tr"):
        cells = []
        for cell in row.findall(W + "tc"):
            content = "".join(_paragraph(p, styles) for p in cell.findall(W + "p"))
            cells.append("<td>%s</td>" % (content or "<p></p>"))
        rows.append("<tr>%s</tr>" % "".join(cells))
    return '<div class="docx-table-wrap"><table>%s</table></div>' % "".join(rows)


# ---------------------------------------------------------------- xlsx 预览


def render_xlsx(data):
    """把 xlsx 字节流渲染为按工作表拆分的 HTML 表格。"""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            workbook = _read_xlsx_part(archive, "xl/workbook.xml", required=True)
            relationships = _xlsx_relationships(archive)
            shared = _xlsx_shared_strings(archive)
            styles = _xlsx_styles(archive)
            sheet_entries = _xlsx_sheet_entries(archive, workbook, relationships, shared, styles)
    except PreviewError:
        raise
    except (zipfile.BadZipFile, KeyError, OSError):
        raise PreviewError("不是有效的 xlsx 文件")
    except ET.ParseError:
        raise PreviewError("xlsx 内容解析失败")
    if not sheet_entries["sheets"]:
        raise PreviewError("xlsx 中没有可预览的工作表")
    return sheet_entries


def _read_xlsx_part(archive, name, required=False):
    try:
        info = archive.getinfo(name)
    except KeyError:
        if required:
            raise
        return None
    if info.file_size > MAX_XLSX_SHEET_XML:
        raise PreviewError("文件体积过大，暂不支持页面内预览")
    return archive.read(name)


def _xlsx_relationships(archive):
    blob = _read_xlsx_part(archive, "xl/_rels/workbook.xml.rels")
    if blob is None:
        return {}
    root = ET.fromstring(blob)
    result = {}
    for rel in root.findall(PKG_REL + "Relationship"):
        rel_id = rel.get("Id")
        target = rel.get("Target") or ""
        if not rel_id or not target:
            continue
        target = target.replace("\\", "/")
        if target.startswith("/"):
            target = target.lstrip("/")
        else:
            target = posixpath.normpath(posixpath.join("xl", target))
        result[rel_id] = target
    return result


def _xlsx_shared_strings(archive):
    blob = _read_xlsx_part(archive, "xl/sharedStrings.xml")
    if blob is None:
        return []
    root = ET.fromstring(blob)
    result = []
    for item in root.findall(S + "si"):
        result.append("".join(node.text or "" for node in item.iter(S + "t")))
    return result


def _xlsx_styles(archive):
    blob = _read_xlsx_part(archive, "xl/styles.xml")
    if blob is None:
        return []
    root = ET.fromstring(blob)
    custom = {}
    num_fmts = root.find(S + "numFmts")
    if num_fmts is not None:
        for fmt in num_fmts.findall(S + "numFmt"):
            try:
                fmt_id = int(fmt.get("numFmtId") or 0)
            except ValueError:
                continue
            custom[fmt_id] = fmt.get("formatCode") or ""
    result = []
    cell_xfs = root.find(S + "cellXfs")
    if cell_xfs is not None:
        for xf in cell_xfs.findall(S + "xf"):
            try:
                fmt_id = int(xf.get("numFmtId") or 0)
            except ValueError:
                fmt_id = 0
            result.append(_xlsx_date_kind(fmt_id, custom.get(fmt_id)))
    return result


def _xlsx_date_kind(fmt_id, custom_format):
    if custom_format:
        code = custom_format.lower()
        code = re.sub(r'"[^"]*"', "", code)
        code = re.sub(r"\\.", "", code)
        code = re.sub(r"\[[^\]]*\]", "", code)
        has_date = bool(re.search(r"[yd]", code))
        has_time = bool(re.search(r"[hs]", code))
        if has_date and has_time:
            return "datetime"
        if has_date:
            return "date"
        if has_time:
            return "time"
    if fmt_id in BUILTIN_DATE_FORMATS:
        return BUILTIN_DATE_FORMATS[fmt_id]
    if fmt_id in BUILTIN_TIME_FORMATS:
        return BUILTIN_TIME_FORMATS[fmt_id]
    return None


def _xlsx_sheet_entries(archive, workbook, relationships, shared, styles):
    root = ET.fromstring(workbook)
    sheets = root.find(S + "sheets")
    if sheets is None:
        return {"sheets": [], "truncated_sheets": 0}
    sheet_nodes = sheets.findall(S + "sheet")
    visible = [sheet for sheet in sheet_nodes if (sheet.get("state") or "").lower() != "hidden"]
    if not visible:
        visible = sheet_nodes
    result = []
    for index, sheet in enumerate(visible[:MAX_XLSX_SHEETS]):
        name = sheet.get("name") or ("Sheet%d" % (index + 1))
        rel_id = sheet.get(R + "id")
        target = relationships.get(rel_id)
        if not target or target not in archive.namelist():
            continue
        info = archive.getinfo(target)
        if info.file_size > MAX_XLSX_SHEET_XML:
            result.append({
                "name": name,
                "html": '<div class="xlsx-note">工作表内容过大，暂不支持预览。</div>',
                "truncated": True,
            })
            continue
        sheet_root = ET.fromstring(archive.read(target))
        html, truncated = _render_xlsx_sheet(sheet_root, shared, styles)
        result.append({"name": name, "html": html, "truncated": truncated})
    return {
        "sheets": result,
        "truncated_sheets": max(0, len(visible) - MAX_XLSX_SHEETS),
    }


def _render_xlsx_sheet(root, shared, styles):
    sheet_data = root.find(S + "sheetData")
    if sheet_data is None:
        return '<div class="xlsx-note">（空工作表）</div>', False
    rows = []
    max_col = -1
    truncated = False
    for row in sheet_data.findall(S + "row"):
        if len(rows) >= MAX_XLSX_ROWS:
            truncated = True
            break
        row_number = row.get("r") or str(len(rows) + 1)
        cells = {}
        sequence = 0
        for cell in row.findall(S + "c"):
            ref = cell.get("r") or ""
            index = _xlsx_col_index(ref)
            if index is None:
                index = sequence
            sequence = index + 1
            if index >= MAX_XLSX_COLS:
                truncated = True
                continue
            text = _xlsx_cell_text(cell, shared, styles)
            if text:
                cells[index] = text
            max_col = max(max_col, index)
        rows.append((row_number, cells))
    if not rows:
        return '<div class="xlsx-note">（空工作表）</div>', False
    width = max(1, min(max_col + 1, MAX_XLSX_COLS))
    parts = ['<div class="xlsx-table-wrap"><table class="xlsx-table"><thead><tr>'
             '<th class="xlsx-corner"></th>']
    for column in range(width):
        parts.append("<th>%s</th>" % _xlsx_col_name(column))
    parts.append("</tr></thead><tbody>")
    for row_number, cells in rows:
        parts.append('<tr><th class="xlsx-rownum">%s</th>' % escape(str(row_number)))
        for column in range(width):
            parts.append("<td>%s</td>" % escape(cells.get(column, "")))
        parts.append("</tr>")
    parts.append("</tbody></table></div>")
    if truncated:
        parts.append(
            '<div class="xlsx-note">内容过长，仅显示前 %d 行、前 %d 列。</div>'
            % (MAX_XLSX_ROWS, MAX_XLSX_COLS)
        )
    return "".join(parts), truncated


def _xlsx_cell_text(cell, shared, styles):
    cell_type = cell.get("t") or "n"
    if cell_type == "inlineStr":
        value = cell.find(S + "is")
        return "".join(node.text or "" for node in value.iter(S + "t")) if value is not None else ""
    value_node = cell.find(S + "v")
    raw = value_node.text if value_node is not None and value_node.text is not None else ""
    if cell_type == "s":
        try:
            return shared[int(raw)]
        except (ValueError, IndexError):
            return ""
    if cell_type == "b":
        return "TRUE" if raw == "1" else "FALSE"
    if cell_type in ("str", "e", "d"):
        return raw
    if not raw:
        return ""
    try:
        number = float(raw)
    except ValueError:
        return raw
    try:
        style_index = int(cell.get("s") or 0)
        date_kind = styles[style_index] if 0 <= style_index < len(styles) else None
    except ValueError:
        date_kind = None
    if date_kind:
        return _format_excel_date(number, date_kind)
    if re.match(r"^[+-]?\d+$", raw.strip()):
        return raw.strip().lstrip("+")
    return format(number, ".12g")


def _xlsx_col_index(ref):
    letters = ""
    for char in ref or "":
        if char.isalpha():
            letters += char.upper()
        else:
            break
    if not letters:
        return None
    index = 0
    for char in letters:
        index = index * 26 + (ord(char) - 64)
    return index - 1


def _xlsx_col_name(index):
    name = ""
    value = index + 1
    while value:
        value, remainder = divmod(value - 1, 26)
        name = chr(65 + remainder) + name
    return name


def _format_excel_date(value, kind):
    if value < 0 or value > 2958466:
        return format(value, ".12g")
    base = datetime.datetime(1899, 12, 30)
    days = int(value)
    fraction = max(0.0, value - days)
    seconds = int(round(fraction * 86400))
    if kind == "time" or (0 <= value < 1 and kind != "date"):
        seconds %= 86400
        return "%02d:%02d:%02d" % (seconds // 3600, (seconds % 3600) // 60, seconds % 60)
    stamp = base + datetime.timedelta(days=days, seconds=seconds)
    if kind == "date":
        return stamp.strftime("%Y-%m-%d")
    return stamp.strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- pptx 预览


def render_pptx(data):
    """把 pptx / pptm 字节流渲染为按幻灯片拆分的 HTML。"""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            presentation = _read_pptx_part(archive, "ppt/presentation.xml", required=True)
            relationships = _pptx_relationships(
                archive, "ppt/_rels/presentation.xml.rels", "ppt"
            )
            html = _pptx_slides_html(archive, presentation, relationships)
    except PreviewError:
        raise
    except (zipfile.BadZipFile, KeyError, OSError):
        raise PreviewError("不是有效的 pptx 文件")
    except ET.ParseError:
        raise PreviewError("pptx 内容解析失败")
    return html


def render_wps_document(data):
    """兼容尝试：部分 .wps 实际是 OOXML 包；原生 WPS 二进制格式无法用标准库解析。"""
    return _render_wps_best_effort(data, render_docx, "文档")


def render_wps_spreadsheet(data):
    return _render_wps_best_effort(data, render_xlsx, "表格")


def render_wps_presentation(data):
    return _render_wps_best_effort(data, render_pptx, "演示文稿")


def _render_wps_best_effort(data, renderer, label):
    if not data.startswith(b"PK\x03\x04"):
        raise PreviewError(
            "该 WPS %s为原生二进制格式，暂不支持页面内预览，请使用系统程序打开" % label
        )
    try:
        return renderer(data)
    except PreviewError:
        raise PreviewError(
            "该 WPS %s不是可解析的 OOXML 格式，暂不支持页面内预览，请使用系统程序打开" % label
        )


def _read_pptx_part(archive, name, required=False):
    try:
        info = archive.getinfo(name)
    except KeyError:
        if required:
            raise
        return None
    if info.file_size > MAX_PPTX_XML:
        raise PreviewError("文件体积过大，暂不支持页面内预览")
    return archive.read(name)


def _pptx_relationships(archive, path, base):
    blob = _read_pptx_part(archive, path)
    if blob is None:
        return {}
    root = ET.fromstring(blob)
    result = {}
    for rel in root.findall(PKG_REL + "Relationship"):
        rel_id = rel.get("Id")
        target = rel.get("Target") or ""
        if not rel_id or not target:
            continue
        target = target.replace("\\", "/")
        if target.startswith("/"):
            target = target.lstrip("/")
        else:
            target = posixpath.normpath(posixpath.join(base, target))
        result[rel_id] = target
    return result


def _pptx_rels_path(path):
    head, tail = posixpath.split(path)
    return posixpath.join(head, "_rels", tail + ".rels")


def _pptx_slides_html(archive, presentation, relationships):
    root = ET.fromstring(presentation)
    sld_id_list = root.find(P + "sldIdLst")
    slide_ids = sld_id_list.findall(P + "sldId") if sld_id_list is not None else []
    if not slide_ids:
        raise PreviewError("pptx 中没有可预览的幻灯片")
    image_state = {"count": 0, "bytes": 0}
    parts = []
    for index, slide_id in enumerate(slide_ids[:MAX_PPTX_SLIDES]):
        rel_id = slide_id.get(R + "id")
        target = relationships.get(rel_id) if rel_id else None
        if not target:
            target = "ppt/slides/slide%d.xml" % (index + 1)
        try:
            slide_xml = _read_pptx_part(archive, target)
        except PreviewError:
            slide_xml = None
        if slide_xml is None:
            parts.append(_pptx_slide_shell(index + 1, '<div class="pptx-note">幻灯片内容缺失。</div>'))
            continue
        slide_root = ET.fromstring(slide_xml)
        parts.append(_pptx_slide_html(archive, target, slide_root, index + 1, image_state))
    if len(slide_ids) > MAX_PPTX_SLIDES:
        parts.append(
            '<div class="pptx-note">另有 %d 页未显示，预览最多显示 %d 页。</div>'
            % (len(slide_ids) - MAX_PPTX_SLIDES, MAX_PPTX_SLIDES)
        )
    return "".join(parts)


def _pptx_slide_shell(number, content):
    return (
        '<section class="pptx-slide">'
        '<div class="pptx-slide-head"><span>第 %d 页</span></div>'
        '<div class="pptx-canvas">%s</div></section>' % (number, content)
    )


def _pptx_slide_html(archive, slide_path, root, number, image_state):
    c_sld = root.find(P + "cSld")
    sp_tree = c_sld.find(P + "spTree") if c_sld is not None else None
    if sp_tree is None:
        return _pptx_slide_shell(number, '<div class="pptx-note">（空白幻灯片）</div>')
    rels = _pptx_relationships(
        archive, _pptx_rels_path(slide_path), posixpath.dirname(slide_path)
    )
    state = {"shapes": 0, "paragraphs": 0, "truncated": False}
    title_parts = []
    body_parts = []
    _pptx_collect_shapes(sp_tree, archive, rels, image_state, state, title_parts, body_parts)
    content = []
    if title_parts:
        content.append('<div class="pptx-title">%s</div>' % "".join(title_parts))
    content.extend(body_parts)
    if state["truncated"]:
        content.append('<div class="pptx-note">内容过长，预览已截断。</div>')
    if not content:
        content.append('<div class="pptx-note">（空白幻灯片）</div>')
    return _pptx_slide_shell(number, "".join(content))


def _pptx_collect_shapes(parent, archive, rels, image_state, state, title_parts, body_parts):
    for child in parent:
        if state["shapes"] >= MAX_PPTX_SHAPES:
            state["truncated"] = True
            return
        if child.tag == P + "grpSp":
            _pptx_collect_shapes(
                child, archive, rels, image_state, state, title_parts, body_parts
            )
        elif child.tag == P + "sp":
            state["shapes"] += 1
            html = _pptx_text_shape(child, image_state, state)
            if html:
                if _pptx_is_title_shape(child):
                    title_parts.append(html)
                else:
                    body_parts.append(html)
        elif child.tag == P + "pic":
            state["shapes"] += 1
            body_parts.append(_pptx_picture(child, archive, rels, image_state))
        elif child.tag == P + "graphicFrame":
            state["shapes"] += 1
            html = _pptx_graphic_frame(child, image_state, state)
            if html:
                body_parts.append(html)


def _pptx_is_title_shape(shape):
    placeholder = shape.find(P + "nvSpPr/" + P + "nvPr/" + P + "ph")
    if placeholder is None:
        return False
    return (placeholder.get("type") or "") in ("title", "ctrTitle")


def _pptx_text_shape(shape, image_state, state):
    text_body = shape.find(P + "txBody")
    if text_body is None:
        return ""
    return _pptx_text_body(text_body, image_state, state, title=_pptx_is_title_shape(shape))


def _pptx_text_body(text_body, image_state, state, title=False, compact=False):
    paragraphs = text_body.findall(A + "p")
    if not paragraphs:
        return ""
    html = []
    for paragraph in paragraphs:
        if state is not None:
            if state["paragraphs"] >= MAX_PPTX_PARAGRAPHS:
                state["truncated"] = True
                break
            state["paragraphs"] += 1
        rendered = _pptx_paragraph(paragraph, title=title, compact=compact)
        if rendered:
            html.append(rendered)
    if not html:
        return ""
    if title:
        return "".join(html)
    return '<div class="pptx-text">%s</div>' % "".join(html)


def _pptx_paragraph(paragraph, title=False, compact=False):
    props = paragraph.find(A + "pPr")
    level = 0
    align = ""
    bullet = ""
    if props is not None:
        try:
            level = int(props.get("lvl") or 0)
        except ValueError:
            level = 0
        level = max(0, min(level, 8))
        align = {"l": "left", "ctr": "center", "r": "right", "just": "justify"}.get(
            props.get("algn") or "", ""
        )
        if props.find(A + "buNone") is None:
            char = props.find(A + "buChar")
            if char is not None:
                bullet = char.get("char") or "•"
            elif props.find(A + "buAutoNum") is not None:
                bullet = "•"
    runs = []
    for node in paragraph:
        if node.tag == A + "r":
            runs.append(_pptx_run(node))
        elif node.tag == A + "fld":
            runs.append(_pptx_run(node, field=True))
        elif node.tag == A + "br":
            runs.append("<br>")
    inner = "".join(runs)
    if not inner:
        return ""
    styles = []
    if align:
        styles.append("text-align:" + align)
    if level:
        styles.append("padding-left:%dpx" % (level * 18))
    if styles:
        style_attr = ' style="%s"' % ";".join(styles)
    else:
        style_attr = ""
    if bullet:
        bullet_html = '<span class="pptx-bullet">%s</span>' % escape(bullet)
    else:
        bullet_html = ""
    cls = "pptx-para" + (" pptx-title-line" if title else "")
    if compact:
        cls += " pptx-compact"
    return '<p class="%s"%s>%s%s</p>' % (cls, style_attr, bullet_html, inner)


def _pptx_run(node, field=False):
    text = "".join(
        child.text or "" for child in node.findall(A + "t")
    )
    if not text:
        return ""
    inner = escape(text)
    props = node.find(A + "rPr")
    if props is not None:
        if _pptx_bool_attr(props, "b"):
            inner = "<strong>%s</strong>" % inner
        if _pptx_bool_attr(props, "i"):
            inner = "<em>%s</em>" % inner
        if props.get("u") and props.get("u") not in ("none", "0", "false"):
            inner = "<u>%s</u>" % inner
        if props.get("strike") and props.get("strike") not in ("noStrike", "0", "false"):
            inner = "<s>%s</s>" % inner
        baseline = props.get("baseline")
        if baseline:
            try:
                offset = int(baseline)
            except ValueError:
                offset = 0
            if offset > 0:
                inner = "<sup>%s</sup>" % inner
            elif offset < 0:
                inner = "<sub>%s</sub>" % inner
        size = props.get("sz")
        if size:
            try:
                points = int(size) / 100.0
                pixels = max(9, min(36, int(round(points * 1.25))))
                inner = '<span style="font-size:%dpx">%s</span>' % (pixels, inner)
            except (TypeError, ValueError):
                pass
    return inner


def _pptx_bool_attr(parent, name):
    value = parent.get(name)
    return value not in (None, "", "0", "false", "off")


def _pptx_picture(shape, archive, rels, image_state):
    description = ""
    props = shape.find(P + "nvPicPr/" + P + "cNvPr")
    if props is not None:
        description = props.get("descr") or props.get("name") or ""
    blip = shape.find(".//" + A + "blip")
    rel_id = blip.get(R + "embed") if blip is not None else None
    target = rels.get(rel_id) if rel_id else None
    if target and image_state["count"] < MAX_PPTX_IMAGES:
        try:
            info = archive.getinfo(target)
            data = archive.read(target) if info.file_size <= MAX_PPTX_IMAGE_BYTES else None
        except (KeyError, OSError):
            data = None
        if data is not None and image_state["bytes"] + len(data) <= MAX_PPTX_IMAGE_TOTAL:
            mime = {
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".gif": "image/gif",
                ".webp": "image/webp",
            }.get(posixpath.splitext(target)[1].lower())
            if mime:
                image_state["count"] += 1
                image_state["bytes"] += len(data)
                alt = escape(description or "图片", quote=True)
                return '<img class="pptx-image" alt="%s" src="data:%s;base64,%s">' % (
                    alt, mime, base64.b64encode(data).decode("ascii")
                )
    label = "[图片]" if not description else "[图片：%s]" % description
    return '<span class="pptx-object">%s</span>' % escape(label)


def _pptx_graphic_frame(frame, image_state, state):
    table = frame.find(".//" + A + "tbl")
    if table is not None:
        return _pptx_table(table, image_state, state)
    chart = frame.find(".//" + "{http://schemas.openxmlformats.org/drawingml/2006/chart}chart")
    if chart is not None:
        return '<div class="pptx-object">[图表]</div>'
    return '<div class="pptx-object">[对象]</div>'


def _pptx_table(table, image_state, state):
    rows = table.findall(A + "tr")
    if not rows:
        return ""
    html = ['<div class="pptx-table-wrap"><table class="pptx-table"><tbody>']
    for row_index, row in enumerate(rows[:MAX_PPTX_TABLE_ROWS]):
        cells = row.findall(A + "tc")[:MAX_PPTX_TABLE_COLS]
        html.append("<tr>")
        for cell in cells:
            text_body = cell.find(A + "txBody")
            content = _pptx_text_body(text_body, image_state, state, compact=True) if text_body is not None else ""
            html.append("<td>%s</td>" % (content or "&nbsp;"))
        html.append("</tr>")
    html.append("</tbody></table></div>")
    if len(rows) > MAX_PPTX_TABLE_ROWS:
        html.append('<div class="pptx-note">表格过长，仅显示前 %d 行。</div>' % MAX_PPTX_TABLE_ROWS)
    return "".join(html)


# ---------------------------------------------------------------- Markdown
MAX_MARKDOWN_BYTES = 5 * 1024 * 1024
MAX_TEXT_PREVIEW_BYTES = 5 * 1024 * 1024
MAX_MARKDOWN_LINES = 20000
MD_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.*)$")
MD_UL_RE = re.compile(r"^\s{0,3}[-*+]\s+(.*)$")
MD_OL_RE = re.compile(r"^\s{0,3}\d+[.)]\s+(.*)$")
MD_HR_RE = re.compile(r"^\s{0,3}(?:(?:\*\s*){3,}|(?:-\s*){3,}|(?:_\s*){3,})$")
MD_FENCE_RE = re.compile(r"^\s{0,3}(```+|~~~+)\s*(.*)$")
MD_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$")


def _decode_text(data):
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _markdown_safe_url(url):
    value = (url or "").strip()
    lower = value.lower()
    if lower.startswith(("http://", "https://", "mailto:", "#", "/", "./", "../")):
        return value
    # 相对路径和锚点可以保留；显式协议只允许白名单。
    if ":" not in value.split("/", 1)[0]:
        return value
    return None


def _markdown_inline(text):
    text = text.replace("\x00", "")
    tokens = []

    def stash(html):
        tokens.append(html)
        return "\x00%d\x00" % (len(tokens) - 1)

    def code_replacement(match):
        return stash("<code>%s</code>" % escape(match.group(1)))

    # 代码和公式先替换成占位符，避免后续 Markdown 标记或 HTML 转义破坏它们。
    text = re.sub(r"`([^`\n]+)`", code_replacement, text)

    def math_replacement(match):
        try:
            return stash(render_math(match.group(1)))
        except Exception:
            return stash(escape(match.group(0)))

    text = re.sub(r"\$\$(.+?)\$\$", math_replacement, text)
    text = re.sub(r"(?<!\\)\$(?!\$)([^$\n]+?)(?<!\\)\$", math_replacement, text)
    text = re.sub(r"\\\((.+?)\\\)", math_replacement, text)
    text = escape(text)
    text = text.replace("\\$", "$")

    def image_replacement(match):
        alt = match.group(1).strip() or "图片"
        url = _markdown_safe_url(match.group(2).strip())
        if not url or not (
            url.startswith("/api/")
            or url.startswith(("http://", "https://"))
        ):
            return '<span class="md-image">[图片：%s]</span>' % alt
        return '<img class="md-image" src="%s" alt="%s" loading="lazy">' % (url, alt)

    text = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", image_replacement, text)

    def link_replacement(match):
        label = match.group(1)
        url = _markdown_safe_url(match.group(2))
        if not url:
            return label
        # url 来自已经整体 HTML 转义过的文本，这里不能再次转义，否则
        # 查询参数中的 & 会变成 &amp;amp;。
        return '<a href="%s" target="_blank" rel="noopener noreferrer">%s</a>' % (
            url, label
        )

    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", link_replacement, text)
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"__([^_\n]+)__", r"<strong>\1</strong>", text)
    text = re.sub(r"~~([^~\n]+)~~", r"<del>\1</del>", text)
    text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", text)
    text = re.sub(r"(?<!_)_([^_\n]+)_(?!_)", r"<em>\1</em>", text)

    def restore_token(match):
        index = int(match.group(1))
        if 0 <= index < len(tokens):
            return tokens[index]
        return ""

    return re.sub(r"\x00(\d+)\x00", restore_token, text)


def _markdown_is_block_start(line):
    stripped = line.strip()
    return bool(
        not stripped
        or stripped.startswith(("$$", "\\["))
        or MD_HEADING_RE.match(line)
        or MD_UL_RE.match(line)
        or MD_OL_RE.match(line)
        or MD_HR_RE.match(line)
        or MD_FENCE_RE.match(line)
        or line.lstrip().startswith(">")
    )


def _consume_math_block(lines, index):
    stripped = lines[index].strip()
    if stripped.startswith("$$"):
        opener, closer = "$$", "$$"
    else:
        opener, closer = "\\[", "\\]"
    content = stripped[len(opener):]
    index += 1
    if content.rstrip().endswith(closer):
        return content.rstrip()[: -len(closer)], index
    parts = [content] if content.strip() else []
    while index < len(lines):
        candidate = lines[index].strip()
        if candidate.endswith(closer):
            before = candidate[: -len(closer)]
            if before.strip():
                parts.append(before)
            index += 1
            return "\n".join(parts), index
        parts.append(lines[index])
        index += 1
    return "\n".join(parts), index


def render_markdown(data):
    """把 Markdown 字节流渲染为安全的 HTML 片段（标准库实现）。"""
    if len(data) > MAX_MARKDOWN_BYTES:
        raise PreviewError("Markdown 文件过大，暂不支持页面内预览")
    text = _decode_text(data).replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if len(lines) > MAX_MARKDOWN_LINES:
        lines = lines[:MAX_MARKDOWN_LINES]
    html = ['<div class="markdown-body">']
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        stripped = line.strip()
        if stripped.startswith("$$") or stripped.startswith("\\["):
            expression, index = _consume_math_block(lines, index)
            html.append(render_math(expression, display=True))
            continue
        fence = MD_FENCE_RE.match(line)
        if fence:
            marker = fence.group(1)
            language = fence.group(2).strip()
            code_lines = []
            index += 1
            while index < len(lines) and not lines[index].strip().startswith(marker):
                code_lines.append(lines[index])
                index += 1
            if index < len(lines):
                index += 1
            code_class = ' class="language-%s"' % escape(language, quote=True) if language else ""
            html.append("<pre><code%s>%s</code></pre>" % (
                code_class, escape("\n".join(code_lines))
            ))
            continue
        heading = MD_HEADING_RE.match(line)
        if heading:
            level = len(heading.group(1))
            html.append("<h%d>%s</h%d>" % (level, _markdown_inline(heading.group(2)), level))
            index += 1
            continue
        if MD_HR_RE.match(line):
            html.append("<hr>")
            index += 1
            continue
        if line.lstrip().startswith(">"):
            quote_lines = []
            while index < len(lines) and lines[index].lstrip().startswith(">"):
                quote_lines.append(re.sub(r"^\s*>\s?", "", lines[index]))
                index += 1
            html.append("<blockquote>%s</blockquote>" % "<br>".join(
                _markdown_inline(item) for item in quote_lines
            ))
            continue
        unordered = MD_UL_RE.match(line)
        if unordered:
            items = []
            while index < len(lines) and MD_UL_RE.match(lines[index]):
                items.append(MD_UL_RE.match(lines[index]).group(1))
                index += 1
            html.append("<ul>%s</ul>" % "".join(
                "<li>%s</li>" % _markdown_inline(item) for item in items
            ))
            continue
        ordered = MD_OL_RE.match(line)
        if ordered:
            items = []
            while index < len(lines) and MD_OL_RE.match(lines[index]):
                items.append(MD_OL_RE.match(lines[index]).group(1))
                index += 1
            html.append("<ol>%s</ol>" % "".join(
                "<li>%s</li>" % _markdown_inline(item) for item in items
            ))
            continue
        if "|" in line and index + 1 < len(lines) and MD_TABLE_SEP_RE.match(lines[index + 1]):
            headers = [cell.strip() for cell in line.strip().strip("|").split("|")]
            index += 2
            rows = []
            while index < len(lines) and "|" in lines[index] and lines[index].strip():
                rows.append([cell.strip() for cell in lines[index].strip().strip("|").split("|")])
                index += 1
            table = ['<div class="md-table-wrap"><table class="md-table"><thead><tr>']
            table.extend("<th>%s</th>" % _markdown_inline(cell) for cell in headers)
            table.append("</tr></thead><tbody>")
            for row in rows:
                table.append("<tr>")
                table.extend("<td>%s</td>" % _markdown_inline(cell) for cell in row)
                table.append("</tr>")
            table.append("</tbody></table></div>")
            html.append("".join(table))
            continue

        paragraph = [line]
        index += 1
        while index < len(lines) and not _markdown_is_block_start(lines[index]):
            paragraph.append(lines[index])
            index += 1
        html.append("<p>%s</p>" % "<br>".join(
            _markdown_inline(item) for item in paragraph
        ))

    if len(html) == 1:
        html.append('<p class="preview-note">空文档</p>')
    html.append("</div>")
    return "".join(html)


def render_text(data):
    """把纯文本渲染为保留空白的 HTML；所有内容均转义。"""
    if len(data) > MAX_TEXT_PREVIEW_BYTES:
        raise PreviewError("文本文件过大，暂不支持页面内预览")
    text = _decode_text(data).replace("\x00", "\ufffd")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        return '<pre class="plain-text-view empty">空文档</pre>'
    return '<pre class="plain-text-view">%s</pre>' % escape(text)
