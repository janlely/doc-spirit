#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端冒烟测试（黑盒，仅用标准库）。

覆盖：静态前端、初始化与锁定、层级/文档增删改移、上传（含目录结构）、
加密落盘、FTS/短词/错字搜索、docx 预览、监控目录扫描、待导入任务、
后台导入、忽略任务、级联删除。

运行：python3 tests/smoke_test.py
"""

import binascii
import glob
import hashlib
import io
import http.client
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from search import SearchEngine, normalize_search_method  # noqa: E402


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


def upload(base, node_id, name, data, rel_path="", mtime=None):
    params = {
        "node_id": str(node_id or 0),
        "name": name,
        "rel_path": rel_path,
        "size": str(len(data)),
    }
    if mtime is not None:
        params["mtime"] = str(mtime)
    query = urllib.parse.urlencode(params)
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


def upload_asset(base, name, data):
    query = urllib.parse.urlencode({"name": name, "size": str(len(data))})
    req = urllib.request.Request(
        base + "/api/assets?" + query,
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


def wait_active_edits(base, expected=0, timeout=15.0):
    deadline = time.time() + timeout
    info = {}
    while time.time() < deadline:
        status, info = request(base, "GET", "/api/status", timeout=3)
        if status == 200 and (info.get("active_edits") or 0) == expected:
            return True, info
        time.sleep(0.1)
    return False, info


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


def run_readme_import_test(failures):
    """独立验证首次 setup 自动导入 README.md，且重复启动不重复导入。"""
    def check(name, condition, detail=""):
        print(("PASS  " if condition else "FAIL  ") + name + (("  " + str(detail)) if detail else ""))
        if not condition:
            failures.append(name)

    work = Path(tempfile.mkdtemp(prefix="docspirit-readme-test-"))
    try:
        from server import App

        data_dir = work / "data"
        trash_dir = work / "trash"
        app = App(str(data_dir), trash_dir=str(trash_dir), import_readme=True)
        try:
            app.setup("readme-test")

            root_docs = app.store.tree(0)["docs"]
            readme_docs = [doc for doc in root_docs if doc["name"] == "README.md"]
            check(
                "首次初始化自动导入 README.md",
                len(readme_docs) == 1 and readme_docs[0].get("ext") == ".md",
                readme_docs,
            )

            if readme_docs:
                info = app.prepare_doc_export(readme_docs[0]["id"])
                try:
                    with open(info["path"], "rb") as handle:
                        content = handle.read()
                finally:
                    app.cleanup_export(info)
                expected = (ROOT / "README.md").read_bytes()
                check(
                    "导入的 README.md 内容与项目文件一致",
                    content == expected,
                    (len(content), len(expected)),
                )
                readme_mtime = (ROOT / "README.md").stat().st_mtime
                check(
                    "首次导入 README.md 保留源文件更新时间",
                    abs(readme_docs[0].get("updated_at", 0) - readme_mtime) < 1e-3,
                    (readme_docs[0].get("updated_at"), readme_mtime),
                )
            else:
                check("导入的 README.md 内容与项目文件一致", False, "README 未导入")
        finally:
            app.store.close()

        app2 = App(str(data_dir), trash_dir=str(trash_dir), import_readme=True)
        try:
            try:
                app2.setup("readme-test")
                setup_rejected = False
            except Exception:
                setup_rejected = True
            root_docs = app2.store.tree(0)["docs"]
            count = len([doc for doc in root_docs if doc["name"] == "README.md"])
            check(
                "非首次初始化不会重复导入 README.md",
                setup_rejected and count == 1,
                {"setup_rejected": setup_rejected, "readme_count": count},
            )
        finally:
            app2.store.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run_trash_auto_clean_test(failures):
    """独立验证开启 TRASH_AUTO_CLEAN 后，后台线程会周期性清空回收站。"""
    def check(name, condition, detail=""):
        print(("PASS  " if condition else "FAIL  ") + name + (("  " + str(detail)) if detail else ""))
        if not condition:
            failures.append(name)

    work = Path(tempfile.mkdtemp(prefix="docspirit-trash-test-"))
    try:
        from server import App

        trash_dir = work / "trash"
        batch_dir = trash_dir / "20260101-000000-abcd1234" / "watch-1-in"
        batch_dir.mkdir(parents=True)
        stale_file = batch_dir / "旧文件.txt"
        stale_file.write_text("stale\n", encoding="utf-8")
        app = App(
            str(work / "data"),
            trash_dir=str(trash_dir),
            import_readme=False,
            trash_auto_clean=True,
            trash_clean_interval=5,
        )
        try:
            app.start_trash_clean_loop()
            deadline = time.time() + 12
            cleaned = False
            while time.time() < deadline:
                if not stale_file.exists():
                    cleaned = True
                    break
                time.sleep(0.5)
            check("自动清空回收站周期任务生效", cleaned)
        finally:
            app.store.close()
    except Exception as exc:
        check("回收站自动清空测试执行", False, exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run_export_picker_fallback_test(failures):
    """系统目录选择器缺失时应返回可回退标记，并支持直接指定目标目录。"""
    def check(name, condition, detail=""):
        print(("PASS  " if condition else "FAIL  ") + name + (("  " + str(detail)) if detail else ""))
        if not condition:
            failures.append(name)

    work = Path(tempfile.mkdtemp(prefix="docspirit-export-picker-test-"))
    try:
        import server as server_module
        from server import App

        app = App(
            str(work / "data"),
            trash_dir=str(work / "trash"),
            import_readme=False,
        )
        original_run = server_module.subprocess.run

        def missing_picker(*args, **kwargs):
            raise FileNotFoundError("picker missing")

        try:
            app.setup("picker-test")
            doc = app.create_doc(None, "导出测试.txt")
            server_module.subprocess.run = missing_picker
            result = app.export_to_directory(
                {"doc_ids": [doc["id"]], "node_ids": []}
            )
            check(
                "系统选择器缺失时返回网页选择标记",
                result.get("picker_unavailable") is True
                and result.get("ok") is False,
                result,
            )

            target = work / "out"
            target.mkdir()
            result = app.export_to_directory(
                {
                    "doc_ids": [doc["id"]],
                    "node_ids": [],
                    "target": str(target),
                }
            )
            check(
                "网页目录选择可直接导出",
                result.get("ok") is True and result.get("exported") == 1
                and (target / "导出测试.txt").is_file(),
                result,
            )
        finally:
            server_module.subprocess.run = original_run
            app.store.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run_temp_cleanup_test(failures):
    """验证定时清理：清理遗留明文目录，跳过会话中、打开中和新目录。"""
    def check(name, condition, detail=""):
        print(("PASS  " if condition else "FAIL  ") + name + (("  " + str(detail)) if detail else ""))
        if not condition:
            failures.append(name)

    work = Path(tempfile.mkdtemp(prefix="docspirit-temp-clean-test-"))
    created = []
    handles = []
    app = None
    try:
        from server import App

        app = App(
            str(work / "data"),
            trash_dir=str(work / "trash"),
            no_open=True,
            import_readme=False,
        )
        app.setup("clean-test")

        def make_stale(prefix):
            path = Path(tempfile.mkdtemp(prefix=prefix))
            created.append(path)
            (path / "secret.txt").write_text("plain\n", encoding="utf-8")
            old = time.time() - 3600
            os.utime(path, (old, old))
            return path

        stale_dirs = [
            make_stale("docspirit-"),
            make_stale("docspirit-export-"),
            make_stale("docspirit-zip-"),
            make_stale("docspirit-zip-src-"),
        ]
        unrelated = make_stale("docspirit-test-")
        recent = Path(tempfile.mkdtemp(prefix="docspirit-export-"))
        created.append(recent)
        (recent / "new.txt").write_text("new\n", encoding="utf-8")

        doc = app.create_doc(None, "清理测试.txt")
        opened = app.open_doc(doc["id"])
        session_path = Path(opened["temp"])
        old = time.time() - 3600
        os.utime(session_path.parent, (old, old))

        busy_dir = make_stale("docspirit-export-")
        busy_file = busy_dir / "secret.txt"
        handles.append(open(busy_file, "rb"))

        removed = app.cleanup_stale_temp()
        check(
            "定时清理删除遗留明文临时目录",
            removed >= 4 and all(not path.exists() for path in stale_dirs),
            (removed, [str(path) for path in stale_dirs if path.exists()]),
        )
        check(
            "定时清理跳过正在编辑会话目录",
            session_path.is_file() and session_path.parent.exists(),
            str(session_path),
        )
        check(
            "定时清理跳过仍被打开的文件",
            busy_file.exists(),
            str(busy_file),
        )
        check(
            "定时清理跳过新建目录和无关目录",
            recent.exists() and unrelated.exists(),
            (recent.exists(), unrelated.exists()),
        )
        app.finish_edit_session(opened["edit_id"])
        check("清理测试会话正常关闭", not session_path.parent.exists())
    except Exception as exc:
        check("定时清理临时文件测试执行", False, exc)
    finally:
        for handle in handles:
            try:
                handle.close()
            except OSError:
                pass
        if app is not None:
            try:
                app.store.close()
            except Exception:
                pass
        for path in created:
            shutil.rmtree(path, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)


def run_fuzz_config_test(failures):
    """用独立服务验证 SERACH_METHOD=FUZZ 的配置解析与 API 行为。"""
    work = Path(tempfile.mkdtemp(prefix="docspirit-fuzz-test-"))
    data_dir = work / "data"
    config_path = work / "config.py"
    config_path.write_text(
        "WATCH_DIRS = []\n"
        "SUPPORTED_EXTENSIONS = ['.txt']\n"
        "SERACH_METHOD = 'FUZZ'\n"
        "WATCH_SCAN_INTERVAL_SECONDS = 7\n"
        "TEMP_CLEAN_INTERVAL_SECONDS = 45\n"
        "TRASH_AUTO_CLEAN_ENABLED = True\n"
        "TRASH_AUTO_CLEAN_INTERVAL_SECONDS = 45\n"
        "IMPORT_README_ON_FIRST_SETUP = False\n",
        encoding="utf-8",
    )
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
            "--config", str(config_path),
        ],
        cwd=str(ROOT),
        stdout=log,
        stderr=subprocess.STDOUT,
    )

    def check(name, condition, detail=""):
        print(("PASS  " if condition else "FAIL  ") + name + (("  " + str(detail)) if detail else ""))
        if not condition:
            failures.append(name)

    try:
        if not wait_ready(base):
            check("FUZZ 配置服务启动", False, log_path.read_text(errors="replace"))
            return
        request(base, "POST", "/api/setup", {"password": "test123"})
        upload(base, 0, "建设实施方案.txt", b"positive\n")
        upload(base, 0, "设计方案.txt", b"negative\n")
        status, scoped_folder = request(
            base, "POST", "/api/nodes", {"parent_id": 0, "name": "子范围"}
        )
        upload(
            base, scoped_folder["id"], "建设方案子目录.txt", b"scoped\n"
        )
        status, info = request(base, "GET", "/api/status")
        check("FUZZ 配置写入状态接口", info.get("search_method") == "FUZZ", info.get("search_method"))
        check(
            "监控扫描间隔从 config.py 读取",
            info.get("scan_interval") == 7,
            info.get("scan_interval"),
        )
        check(
            "临时清理间隔从 config.py 读取",
            info.get("temp_clean_interval") == 45,
            info.get("temp_clean_interval"),
        )
        check(
            "回收站自动清空配置从 config.py 读取",
            info.get("trash_auto_clean") is True and info.get("trash_clean_interval") == 45,
            (info.get("trash_auto_clean"), info.get("trash_clean_interval")),
        )
        status, result = request(
            base, "GET", "/api/search?q=" + urllib.parse.quote("建设方案") + "&limit=50"
        )
        names = [item["name"] for item in result.get("results", [])]
        check(
            "SERACH_METHOD=FUZZ 走子序列搜索",
            status == 200 and "建设实施方案.txt" in names
            and "设计方案.txt" not in names,
            names,
        )
        status, result = request(
            base,
            "GET",
            "/api/search?q=" + urllib.parse.quote("建设方案")
            + "&limit=50&node_id=" + str(scoped_folder["id"]),
        )
        scoped_names = [item["name"] for item in result.get("results", [])]
        check(
            "FUZZ 搜索限定当前目录及子目录",
            status == 200 and scoped_names == ["建设方案子目录.txt"],
            scoped_names,
        )
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
        shutil.rmtree(work, ignore_errors=True)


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
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    package_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    document_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>'
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", package_rels)
        archive.writestr("word/_rels/document.xml.rels", document_rels)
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


def make_pptx(path):
    presentation = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<p:sldIdLst><p:sldId id="256" r:id="rId1"/><p:sldId id="257" r:id="rId2"/></p:sldIdLst>'
        "</p:presentation>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
        'Target="slides/slide1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
        'Target="slides/slide2.xml"/>'
        "</Relationships>"
    )
    slide1 = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        "<p:cSld><p:spTree>"
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="标题"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
        "<p:txBody><a:p><a:r><a:rPr b=\"1\"/><a:t>PPTX 标题</a:t></a:r></a:p></p:txBody></p:sp>"
        '<p:sp><p:nvSpPr><p:cNvPr id="3" name="正文"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        "<p:txBody><a:p><a:pPr><a:buChar char=\"•\"/></a:pPr>"
        "<a:r><a:t>第一页正文</a:t></a:r></a:p>"
        "<a:p><a:r><a:rPr b=\"1\" i=\"1\"/><a:t>加粗斜体</a:t></a:r></a:p></p:txBody></p:sp>"
        "<p:graphicFrame><a:graphic><a:graphicData><a:tbl><a:tr><a:tc><a:txBody>"
        "<a:p><a:r><a:t>单元格</a:t></a:r></a:p></a:txBody></a:tc></a:tr></a:tbl>"
        "</a:graphicData></a:graphic></p:graphicFrame>"
        "</p:spTree></p:cSld></p:sld>"
    )
    slide2 = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        "<p:cSld><p:spTree>"
        '<p:sp><p:nvSpPr><p:cNvPr id="4" name="正文"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        "<p:txBody><a:p><a:r><a:t>第二页正文</a:t></a:r></a:p></p:txBody></p:sp>"
        "</p:spTree></p:cSld></p:sld>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        '<Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        '<Override PartName="/ppt/slides/slide2.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        "</Types>"
    )
    package_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
        "</Relationships>"
    )
    empty_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>'
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", package_rels)
        archive.writestr("ppt/presentation.xml", presentation)
        archive.writestr("ppt/_rels/presentation.xml.rels", rels)
        archive.writestr("ppt/slides/slide1.xml", slide1)
        archive.writestr("ppt/slides/slide2.xml", slide2)
        archive.writestr("ppt/slides/_rels/slide1.xml.rels", empty_rels)
        archive.writestr("ppt/slides/_rels/slide2.xml.rels", empty_rels)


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


def make_png(width=2, height=2):
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", binascii.crc32(kind + data) & 0xFFFFFFFF))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def png_size(blob):
    """从 PNG IHDR 块读取 (宽, 高)；非 PNG 返回 None。"""
    if len(blob) < 24 or blob[:8] != b"\x89PNG\r\n\x1a\n" or blob[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", blob[16:24])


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
        "SUPPORTED_EXTENSIONS = ['.docx', '.txt', '.xlsx', '.pdf', '.pptx', '.wps', '.et', '.dps', '.md', '.png']\n"
        "SHOW_SEARCH_SCORE = False\n"
        "SERACH_METHOD = 'RECALL_SORT'\n"
        "IMPORT_README_ON_FIRST_SETUP = False\n"
        "EDIT_MIN_SESSION_SECONDS = 3\n"
        "EDIT_CLOSE_GRACE_SECONDS = 0.3\n"
        "STATUS_POLL_INTERVAL_SECONDS = 4\n"
        % (str(watch_dir), str(existing_watch)),
        encoding="utf-8",
    )
    docx_path = work / "汇报.docx"
    make_docx(docx_path)
    xlsx_path = work / "数据.xlsx"
    make_xlsx(xlsx_path)
    pdf_path = work / "说明.pdf"
    make_pdf(pdf_path)
    pptx_path = work / "演示.pptx"
    make_pptx(pptx_path)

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
            and b'id="pickerNewBtn"' in html and b'id="pickerNewRow"' in html
            and b'id="editBtn"' in html and b'id="editBadge"' in html
            and b'id="batchTray"' in html,
        )
        status, js = request(base, "GET", "/app.js")
        check("独立 app.js 可访问", status == 200 and b"function openUploadDialog" in js and b"function enterBatchMode" in js and b"function docActionButtons" in js and b"function openEditSessionsDialog" in js and b"back-crumb" in js and b"boot()" in js)
        check("搜索打分显示开关已接入前端", b"state.showSearchScore" in js and b"no-score" in js)
        check(
            "非连续关键词高亮已接入前端",
            b"function matchRanges" in js and b"Array.from(needle)" in js,
        )
        check(
            "批量选择跨目录 / 搜索状态已接入前端",
            b"function currentViewBatchItems" in js and b"batch-enter-btn" in js
            and b"exclude_nodes" in js and b"function openBatchSelectionDialog" in js,
        )
        check(
            "搜索结果页可进入批量模式",
            b"if (results.length)" in js
            and b"toolbarButton('\xe6\x89\xb9\xe9\x87\x8f\xe6\x93\x8d\xe4\xbd\x9c', 'ghost', enterBatchMode)" in js,
        )
        check("PPTX / WPS 预览入口已接入前端", b"pptx" in js and b"wps" in js and b"dps" in js)
        excel_utils = (ROOT / "web" / "excel-preview-utils.js").read_bytes()
        check(
            "docx / pptx / xlsx 使用浏览器端预览库",
            b"docx.renderAsync" in js and b"PPTXjs.PptxViewer" in js
            and b"/preview?client=1" in js and b"ExcelJS.Workbook" in js
            and b"function buildExcelPreview" in excel_utils
            and b"inspectXlsxComplexity" in js,
        )
        vendor_files = (
            "web/vendor/jszip/jszip.min.js",
            "web/vendor/docx-preview/docx-preview.min.js",
            "web/vendor/pptxjs/pptxjs.umd.js",
            "web/vendor/pptxjs/pptxjs.css",
            "web/vendor/exceljs/exceljs.min.js",
            "web/excel-preview-utils.js",
        )
        check(
            "浏览器端预览依赖已随项目分发",
            all((ROOT / rel).is_file() and (ROOT / rel).stat().st_size > 1000 for rel in vendor_files),
        )
        icon_files = sorted(glob.glob(str(ROOT / "web" / "icons" / "*.png")))
        icon_sizes = [png_size(Path(p).read_bytes()) for p in icon_files]
        check(
            "格式图标已生成为 64x64 并随项目分发",
            len(icon_files) == 18 and all(size == (64, 64) for size in icon_sizes),
            (len(icon_files), icon_sizes),
        )
        status, icon_headers, icon_bytes = request_raw(base, "/icons/docx.png")
        check(
            "格式图标可通过静态服务访问",
            status == 200 and icon_headers.get("Content-Type") == "image/png"
            and png_size(icon_bytes) == (64, 64),
            (status, icon_headers.get("Content-Type")),
        )
        status, dir_headers, dir_bytes = request_raw(base, "/icons/dir.png")
        check(
            "文件夹图标可通过静态服务访问",
            status == 200 and dir_headers.get("Content-Type") == "image/png"
            and png_size(dir_bytes) == (64, 64),
            (status, dir_headers.get("Content-Type")),
        )
        status, css = request(base, "GET", "/style.css")
        check("独立 style.css 可访问", status == 200 and b"--accent" in css and b"scrollbar-width:none" in css)
        check(
            "搜索高亮使用独立强调色",
            b"--mark-bg" in css and b"background:var(--mark-bg)" in css,
        )
        check(
            "文档列表与搜索结果接入格式图标",
            b"function docIconUrl" in js and b"DOC_ICON_FILES" in js
            and b"function createDocIcon" in js
            and b"createDocIcon(result)" in js
            and b"row.append(icon, name, path" in js
            and b"doc-icon-image" in js and b".doc-icon-image" in css
            and b".result-row{display:grid;grid-template-columns:auto minmax(0,1fr) auto auto" in css,
        )
        check(
            "文件夹图标已接入前端",
            b"function setFolderIcon" in js and b"'/icons/dir.png'" in js
            and b".upload-item-icon.doc-icon-image" in css,
        )
        check(
            "批量选择托盘与目录锁定样式已接入",
            b".batch-tray" in css and b".folder-row.batch-locked" in css,
        )
        check(
            "文档列表支持按时间升降序且文件夹在前",
            b"docSortControl" in js
            and b"sortDocsByTime" in js
            and b"time_desc" in js
            and b"time_asc" in js
            and b"for (const node of nodes) list.appendChild(folderRow(node));" in js
            and b".sort-control" in css,
        )
        check(
            "文档大小与更新时间使用图标和差异化样式",
            b"doc-meta-icon" in js
            and b"doc-size-value" in js
            and b"doc-time-value" in js
            and b".doc-size-value" in css
            and b".doc-time-value" in css
            and b"--meta-size" in css
            and b"--meta-time" in css,
        )
        check(
            "新建文档与 Markdown 预览已接入前端",
            b"function openNewDocDialog" in js and b"markdown" in js
            and b".markdown-body" in css,
        )
        check(
            "纯文本页面编辑已接入前端",
            b"function editTextDoc" in js and b"function isTextEditable" in js
            and b"/text" in js and b".text-editor" in css,
        )
        check(
            "Markdown 实时预览与插入图片已接入前端",
            b"function isMarkdownEditable" in js and b"/api/markdown/render" in js
            and b"/api/assets?" in js and "插入图片".encode("utf-8") in js
            and b"text-editor-split" in js and b".text-editor-split" in css
            and b"img.md-image" in css,
        )
        check(
            "文档导出与搜索结果菜单已接入前端",
            b"function batchExport" in js and "导出到…".encode("utf-8") in js
            and b"function docMenuButton" in js and b"docMenuButton(result)" in js
            and b"batchExportBtn" in js and b"/api/export/directory" in js,
        )
        check(
            "文档列表显示大小和相对更新时间",
            b"function fmtRelativeTime" in js and b"updated_at" in js
            and b"doc-meta-size" in js and b"doc-meta-time" in js
            and b"doc-size-value" in js and b"doc-time-value" in js,
        )
        check(
            "回收站界面与导入提示已接入前端",
            b"function openTrashView" in js and b"/api/trash" in js
            and b"function emptyTrash" in js and b"/api/trash/empty" in js
            and b"function reimportTrashFile" in js and b"/api/trash/import" in js
            and "重新导入".encode("utf-8") in js
            and b"trashBtn" in js and b"trash-row" in js
            and "移动到回收站".encode("utf-8") in js
            and b".trash-row" in css and b".trash-hint-bar" in css,
        )
        check(
            "页面状态轮询间隔由后端配置控制",
            b"status_poll_interval" in js and b"}, 6000);" not in js,
        )
        check(
            "打开系统编辑文档后立即刷新编辑状态",
            b"    await refreshStatus();\n  } catch (err) {" in js,
        )
        check(
            "目录菜单包含导出入口",
            b"function openNodeMenu" in js and b"runExport([], [node.id])" in js,
        )
        check(
            "面包屑和工具栏固定、列表独立滚动",
            b"overflow:hidden;padding:16px 24px 0;display:flex;flex-direction:column" in css
            and b"gap:7px;flex:1;min-height:0;overflow:auto" in css,
        )
        check(
            "导出使用网页内服务器目录选择器",
            b"function chooseExportDirectory" in js and b"/api/export/browse" in js
            and b"/api/export/directory" in js and b"dir-picker" in js
            and b"showDirectoryPicker" not in js,
        )
        check(
            "导出目录选择器为横向双栏布局",
            b".modal-card.dir-picker-card" in css
            and b"grid-template-columns:230px minmax(0,1fr)" in css
            and b".dir-picker-side" in css and b".dir-picker-main" in css
            and b"dir-picker-shortcut" in js,
        )
        webmail_js = (ROOT / "extension" / "webmail-content.js")
        webmail_source = webmail_js.read_text(encoding="utf-8") if webmail_js.is_file() else ""
        check(
            "邮件助手扩展与前端桥接已接入",
            b"MAIL_BRIDGE_SOURCE" in js and "以邮件发送".encode("utf-8") in js
            and b"function sendByEmail" in js and b"batchEmailBtn" in js
            and (ROOT / "extension" / "manifest.json").is_file()
            and webmail_js.is_file() and b"input.uploadfile" in webmail_js.read_bytes(),
        )
        check(
            "邮件助手避免重复写信和重复注入附件",
            "document.querySelector('frameset')" in webmail_source
            and webmail_source.count("compose.el.click()") == 1
            and "markPendingHandled(pending)" in webmail_source,
        )
        background_js = (ROOT / "extension" / "background.js")
        background_source = background_js.read_text(encoding="utf-8") if background_js.is_file() else ""
        check(
            "批量操作提供压缩后以邮件发送入口",
            b"batchZipEmailBtn" in js and "压缩后以邮件发送".encode("utf-8") in js
            and b"function batchEmailZip" in js
            and "/api/export/zip" in background_source and "zipName" in background_source,
        )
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
            and ".xlsx" in extensions and ".pdf" in extensions and ".png" in extensions,
            extensions,
        )
        check("状态接口返回搜索打分显示配置", info.get("show_search_score") is False)
        check(
            "状态接口返回搜索方法",
            info.get("search_method") == "RECALL_SORT",
            info.get("search_method"),
        )
        check(
            "状态接口返回页面轮询间隔",
            info.get("status_poll_interval") == 4,
            info.get("status_poll_interval"),
        )
        check(
            "状态接口返回临时清理间隔",
            info.get("temp_clean_interval") == 300,
            info.get("temp_clean_interval"),
        )
        check(
            "状态接口返回回收站自动清空配置（默认关闭）",
            info.get("trash_auto_clean") is False and info.get("trash_clean_interval") == 7 * 24 * 3600,
            (info.get("trash_auto_clean"), info.get("trash_clean_interval")),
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
        pptx_bytes = pptx_path.read_bytes()
        status, doc7 = upload(base, project_id, "演示.pptx", pptx_bytes)
        check("上传 pptx", status == 200 and doc7["doc"]["ext"] == ".pptx", doc7)
        pptx_id = doc7["doc"]["id"]
        status, doc8 = upload(base, project_id, "兼容.wps", docx_bytes)
        check("上传 OOXML 兼容的 wps", status == 200 and doc8["doc"]["ext"] == ".wps", doc8)
        wps_docx_id = doc8["doc"]["id"]
        status, doc9 = upload(base, project_id, "原生.wps", b"not a zip")
        check("上传原生 wps", status == 200 and doc9["doc"]["ext"] == ".wps", doc9)
        native_wps_id = doc9["doc"]["id"]
        xlsx_bytes = xlsx_path.read_bytes()
        status, doc10 = upload(base, project_id, "兼容.et", xlsx_bytes)
        check("上传 OOXML 兼容的 et", status == 200 and doc10["doc"]["ext"] == ".et", doc10)
        et_id = doc10["doc"]["id"]
        status, doc11 = upload(base, project_id, "兼容.dps", pptx_bytes)
        check("上传 OOXML 兼容的 dps", status == 200 and doc11["doc"]["ext"] == ".dps", doc11)
        dps_id = doc11["doc"]["id"]
        long_name = "一代增强系统-应用服务平台-数据应用分系统建设实施方案汇报-子系统更改模板.txt"
        status, doc12 = upload(base, finance_id, long_name, "建设实施方案正文\n".encode("utf-8"))
        check("上传长文件名样例", status == 200 and doc12["doc"]["name"] == long_name, doc12)
        design_name = "面向仿真分析的数据治理与智能应用需求规格说明书与设计方案评审评审证明忆（公司级）.pdf"
        status, doc_design = upload(
            base, project_id, design_name, b"%PDF-1.4 design ranking fixture\n"
        )
        check("上传缺字对照样例", status == 200 and doc_design["doc"]["name"] == design_name, doc_design)
        status, doc4 = upload(base, project_id, "汇报.docx", docx_bytes)
        check("上传 docx", status == 200 and doc4["doc"]["ext"] == ".docx", doc4)
        docx_id = doc4["doc"]["id"]
        status, doc5 = upload(base, project_id, "数据.xlsx", xlsx_bytes)
        check("上传 xlsx", status == 200 and doc5["doc"]["ext"] == ".xlsx", doc5)
        xlsx_id = doc5["doc"]["id"]
        pdf_bytes = pdf_path.read_bytes()
        status, doc6 = upload(base, project_id, "说明.pdf", pdf_bytes)
        check("上传 pdf", status == 200 and doc6["doc"]["ext"] == ".pdf", doc6)
        pdf_id = doc6["doc"]["id"]
        png_bytes = make_png()
        status, image_doc = upload(base, project_id, "图片样例.png", png_bytes)
        check("上传图片", status == 200 and image_doc["doc"]["ext"] == ".png", image_doc)
        image_id = image_doc["doc"]["id"]

        # 目录上传过滤：隐藏/临时/非文档文件应被服务端拒绝。
        status, _ = upload(
            base, finance_id, "图片.xyz", b"not a document", rel_path="上传/图片.xyz"
        )
        check("目录上传拒绝非文档文件", status == 400)
        status, _ = upload(base, finance_id, "README", b"no extension")
        check("上传拒绝没有扩展名的文件", status == 400)
        status, _ = upload(base, finance_id, "图片.xyz", b"not a document")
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
        check("上传后的文档列表", sorted(finance_docs) == sorted(["2025年财务报告.txt", "说明.txt", long_name]), finance_docs)
        status, info = request(base, "GET", "/api/status")
        check("文档计数", info.get("docs") == 14, info.get("docs"))

        # ---------------------------------------------------- 加密落盘
        vault_files = glob.glob(str(data_dir / "vault" / "*.dsp"))
        needles = [b"SECRET-FINANCE-CONTENT", b"UNIQUE-MARKER-MD", b"PDF preview test", b"EDITED-BY-SYSTEM-APP", "财务报告".encode("utf-8"), "张三".encode("utf-8")]
        leak = False
        for path in vault_files:
            blob = open(path, "rb").read()
            if any(needle in blob for needle in needles) or not blob.startswith(b"DSP1"):
                leak = True
        check("保险库中无明文", len(vault_files) == 13 and not leak, len(vault_files))
        plain_images = glob.glob(str(data_dir / "vault" / "images" / "*.png"))
        check(
            "图片以明文保存且不生成 .dsp 密文",
            len(plain_images) == 1 and Path(plain_images[0]).read_bytes() == png_bytes,
            plain_images,
        )
        status, image_preview = request(base, "GET", "/api/docs/%d/preview" % image_id)
        check(
            "图片页面内预览",
            status == 200 and image_preview.get("kind") == "image"
            and image_preview.get("mime") == "image/png",
            image_preview,
        )
        status, headers, image_bytes = request_raw(
            base, "/api/docs/%d/image" % image_id
        )
        check(
            "图片接口直接返回原始字节",
            status == 200 and image_bytes == png_bytes
            and headers.get("Content-Type") == "image/png",
            (status, headers.get("Content-Type")),
        )
        status, image_open = request(base, "POST", "/api/docs/%d/open" % image_id, {})
        check(
            "图片直接使用明文文件打开，不创建编辑会话",
            status == 200 and image_open.get("no_writeback") is True
            and image_open.get("temp", "").endswith(".png"),
            image_open,
        )

        # ---------------------------------------------------- Markdown 全局图片资源
        png_sha = hashlib.sha256(png_bytes).hexdigest()
        status, asset1 = upload_asset(base, "插图.png", png_bytes)
        check(
            "Markdown 插图上传到全局资源库",
            status == 200 and asset1.get("asset", {}).get("sha256") == png_sha
            and asset1.get("asset", {}).get("url") == "/api/assets/" + png_sha
            and asset1.get("asset", {}).get("dedup") is False,
            asset1,
        )
        status, asset2 = upload_asset(base, "副本.jpg", png_bytes)
        check(
            "相同 SHA-256 图片直接复用",
            status == 200 and asset2.get("asset", {}).get("sha256") == png_sha
            and asset2.get("asset", {}).get("dedup") is True,
            asset2,
        )
        asset_files = glob.glob(str(data_dir / "assets" / (png_sha + ".*")))
        check(
            "全局图片资源按 SHA-256 只保存一份",
            len(asset_files) == 1 and Path(asset_files[0]).read_bytes() == png_bytes,
            asset_files,
        )
        status, asset_headers, asset_bytes = request_raw(
            base, "/api/assets/" + png_sha
        )
        check(
            "全局图片资源可被 Markdown 引用",
            status == 200 and asset_bytes == png_bytes
            and asset_headers.get("Content-Type") == "image/png",
            (status, asset_headers.get("Content-Type")),
        )
        status, _ = request(base, "GET", "/api/assets/" + "0" * 64)
        check("不存在的图片资源返回 404", status == 404)
        status, fake_asset = upload_asset(base, "伪装.png", b"not an image")
        check("插入图片拒绝伪装成图片的文件", status == 400, fake_asset)
        status, text_asset = upload_asset(base, "说明.txt", b"plain text")
        check("插入图片只支持图片文件", status == 400, text_asset)
        status, info = request(base, "GET", "/api/status")
        status, tree = request(base, "GET", "/api/tree?parent_id=0")
        status, search_result = request(
            base, "GET", "/api/search?q=" + urllib.parse.quote("插图") + "&limit=50"
        )
        check(
            "全局图片资源不出现在目录和搜索中",
            info.get("docs") == 14 and tree.get("docs") == []
            and all(item.get("name") not in ("插图.png", "副本.png", "副本.jpg")
                    for item in search_result.get("results", [])),
            (info.get("docs"), tree.get("docs"), search_result),
        )
        status, asset_markdown = request(
            base,
            "POST",
            "/api/markdown/render",
            {"text": "![资源图](/api/assets/%s)" % png_sha},
        )
        check(
            "Markdown 可渲染全局图片资源",
            status == 200
            and '<img class="md-image" src="/api/assets/%s"' % png_sha
            in asset_markdown.get("html", ""),
            asset_markdown,
        )

        # ---------------------------------------------------- 导出
        status, export_manifest = request(
            base,
            "POST",
            "/api/export/manifest",
            {"doc_ids": [doc1["doc"]["id"]], "node_ids": []},
        )
        check(
            "单文档导出清单",
            status == 200 and export_manifest.get("total") == 1
            and export_manifest["files"][0]["path"] == ["2025年财务报告.txt"],
            export_manifest,
        )
        status, folder_manifest = request(
            base,
            "POST",
            "/api/export/manifest",
            {"doc_ids": [], "node_ids": [finance_id]},
        )
        folder_files = folder_manifest.get("files", []) if isinstance(folder_manifest, dict) else []
        check(
            "文件夹导出清单保留层级",
            status == 200 and folder_files
            and all(item["path"][0] == "财务" for item in folder_files)
            and not any(item["name"] == "说明.pdf" for item in folder_files),
            [(item["name"], item["path"]) for item in folder_files],
        )
        status, finance_tree = request(base, "GET", "/api/tree?parent_id=%d" % finance_id)
        exchange_id = next(
            node["id"] for node in finance_tree.get("nodes", [])
            if node["name"] == "往来"
        )
        status, nested_folder_manifest = request(
            base,
            "POST",
            "/api/export/manifest",
            {"doc_ids": [], "node_ids": [exchange_id]},
        )
        nested_paths = [
            item["path"] for item in nested_folder_manifest.get("files", [])
        ]
        check(
            "导出选中文件夹从自身一级开始",
            status == 200 and nested_paths
            and all(path[0] == "往来" for path in nested_paths)
            and all("财务" not in path for path in nested_paths),
            nested_paths,
        )
        status, nested_doc_manifest = request(
            base,
            "POST",
            "/api/export/manifest",
            {"doc_ids": [doc3["doc"]["id"]], "node_ids": []},
        )
        nested_doc_paths = [
            item["path"] for item in nested_doc_manifest.get("files", [])
        ]
        check(
            "导出选中文件仅保留文件名",
            status == 200 and nested_doc_paths == [["说明.txt"]],
            nested_doc_paths,
        )
        status, export_headers, export_bytes = request_raw(
            base, "/api/docs/%d/export" % doc1["doc"]["id"]
        )
        check(
            "单文档导出返回原始内容",
            status == 200 and export_bytes == finance_report
            and "attachment" in (export_headers.get("Content-Disposition") or ""),
            (status, export_headers.get("Content-Disposition"), len(export_bytes)),
        )
        status, _, image_export = request_raw(
            base, "/api/docs/%d/export" % image_id
        )
        check(
            "图片导出返回明文原始字节",
            status == 200 and image_export == png_bytes,
            (status, len(image_export)),
        )
        status, zip_raw = request(
            base,
            "POST",
            "/api/export/zip",
            {"doc_ids": [doc1["doc"]["id"]], "node_ids": [], "name": "发送附件"},
        )
        zip_names = []
        zip_values = {}
        try:
            with zipfile.ZipFile(io.BytesIO(zip_raw)) as archive:
                zip_names = archive.namelist()
                zip_values = {name: archive.read(name) for name in zip_names}
        except Exception:
            pass
        check(
            "按文件名打包 zip 压缩包",
            status == 200 and zip_names == ["2025年财务报告.txt"]
            and zip_values.get("2025年财务报告.txt") == finance_report,
            (status, zip_names),
        )
        status, folder_zip_raw = request(
            base,
            "POST",
            "/api/export/zip",
            {"doc_ids": [], "node_ids": [finance_id], "name": "财务资料.zip"},
        )
        folder_zip_names = []
        try:
            with zipfile.ZipFile(io.BytesIO(folder_zip_raw)) as archive:
                folder_zip_names = archive.namelist()
        except Exception:
            pass
        check(
            "打包选中文件夹保留目录层级",
            status == 200 and folder_zip_names
            and all(name.startswith("财务/") for name in folder_zip_names),
            (status, folder_zip_names),
        )
        status, empty_zip = request(
            base,
            "POST",
            "/api/export/zip",
            {"doc_ids": [], "node_ids": [], "name": "空.zip"},
        )
        check("空选择打包返回 400", status == 400 and "error" in empty_zip, empty_zip)
        temp_root = Path(tempfile.gettempdir())
        temp_prefixes = ("docspirit-zip-", "docspirit-zip-src-", "docspirit-export-")
        def snapshot_mail_temp():
            names = set()
            for prefix in temp_prefixes:
                names.update(p.name for p in temp_root.glob(prefix + "*"))
            return names
        before_mail_temp = snapshot_mail_temp()
        status, _ = request(
            base,
            "POST",
            "/api/export/zip",
            {"doc_ids": [doc1["doc"]["id"]], "node_ids": [], "name": "清理检查.zip"},
        )
        status2, _ = request(base, "GET", "/api/docs/%d/export" % doc1["doc"]["id"])
        after_mail_temp = snapshot_mail_temp()
        check(
            "邮件附件读取完成后临时文件已清理",
            status == 200 and status2 == 200 and after_mail_temp == before_mail_temp,
            (after_mail_temp - before_mail_temp),
        )
        status, empty_manifest = request(
            base, "POST", "/api/export/manifest", {"doc_ids": [], "node_ids": []}
        )
        check(
            "空导出清单",
            status == 200 and empty_manifest.get("files") == [],
            empty_manifest,
        )
        status, invalid_manifest = request(
            base,
            "POST",
            "/api/export/manifest",
            {"doc_ids": [], "node_ids": [999999]},
        )
        check("导出不存在的文件夹返回 400", status == 400, invalid_manifest)
        status, no_open_export = request(
            base,
            "POST",
            "/api/export/directory",
            {"doc_ids": [doc1["doc"]["id"]], "node_ids": []},
        )
        check(
            "--no-open 模式不打开系统目录选择器",
            status == 400 and "no-open" in str(no_open_export),
            no_open_export,
        )
        status, browse_result = request(
            base, "POST", "/api/export/browse", {"path": str(work)}
        )
        check(
            "网页内目录浏览器列出子目录",
            status == 200 and browse_result.get("path") == str(work)
            and any(item.get("name") == "data" for item in browse_result.get("dirs", [])),
            browse_result,
        )
        export_target = work / "export-out"
        export_target.mkdir()
        status, target_export = request(
            base,
            "POST",
            "/api/export/directory",
            {
                "doc_ids": [doc1["doc"]["id"]],
                "node_ids": [],
                "target": str(export_target),
            },
        )
        check(
            "指定目标目录可直接导出",
            status == 200 and target_export.get("exported") == 1
            and (export_target / "2025年财务报告.txt").read_bytes() == finance_report,
            target_export,
        )
        status, missing_target = request(
            base,
            "POST",
            "/api/export/directory",
            {
                "doc_ids": [doc1["doc"]["id"]],
                "node_ids": [],
                "target": str(work / "does-not-exist"),
            },
        )
        check(
            "导出到不存在的目录返回 400",
            status == 400 and "不存在" in str(missing_target),
            missing_target,
        )

        # ---------------------------------------------------- 新建文档 / Markdown 预览
        created = {}
        for ext, name in (
            (".docx", "新建Word.docx"),
            (".pptx", "新建演示.pptx"),
            (".xlsx", "新建表格.xlsx"),
            (".txt", "新建文本.txt"),
            (".md", "新建Markdown.md"),
        ):
            status, result = request(
                base, "POST", "/api/docs", {"node_id": project_id, "name": name}
            )
            created[ext] = result.get("doc") if isinstance(result, dict) else None
            check(
                "新建文档：" + ext,
                status == 200 and created[ext] and created[ext].get("ext") == ext,
                result,
            )
        status, result = request(
            base, "POST", "/api/docs", {"node_id": project_id, "name": "新建文本.txt"}
        )
        check(
            "新建文档保存到指定目录",
            status == 200 and result["doc"]["node_id"] == project_id,
            result,
        )
        status, _ = request(
            base, "POST", "/api/docs", {"node_id": project_id, "name": "不支持.exe"}
        )
        check("新建文档拒绝不支持的类型", status == 400)
        status, _ = request(
            base, "POST", "/api/docs", {"node_id": project_id, "name": "没有扩展名"}
        )
        check("新建文档拒绝无扩展名", status == 400)

        if created.get(".docx"):
            status, result = request(
                base, "GET", "/api/docs/%d/preview" % created[".docx"]["id"]
            )
            check(
                "新建 docx 可预览",
                status == 200 and result.get("kind") == "docx" and "html" in result,
                result,
            )
            status, opened = request(
                base, "POST", "/api/docs/%d/open" % created[".docx"]["id"], {}
            )
            check(
                "新建文档可进入编辑会话",
                status == 200 and opened.get("edit_status") == "editing" and opened.get("temp"),
                opened,
            )
            if opened.get("edit_id"):
                status, finished = request(
                    base, "POST", "/api/edits/%s/finish" % opened["edit_id"], {}
                )
                check(
                    "新建文档关闭后回写并清理",
                    status == 200 and finished.get("status") == "saved"
                    and not os.path.exists(opened.get("temp") or ""),
                    finished,
                )
        if created.get(".pptx"):
            status, result = request(
                base, "GET", "/api/docs/%d/preview" % created[".pptx"]["id"]
            )
            check(
                "新建 pptx 可预览",
                status == 200 and result.get("kind") == "pptx"
                and "pptx-slide" in result.get("html", ""),
                result,
            )
        if created.get(".xlsx"):
            status, result = request(
                base, "GET", "/api/docs/%d/preview" % created[".xlsx"]["id"]
            )
            check(
                "新建 xlsx 可预览",
                status == 200 and result.get("kind") == "xlsx" and result.get("sheets"),
                result,
            )
        if created.get(".md"):
            status, result = request(
                base, "GET", "/api/docs/%d/preview" % created[".md"]["id"]
            )
            check(
                "新建 md 可预览",
                status == 200 and result.get("kind") == "markdown"
                and "空文档" in result.get("html", ""),
                result,
            )

        if created.get(".txt"):
            txt_id = created[".txt"]["id"]
            status, text_info = request(base, "GET", "/api/docs/%d/text" % txt_id)
            check(
                "纯文本页面编辑读取",
                status == 200 and text_info.get("text") == ""
                and text_info.get("node_id") == project_id
                and text_info.get("encoding") in ("utf-8", "utf-8-sig", "gb18030"),
                text_info,
            )
            saved_text = "第一行\n第二行\n"
            status, saved = request(
                base,
                "POST",
                "/api/docs/%d/text" % txt_id,
                {
                    "text": saved_text,
                    "encoding": text_info.get("encoding"),
                    "newline": text_info.get("newline"),
                },
            )
            check("纯文本页面保存", status == 200 and saved.get("size", 0) > 0, saved)
            status, text_info = request(base, "GET", "/api/docs/%d/text" % txt_id)
            check(
                "纯文本保存后内容一致",
                status == 200 and text_info.get("text") == saved_text,
                text_info,
            )
            status, project_tree = request(
                base, "GET", "/api/tree?parent_id=%d" % project_id
            )
            txt_row = next(
                (item for item in project_tree.get("docs", []) if item.get("id") == txt_id),
                {},
            )
            check(
                "纯文本保存后更新时间刷新",
                txt_row.get("updated_at", 0) > txt_row.get("created_at", 0),
                txt_row,
            )
            status, txt_preview = request(base, "GET", "/api/docs/%d/preview" % txt_id)
            check(
                "纯文本页面内预览",
                status == 200 and txt_preview.get("kind") == "text"
                and "plain-text-view" in txt_preview.get("html", "")
                and "第一行" in txt_preview.get("html", ""),
                txt_preview,
            )
            status, opened = request(base, "POST", "/api/docs/%d/open" % txt_id, {})
            status_text, locked_text = request(base, "GET", "/api/docs/%d/text" % txt_id)
            check(
                "系统编辑会话期间禁止页面编辑",
                status == 200 and status_text == 409,
                locked_text,
            )
            if opened.get("edit_id"):
                request(base, "POST", "/api/edits/%s/finish" % opened["edit_id"], {})
        if created.get(".md"):
            md_id = created[".md"]["id"]
            status, saved = request(
                base,
                "POST",
                "/api/docs/%d/text" % md_id,
                {
                    "text": "# 页面编辑标题\n\n**页面保存**\n",
                    "encoding": "utf-8",
                    "newline": "\n",
                },
            )
            check("Markdown 页面保存", status == 200 and saved.get("size", 0) > 0, saved)
            status, result = request(base, "GET", "/api/docs/%d/preview" % md_id)
            check(
                "Markdown 页面保存后可预览",
                status == 200 and result.get("kind") == "markdown"
                and "<h1>页面编辑标题</h1>" in result.get("html", "")
                and "<strong>页面保存</strong>" in result.get("html", ""),
                result,
            )
        if created.get(".docx"):
            status, result = request(
                base,
                "POST",
                "/api/docs/%d/text" % created[".docx"]["id"],
                {"text": "not text"},
            )
            check("非纯文本拒绝页面保存", status == 400, result)

        markdown_source = (
            "# Markdown 标题\n\n**粗体** 和 `inline code`\n\n"
            "行内公式 $E=mc^2$。\n\n"
            "$$\n\\frac{a}{b}\n$$\n\n"
            "![图片样例](/api/docs/%d/image)\n\n"
            "- 项目一\n- 项目二\n\n<script>alert(1)</script>\n" % image_id
        ).encode("utf-8")
        status, markdown_doc = upload(
            base, project_id, "Markdown预览样例.md", markdown_source
        )
        check("上传 Markdown 样例", status == 200, markdown_doc)
        status, result = request(
            base, "GET", "/api/docs/%d/preview" % markdown_doc["doc"]["id"]
        )
        markdown_html = result.get("html", "") if isinstance(result, dict) else ""
        check(
            "Markdown 页面内预览",
            status == 200 and result.get("kind") == "markdown"
            and "<h1>Markdown 标题</h1>" in markdown_html
            and "<strong>粗体</strong>" in markdown_html
            and "<code>inline code</code>" in markdown_html
            and "math-inline" in markdown_html and "math-frac" in markdown_html
            and "math-display" in markdown_html
            and '<img class="md-image" src="/api/docs/%d/image"' % image_id in markdown_html
            and "&lt;script&gt;" in markdown_html
            and "<script>" not in markdown_html,
            markdown_html,
        )
        status, live = request(
            base,
            "POST",
            "/api/markdown/render",
            {"text": "# 实时预览\n\n**未保存**\n\n![图](/api/docs/%d/image)" % image_id},
        )
        check(
            "未保存 Markdown 可实时渲染",
            status == 200 and "<h1>实时预览</h1>" in live.get("html", "")
            and "<strong>未保存</strong>" in live.get("html", "")
            and '<img class="md-image" src="/api/docs/%d/image"' % image_id in live.get("html", ""),
            live,
        )

        # ---------------------------------------------------- 搜索
        def search(query):
            return request(base, "GET", "/api/search?q=" + urllib.parse.quote(query) + "&limit=50")

        status, result = search("财务报告")
        check(
            "FTS/长词搜索",
            status == 200 and any("财务报告" in item["name"] for item in result["results"]),
            [(item["name"], item["score"]) for item in result.get("results", [])],
        )
        first_result = (result.get("results") or [{}])[0]
        check(
            "搜索结果包含文件大小和更新时间",
            first_result.get("updated_at", 0) > 0
            and first_result.get("size", 0) > 0,
            first_result,
        )
        status, result = search("财务")
        check(
            "短词搜索",
            status == 200 and any("财务" in item["name"] for item in result["results"]),
            [(item["name"], item["score"]) for item in result.get("results", [])],
        )
        status, result = search("建设方案")
        result_scores = {item["name"]: item["score"] for item in result.get("results", [])}
        check(
            "非连续关键词匹配",
            status == 200 and long_name in result_scores,
            [(item["name"], item["score"]) for item in result.get("results", [])],
        )
        check(
            "非连续完整命中优先于缺字局部命中",
            long_name in result_scores
            and design_name in result_scores
            and result_scores[long_name] > result_scores[design_name],
            {
                "建设实施方案": result_scores.get(long_name),
                "设计方案": result_scores.get(design_name),
            },
        )
        status, result = search("财午报告")
        check(
            "difflib 错字容错",
            status == 200 and any("财务报告" in item["name"] for item in result["results"]),
            [(item["name"], item["score"]) for item in result.get("results", [])],
        )
        status, result = request(
            base,
            "GET",
            "/api/search?q=" + urllib.parse.quote("说明") + "&limit=50&node_id=" + str(finance_id),
        )
        scoped_names = [item["name"] for item in result.get("results", [])]
        check(
            "搜索限定当前目录及子目录",
            status == 200 and "说明.txt" in scoped_names and "说明.pdf" not in scoped_names
            and all(finance_id in (item.get("path_ids") or [])
                    for item in result.get("results", [])),
            [(item["name"], item.get("path_ids")) for item in result.get("results", [])],
        )
        status, result = request(
            base,
            "GET",
            "/api/search?q=" + urllib.parse.quote("说明") + "&limit=50&node_id=" + str(project_id),
        )
        scoped_names = [item["name"] for item in result.get("results", [])]
        check(
            "搜索范围不包含其他目录",
            status == 200 and "说明.pdf" in scoped_names and "说明.txt" not in scoped_names,
            [(item["name"], item.get("path_ids")) for item in result.get("results", [])],
        )
        status, result = request(
            base,
            "GET",
            "/api/search?q=" + urllib.parse.quote("财务报告") + "&limit=50&node_id=" + str(project_id),
        )
        check(
            "当前目录无匹配时返回空结果",
            status == 200 and result.get("results") == [],
            result.get("results"),
        )
        status, result = request(
            base,
            "GET",
            "/api/search?q=" + urllib.parse.quote("说明") + "&limit=50&node_id=" + str(nested_id),
        )
        check(
            "子目录结果不反向包含父目录",
            status == 200 and result.get("results") == [],
            result.get("results"),
        )
        status, result = request(
            base,
            "GET",
            "/api/search?q=" + urllib.parse.quote("说明") + "&limit=50&node_id=0",
        )
        scoped_names = [item["name"] for item in result.get("results", [])]
        check(
            "根层级搜索覆盖全部子目录",
            status == 200 and "说明.txt" in scoped_names and "说明.pdf" in scoped_names
            and result.get("scope_node_id") == 0,
            [(item["name"], item.get("path_ids")) for item in result.get("results", [])],
        )
        status, result = request(
            base,
            "GET",
            "/api/search?q=" + urllib.parse.quote("说明")
            + "&limit=50&node_id=999999",
        )
        check("搜索不存在的当前层级返回 404", status == 404, result)
        # FUZZ 方法独立的打分回归：连续命中 > 分段命中 > 中间插入字符；
        # 缺少查询字符的“设计方案”不再命中。
        class StubStore:
            def __init__(self, names):
                self.rows = [
                    {
                        "id": index,
                        "node_id": 0,
                        "name": name,
                        "ext": Path(name).suffix,
                        "size": 0,
                        "created_at": 0.0,
                        "updated_at": 0.0,
                        "rank": None,
                    }
                    for index, name in enumerate(names, 1)
                ]

            def iter_docs(self, batch_size=2000, scope_node_id=None):
                return iter(self.rows)

            def node_paths(self, node_ids):
                return {}

            def node_id_paths(self, node_ids):
                return {}

            def descendant_node_ids(self, node_ids):
                return set()

        fuzz_names = [
            "2023年数据中心建设实施方案V2.docx",
            "设计方案.docx",
            "建设方案.docx",
            "建设-方案.docx",
        ]
        fuzz_engine = SearchEngine(StubStore(fuzz_names), method="FUZZ")
        status, fuzz_result = 200, fuzz_engine.search("建设方案", 50)
        fuzz_scores = {item["name"]: item["score"] for item in fuzz_result["results"]}
        check(
            "FUZZ 子序列匹配与排序",
            fuzz_scores.get("建设方案.docx") == 100
            and fuzz_scores.get("建设-方案.docx", 0) > fuzz_scores.get("2023年数据中心建设实施方案V2.docx", 0)
            and "设计方案.docx" not in fuzz_scores,
            [(item["name"], item["score"]) for item in fuzz_result["results"]],
        )
        check(
            "非法搜索方法回退默认值",
            normalize_search_method("not-a-method") == "RECALL_SORT",
            normalize_search_method("not-a-method"),
        )

        status, result = search("说明")
        check(
            "搜索结果包含完整层级路径",
            status == 200
            and any(
                item["name"] == "说明.txt"
                and item["path"][-2:] == ["财务", "往来"]
                and finance_id in (item.get("path_ids") or [])
                for item in result["results"]
            ),
            [(item["name"], item["path"], item.get("path_ids")) for item in result.get("results", [])],
        )
        status, result = request(
            base,
            "GET",
            "/api/search?q=" + urllib.parse.quote("财务报告")
            + "&limit=50&exclude_nodes=" + str(finance_id),
        )
        check(
            "搜索可通过 exclude_nodes 排除已选文件夹",
            status == 200 and result.get("results") == [],
            result.get("results"),
        )
        status, result = request(
            base,
            "GET",
            "/api/search?q=" + urllib.parse.quote("说明")
            + "&limit=50&exclude_nodes=" + str(finance_id),
        )
        check(
            "排除文件夹时保留其他目录的结果",
            status == 200
            and result.get("results")
            and all(
                finance_id not in (item.get("path_ids") or [])
                for item in result.get("results", [])
            ),
            [(item["name"], item.get("path_ids")) for item in result.get("results", [])],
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
        status, preview = request(base, "GET", "/api/docs/%d/preview" % pptx_id)
        pptx_html = preview.get("html", "") if isinstance(preview, dict) else ""
        check(
            "pptx 页面内预览",
            status == 200 and preview.get("kind") == "pptx"
            and "PPTX 标题" in pptx_html
            and "第一页正文" in pptx_html
            and "第二页正文" in pptx_html
            and "<strong>加粗斜体</strong>" in pptx_html
            and "单元格" in pptx_html
            and "<script" not in pptx_html.lower(),
            pptx_html[:180],
        )
        status, preview = request(base, "GET", "/api/docs/%d/preview" % wps_docx_id)
        wps_html = preview.get("html", "") if isinstance(preview, dict) else ""
        check(
            "OOXML 兼容的 wps 页面内预览",
            status == 200 and preview.get("kind") == "docx" and "预览标题" in wps_html,
            wps_html[:120],
        )
        status, preview = request(base, "GET", "/api/docs/%d/preview" % native_wps_id)
        check(
            "原生二进制 wps 返回友好提示",
            status == 400 and "WPS" in str(preview.get("error", "")),
            preview,
        )
        status, preview = request(base, "GET", "/api/docs/%d/preview" % et_id)
        et_sheets = preview.get("sheets", []) if isinstance(preview, dict) else []
        check(
            "OOXML 兼容的 et 页面内预览",
            status == 200 and preview.get("kind") == "xlsx"
            and "张三" in "".join(sheet.get("html", "") for sheet in et_sheets),
            preview,
        )
        status, preview = request(base, "GET", "/api/docs/%d/preview" % dps_id)
        check(
            "OOXML 兼容的 dps 页面内预览",
            status == 200 and preview.get("kind") == "pptx"
            and "PPTX 标题" in preview.get("html", ""),
            preview,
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
        for label, doc_id, expected_kind, source in (
            ("docx", docx_id, "docx", docx_bytes),
            ("pptx", pptx_id, "pptx", pptx_bytes),
            ("xlsx", xlsx_id, "xlsx", xlsx_bytes),
        ):
            status, client_preview = request(
                base, "GET", "/api/docs/%d/preview?client=1" % doc_id
            )
            raw_url = client_preview.get("raw_url", "") if isinstance(client_preview, dict) else ""
            check(
                "%s 浏览器端预览返回原始文件地址" % label,
                status == 200 and client_preview.get("client_only") is True
                and client_preview.get("kind") == expected_kind
                and raw_url == "/api/docs/%d/raw" % doc_id,
                client_preview,
            )
            status, headers, raw_body = request_raw(base, raw_url)
            check(
                "%s 原始文件接口返回相同内容" % label,
                status == 200 and raw_body == source,
                (status, headers.get("Content-Type"), len(raw_body)),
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
        status, txt_preview = request(base, "GET", "/api/docs/%d/preview" % doc1["doc"]["id"])
        check(
            "普通 txt 也可页面内预览",
            status == 200 and txt_preview.get("kind") == "text"
            and "SECRET-FINANCE-CONTENT" in txt_preview.get("html", ""),
            txt_preview,
        )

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
        edited_text = "EDITED-BY-SYSTEM-APP\n"
        opened_path.write_text(edited_text, encoding="utf-8")
        writeback_ok, writeback_info = wait_active_edits(base, 0, timeout=15)
        check(
            "编辑关闭后自动加密回写并清理临时文件",
            writeback_ok and not opened_path.exists() and not opened_path.parent.exists(),
            writeback_info,
        )
        status, reopened = request(base, "POST", "/api/docs/%d/open" % doc1["doc"]["id"], {})
        reopened_path = Path(reopened.get("temp", ""))
        check(
            "重新打开读取到加密回写后的内容",
            status == 200 and reopened_path.is_file()
            and reopened_path.read_text(encoding="utf-8") == edited_text,
            reopened,
        )
        status, _ = request(base, "POST", "/api/lock", {})
        check("有文档正在编辑时锁定被拒绝", status == 409)
        status, finished = request(
            base, "POST", "/api/edits/%s/finish" % reopened.get("edit_id"), {}
        )
        check("手动完成编辑并加密回写", status == 200, finished)
        finished_ok, finished_info = wait_active_edits(base, 0, timeout=10)
        check(
            "完成编辑后临时文件已清理",
            finished_ok and not reopened_path.exists() and not reopened_path.parent.exists(),
            finished_info,
        )

        # 并发打开同一文档时应复用同一个编辑会话，避免两份明文互相覆盖。
        doc2_id = doc2["doc"]["id"]
        opened_list = []
        lock = threading.Lock()
        def open_once():
            status, data = request(base, "POST", "/api/docs/%d/open" % doc2_id, {})
            if status == 200:
                with lock:
                    opened_list.append(data)
        threads = [threading.Thread(target=open_once) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        edit_ids = {item.get("edit_id") for item in opened_list if item.get("edit_id")}
        check(
            "同一文档并发打开复用一个编辑会话",
            len(opened_list) == 4 and len(edit_ids) == 1,
            opened_list,
        )
        if edit_ids:
            request(base, "POST", "/api/edits/%s/finish" % next(iter(edit_ids)), {})
        wait_active_edits(base, 0, timeout=10)

        # “另存为”产生的额外文件不能被临时目录清理误删。
        status, extra_opened = request(base, "POST", "/api/docs/%d/open" % doc2_id, {})
        extra_temp = Path(extra_opened.get("temp", ""))
        extra_file = extra_temp.parent / "另存为.txt"
        extra_file.write_text("SAVED-AS-COPY\n", encoding="utf-8")
        deadline = time.time() + 10
        extra_session = None
        while time.time() < deadline:
            status, edits = request(base, "GET", "/api/edits")
            extra_session = next(
                (item for item in edits.get("sessions", []) if item.get("doc_id") == doc2_id),
                None,
            )
            if extra_session and extra_session.get("status") == "error":
                break
            time.sleep(0.1)
        check(
            "另存为产生的额外文件被保留并报错",
            extra_file.exists() and extra_session is not None
            and extra_session.get("status") == "error",
            extra_session,
        )
        extra_file.unlink()
        if extra_session:
            request(base, "POST", "/api/edits/%s/finish" % extra_session["id"], {})
        extra_ok, extra_info = wait_active_edits(base, 0, timeout=10)
        check(
            "处理额外文件后可正常清理临时目录",
            extra_ok and not extra_temp.parent.exists(),
            extra_info,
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
        status, initial_ignored = request(
            base, "POST", "/api/tasks/ignore", {"task_ids": [initial_task]}
        )
        check(
            "忽略任务后源文件移入回收站",
            status == 200
            and initial_ignored.get("ignored") == 1
            and initial_ignored.get("moved") == 1
            and not (existing_watch / "existing.txt").exists(),
            initial_ignored,
        )
        status, tasks = request(base, "GET", "/api/tasks")
        check("清理 include_existing 产生的初始任务", status == 200 and tasks["tasks"] == [], tasks)
        request(base, "POST", "/api/trash/empty", {})

        new_file = watch_dir / "sub" / "new.txt"
        new_file.write_text("new watch content\n", encoding="utf-8")
        watch_mtime = 1609459200.5
        os.utime(new_file, (watch_mtime, watch_mtime))
        # 这些无关文件不应出现在扫描结果/任务里。
        (watch_dir / "not_doc.xyz").write_bytes(b"not a document")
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
        trash_dir.mkdir(exist_ok=True)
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
            imported_doc = next(
                (item for item in tree["docs"] if item["name"] == "renamed-new.txt"), None
            )
            check(
                "监控导入保留源文件更新时间",
                imported_doc is not None
                and abs(imported_doc.get("updated_at", 0) - watch_mtime) < 1e-3,
                imported_doc,
            )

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

        # ---------------------------------------------------- 回收站
        status, trash_info = request(base, "GET", "/api/trash")
        trash_files = trash_info.get("files", []) if isinstance(trash_info, dict) else []
        check(
            "回收站查看历史导入文件",
            status == 200
            and trash_info.get("count") == 2
            and trash_info.get("total_size") == sum(item["size"] for item in trash_files)
            and all(item["path"].endswith("sub/new.txt") for item in trash_files)
            and all(item.get("batch") for item in trash_files)
            and all(item.get("imported_at", 0) > 0 for item in trash_files)
            and trash_files[0]["imported_at"] >= trash_files[1]["imported_at"],
            trash_info,
        )
        status, emptied = request(base, "POST", "/api/trash/empty", {})
        check(
            "手动清空回收站",
            status == 200
            and emptied.get("removed_files") == 2
            and emptied.get("freed_bytes") == trash_info.get("total_size")
            and not any(trash_dir.rglob("*")),
            emptied,
        )
        status, trash_after = request(base, "GET", "/api/trash")
        check(
            "清空后回收站为空",
            status == 200 and trash_after.get("count") == 0 and trash_after.get("files") == [],
            trash_after,
        )

        second_file = watch_dir / "ignored.txt"
        second_file.write_text("ignore me\n", encoding="utf-8")
        ignore_mtime = 1609459300.25
        os.utime(second_file, (ignore_mtime, ignore_mtime))
        status, scanned = request(base, "POST", "/api/watch/%d/scan" % watch_id, {})
        check("再次扫描发现新文件", status == 200 and scanned.get("created") == 1, scanned)
        status, tasks = request(base, "GET", "/api/tasks")
        ignored_id = tasks["tasks"][0]["id"]
        status, ignored = request(base, "POST", "/api/tasks/ignore", {"task_ids": [ignored_id]})
        check(
            "忽略任务",
            status == 200 and ignored.get("ignored") == 1 and ignored.get("moved") == 1,
            ignored,
        )
        status, tasks = request(base, "GET", "/api/tasks")
        check("忽略后不再出现在活动任务", tasks["tasks"] == [])
        check("忽略任务后源文件移入回收站", not second_file.exists())
        status, trash_info = request(base, "GET", "/api/trash")
        ignored_trash = next(
            (item for item in trash_info.get("files", []) if item["name"] == "ignored.txt"),
            None,
        )
        check(
            "回收站可见被忽略的文件",
            status == 200
            and trash_info.get("count") == 1
            and ignored_trash is not None
            and ignored_trash["path"].endswith("ignored.txt"),
            trash_info,
        )
        if ignored_trash:
            status, reimported = request(
                base, "POST", "/api/trash/import",
                {"path": ignored_trash["path"], "node_id": project_id},
            )
            reimport_doc = reimported.get("doc", {}) if isinstance(reimported, dict) else {}
            check(
                "从回收站重新导入文件",
                status == 200
                and reimport_doc.get("name") == "ignored.txt"
                and reimport_doc.get("node_id") == project_id,
                reimported,
            )
            status, project_tree = request(base, "GET", "/api/tree?parent_id=%d" % project_id)
            reimport_item = next(
                (item for item in project_tree.get("docs", []) if item["name"] == "ignored.txt"),
                None,
            )
            check(
                "重新导入后文档保留源文件更新时间",
                reimport_item is not None
                and abs(reimport_item.get("updated_at", 0) - ignore_mtime) < 1e-3,
                reimport_item,
            )
            status, trash_after = request(base, "GET", "/api/trash")
            check(
                "重新导入后文件移出回收站",
                status == 200 and trash_after.get("count") == 0
                and not any(trash_dir.rglob("*")),
                trash_after,
            )
        status, invalid = request(
            base, "POST", "/api/trash/import", {"path": "../outside.txt"}
        )
        check("从回收站导入拒绝越界路径", status == 400, invalid)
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

        # ---------------------------------------------------- 导入保留源文件更新时间
        source_mtime = 1609459200.25
        status, mtime_upload = upload(
            base, 0, "保留源更新时间.txt", b"source file mtime\n", mtime=source_mtime
        )
        check(
            "上传接受源文件更新时间参数",
            status == 200 and mtime_upload.get("doc", {}).get("name") == "保留源更新时间.txt",
            mtime_upload,
        )
        status, root_tree = request(base, "GET", "/api/tree?parent_id=0")
        mtime_doc = next(
            (item for item in root_tree.get("docs", []) if item["name"] == "保留源更新时间.txt"),
            None,
        )
        check(
            "上传导入保留源文件更新时间",
            mtime_doc is not None
            and abs(mtime_doc.get("updated_at", 0) - source_mtime) < 1e-3
            and mtime_doc.get("created_at", 0) > source_mtime,
            mtime_doc,
        )
        status, invalid_mtime = upload(
            base, 0, "非法更新时间.txt", b"invalid mtime\n", mtime="not-a-number"
        )
        check("上传拒绝非法的更新时间参数", status == 400, invalid_mtime)
        status, negative_mtime = upload(
            base, 0, "负更新时间.txt", b"negative mtime\n", mtime=-1
        )
        check("上传拒绝非正数的更新时间参数", status == 400, negative_mtime)

        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        check(
            "服务日志记录启动与关键操作",
            all(
                tag in log_text
                for tag in (
                    "服务启动",
                    "[docspirit.auth]",
                    "[docspirit.doc]",
                    "[docspirit.edit]",
                    "[docspirit.export]",
                    "[docspirit.http]",
                )
            ),
        )
        check(
            "服务日志带时间戳与级别",
            bool(re.search(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} INFO \[docspirit\.app\]", log_text, re.M)),
        )

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
        shutil.rmtree(work, ignore_errors=True)

    run_readme_import_test(failures)
    run_export_picker_fallback_test(failures)
    run_temp_cleanup_test(failures)
    run_trash_auto_clean_test(failures)
    run_fuzz_config_test(failures)

    print()
    if failures:
        print("FAILED: %d 项未通过 -> %s" % (len(failures), ", ".join(failures)))
        return 1
    print("ALL PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
