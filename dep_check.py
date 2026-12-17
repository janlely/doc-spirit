#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Doc Spirit 依赖 / 环境自检脚本（单文件，可放到项目根目录直接运行）。

用途：在目标机器（如麒麟 V10 SP1 / aarch64）上确认项目能否运行，
并定位“cipher / preview / search / store 无法 import”的具体原因。

运行：
    python3 dep_check.py
    python3 dep_check.py --root /path/to/doc-spirit   # 脚本不在项目根目录时

脚本只做只读检查：不启动服务、不修改项目数据；功能自检使用临时目录。
"""

from __future__ import print_function

import os
import sys

if sys.version_info < (3, 5):
    sys.stderr.write("需要 Python 3.5+，当前是 %s\n" % sys.version.split()[0])
    sys.exit(2)

import argparse
import importlib
import io
import json
import platform
import shutil
import socket
import sqlite3
import tempfile
import traceback
import zipfile

REQUIRED_FILES = [
    "README.md",
    "cipher.py",
    "exporter.py",
    "mathrender.py",
    "newdoc.py",
    "preview.py",
    "search.py",
    "store.py",
    "server.py",
    "config.py",
    "web/index.html",
    "web/style.css",
    "web/app.js",
    "web/vendor/jszip/jszip.min.js",
    "web/vendor/docx-preview/docx-preview.min.js",
    "web/vendor/pptxjs/pptxjs.umd.js",
    "web/vendor/pptxjs/pptxjs.css",
    "web/vendor/exceljs/exceljs.min.js",
    "web/excel-preview-utils.js",
    "templates/blank.docx",
    "templates/blank.xlsx",
    "templates/blank.pptx",
    "extension/manifest.json",
    "extension/background.js",
    "extension/docspirit-content.js",
    "extension/webmail-content.js",
    "extension/webmail-main.js",
    "extension/options.html",
    "scripts/desktop-check.sh",
]
LOCAL_MODULES = ["cipher", "exporter", "mathrender", "newdoc", "preview", "search", "store", "server"]
STDLIB_MODULES = [
    "http.server",
    "sqlite3",
    "difflib",
    "zlib",
    "struct",
    "json",
    "mimetypes",
    "subprocess",
    "threading",
    "tempfile",
    "uuid",
    "zipfile",
    "xml.etree.ElementTree",
    "html",
    "io",
    "re",
    "shutil",
]
SHADOW_NAMES = [
    "json.py",
    "sqlite3.py",
    "http.py",
    "email.py",
    "random.py",
    "struct.py",
    "zlib.py",
    "html.py",
    "io.py",
    "os.py",
    "time.py",
    "uuid.py",
    "tempfile.py",
    "threading.py",
    "mimetypes.py",
    "difflib.py",
    "zipfile.py",
    "re.py",
    "subprocess.py",
    "importlib.py",
]

FAILURES = []
NOTES = []


def section(title):
    print("\n" + "-" * 62)
    print(title)
    print("-" * 62)


def fail(message):
    FAILURES.append(message)
    print("FAIL  " + message)


def ok(message):
    print("OK    " + message)


def note(message):
    NOTES.append(message)
    print("NOTE  " + message)


def looks_like_root(path):
    return all(os.path.isfile(os.path.join(path, name)) for name in REQUIRED_FILES[:5])


def find_root(explicit):
    here = os.path.dirname(os.path.abspath(__file__))
    cwd = os.getcwd()
    if explicit:
        path = os.path.abspath(explicit)
        if not looks_like_root(path):
            print("NOTE  指定的 --root 目录缺少项目文件: %s" % path)
        return path
    candidates = []
    candidates.extend([here, cwd])
    for base in (here, cwd):
        try:
            for name in sorted(os.listdir(base)):
                full = os.path.join(base, name)
                if os.path.isdir(full):
                    candidates.append(full)
        except OSError:
            pass
    candidates.append(os.path.dirname(here))
    seen = set()
    for candidate in candidates:
        real = os.path.realpath(candidate)
        if real in seen:
            continue
        seen.add(real)
        if looks_like_root(real):
            return real
    return here


def check_version():
    section("[1] Python 运行环境")
    print("版本      : %s" % sys.version.split()[0])
    print("解释器    : %s" % sys.executable)
    print("架构      : %s" % platform.machine())
    print("系统      : %s" % platform.platform())
    print("当前目录  : %s" % os.getcwd())
    print("脚本位置  : %s" % os.path.abspath(__file__))
    if sys.version_info < (3, 6):
        fail("Python 版本低于 3.6（建议 3.7+），请使用 python3 运行")
    else:
        ok("Python 版本满足要求")


def check_paths(root, explicit=None):
    section("[2] 项目文件")
    print("项目根目录: %s" % root)
    if root != os.path.dirname(os.path.abspath(__file__)):
        if explicit:
            note("使用 --root 指定的项目目录: %s" % root)
        else:
            note("脚本不在项目根目录，已自动定位到: %s" % root)
    for name in REQUIRED_FILES:
        path = os.path.join(root, name)
        if not os.path.isfile(path):
            fail("缺少文件: %s" % name)
            continue
        size = os.path.getsize(path)
        if size == 0:
            fail("文件为空: %s" % name)
        else:
            ok("%s (%d 字节)" % (name, size))
    manifest_path = os.path.join(root, "extension", "manifest.json")
    try:
        with open(manifest_path, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
        background = manifest.get("background") or {}
        if manifest.get("manifest_version") != 3 or not background.get("service_worker"):
            fail("浏览器扩展 manifest.json 不是有效的 MV3 配置")
        else:
            ok("浏览器扩展 manifest.json 有效")
    except Exception as exc:
        fail("浏览器扩展 manifest.json 无法读取: %s" % exc)
    for name in sorted(set(SHADOW_NAMES)):
        for base in (root, os.getcwd()):
            path = os.path.join(base, name)
            if os.path.isfile(path):
                fail("发现会遮蔽标准库的文件: %s（请改名或删除）" % path)


def check_stdlib():
    section("[3] 标准库依赖")
    for name in STDLIB_MODULES:
        try:
            importlib.import_module(name)
            ok(name)
        except Exception:
            fail("无法导入标准库模块: %s" % name)
            traceback.print_exc(file=sys.stdout)


def check_local_imports(root):
    section("[4] 项目模块导入")
    if root not in sys.path:
        sys.path.insert(0, root)
    print("sys.path[0] = %s" % sys.path[0])
    ok_modules = {}
    for name in LOCAL_MODULES:
        path = os.path.join(root, name + ".py")
        if not os.path.isfile(path):
            fail("跳过 %s：文件不存在" % name)
            continue
        try:
            sys.modules.pop(name, None)
            module = importlib.import_module(name)
            ok_modules[name] = module
            ok("%s -> %s" % (name, getattr(module, "__file__", "?")))
        except Exception:
            fail("import %s 失败" % name)
            traceback.print_exc(file=sys.stdout)
    if len(ok_modules) < len(LOCAL_MODULES):
        print()
        print("可能的排查方向：")
        print("  1. 必须用 python3 运行，不要用 python / python2")
        print("  2. 在项目根目录运行，或让脚本与 cipher.py 等文件放在同一目录")
        print("  3. 确认文件是完整复制过去的（不是 0 字节 / 只有 .pyc）")
        print("  4. 根据上面的 Traceback 定位缺失的标准库或不兼容语法")
    return ok_modules


def check_sqlite():
    section("[5] SQLite / FTS5")
    print("sqlite3 模块: OK")
    print("SQLite 版本 : %s" % sqlite3.sqlite_version)
    conn = sqlite3.connect(":memory:")
    fts5 = trigram = False
    try:
        conn.execute("CREATE VIRTUAL TABLE fts_probe USING fts5(x)")
        fts5 = True
    except sqlite3.OperationalError as exc:
        print("FTS5        : 不可用（%s）" % exc)
    if fts5:
        ok("FTS5 模块可用")
        try:
            conn.execute(
                "CREATE VIRTUAL TABLE trigram_probe USING fts5(x, tokenize='trigram')"
            )
            trigram = True
            ok("trigram 分词器可用（完整搜索模式）")
        except sqlite3.OperationalError as exc:
            print("trigram     : 不可用（%s）" % exc)
            note("SQLite 低于 3.34 时没有 trigram，搜索会自动改为 LIKE + difflib 兜底")
    else:
        note("没有 FTS5，搜索会自动改为 LIKE + difflib 兜底")
    conn.close()
    return fts5, trigram


def check_cipher():
    section("[6] 加密往返")
    try:
        import cipher

        provider = cipher.default_provider()
        key = provider.derive_key("dep-check")
        probe = b"docspirit-dep-check"

        if provider.decrypt_bytes(provider.encrypt_bytes(probe, key), key) != probe:
            fail("加密/解密结果不一致")
            return
        src_dir = tempfile.mkdtemp(prefix="dsp-dep-src-")
        dst_dir = tempfile.mkdtemp(prefix="dsp-dep-enc-")
        try:
            src = os.path.join(src_dir, "probe.txt")
            enc = os.path.join(dst_dir, "probe.dsp")
            dec = os.path.join(dst_dir, "probe.out")
            with open(src, "wb") as handle:
                handle.write(probe)
            provider.encrypt_stream(src, enc, key)
            provider.decrypt_stream(enc, dec, key)
            with open(dec, "rb") as handle:
                if handle.read() != probe:
                    fail("文件加密/解密结果不一致")
                    return
        finally:
            shutil.rmtree(src_dir, ignore_errors=True)
            shutil.rmtree(dst_dir, ignore_errors=True)
        ok("字节与文件加解密均正常")
    except Exception:
        fail("加密自检失败")
        traceback.print_exc(file=sys.stdout)


def check_store_search():
    section("[7] 数据层 / 搜索 / txt / docx / xlsx / pptx / Markdown / 图片预览 / 图片资源 / 导出")
    data_dir = tempfile.mkdtemp(prefix="dsp-dep-data-")
    src_dir = tempfile.mkdtemp(prefix="dsp-dep-sample-")
    store = None
    try:
        from store import Store
        from search import SearchEngine
        import cipher
        import newdoc
        import preview
        from mathrender import render_math

        store = Store(data_dir)
        ok("Store 初始化正常，索引模式: %s" % store.fts_mode)
        provider = cipher.default_provider()
        key = provider.derive_key("dep-check")
        sample_name = "2025年财务报告.txt"
        sample_data = "自检正文".encode("utf-8")
        doc = store.import_upload(
            io.BytesIO(sample_data), sample_name, None, "", provider, key, len(sample_data)
        )
        if not doc.get("id"):
            fail("上传自检文件失败（%s）" % doc)
        else:
            ok("上传 + 加密落盘正常")
        results = SearchEngine(store).search("财务报告")["results"]
        if any("财务报告" in item["name"] for item in results):
            ok("中文搜索正常")
        else:
            fail("中文搜索未命中")
        results = SearchEngine(store).search("财午报告")["results"]
        if any("财务报告" in item["name"] for item in results):
            ok("difflib 错字容错正常")
        else:
            fail("difflib 错字容错未命中")
        results = SearchEngine(store, method="FUZZ").search("财务报告")["results"]
        if any("财务报告" in item["name"] for item in results):
            ok("FUZZ 子序列搜索正常")
        else:
            fail("FUZZ 子序列搜索未命中")
        scope_node = store.create_node(None, "搜索范围")
        scoped_data = "范围自检".encode("utf-8")
        store.import_upload(
            io.BytesIO(scoped_data), "范围内文档.txt", scope_node["id"], "",
            provider, key, len(scoped_data),
        )
        results = SearchEngine(store).search(
            "范围内", scope_node_id=scope_node["id"]
        )["results"]
        if [item["name"] for item in results] == ["范围内文档.txt"]:
            ok("当前目录及子目录范围搜索正常")
        else:
            fail("当前目录范围搜索异常：%s" % results)

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr(
                "word/document.xml",
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body><w:p><w:r><w:t>预览自检</w:t></w:r></w:p></w:body></w:document>",
            )
        html = preview.render_docx(buf.getvalue())
        if "预览自检" in html:
            ok("docx 预览渲染正常")
        else:
            fail("docx 预览渲染结果异常")
        markdown_html = preview.render_markdown(
            "# 标题\n\n**粗体** 和 `<code>`\n\n$E=mc^2$\n".encode("utf-8")
        )
        if ("<h1>标题</h1>" in markdown_html and "<strong>粗体</strong>" in markdown_html
                and "math-inline" in markdown_html):
            ok("Markdown 预览 / 数学公式渲染正常")
        else:
            fail("Markdown 预览渲染结果异常")
        image_html = preview.render_markdown(
            "![图片](/api/docs/1/image)".encode("utf-8")
        )
        if '<img class="md-image" src="/api/docs/1/image"' in image_html:
            ok("Markdown 图片渲染正常")
        else:
            fail("Markdown 图片渲染结果异常")
        image_bytes = b"\x89PNG\r\n\x1a\ndep-check-image"
        image_doc = store.import_upload(
            io.BytesIO(image_bytes), "自检图片.png", None, "", provider, key, len(image_bytes)
        )
        image_row = store.get_doc(image_doc["id"])
        image_path = os.path.join(store.vault, image_row["vault_name"])
        if (image_row["vault_name"].startswith("images/")
                and os.path.isfile(image_path)
                and open(image_path, "rb").read() == image_bytes):
            ok("图片明文落盘正常")
        else:
            fail("图片未按预期明文落盘")
        docs_before_assets = store.doc_count()
        asset_bytes = b"\x89PNG\r\n\x1a\ndep-check-asset"
        asset1 = store.import_image_asset(io.BytesIO(asset_bytes), len(asset_bytes))
        asset2 = store.import_image_asset(io.BytesIO(asset_bytes), len(asset_bytes))
        asset_row = store.get_image_asset(asset1["sha256"])
        if (asset1["sha256"] == asset2["sha256"] and asset2["dedup"] is True
                and asset_row and open(asset_row["path"], "rb").read() == asset_bytes
                and store.doc_count() == docs_before_assets):
            ok("Markdown 图片资源按 SHA-256 去重且不进入文档目录")
        else:
            fail("Markdown 图片资源去重或隔离异常")
        try:
            store.import_image_asset(io.BytesIO(b"not an image"), 12)
        except ValueError:
            ok("Markdown 图片资源拒绝非图片内容")
        else:
            fail("Markdown 图片资源未拒绝非图片内容")
        from exporter import build_manifest, export_manifest
        export_target = tempfile.mkdtemp(prefix="dsp-dep-export-")
        manifest = build_manifest(store, doc_ids=[doc["id"]])
        export_result = export_manifest(
            store, manifest, export_target, provider, key
        )
        exported_path = os.path.join(export_target, sample_name)
        if (export_result["exported"] == 1
                and os.path.isfile(exported_path)
                and open(exported_path, "rb").read() == sample_data):
            ok("文档导出清单与解密写入正常")
        else:
            fail("文档导出异常：%s" % export_result)
        math_html = render_math(r"\frac{a}{b}")
        if "math-frac" in math_html:
            ok("LaTeX 公式渲染正常")
        else:
            fail("LaTeX 公式渲染结果异常")
        for ext in (".docx", ".xlsx", ".pptx"):
            data = newdoc.new_document_bytes(ext)
            if data.startswith(b"PK") and len(data) > 100:
                ok("新建 %s 模板正常" % ext)
            else:
                fail("新建 %s 模板异常" % ext)

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr(
                "xl/workbook.xml",
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<sheets><sheet name="自检" sheetId="1" r:id="rId1"/></sheets></workbook>',
            )
            archive.writestr(
                "xl/_rels/workbook.xml.rels",
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                'Target="worksheets/sheet1.xml"/></Relationships>',
            )
            archive.writestr(
                "xl/sharedStrings.xml",
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="1" uniqueCount="1">'
                "<si><t>xlsx预览自检</t></si></sst>",
            )
            archive.writestr(
                "xl/worksheets/sheet1.xml",
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                '<sheetData><row r="1"><c r="A1" t="s"><v>0</v></c></row></sheetData></worksheet>',
            )
        workbook = preview.render_xlsx(buf.getvalue())
        xlsx_html = "".join(sheet.get("html", "") for sheet in workbook.get("sheets", []))
        if "xlsx预览自检" in xlsx_html:
            ok("xlsx 预览渲染正常")
        else:
            fail("xlsx 预览渲染结果异常")

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr(
                "ppt/presentation.xml",
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst></p:presentation>',
            )
            archive.writestr(
                "ppt/_rels/presentation.xml.rels",
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
                'Target="slides/slide1.xml"/></Relationships>',
            )
            archive.writestr(
                "ppt/slides/slide1.xml",
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                "<p:cSld><p:spTree><p:sp><p:nvSpPr><p:cNvPr id=\"2\" name=\"正文\"/>"
                "<p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:txBody><a:p><a:r><a:t>pptx预览自检</a:t>"
                "</a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>",
            )
        pptx_html = preview.render_pptx(buf.getvalue())
        if "pptx预览自检" in pptx_html:
            ok("pptx 预览渲染正常")
        else:
            fail("pptx 预览渲染结果异常")
    except Exception:
        fail("数据层/搜索/预览自检失败")
        traceback.print_exc(file=sys.stdout)
    finally:
        if store is not None:
            try:
                store.close()
            except Exception:
                pass
        shutil.rmtree(data_dir, ignore_errors=True)
        shutil.rmtree(src_dir, ignore_errors=True)


def check_runtime():
    section("[8] 运行时环境")
    if sys.platform.startswith("linux"):
        opener = shutil.which("xdg-open") or shutil.which("gio")
        if opener:
            ok("系统打开命令: %s" % opener)
        else:
            note("未找到 xdg-open / gio；docx 仍可在网页内预览，但“用系统程序打开”不可用")
    elif sys.platform == "darwin":
        ok("系统打开命令: open")
    elif os.name == "nt":
        ok("系统打开命令: os.startfile")
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", 8765))
            ok("默认端口 8765 可用")
        except OSError:
            note("默认端口 8765 已被占用；可用 --port 指定其他端口")
        finally:
            sock.close()
    except Exception:
        pass
    print("文件系统编码: %s" % sys.getfilesystemencoding())
    print("标准输出编码: %s" % getattr(sys.stdout, "encoding", "?"))
    try:
        "中文".encode(sys.getfilesystemencoding())
    except Exception:
        fail("文件系统编码无法处理中文文件名，请检查 locale（建议 zh_CN.UTF-8）")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Doc Spirit 依赖与环境自检")
    parser.add_argument("--root", help="项目根目录（默认自动查找）")
    args = parser.parse_args(argv)

    print("=" * 62)
    print(" Doc Spirit 依赖 / 环境自检")
    print("=" * 62)

    check_version()
    root = find_root(args.root)
    check_paths(root, args.root)
    check_stdlib()
    check_local_imports(root)
    check_sqlite()
    check_cipher()
    check_store_search()
    check_runtime()

    section("结论")
    if FAILURES:
        print("发现 %d 个问题：" % len(FAILURES))
        for item in FAILURES:
            print("  - %s" % item)
        print("\n请根据上面的 Traceback 修复；如仍无法定位，把完整输出发回。")
        return 1
    print("依赖自检全部通过，可以在本机运行：python3 server.py")
    for item in NOTES:
        print("提示：%s" % item)
    return 0


if __name__ == "__main__":
    sys.exit(main())
