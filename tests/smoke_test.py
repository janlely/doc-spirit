#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端冒烟测试（黑盒，仅用标准库）。

覆盖：静态前端、初始化与锁定、层级/文档增删改移、上传（含目录结构）、
加密落盘、FTS/短词/错字搜索、docx 预览、监控目录扫描、待导入任务、
后台导入、忽略任务、级联删除。

运行：python3 tests/smoke_test.py
"""

import glob
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def request(base, method, path, body=None, timeout=30):
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        base + path,
        data=payload,
        method=method,
        headers={"Content-Type": "application/json"} if payload is not None else {},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            try:
                return resp.status, json.loads(raw.decode("utf-8"))
            except Exception:
                return resp.status, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw.decode("utf-8"))
        except Exception:
            return exc.code, raw


def request_raw(base, path, timeout=30):
    req = urllib.request.Request(base + path)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def upload(base, node_id, name, data, rel_path=""):
    query = urllib.parse.urlencode(
        {"node_id": str(node_id or 0), "name": name, "rel_path": rel_path, "size": str(len(data))}
    )
    req = urllib.request.Request(
        base + "/api/upload?" + query,
        data=data,
        method="POST",
        headers={"Content-Type": "application/octet-stream"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw.decode("utf-8"))
        except Exception:
            return exc.code, raw


def wait_ready(base, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status, _ = request(base, "GET", "/api/status", timeout=3)
            if status == 200:
                return True
        except Exception:
            pass
        time.sleep(0.1)
    return False


def wait_job(base, job_id, timeout=60.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        status, info = request(base, "GET", "/api/jobs/" + job_id)
        if status == 200:
            last = info
            if info.get("status") != "running":
                return info
        time.sleep(0.1)
    return last or {"status": "timeout"}


def make_docx(path):
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        "<w:p><w:pPr><w:pStyle w:val=\"Heading1\"/></w:pPr>"
        "<w:r><w:t>预览标题</w:t></w:r></w:p>"
        "<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>加粗正文</w:t></w:r>"
        "<w:r><w:t> A &lt; B</w:t></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>单元格</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml)


def make_xlsx(path):
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="数据" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/></Relationships>'
    )
    shared = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="3" uniqueCount="3">'
        "<si><t>姓名</t></si><si><t>数量</t></si><si><t>张三</t></si></sst>"
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="14" applyNumberFormat="1"/></cellXfs>'
        "</styleSheet>"
    )
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
        '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>42</v></c><c r="C2" s="1"><v>45292</v></c></row>'
        "</sheetData></worksheet>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", rels)
        archive.writestr("xl/sharedStrings.xml", shared)
        archive.writestr("xl/styles.xml", styles)
        archive.writestr("xl/worksheets/sheet1.xml", sheet)


def make_pdf(path):
    content = b"BT /F1 18 Tf 20 100 Td (PDF preview test) Tj ET\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += ("%d 0 obj\n" % index).encode("ascii") + obj + b"\nendobj\n"
    xref = len(out)
    out += ("xref\n0 %d\n" % (len(objects) + 1)).encode("ascii")
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += ("%010d 00000 n \n" % offset).encode("ascii")
    out += ("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, xref)).encode("ascii")
    path.write_bytes(bytes(out))


def main():
    work = Path(tempfile.mkdtemp(prefix="docspirit-test-"))
    data_dir = work / "data"
    watch_dir = work / "watch"
    watch_dir.mkdir()
    (watch_dir / "baseline.txt").write_text("baseline\n", encoding="utf-8")
    (watch_dir / "sub").mkdir()
    (watch_dir / "sub" / "old.txt").write_text("old\n", encoding="utf-8")
    existing_watch = work / "watch-existing"
    existing_watch.mkdir()
    (existing_watch / "existing.txt").write_text("existing\n", encoding="utf-8")
    config_path = work / "config.py"
    config_path.write_text(
        "WATCH_DIRS = ["
        "{'path': %r, 'recursive': True, 'include_existing': False}, "
        "{'path': %r, 'recursive': True, 'include_existing': True}"
        "]\n"
        "SUPPORTED_EXTENSIONS = ['.docx', '.txt', '.xlsx', '.pdf']\n"
        % (str(watch_dir), str(existing_watch)),
        encoding="utf-8",
    )
    docx_path = work / "汇报.docx"
    make_docx(docx_path)
    xlsx_path = work / "数据.xlsx"
    make_xlsx(xlsx_path)
    pdf_path = work / "说明.pdf"
    make_pdf(pdf_path)

    log_path = work / "server.log"
    port = free_port()
    base = "http://127.0.0.1:%d" % port

    log = open(log_path, "wb")
    proc = subprocess.Popen(
        [
            sys.executable,
            str(ROOT / "server.py"),
            "--host", "127.0.0.1",
            "--port", str(port),
            "--data-dir", str(data_dir),
            "--trash-dir", str(work / "trash"),
            "--no-open",
            "--timeout", "600",
            "--scan-interval", "300",
            "--config", str(config_path),
        ],
        cwd=str(ROOT),
        stdout=log,
        stderr=subprocess.STDOUT,
    )

    failures = []

    def check(name, condition, detail=""):
        print(("PASS  " if condition else "FAIL  ") + name + (("  " + str(detail)) if detail else ""))
        if not condition:
            failures.append(name)

    try:
        if not wait_ready(base):
            print("FAIL  服务未能启动，日志：")
            print(log_path.read_text(errors="replace"))
            return 1

        # ---------------------------------------------------- 静态前端
        status, html = request(base, "GET", "/")
        check(
            "首页与前端结构",
            status == 200 and b"Doc Spirit" in html and b'id="watchBtn"' in html
            and b'id="watchMenu"' in html and b'id="taskBadge"' in html and b'id="picker"' in html
            and b'id="pickerNewBtn"' in html and b'id="pickerNewRow"' in html,
        )
        status, js = request(base, "GET", "/app.js")
        check("独立 app.js 可访问", status == 200 and b"function openUploadDialog" in js and b"function enterBatchMode" in js and b"function docActionButtons" in js and b"boot()" in js)
        status, css = request(base, "GET", "/style.css")
        check("独立 style.css 可访问", status == 200 and b"--accent" in css)
        status, _ = request(base, "GET", "/../server.py")
        check("路径穿越被拒绝", status == 404)

        # ---------------------------------------------------- 初始化
        status, info = request(base, "GET", "/api/status")
        check("初始未初始化", status == 200 and info["initialized"] is False)
        status, info = request(base, "POST", "/api/setup", {"password": "test123"})
        check("设置主密码", status == 200 and info.get("locked") is False)
        status, info = request(base, "GET", "/api/status")
        check("初始文档数为 0", info.get("docs") == 0)
        extensions = info.get("doc_extensions") or []
        check(
            "状态接口返回后台支持的文件扩展名",
            ".docx" in extensions and ".txt" in extensions
            and ".xlsx" in extensions and ".pdf" in extensions and ".png" not in extensions,
            extensions,
        )

        # ---------------------------------------------------- 层级
        status, finance = request(base, "POST", "/api/nodes", {"parent_id": 0, "name": "财务"})
        check("创建根文件夹", status == 200 and finance.get("id"))
        finance_id = finance["id"]
        status, project = request(base, "POST", "/api/nodes", {"parent_id": 0, "name": "项目"})
        project_id = project["id"]
        status, nested = request(base, "POST", "/api/nodes", {"parent_id": finance_id, "name": "2025"})
        check("创建子文件夹", status == 200 and nested.get("id"))
        nested_id = nested["id"]
        status, dup = request(base, "POST", "/api/nodes", {"parent_id": 0, "name": "财务"})
        check("同级同名文件夹被拒绝", status == 400, dup)
        status, dup2 = request(base, "POST", "/api/nodes", {"parent_id": 0, "name": "财务"})
        check("重复创建被拒绝", status == 400)

        status, tree = request(base, "GET", "/api/tree?parent_id=0")
        names = sorted(node["name"] for node in tree["nodes"])
        check("根层级结构", names == ["财务", "项目"], names)
        check("根层级无文档", tree["docs"] == [])

        # ---------------------------------------------------- 上传
        finance_report = "这是2025年度财务报告正文。SECRET-FINANCE-CONTENT\n".encode("utf-8")
        status, doc1 = upload(base, finance_id, "2025年财务报告.txt", finance_report)
        check("上传单个文件", status == 200 and doc1["doc"]["name"] == "2025年财务报告.txt", doc1)
        status, doc2 = upload(base, finance_id, "说明.txt", "唯一标记 UNIQUE-MARKER-MD\n".encode("utf-8"))
        check("同名文档允许重复", status == 200)
        status, doc3 = upload(
            base, finance_id, "说明.txt", "第二份同名文档\n".encode("utf-8"), rel_path="往来/说明.txt"
        )
        check("上传时自动创建目录结构", status == 200 and doc3["doc"]["node_id"] != finance_id, doc3)
        docx_bytes = docx_path.read_bytes()
        status, doc4 = upload(base, project_id, "汇报.docx", docx_bytes)
        check("上传 docx", status == 200 and doc4["doc"]["ext"] == ".docx", doc4)
        docx_id = doc4["doc"]["id"]
        xlsx_bytes = xlsx_path.read_bytes()
        status, doc5 = upload(base, project_id, "数据.xlsx", xlsx_bytes)
        check("上传 xlsx", status == 200 and doc5["doc"]["ext"] == ".xlsx", doc5)
        xlsx_id = doc5["doc"]["id"]
        pdf_bytes = pdf_path.read_bytes()
        status, doc6 = upload(base, project_id, "说明.pdf", pdf_bytes)
        check("上传 pdf", status == 200 and doc6["doc"]["ext"] == ".pdf", doc6)
        pdf_id = doc6["doc"]["id"]

        # 目录上传过滤：隐藏/临时/非文档文件应被服务端拒绝。
        status, _ = upload(
            base, finance_id, "图片.png", b"not a document", rel_path="上传/图片.png"
        )
        check("目录上传拒绝非文档文件", status == 400)
        status, _ = upload(base, finance_id, "README", b"no extension")
        check("上传拒绝没有扩展名的文件", status == 400)
        status, _ = upload(base, finance_id, "图片.png", b"not a document")
        check("上传拒绝不在支持列表中的扩展名", status == 400)
        status, _ = upload(
            base, finance_id, "隐藏.docx", docx_bytes, rel_path=".隐藏/隐藏.docx"
        )
        check("目录上传拒绝隐藏目录", status == 400)
        status, _ = upload(
            base, finance_id, ".隐藏.docx", docx_bytes, rel_path="上传/.隐藏.docx"
        )
        check("目录上传拒绝隐藏文件", status == 400)
        status, _ = upload(
            base, finance_id, "~$汇报.docx", docx_bytes, rel_path="上传/~$汇报.docx"
        )
        check("目录上传拒绝 Office/WPS 临时文件", status == 400)
        status, _ = upload(
            base, finance_id, "old.docx.tmp", docx_bytes, rel_path="上传/old.docx.tmp"
        )
        check("目录上传拒绝临时后缀", status == 400)
        status, _ = upload(
            base, finance_id, "附件.zip", b"PK\x03\x04", rel_path="上传/附件.zip"
        )
        check("目录上传遵守后台扩展名白名单", status == 400)

        status, tree = request(base, "GET", "/api/tree?parent_id=%d" % finance_id)
        child_names = sorted(node["name"] for node in tree["nodes"])
        check("上传后的子层级", child_names == ["2025", "往来"], child_names)
        finance_docs = [item["name"] for item in tree["docs"]]
        check("上传后的文档列表", sorted(finance_docs) == ["2025年财务报告.txt", "说明.txt"], finance_docs)
        status, info = request(base, "GET", "/api/status")
        check("文档计数", info.get("docs") == 6, info.get("docs"))

        # ---------------------------------------------------- 加密落盘
        vault_files = glob.glob(str(data_dir / "vault" / "*.dsp"))
        needles = [b"SECRET-FINANCE-CONTENT", b"UNIQUE-MARKER-MD", b"PDF preview test", "财务报告".encode("utf-8"), "张三".encode("utf-8")]
        leak = False
        for path in vault_files:
            blob = open(path, "rb").read()
            if any(needle in blob for needle in needles) or not blob.startswith(b"DSP1"):
                leak = True
        check("保险库中无明文", len(vault_files) == 6 and not leak, len(vault_files))

        # ---------------------------------------------------- 搜索
        def search(query):
            return request(base, "GET", "/api/search?q=" + urllib.parse.quote(query) + "&limit=50")

        status, result = search("财务报告")
        check(
            "FTS/长词搜索",
            status == 200 and any("财务报告" in item["name"] for item in result["results"]),
            [(item["name"], item["score"]) for item in result.get("results", [])],
        )
        status, result = search("财务")
        check(
            "短词搜索",
            status == 200 and any("财务" in item["name"] for item in result["results"]),
            [(item["name"], item["score"]) for item in result.get("results", [])],
        )
        status, result = search("财午报告")
        check(
            "difflib 错字容错",
            status == 200 and any("财务报告" in item["name"] for item in result["results"]),
            [(item["name"], item["score"]) for item in result.get("results", [])],
        )
        status, result = search("说明")
        check(
            "搜索结果包含完整层级路径",
            status == 200
            and any(
                item["name"] == "说明.txt" and item["path"][-2:] == ["财务", "往来"]
                for item in result["results"]
            ),
            [(item["name"], item["path"]) for item in result.get("results", [])],
        )

        # ---------------------------------------------------- 预览 / 打开
        status, preview = request(base, "GET", "/api/docs/%d/preview" % docx_id)
        preview_html = preview.get("html", "") if isinstance(preview, dict) else ""
        check(
            "docx 页面内预览",
            status == 200
            and "预览标题" in preview_html
            and "<strong>加粗正文</strong>" in preview_html
            and "A &lt; B" in preview_html
            and "单元格" in preview_html
            and "<w:" not in preview_html,
            preview_html[:120],
        )
        status, preview = request(base, "GET", "/api/docs/%d/preview" % xlsx_id)
        sheets = preview.get("sheets", []) if isinstance(preview, dict) else []
        xlsx_html = "".join(sheet.get("html", "") for sheet in sheets)
        check(
            "xlsx 页面内预览",
            status == 200 and preview.get("kind") == "xlsx"
            and len(sheets) == 1 and sheets[0].get("name") == "数据"
            and "张三" in xlsx_html and "42" in xlsx_html
            and "2024-01-01" in xlsx_html
            and "<script" not in xlsx_html.lower(),
            xlsx_html[:160],
        )
        status, headers, pdf_body = request_raw(base, "/api/docs/%d/pdf" % pdf_id)
        check(
            "PDF 页面内预览接口",
            status == 200
            and headers.get_content_type() == "application/pdf"
            and "inline" in (headers.get("Content-Disposition") or "")
            and pdf_body.startswith(b"%PDF-")
            and pdf_body == pdf_bytes,
            (status, headers.get("Content-Type"), len(pdf_body)),
        )
        status, _ = request(base, "GET", "/api/docs/%d/preview" % doc1["doc"]["id"])
        check("非 docx/xlsx 预览被拒绝", status == 400)

        status, opened = request(base, "POST", "/api/docs/%d/open" % doc1["doc"]["id"], {})
        check(
            "解密打开",
            status == 200 and opened.get("launched") is False and opened.get("temp"),
            opened,
        )
        opened_path = Path(opened.get("temp", ""))
        check(
            "解密内容与原文一致",
            opened_path.is_file() and "SECRET-FINANCE-CONTENT" in opened_path.read_text(encoding="utf-8"),
        )

        # ---------------------------------------------------- 文档改/移/删
        status, renamed = request(
            base, "PATCH", "/api/docs/%d" % doc1["doc"]["id"],
            {"name": "2025年财务报告-最终.txt"},
        )
        check("重命名文档", status == 200 and renamed["name"] == "2025年财务报告-最终.txt", renamed)
        status, result = search("2025年财务报告")
        check(
            "重命名后搜索索引更新",
            status == 200 and any(item["id"] == doc1["doc"]["id"] for item in result["results"]),
        )
        status, moved = request(
            base, "PATCH", "/api/docs/%d" % doc1["doc"]["id"], {"node_id": nested_id}
        )
        check("移动文档", status == 200 and moved["node_id"] == nested_id, moved)
        status, tree = request(base, "GET", "/api/tree?parent_id=%d" % nested_id)
        check("移动后目标层级可见", any(item["name"].startswith("2025年财务报告") for item in tree["docs"]))

        status, renamed_node = request(
            base, "PATCH", "/api/nodes/%d" % nested_id, {"name": "2025年度"}
        )
        check("重命名层级", status == 200 and renamed_node["name"] == "2025年度", renamed_node)
        status, tree = request(base, "GET", "/api/tree?parent_id=%d" % finance_id)
        check("重命名后层级树更新", "2025年度" in [node["name"] for node in tree["nodes"]])

        status, move_node = request(base, "POST", "/api/nodes", {"parent_id": 0, "name": "待移动"})
        move_id = move_node["id"]
        status, moved_node = request(
            base, "PATCH", "/api/nodes/%d" % move_id, {"parent_id": project_id}
        )
        check("移动层级", status == 200 and moved_node["parent_id"] == project_id, moved_node)

        # ---------------------------------------------------- 监控目录
        status, watched = request(base, "GET", "/api/watch")
        watches = watched.get("watches", []) if isinstance(watched, dict) else []
        baseline_watch = next((w for w in watches if w["path"] == str(watch_dir)), None)
        existing_watch_info = next((w for w in watches if w["path"] == str(existing_watch)), None)
        check(
            "后台 config.py 加载多个监控目录",
            status == 200 and len(watches) == 2
            and baseline_watch is not None and existing_watch_info is not None,
            watched,
        )
        check(
            "include_existing=False 的目录只建立基线",
            baseline_watch is not None
            and baseline_watch["last_scan_at"] is not None
            and baseline_watch["pending_count"] == 0,
            baseline_watch,
        )
        check(
            "include_existing=True 的目录生成已有文件任务",
            existing_watch_info is not None and existing_watch_info["pending_count"] == 1,
            existing_watch_info,
        )
        watch_id = baseline_watch["id"]
        status, tasks = request(base, "GET", "/api/tasks")
        check(
            "配置扫描生成的任务路径正确",
            status == 200
            and len(tasks["tasks"]) == 1
            and tasks["tasks"][0]["rel_path"] == "existing.txt"
            and tasks["tasks"][0]["watch_id"] == existing_watch_info["id"],
            tasks,
        )
        initial_task = tasks["tasks"][0]["id"]
        status, _ = request(base, "POST", "/api/tasks/ignore", {"task_ids": [initial_task]})
        status, tasks = request(base, "GET", "/api/tasks")
        check("清理 include_existing 产生的初始任务", status == 200 and tasks["tasks"] == [], tasks)

        new_file = watch_dir / "sub" / "new.txt"
        new_file.write_text("new watch content\n", encoding="utf-8")
        # 这些无关文件不应出现在扫描结果/任务里。
        (watch_dir / "image.png").write_bytes(b"not a document")
        (watch_dir / "old.docx.tmp").write_bytes(b"temp")
        (watch_dir / "~$lock.docx").write_bytes(b"lock")
        hidden_dir = watch_dir / ".hidden"
        hidden_dir.mkdir()
        (hidden_dir / "secret.docx").write_bytes(b"hidden")
        status, scanned = request(base, "POST", "/api/watch/%d/scan" % watch_id, {})
        check("扫描发现新文件", status == 200 and scanned.get("created") == 1, scanned)
        check(
            "扫描过滤隐藏/临时/非文档文件",
            scanned.get("total") == 3,
            scanned,
        )
        status, tasks = request(base, "GET", "/api/tasks")
        check(
            "新文件生成待导入任务",
            status == 200 and len(tasks["tasks"]) == 1
            and tasks["tasks"][0]["rel_path"] == "sub/new.txt"
            and tasks["tasks"][0]["state"] == "pending",
            tasks,
        )
        task_id = tasks["tasks"][0]["id"]
        status, renamed = request(
            base, "PATCH", "/api/tasks/%d" % task_id, {"name": "renamed-new.txt"}
        )
        check(
            "重命名待导入任务",
            status == 200 and renamed.get("display_name") == "renamed-new.txt",
            renamed,
        )
        status, tasks = request(base, "GET", "/api/tasks")
        check(
            "重命名只影响导入后的名称",
            new_file.exists()
            and tasks["tasks"][0]["name"] == "new.txt"
            and tasks["tasks"][0]["display_name"] == "renamed-new.txt",
            tasks["tasks"][0],
        )
        status, _ = request(
            base, "PATCH", "/api/tasks/%d" % task_id, {"name": "no-extension"}
        )
        check("待导入任务重命名拒绝无扩展名", status == 400)
        status, _ = request(base, "PATCH", "/api/tasks/%d" % task_id, {"node_id": project_id})
        check("为任务指定单独层级", status == 200)
        status, tasks = request(base, "GET", "/api/tasks")
        check("任务层级已保存", tasks["tasks"][0]["node_id"] == project_id)

        trash_dir = work / "trash"
        trash_dir.mkdir()
        status, job_info = request(
            base, "POST", "/api/tasks/import",
            {"task_ids": [task_id], "node_id": project_id, "preserve_structure": True},
        )
        check("启动后台导入任务", status == 200 and job_info.get("job_id"), job_info)
        job = wait_job(base, job_info["job_id"])
        check(
            "后台导入完成",
            job.get("status") == "done" and job.get("result", {}).get("imported") == 1,
            job,
        )
        moved = list(trash_dir.rglob("new.txt"))
        moved_parts = moved[0].relative_to(trash_dir).parts if len(moved) == 1 else ()
        check(
            "导入后源文件移入 trash 唯一批次目录",
            not new_file.exists()
            and len(moved) == 1
            and moved[0].read_text(encoding="utf-8") == "new watch content\n"
            and len(moved_parts) == 4
            and moved_parts[0].count("-") >= 2
            and moved_parts[1].startswith("watch-")
            and moved_parts[2] == "sub",
            (moved, moved_parts),
        )
        status, tree = request(base, "GET", "/api/tree?parent_id=%d" % project_id)
        sub_nodes = [node["id"] for node in tree["nodes"] if node["name"] == "sub"]
        check("导入时保留源目录结构", len(sub_nodes) == 1, tree["nodes"])
        if sub_nodes:
            status, tree = request(base, "GET", "/api/tree?parent_id=%d" % sub_nodes[0])
            check("导入使用重命名后的文件名", any(item["name"] == "renamed-new.txt" for item in tree["docs"]))

        # 同一相对路径再次导入时，必须进入新的唯一批次目录，不能覆盖已有回收文件。
        new_file.write_text("second watch content\n", encoding="utf-8")
        status, scanned = request(base, "POST", "/api/watch/%d/scan" % watch_id, {})
        check("再次扫描同名文件生成新任务", status == 200 and scanned.get("created") == 1, scanned)
        status, tasks = request(base, "GET", "/api/tasks")
        repeat_task = next((task for task in tasks.get("tasks", []) if task["rel_path"] == "sub/new.txt"), None)
        status = 0
        repeat_job = {}
        if repeat_task:
            status, job_info = request(
                base, "POST", "/api/tasks/import",
                {"task_ids": [repeat_task["id"]], "node_id": project_id, "preserve_structure": True},
            )
            if status == 200:
                repeat_job = wait_job(base, job_info["job_id"])
        copies = sorted(trash_dir.rglob("new.txt"))
        check(
            "重复导入同名文件使用不同批次目录",
            status == 200
            and repeat_job.get("status") == "done"
            and len(copies) == 2
            and len({copy.parent for copy in copies}) == 2
            and {copy.read_text(encoding="utf-8") for copy in copies}
            == {"new watch content\n", "second watch content\n"},
            (copies, repeat_job),
        )

        second_file = watch_dir / "ignored.txt"
        second_file.write_text("ignore me\n", encoding="utf-8")
        status, scanned = request(base, "POST", "/api/watch/%d/scan" % watch_id, {})
        check("再次扫描发现新文件", status == 200 and scanned.get("created") == 1, scanned)
        status, tasks = request(base, "GET", "/api/tasks")
        ignored_id = tasks["tasks"][0]["id"]
        status, ignored = request(base, "POST", "/api/tasks/ignore", {"task_ids": [ignored_id]})
        check("忽略任务", status == 200 and ignored.get("ignored") == 1, ignored)
        status, tasks = request(base, "GET", "/api/tasks")
        check("忽略后不再出现在活动任务", tasks["tasks"] == [])
        check("忽略任务不删除源文件", second_file.exists())
        status, watched = request(base, "GET", "/api/watch")
        check(
            "所有监控目录待处理数为 0",
            status == 200 and all(w["pending_count"] == 0 for w in watched["watches"]),
            watched,
        )

        # ---------------------------------------------------- 级联删除
        status, trash = request(base, "POST", "/api/nodes", {"parent_id": project_id, "name": "待删除"})
        trash_id = trash["id"]
        status, trash_doc = upload(base, trash_id, "trash.txt", b"trash content\n")
        before = len(glob.glob(str(data_dir / "vault" / "*.dsp")))
        status, deleted = request(base, "DELETE", "/api/nodes/%d" % trash_id)
        after = len(glob.glob(str(data_dir / "vault" / "*.dsp")))
        check(
            "级联删除文件夹和文档",
            status == 200 and deleted.get("deleted_nodes") == 1
            and deleted.get("deleted_docs") == 1 and after == before - 1,
            (deleted, before, after),
        )
        status, _ = request(base, "GET", "/api/tree?parent_id=%d" % trash_id)
        check("已删除层级不可访问", status == 404)

        # ---------------------------------------------------- 锁定 / 解锁
        status, _ = request(base, "POST", "/api/lock", {})
        check("锁定文档库", status == 200)
        status, info = request(base, "GET", "/api/status")
        check("锁定状态", info["locked"] is True)
        status, _ = search("财务")
        check("锁定后搜索返回 401", status == 401)
        status, _ = request(base, "POST", "/api/unlock", {"password": "wrong"})
        check("错误密码被拒绝", status == 401)

        # 同一 keep-alive 连接上连续 lock/unlock，验证请求体不会残留。
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
        try:
            conn.request("POST", "/api/lock", body="{}", headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            lock_body = json.loads(resp.read().decode("utf-8"))
            conn.request(
                "POST", "/api/unlock",
                body=json.dumps({"password": "test123"}),
                headers={"Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            unlock_body = json.loads(resp.read().decode("utf-8"))
        finally:
            conn.close()
        check(
            "keep-alive 下 lock/unlock 正常",
            lock_body.get("locked") is True and unlock_body.get("locked") is False,
            (lock_body, unlock_body),
        )

        status, info = request(base, "GET", "/api/status")
        check("解锁后状态", info["locked"] is False and info["initialized"] is True)
        status, result = search("财务报告")
        check("解锁后搜索恢复", status == 200 and len(result["results"]) >= 1)

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
        shutil.rmtree(work, ignore_errors=True)

    print()
    if failures:
        print("FAILED: %d 项未通过 -> %s" % (len(failures), ", ".join(failures)))
        return 1
    print("ALL PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
