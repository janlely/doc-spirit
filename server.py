#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Doc Spirit 服务入口。

职责：HTTP 路由、静态文件、解锁状态、上传、层级/文档管理、
监控目录任务编排。算法见 cipher.py，数据层见 store.py，搜索见 search.py。
"""

import argparse
import hashlib
import io
import json
import logging
import math
import mimetypes
import os
import re
import runpy
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, quote, urlparse

try:  # Python 3.7+
    from http.server import ThreadingHTTPServer
except ImportError:  # Python 3.6
    from http.server import ThreadingMixIn

    class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
        daemon_threads = True
        allow_reuse_address = True

from cipher import CipherError, VERIFY_TOKEN, default_provider, get_provider
from exporter import build_manifest, build_zip, export_manifest
from newdoc import is_creatable_extension, new_document_bytes
from preview import (
    PreviewError, render_docx, render_markdown, render_pptx, render_text,
    render_wps_document, render_wps_presentation, render_wps_spreadsheet,
    render_xlsx,
)
from search import SearchEngine, normalize_search_method
from store import IMAGE_EXTENSIONS, SourceChangedError, Store

APP_NAME = "Doc Spirit"
APP_VERSION = "1.4.1"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_ROOT = os.path.join(BASE_DIR, "web")

LOG_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"
LOG_DATEFMT = "%Y-%m-%d %H:%M:%S"


def configure_logging(level="INFO"):
    """配置服务日志：统一输出到 stderr，由 systemd / 终端负责落盘。"""
    root = logging.getLogger("docspirit")
    if not root.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter(LOG_FORMAT, LOG_DATEFMT))
        root.addHandler(handler)
    if isinstance(level, str):
        resolved = logging.getLevelName(level.upper())
        level = resolved if isinstance(resolved, int) else logging.INFO
    root.setLevel(level)
    root.propagate = False
    return root


def _logger(name):
    return logging.getLogger("docspirit." + name)


configure_logging()
_log_app = _logger("app")
_log_auth = _logger("auth")
_log_http = _logger("http")
_log_doc = _logger("doc")
_log_edit = _logger("edit")
_log_export = _logger("export")
_log_watch = _logger("watch")
_log_job = _logger("job")
_log_temp = _logger("temp-clean")
_log_trash = _logger("trash")

API_NODE = re.compile(r"^/api/nodes/(\d+)$")
API_DOC = re.compile(r"^/api/docs/(\d+)$")
API_DOC_OPEN = re.compile(r"^/api/docs/(\d+)/open$")
API_DOC_PREVIEW = re.compile(r"^/api/docs/(\d+)/preview$")
API_DOC_RAW = re.compile(r"^/api/docs/(\d+)/raw$")
API_DOC_TEXT = re.compile(r"^/api/docs/(\d+)/text$")
API_DOC_PDF = re.compile(r"^/api/docs/(\d+)/pdf$")
API_DOC_EXPORT = re.compile(r"^/api/docs/(\d+)/export$")
API_DOC_IMAGE = re.compile(r"^/api/docs/(\d+)/image$")
API_MARKDOWN_RENDER = re.compile(r"^/api/markdown/render$")
API_ASSET = re.compile(r"^/api/assets/([0-9a-f]{64})$")

TEXT_EDIT_EXTENSIONS = (".txt", ".md", ".markdown")
TEXT_EDIT_MAX_BYTES = 5 * 1024 * 1024
TEXT_EDIT_ENCODINGS = ("utf-8", "utf-8-sig", "gb18030")

MARKDOWN_ASSET_MAX_BYTES = 50 * 1024 * 1024

DOCX_PREVIEW_EXTENSIONS = (".docx", ".wps", ".wpt")
XLSX_PREVIEW_EXTENSIONS = (".xlsx", ".xlsm", ".et", ".ett")
PPTX_PREVIEW_EXTENSIONS = (
    ".pptx", ".pptm", ".ppsx", ".ppsm", ".potx", ".potm",
    ".dps", ".dpt",
)
CLIENT_PREVIEW_EXTENSIONS = (
    DOCX_PREVIEW_EXTENSIONS + XLSX_PREVIEW_EXTENSIONS + PPTX_PREVIEW_EXTENSIONS
)

# 定时清理临时目录时只匹配本服务创建的目录名（前缀 + tempfile 的 8 位随机后缀）。
STALE_TEMP_DIR_NAME = re.compile(
    r"^docspirit-(?:export-|zip-src-|zip-)?[A-Za-z0-9_]{8}$"
)
# 新建不久的临时目录先跳过，避免与正在进行的解密/打包请求竞争。
TEMP_CLEAN_GRACE_SECONDS = 30.0

IMAGE_MIME_MAP = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".tiff": "image/tiff",
    ".tif": "image/tiff",
}


def _image_mime(ext):
    return IMAGE_MIME_MAP.get(ext, "application/octet-stream")


def is_plain_image_row(row):
    return Store.is_plain_image(row["ext"] if "ext" in row.keys() else "")

API_WATCH_SCAN = re.compile(r"^/api/watch/(\d+)/scan$")
API_TASK = re.compile(r"^/api/tasks/(\d+)$")
API_EDIT_FINISH = re.compile(r"^/api/edits/([0-9a-f]+)/finish$")


class ApiError(Exception):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


class DirectoryPickerUnavailable(Exception):
    """系统目录选择器不可用；前端可改用网页内目录浏览。"""


class UploadIncomplete(IOError):
    pass


class BoundedReader:
    """只读取 Content-Length 指定的字节，供上传流式加密使用。"""

    def __init__(self, rfile, length):
        self.rfile = rfile
        self.remaining = length

    def read(self, size=-1):
        if self.remaining <= 0:
            return b""
        if size is None or size < 0 or size > self.remaining:
            size = self.remaining
        data = self.rfile.read(size)
        if not data:
            raise UploadIncomplete("上传数据不完整")
        self.remaining -= len(data)
        return data


class Job:
    def __init__(self, job_id, kind, total):
        self.id = job_id
        self.kind = kind
        self.status = "running"
        self.total = total
        self.done = 0
        self.failed = 0
        self.current = ""
        self.errors = []
        self.result = None
        self.created_at = time.time()
        self.updated_at = self.created_at

    def snapshot(self):
        return {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "total": self.total,
            "done": self.done,
            "failed": self.failed,
            "current": self.current,
            "errors": list(self.errors),
            "result": self.result,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class App:
    def __init__(self, data_dir, timeout=600, no_open=False, search_mode="auto",
                 scan_interval=30, max_upload_mb=2048, watch_dirs=None,
                 document_extensions=None, trash_dir=None, show_search_score=True,
                 search_method="RECALL_SORT",
                 edit_close_grace=4.0, edit_min_session=15.0,
                 edit_unobserved_timeout=600.0, import_readme=True,
                 status_poll_interval=3.0, temp_clean_interval=300,
                 trash_auto_clean=False, trash_clean_interval=7 * 24 * 3600):
        self.store = Store(
            data_dir,
            search_mode=search_mode,
            document_extensions=document_extensions,
            trash_dir=trash_dir,
        )
        self.watch_dirs = watch_dirs or []
        self.show_search_score = bool(show_search_score)
        self.search_method = normalize_search_method(search_method)
        self.search = SearchEngine(self.store, method=self.search_method)
        self.timeout = max(30, int(timeout))
        self.no_open = no_open
        self.scan_interval = max(5, int(scan_interval))
        self.max_upload_bytes = max(1, int(max_upload_mb)) * 1024 * 1024

        self.provider = default_provider()
        self.key = None
        self.last_active = 0.0
        self.state_lock = threading.Lock()
        self.edit_lock = threading.Lock()
        self.edit_sessions = {}
        self.edit_doc_locks = {}
        self.active_edits = 0
        self.edit_close_grace = max(0.5, float(edit_close_grace))
        self.edit_min_session = max(0.0, float(edit_min_session))
        self.edit_unobserved_timeout = max(0.0, float(edit_unobserved_timeout))
        self.status_poll_interval = max(1.0, float(status_poll_interval))
        self.temp_clean_interval = max(5, int(temp_clean_interval))
        self.trash_auto_clean = bool(trash_auto_clean)
        self.trash_clean_interval = max(5, int(trash_clean_interval))
        self.protected_temp_dirs = set()
        self.protected_temp_lock = threading.Lock()
        self.import_readme = bool(import_readme)
        self.jobs = {}
        self.jobs_lock = threading.Lock()
        self.active_jobs = 0
        self.active_uploads = 0
        self.scan_lock = threading.Lock()

        self.verifier = self.store.get_meta("verifier")
        cipher_id = self.store.get_meta("cipher_id")
        if self.verifier and cipher_id:
            try:
                self.provider = get_provider(int(cipher_id))
            except (ValueError, CipherError):
                self.provider = default_provider()

    # ------------------------------------------------------------ 状态
    def is_busy(self):
        with self.state_lock:
            return self.active_jobs > 0 or self.active_uploads > 0 or self.active_edits > 0

    def _maybe_lock(self):
        expired = False
        with self.state_lock:
            busy = self.active_jobs > 0 or self.active_uploads > 0 or self.active_edits > 0
            if not busy and self.key is not None and (time.time() - self.last_active) > self.timeout:
                self.key = None
                expired = True
        if expired:
            _log_auth.info("闲置超过 %d 秒，文档库已自动锁定", self.timeout)
            self.cleanup_temp()

    def is_unlocked(self):
        self._maybe_lock()
        with self.state_lock:
            return self.key is not None

    def touch(self):
        with self.state_lock:
            if self.key is not None:
                self.last_active = time.time()

    def status(self):
        self._maybe_lock()
        with self.state_lock:
            unlocked = self.key is not None
            active_jobs = self.active_jobs
            active_uploads = self.active_uploads
            active_edits = self.active_edits
        with self.edit_lock:
            edit_errors = sum(
                1 for session in self.edit_sessions.values() if session.get("status") == "error"
            )
            readonly_edits = sum(
                1 for session in self.edit_sessions.values() if session.get("no_writeback")
            )
        active_edits = max(0, active_edits - readonly_edits)
        return {
            "app": APP_NAME,
            "version": APP_VERSION,
            "initialized": bool(self.verifier),
            "locked": not unlocked,
            "docs": self.store.doc_count(),
            "pending_tasks": self.store.pending_task_count(),
            "cipher": self.provider.name,
            "search": self.store.fts_mode,
            "doc_extensions": list(self.store.document_extensions),
            "show_search_score": self.show_search_score,
            "search_method": self.search_method,
            "python": sys.version.split()[0],
            "sqlite": sqlite3.sqlite_version,
            "timeout": self.timeout,
            "scan_interval": self.scan_interval,
            "status_poll_interval": self.status_poll_interval,
            "temp_clean_interval": self.temp_clean_interval,
            "trash_auto_clean": self.trash_auto_clean,
            "trash_clean_interval": self.trash_clean_interval,
            "active_jobs": active_jobs,
            "active_uploads": active_uploads,
            "active_edits": active_edits,
            "edit_errors": edit_errors,
        }

    # ------------------------------------------------------------ 密码
    def setup(self, password):
        if self.verifier:
            raise ApiError("已经初始化过了")
        if not password:
            raise ApiError("密码不能为空")
        provider = default_provider()
        key = provider.derive_key(password)
        verifier = provider.encrypt_bytes(VERIFY_TOKEN, key).hex()
        self.store.set_meta("cipher_id", str(provider.id))
        self.store.set_meta("verifier", verifier)
        self.provider = provider
        self.verifier = verifier
        result = self._unlock_with_key(key)
        self._import_readme_on_first_setup(key)
        _log_auth.info("文档库已初始化：%s", self.store.data_dir)
        return result

    def _import_readme_on_first_setup(self, key):
        """首次初始化时把项目 README.md 放到“全部文档”下。

        已有数据库不会走到 setup()，所以升级安装不会重复添加。导入失败只
        记录警告，不影响首次设置密码。
        """
        if not self.import_readme:
            return
        try:
            if any(doc["name"] == "README.md" for doc in self.store.tree(0)["docs"]):
                return
        except Exception:
            pass
        path = os.path.join(BASE_DIR, "README.md")
        if not os.path.isfile(path):
            return
        try:
            with open(path, "rb") as handle:
                data = handle.read()
                source_mtime = os.fstat(handle.fileno()).st_mtime
            if data:
                self.store.import_upload(
                    io.BytesIO(data), "README.md", 0, "", self.provider, key,
                    updated_at=source_mtime,
                )
        except Exception as exc:
            _log_auth.warning("无法导入 README.md：%s", exc)

    def unlock(self, password):
        if not self.verifier:
            raise ApiError("尚未设置主密码")
        if not password:
            raise ApiError("密码不能为空")
        key = self.provider.derive_key(password)
        try:
            if self.provider.decrypt_bytes(bytes.fromhex(self.verifier), key) != VERIFY_TOKEN:
                raise CipherError("密码错误")
        except (CipherError, ValueError):
            _log_auth.warning("解锁失败：主密码错误")
            raise ApiError("密码错误", 401)
        return self._unlock_with_key(key)

    def _unlock_with_key(self, key):
        with self.state_lock:
            self.key = key
            self.last_active = time.time()
        _log_auth.info("文档库已解锁")
        return {"ok": True, "locked": False}

    def lock(self):
        if self.is_busy():
            raise ApiError("有文档正在编辑或有上传/导入任务进行中，请完成后再锁定", 409)
        with self.state_lock:
            self.key = None
        self.cleanup_temp()
        _log_auth.info("文档库已手动锁定")
        return {"ok": True, "locked": True}

    def cleanup_temp(self):
        """结束所有编辑会话；正常流程应在编辑器关闭后自动完成。"""
        with self.edit_lock:
            sessions = list(self.edit_sessions.values())
        if sessions:
            _log_edit.info("正在结束 %d 个打开/编辑会话", len(sessions))
        for session in sessions:
            self._finalize_edit_session(session, manual=True)

    def _protect_temp_dir(self, path):
        if not path:
            return
        with self.protected_temp_lock:
            self.protected_temp_dirs.add(os.path.realpath(path))

    def _release_temp_dir(self, path):
        if not path:
            return
        with self.protected_temp_lock:
            self.protected_temp_dirs.discard(os.path.realpath(path))

    def _discard_temp_dir(self, path):
        self._release_temp_dir(path)
        if path:
            shutil.rmtree(path, ignore_errors=True)

    def _temp_dir_in_use(self, temp_dir):
        """目录被任意进程打开、或存在编辑器锁文件时视为正在使用。"""
        try:
            entries = os.listdir(temp_dir)
        except OSError:
            return False
        for entry in entries:
            lower = entry.lower()
            if (
                lower.startswith(".~lock.")
                or lower.startswith("~$")
                or lower.endswith((".swp", ".swo", ".swx", ".lock"))
            ):
                return True
        if self._path_in_use(temp_dir):
            return True
        for dirpath, _dirnames, filenames in os.walk(temp_dir):
            for name in filenames:
                if self._path_in_use(os.path.join(dirpath, name)):
                    return True
        return False

    def cleanup_stale_temp(self):
        """清理系统临时目录里遗留的明文临时目录。

        跳过正在编辑/等待回写的会话目录、仍在处理的导出/打包目录，以及
        仍被任何进程打开（或存在编辑器锁文件）的目录。
        """
        protected = set()
        with self.edit_lock:
            for session in self.edit_sessions.values():
                temp_dir = session.get("temp_dir")
                if temp_dir:
                    protected.add(os.path.realpath(temp_dir))
        with self.protected_temp_lock:
            protected.update(self.protected_temp_dirs)
        try:
            entries = list(os.scandir(tempfile.gettempdir()))
        except OSError:
            return 0
        now = time.time()
        removed = 0
        for entry in entries:
            if not STALE_TEMP_DIR_NAME.match(entry.name):
                continue
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                stat = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if now - stat.st_mtime < TEMP_CLEAN_GRACE_SECONDS:
                continue
            path = os.path.realpath(entry.path)
            if path in protected or self._temp_dir_in_use(path):
                continue
            try:
                shutil.rmtree(path)
                removed += 1
            except FileNotFoundError:
                pass
            except OSError as exc:
                _log_temp.warning("清理失败 %s：%s", path, exc)
        if removed:
            _log_temp.info("定时清理临时文件：删除 %d 个遗留目录", removed)
        return removed

    # ------------------------------------------------------------ 回收站
    def list_trash(self):
        """查看回收站：监控目录导入后移入的历史源文件。"""
        result = self.store.list_trash()
        result["auto_clean"] = {
            "enabled": self.trash_auto_clean,
            "interval": self.trash_clean_interval,
        }
        return result

    def empty_trash(self):
        """手动清空回收站。"""
        result = self.store.empty_trash()
        if result.get("errors"):
            _log_trash.warning(
                "清空回收站部分失败：%s", "；".join(result["errors"])[:500]
            )
        _log_trash.info(
            "清空回收站：删除 %d 个文件，释放 %d 字节",
            result.get("removed_files", 0),
            result.get("freed_bytes", 0),
        )
        self.touch()
        return result

    def import_trash_file(self, payload):
        """从回收站重新导入文件到指定层级（未指定则导入“全部文档”）。"""
        key = self._current_key()
        rel_path = str(payload.get("path") or "")
        raw_node = payload.get("node_id")
        node_id = None
        if raw_node not in (None, 0, "0", ""):
            try:
                node_id = int(raw_node)
            except (TypeError, ValueError):
                raise ApiError("node_id 无效")
        doc = self.store.import_trash_file(
            rel_path, node_id, self.provider, key
        )
        _log_trash.info(
            "从回收站重新导入：%s -> 文档 #%s（%s 字节）",
            rel_path,
            doc.get("id"),
            doc.get("size"),
        )
        self.touch()
        return {"ok": True, "doc": doc}

    def start_trash_clean_loop(self):
        """按 config.py 配置的周期自动清空回收站；默认关闭。"""
        if not self.trash_auto_clean:
            return

        def loop():
            while True:
                time.sleep(self.trash_clean_interval)
                try:
                    result = self.store.empty_trash()
                    if result.get("removed_files"):
                        _log_trash.info(
                            "自动清空回收站：删除 %d 个文件，释放 %d 字节",
                            result["removed_files"],
                            result["freed_bytes"],
                        )
                except Exception as exc:  # pragma: no cover - 防御
                    _log_trash.exception("自动清空回收站异常：%s", exc)

        threading.Thread(target=loop, daemon=True).start()

    def _current_key(self):
        with self.state_lock:
            key = self.key
        if key is None:
            raise ApiError("未解锁", 401)
        return key

    # ------------------------------------------------------------ 节点 / 文档
    def create_node(self, parent_id, name):
        result = self.store.create_node(parent_id, name)
        _log_doc.info(
            "创建文件夹 #%s：%s（父层级 %s）",
            result.get("id"),
            result.get("name"),
            parent_id if parent_id else "根",
        )
        self.touch()
        return result

    def update_node(self, node_id, payload):
        result = None
        actions = []
        if "name" in payload:
            result = self.store.rename_node(node_id, str(payload.get("name") or ""))
            actions.append("重命名")
        if "parent_id" in payload:
            parent_id = payload.get("parent_id")
            parent_id = int(parent_id) if parent_id not in (None, 0, "0") else None
            result = self.store.move_node(node_id, parent_id)
            actions.append("移动")
        if result is None:
            raise ApiError("没有可更新的字段")
        _log_doc.info("更新文件夹 #%s（%s）：%s", node_id, "、".join(actions), result.get("name", ""))
        self.touch()
        return result

    def delete_node(self, node_id):
        result = self.store.delete_node(node_id)
        _log_doc.info("删除文件夹 #%s：%s", node_id, result)
        self.touch()
        return result

    def update_doc(self, doc_id, payload):
        result = None
        actions = []
        if "name" in payload:
            result = self.store.rename_doc(doc_id, str(payload.get("name") or ""))
            actions.append("重命名")
        if "node_id" in payload:
            node_id = payload.get("node_id")
            node_id = int(node_id) if node_id not in (None, 0, "0") else None
            result = self.store.move_doc(doc_id, node_id)
            actions.append("移动")
        if result is None:
            raise ApiError("没有可更新的字段")
        _log_doc.info("更新文档 #%s（%s）：%s", doc_id, "、".join(actions), result.get("name", ""))
        self.touch()
        return result

    def delete_doc(self, doc_id):
        result = self.store.delete_doc(doc_id)
        _log_doc.info("删除文档 #%s", doc_id)
        self.touch()
        return result

    # ------------------------------------------------------------ 上传 / 打开
    def create_doc(self, node_id, name):
        key = self._current_key()
        safe_name = (name or "").strip()
        if not safe_name:
            raise ApiError("文件名不能为空")
        if "/" in safe_name or "\\" in safe_name or "\x00" in safe_name:
            raise ApiError("文件名不能包含路径分隔符")
        ext = os.path.splitext(safe_name)[1].lower()
        if not is_creatable_extension(ext):
            raise ApiError("不支持新建该类型的文档：%s" % (ext or "无扩展名"))
        try:
            data = new_document_bytes(ext)
        except ValueError as exc:
            raise ApiError(str(exc))
        try:
            doc = self.store.import_upload(
                io.BytesIO(data), safe_name, node_id, "", self.provider, key, len(data)
            )
        except ValueError as exc:
            raise ApiError(str(exc))
        _log_doc.info("新建文档 #%s：%s（层级 %s）", doc.get("id"), doc.get("name"), node_id if node_id else "根")
        self.touch()
        return doc

    def upload_doc(self, reader, name, node_id, rel_path, expected_size, updated_at=None):
        key = self._current_key()
        with self.state_lock:
            self.active_uploads += 1
        try:
            doc = self.store.import_upload(
                reader, name, node_id, rel_path, self.provider, key, expected_size,
                updated_at=updated_at,
            )
        except Exception as exc:
            _log_doc.warning("上传文档失败：%s（%s 字节）：%s", name, expected_size, exc)
            raise
        finally:
            with self.state_lock:
                self.active_uploads -= 1
        _log_doc.info(
            "上传文档 #%s：%s（%s 字节，层级 %s%s）",
            doc.get("id"),
            doc.get("name"),
            doc.get("size", expected_size),
            node_id if node_id else "根",
            ("，相对路径 %s" % rel_path) if rel_path else "",
        )
        self.touch()
        return doc

    def upload_image_asset(self, reader, name, expected_size):
        """Markdown 插图：只接收图片，保存到全局资源目录并按 SHA-256 去重。"""
        self._current_key()
        if expected_size > MARKDOWN_ASSET_MAX_BYTES:
            raise ApiError(
                "图片超过 %d MB，暂不支持插入" % (MARKDOWN_ASSET_MAX_BYTES // 1024 // 1024),
                413,
            )
        with self.state_lock:
            self.active_uploads += 1
        try:
            asset = self.store.import_image_asset(reader, expected_size)
        except ValueError as exc:
            raise ApiError(str(exc))
        finally:
            with self.state_lock:
                self.active_uploads -= 1
        asset["url"] = "/api/assets/" + asset["sha256"]
        asset["name"] = os.path.basename(name or "") or ("image" + asset["ext"])
        _log_doc.info(
            "上传图片资源：%s（%s 字节，sha256=%s…）",
            asset["name"],
            expected_size,
            asset["sha256"][:12],
        )
        self.touch()
        return {"ok": True, "asset": asset}

    def get_image_asset(self, sha256):
        self._current_key()
        asset = self.store.get_image_asset(sha256)
        if not asset:
            raise ApiError("图片资源不存在", 404)
        try:
            if os.path.getsize(asset["path"]) > MARKDOWN_ASSET_MAX_BYTES:
                raise ApiError("图片资源过大", 413)
            with open(asset["path"], "rb") as handle:
                data = handle.read()
        except OSError:
            raise ApiError("图片资源不存在", 404)
        self.touch()
        return data, _image_mime(asset["ext"]), sha256

    def _edit_doc_lock(self, doc_id):
        with self.edit_lock:
            lock = self.edit_doc_locks.get(doc_id)
            if lock is None:
                lock = threading.Lock()
                self.edit_doc_locks[doc_id] = lock
            return lock

    def open_doc(self, doc_id):
        # 同一文档的打开/创建编辑会话串行化，避免并发请求产生两份明文副本。
        with self._edit_doc_lock(doc_id):
            return self._open_doc_locked(doc_id)

    def _open_doc_locked(self, doc_id):
        self._current_key()
        row = self.store.get_doc(doc_id)
        if not row:
            raise ApiError("文档不存在", 404)
        safe_name = os.path.basename(row["name"]) or "document"

        if is_plain_image_row(row):
            image_path = os.path.join(self.store.vault, row["vault_name"])
            if not os.path.isfile(image_path):
                raise ApiError("图片文件缺失", 404)
            if self.no_open:
                self.touch()
                return {
                    "ok": True,
                    "name": safe_name,
                    "launched": False,
                    "temp": image_path,
                    "no_writeback": True,
                }
            try:
                self._launch(image_path)
                launched = True
            except Exception:
                launched = False
            self.touch()
            if not launched:
                _log_edit.warning("打开图片失败，未能调起系统默认程序：%s", safe_name)
                raise ApiError("未能调起系统默认程序")
            _log_edit.info("只读打开图片：%s", safe_name)
            return {
                "ok": True,
                "name": safe_name,
                "launched": True,
                "temp": None,
                "no_writeback": True,
            }

        existing = self._active_edit_for_doc(doc_id)
        if existing and not os.path.isfile(existing["temp_path"]):
            if not self._close_edit_session(existing, "missing"):
                raise ApiError("该文档存在未处理的编辑临时文件，请先在“编辑中”面板处理", 409)
            existing = None
        if existing:
            if existing["status"] == "saving":
                raise ApiError("文档正在加密回写，请稍后重试", 409)
            launched = False
            if not self.no_open:
                try:
                    self._launch(existing["temp_path"])
                    launched = True
                except Exception:
                    launched = False
            _log_edit.info(
                "复用打开的编辑会话：%s（session=%s，状态=%s）",
                existing["name"],
                existing["id"][:8],
                existing["status"],
            )
            self.touch()
            return {
                "ok": True,
                "name": existing["name"],
                "launched": launched,
                "temp": existing["temp_path"] if self.no_open else None,
                "edit_id": existing["id"],
                "edit_status": existing["status"],
                "edit_error": existing.get("error"),
                "no_writeback": bool(existing.get("no_writeback")),
            }

        with self.state_lock:
            if self.key is None:
                raise ApiError("未解锁", 401)
            key = self.key
            self.active_edits += 1

        is_pdf = (row["ext"] or "").lower() == ".pdf"
        temp_dir = None
        try:
            temp_dir = tempfile.mkdtemp(prefix="docspirit-")
            self._protect_temp_dir(temp_dir)
            try:
                os.chmod(temp_dir, 0o700)
            except OSError:
                pass
            temp_path = os.path.join(temp_dir, safe_name)
            try:
                self.provider.decrypt_stream(
                    os.path.join(self.store.vault, row["vault_name"]), temp_path, key
                )
            except CipherError:
                raise ApiError("解密失败：密码错误或文件已损坏")
            try:
                # PDF 默认只读打开：临时明文设为只读，关闭后直接清理，不回写。
                os.chmod(temp_path, 0o400 if is_pdf else 0o600)
            except OSError:
                pass
            baseline_hash = self._stable_file_hash(temp_path) or self._file_hash(temp_path)
            stat = os.stat(temp_path)
            session = {
                "id": uuid.uuid4().hex,
                "doc_id": doc_id,
                "name": safe_name,
                "temp_dir": temp_dir,
                "temp_path": temp_path,
                "baseline_hash": baseline_hash,
                "baseline_size": stat.st_size,
                "started_at": time.time(),
                "last_activity": time.time(),
                "last_sig": (stat.st_size, stat.st_mtime_ns),
                "status": "editing",
                "seen_active": False,
                "error": None,
                "no_writeback": is_pdf,
                "lock": threading.RLock(),
            }
            with self.edit_lock:
                self.edit_sessions[session["id"]] = session
        except Exception:
            if temp_dir:
                self._discard_temp_dir(temp_dir)
            with self.state_lock:
                self.active_edits = max(0, self.active_edits - 1)
            raise

        launched = False
        if not self.no_open:
            try:
                self._launch(temp_path)
                launched = True
            except Exception:
                launched = False
        if not self.no_open and not launched:
            _log_edit.warning("未能调起系统默认程序，已取消打开：%s", safe_name)
            self._close_edit_session(session, "canceled")
            self.touch()
            return {
                "ok": True,
                "name": safe_name,
                "launched": False,
                "temp": None,
            }

        _log_edit.info(
            "%s：%s（文档 #%s，session=%s）",
            "只读打开 PDF" if is_pdf else "打开文档编辑",
            safe_name,
            doc_id,
            session["id"][:8],
        )
        thread = threading.Thread(
            target=self._monitor_edit_session,
            args=(session,),
            name="edit-watch-%s" % session["id"],
            daemon=True,
        )
        session["thread"] = thread
        thread.start()
        self.touch()
        return {
            "ok": True,
            "name": safe_name,
            "launched": launched,
            "temp": temp_path if self.no_open else None,
            "edit_id": session["id"],
            "edit_status": "editing",
            "no_writeback": is_pdf,
        }

    # ------------------------------------------------------------ 编辑回写
    @staticmethod
    def _file_hash(path):
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()

    def _stable_file_hash(self, path):
        """文件在读取期间未变化时返回哈希，否则返回 None。"""
        for _ in range(3):
            before = os.stat(path)
            digest = self._file_hash(path)
            after = os.stat(path)
            if (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns):
                return digest
            time.sleep(0.1)
        return None

    @staticmethod
    def _linux_path_in_use(path):
        proc = "/proc"
        if not os.path.isdir(proc):
            return False
        target = os.path.realpath(path)
        needle = os.fsencode(path)
        uid = os.getuid() if hasattr(os, "getuid") else None
        try:
            pids = os.listdir(proc)
        except OSError:
            return False
        for pid in pids:
            if not pid.isdigit():
                continue
            base = os.path.join(proc, pid)
            if uid is not None:
                try:
                    if os.stat(base).st_uid != uid:
                        continue
                except OSError:
                    continue
            fd_dir = os.path.join(base, "fd")
            try:
                for fd in os.listdir(fd_dir):
                    try:
                        link = os.readlink(os.path.join(fd_dir, fd))
                    except OSError:
                        continue
                    if link.endswith(" (deleted)"):
                        link = link[:-10]
                    if os.path.realpath(link) == target:
                        return True
            except OSError:
                pass
            try:
                with open(os.path.join(base, "cmdline"), "rb") as handle:
                    if needle in handle.read():
                        return True
            except OSError:
                pass
        return False

    @staticmethod
    def _edit_lock_present(session):
        try:
            entries = os.listdir(session["temp_dir"])
        except OSError:
            return False
        name = session["name"].lower()
        known = {
            ".~lock." + name + "#",
            "~$" + name,
            "." + name + ".swp",
            "." + name + ".swo",
            "." + name + ".swx",
            "." + name + ".lock",
        }
        for entry in entries:
            lower = entry.lower()
            if lower == name:
                continue
            if lower in known or lower.startswith(".~lock.") or lower.startswith("~$"):
                return True
        return False

    def _edit_path_in_use(self, session):
        if self._edit_lock_present(session):
            return True
        return self._path_in_use(session["temp_path"])

    def _path_in_use(self, path):
        if os.path.isdir("/proc") and self._linux_path_in_use(path):
            return True
        if sys.platform == "darwin":
            lsof = shutil.which("lsof")
            if lsof:
                try:
                    result = subprocess.run(
                        [lsof, "-n", "-F", "n", "--", path],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        timeout=2,
                        check=False,
                    )
                    target = os.path.realpath(path)
                    for line in result.stdout.decode("utf-8", "replace").splitlines():
                        if line.startswith("n") and os.path.realpath(line[1:]) == target:
                            return True
                except Exception:
                    pass
        return False

    def _active_edit_for_doc(self, doc_id):
        with self.edit_lock:
            for session in self.edit_sessions.values():
                if session["doc_id"] == doc_id:
                    return session
        return None

    def _mark_edit_error(self, session, message):
        session["status"] = "error"
        session["error"] = message
        session["last_activity"] = time.time()
        _log_edit.warning(
            "编辑会话异常：%s（session=%s）：%s",
            session["name"],
            session["id"][:8],
            message,
        )

    def _unexpected_temp_files(self, session):
        """找出编辑器“另存为”等操作产生的额外文件，避免直接删除。"""
        try:
            entries = os.listdir(session["temp_dir"])
        except OSError:
            return []
        name = session["name"].lower()
        transient_suffixes = (".swp", ".swo", ".swx", ".lock", ".tmp", ".temp")
        unexpected = []
        for entry in entries:
            lower = entry.lower()
            if lower == name:
                continue
            if lower in (".ds_store", "thumbs.db"):
                continue
            if lower.startswith(".~lock.") or lower.startswith("~$"):
                continue
            # vim/Office 临时文件通常以原文件名开头，例如 .report.docx.swp、
            # report.docx.tmp；只放过这类文件，避免误删用户“另存为”的文件。
            if lower == name + "~":
                continue
            if lower.endswith(transient_suffixes) and (
                lower.startswith(name + ".") or lower.startswith("." + name + ".")
            ):
                continue
            unexpected.append(entry)
        return sorted(unexpected)

    def _close_edit_session(self, session, status="saved"):
        with session["lock"]:
            if session.get("closed"):
                return True
            extra = [] if session.get("no_writeback") else self._unexpected_temp_files(session)
            if extra:
                self._mark_edit_error(
                    session,
                    "临时目录中发现额外文件（可能来自“另存为”），已保留未清理：%s；目录：%s。"
                    "请先处理这些文件，再点击“重试加密回写”。" % ("、".join(extra), session["temp_dir"]),
                )
                return False
            try:
                shutil.rmtree(session["temp_dir"])
            except FileNotFoundError:
                pass
            except OSError as exc:
                self._mark_edit_error(session, "明文临时目录清理失败：%s" % exc)
                return False
            if os.path.exists(session["temp_dir"]):
                self._mark_edit_error(session, "明文临时目录清理失败：%s" % session["temp_dir"])
                return False
            session["closed"] = True
            session["status"] = status
            session["error"] = None
            session["finished_at"] = time.time()
            self._release_temp_dir(session["temp_dir"])
            if session.get("no_writeback"):
                _log_edit.info("只读打开已关闭并清理：%s（session=%s）", session["name"], session["id"][:8])
            else:
                _log_edit.info(
                    "编辑会话已关闭（%s）：%s（session=%s）",
                    status,
                    session["name"],
                    session["id"][:8],
                )
            with self.edit_lock:
                self.edit_sessions.pop(session["id"], None)
            with self.state_lock:
                self.active_edits = max(0, self.active_edits - 1)
            self.touch()
            return True

    def _finalize_edit_session(self, session, manual=False):
        if session.get("closed"):
            return True
        if session["status"] in ("saved", "canceled", "missing"):
            return True
        if session["status"] == "saving":
            return False
        if not session["lock"].acquire(False):
            return False
        try:
            if session.get("closed"):
                return True
            if session["status"] == "saving":
                return False
            session["status"] = "saving"
            if session.get("no_writeback"):
                return self._close_edit_session(session, "saved")
            path = session["temp_path"]
            if not os.path.isfile(path):
                if manual:
                    return self._close_edit_session(session, "missing")
                self._mark_edit_error(session, "明文临时文件已被移除，无法确认修改")
                return False
            try:
                current_hash = self._stable_file_hash(path)
            except OSError as exc:
                self._mark_edit_error(session, "读取临时文件失败：%s" % exc)
                return False
            if current_hash is None:
                session["status"] = "editing"
                session["last_activity"] = time.time()
                return False
            if current_hash == session["baseline_hash"]:
                return self._close_edit_session(session, "saved")
            try:
                key = self._current_key()
            except ApiError as exc:
                self._mark_edit_error(session, "文档库已锁定，无法加密回写：%s" % exc)
                return False
            try:
                self.store.write_back_doc(session["doc_id"], path, self.provider, key)
            except SourceChangedError:
                session["status"] = "editing"
                session["last_activity"] = time.time()
                return False
            except ValueError as exc:
                if "文档已被删除" in str(exc):
                    _log_edit.warning(
                        "文档已被删除，取消写回并清理：%s（文档 #%s，session=%s）",
                        session["name"],
                        session["doc_id"],
                        session["id"][:8],
                    )
                    return self._close_edit_session(session, "canceled")
                self._mark_edit_error(session, "加密回写失败：%s" % exc)
                return False
            except Exception as exc:
                self._mark_edit_error(session, "加密回写失败：%s" % exc)
                return False
            _log_edit.info(
                "已加密回写：%s（文档 #%s，session=%s）",
                session["name"],
                session["doc_id"],
                session["id"][:8],
            )
            return self._close_edit_session(session, "saved")
        finally:
            session["lock"].release()

    def _monitor_edit_session(self, session):
        interval = min(1.0, max(0.05, self.edit_close_grace / 2.0))
        while True:
            time.sleep(interval)
            if session.get("closed") or session["status"] != "editing":
                return
            path = session["temp_path"]
            try:
                stat = os.stat(path)
            except OSError:
                if session.get("no_writeback"):
                    self._close_edit_session(session, "missing")
                    return
                self._mark_edit_error(session, "明文临时文件已被移除，无法写回")
                return
            signature = (stat.st_size, stat.st_mtime_ns)
            now = time.time()
            if signature != session["last_sig"]:
                session["last_sig"] = signature
                session["last_activity"] = now
                session["seen_active"] = True
            if self._edit_path_in_use(session):
                session["seen_active"] = True
                session["last_activity"] = now
                continue
            if now - session["started_at"] < self.edit_min_session:
                continue
            if now - session["last_activity"] < self.edit_close_grace:
                continue
            if not self.no_open and not session["seen_active"]:
                if self.edit_unobserved_timeout <= 0:
                    continue
                if now - session["started_at"] < self.edit_unobserved_timeout:
                    continue
            self._finalize_edit_session(session)
            if session["status"] != "editing":
                return

    def list_edit_sessions(self):
        with self.edit_lock:
            sessions = list(self.edit_sessions.values())
        labels = {"editing": "编辑中", "saving": "加密回写中", "error": "回写失败"}
        result = []
        for session in sessions:
            # PDF 只读打开不参与“编辑中”管理。
            if session.get("no_writeback"):
                continue
            result.append({
                "id": session["id"],
                "doc_id": session["doc_id"],
                "name": session["name"],
                "status": session["status"],
                "status_label": labels.get(session["status"], session["status"]),
                "error": session.get("error"),
                "started_at": session["started_at"],
                "last_activity": session["last_activity"],
            })
        result.sort(key=lambda item: item["started_at"])
        return {"sessions": result}

    def finish_edit_session(self, session_id):
        with self.edit_lock:
            session = self.edit_sessions.get(session_id)
        if not session:
            raise ApiError("编辑会话不存在", 404)
        if session["status"] == "saving":
            raise ApiError("正在加密回写，请稍后重试", 409)
        self._finalize_edit_session(session, manual=True)
        if session["status"] == "error":
            raise ApiError(session.get("error") or "加密回写失败")
        if session["status"] == "editing":
            raise ApiError("文件仍在变化，请关闭编辑器后再试", 409)
        self.touch()
        return {"ok": True, "status": session["status"]}

    def _decrypted_document(self, doc_id, max_bytes, action="页面内预览"):
        key = self._current_key()
        row = self.store.get_doc(doc_id)
        if not row:
            raise ApiError("文档不存在", 404)
        vault_path = os.path.join(self.store.vault, row["vault_name"])
        try:
            if os.path.getsize(vault_path) > max_bytes:
                raise ApiError("文件过大，暂不支持%s" % action)
            with open(vault_path, "rb") as handle:
                blob = handle.read()
        except OSError:
            raise ApiError("文档文件缺失", 404)
        if is_plain_image_row(row):
            return row, blob
        try:
            data = self.provider.decrypt_bytes(blob, key)
        except CipherError:
            raise ApiError("解密失败：密码错误或文件已损坏")
        return row, data

    def read_text_doc(self, doc_id):
        if self._active_edit_for_doc(doc_id):
            raise ApiError("该文档正在系统编辑器中打开，请先关闭编辑器或完成回写", 409)
        row, data = self._decrypted_document(doc_id, TEXT_EDIT_MAX_BYTES, "页面内编辑")
        ext = (row["ext"] or "").lower()
        if ext not in TEXT_EDIT_EXTENSIONS:
            raise ApiError("该文档不是可页面内编辑的纯文本")
        encoding = None
        if data.startswith(b"\xef\xbb\xbf"):
            encoding = "utf-8-sig"
        else:
            try:
                data.decode("utf-8")
                encoding = "utf-8"
            except UnicodeDecodeError:
                try:
                    data.decode("gb18030")
                    encoding = "gb18030"
                except UnicodeDecodeError:
                    raise ApiError("文本编码无法识别，暂不支持页面内编辑")
        text = data.decode(encoding)
        crlf = text.count("\r\n")
        lf = text.count("\n") - crlf
        newline = "\r\n" if crlf > lf else "\n"
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        self.touch()
        return {
            "ok": True,
            "id": row["id"],
            "node_id": row["node_id"] or 0,
            "name": row["name"],
            "size": row["size"],
            "encoding": encoding,
            "newline": newline,
            "text": text,
        }

    def save_text_doc(self, doc_id, payload):
        key = self._current_key()
        row = self.store.get_doc(doc_id)
        if not row:
            raise ApiError("文档不存在", 404)
        ext = (row["ext"] or "").lower()
        if ext not in TEXT_EDIT_EXTENSIONS:
            raise ApiError("该文档不是可页面内编辑的纯文本")
        if self._active_edit_for_doc(doc_id):
            raise ApiError("该文档正在系统编辑器中打开，请先关闭编辑器或完成回写", 409)
        text = payload.get("text")
        if not isinstance(text, str):
            raise ApiError("缺少文本内容")
        if "\x00" in text:
            raise ApiError("文本不能包含 NUL 字符")
        encoding = str(payload.get("encoding") or "utf-8").lower()
        if encoding not in TEXT_EDIT_ENCODINGS:
            encoding = "utf-8"
        newline = payload.get("newline")
        if newline not in ("\n", "\r\n"):
            newline = "\n"
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if newline == "\r\n":
            text = text.replace("\n", "\r\n")
        try:
            data = text.encode(encoding)
        except UnicodeEncodeError:
            raise ApiError("文本包含当前编码无法保存的字符")
        if len(data) > TEXT_EDIT_MAX_BYTES:
            raise ApiError("文本超过 5 MB，暂不支持页面内保存")
        try:
            result = self.store.replace_doc_bytes(doc_id, data, self.provider, key)
        except ValueError as exc:
            raise ApiError(str(exc))
        _log_doc.info("保存纯文本 #%s：%s（%d 字节，编码 %s）", doc_id, row["name"], len(data), encoding)
        self.touch()
        return {
            "ok": True,
            "id": doc_id,
            "size": result["size"],
            "encoding": encoding,
            "newline": newline,
        }

    def preview_doc(self, doc_id, client_only=False):
        self._current_key()
        row = self.store.get_doc(doc_id)
        if not row:
            raise ApiError("文档不存在", 404)
        ext = (row["ext"] or "").lower()
        docx_exts = DOCX_PREVIEW_EXTENSIONS
        xlsx_exts = XLSX_PREVIEW_EXTENSIONS
        pptx_exts = PPTX_PREVIEW_EXTENSIONS
        if client_only and ext in CLIENT_PREVIEW_EXTENSIONS:
            if ext in docx_exts:
                kind = "docx"
            elif ext in xlsx_exts:
                kind = "xlsx"
            else:
                kind = "pptx"
            self.touch()
            return {
                "ok": True,
                "kind": kind,
                "name": row["name"],
                "size": row["size"],
                "raw_url": "/api/docs/%d/raw" % doc_id,
                "client_only": True,
            }
        row, data = self._decrypted_document(doc_id, 50 * 1024 * 1024)
        if ext == ".txt":
            try:
                html = render_text(data)
            except PreviewError as exc:
                raise ApiError(str(exc))
            self.touch()
            return {
                "ok": True,
                "kind": "text",
                "name": row["name"],
                "html": html,
                "size": row["size"],
            }
        if ext in (".md", ".markdown"):
            try:
                html = render_markdown(data)
            except PreviewError as exc:
                raise ApiError(str(exc))
            self.touch()
            return {
                "ok": True,
                "kind": "markdown",
                "name": row["name"],
                "html": html,
                "size": row["size"],
            }
        if ext in docx_exts:
            try:
                if ext == ".docx":
                    html = render_docx(data)
                else:
                    html = render_wps_document(data)
            except PreviewError as exc:
                raise ApiError(str(exc))
            self.touch()
            return {
                "ok": True,
                "kind": "docx",
                "name": row["name"],
                "html": html,
                "size": row["size"],
                "wps_fallback": ext in (".wps", ".wpt"),
            }
        if ext in xlsx_exts:
            try:
                if ext in (".xlsx", ".xlsm"):
                    workbook = render_xlsx(data)
                else:
                    workbook = render_wps_spreadsheet(data)
            except PreviewError as exc:
                raise ApiError(str(exc))
            self.touch()
            return {
                "ok": True,
                "kind": "xlsx",
                "name": row["name"],
                "sheets": workbook["sheets"],
                "truncated_sheets": workbook.get("truncated_sheets", 0),
                "size": row["size"],
                "wps_fallback": ext in (".et", ".ett"),
            }
        if ext in pptx_exts:
            try:
                if ext in (".dps", ".dpt"):
                    html = render_wps_presentation(data)
                else:
                    html = render_pptx(data)
            except PreviewError as exc:
                raise ApiError(str(exc))
            self.touch()
            return {
                "ok": True,
                "kind": "pptx",
                "name": row["name"],
                "html": html,
                "size": row["size"],
                "wps_fallback": ext in (".dps", ".dpt"),
            }
        if ext in IMAGE_EXTENSIONS:
            self.touch()
            return {
                "ok": True,
                "kind": "image",
                "name": row["name"],
                "size": row["size"],
                "mime": _image_mime(ext),
            }

        raise ApiError("该格式暂不支持页面内预览")

    def preview_raw(self, doc_id):
        """返回客户端预览所需的解密原始文件，由浏览器端库负责渲染。"""
        row, data = self._decrypted_document(doc_id, 50 * 1024 * 1024)
        ext = (row["ext"] or "").lower()
        if ext not in CLIENT_PREVIEW_EXTENSIONS:
            raise ApiError("该文档不支持浏览器端预览")
        mime = mimetypes.guess_type(row["name"])[0] or "application/octet-stream"
        self.touch()
        return row["name"], data, mime

    def preview_pdf(self, doc_id):
        row, data = self._decrypted_document(doc_id, 100 * 1024 * 1024)
        if (row["ext"] or "").lower() != ".pdf":
            raise ApiError("该文档不是 PDF")
        self.touch()
        return row["name"], data

    def preview_image(self, doc_id):
        row, data = self._decrypted_document(doc_id, 50 * 1024 * 1024)
        ext = (row["ext"] or "").lower()
        if ext not in IMAGE_EXTENSIONS:
            raise ApiError("该文档不是图片")
        self.touch()
        return row["name"], data, _image_mime(ext)

    def render_markdown_text(self, payload):
        """渲染尚未保存的 Markdown 文本，供编辑器实时预览。"""
        self._current_key()
        text = payload.get("text")
        if not isinstance(text, str):
            raise ApiError("缺少 Markdown 文本")
        if "\x00" in text:
            raise ApiError("文本不能包含 NUL 字符")
        try:
            data = text.encode("utf-8")
        except UnicodeEncodeError:
            raise ApiError("文本包含无法编码的字符")
        if len(data) > TEXT_EDIT_MAX_BYTES:
            raise ApiError("文本超过 5 MB，暂不支持实时预览")
        try:
            html = render_markdown(data)
        except PreviewError as exc:
            raise ApiError(str(exc))
        self.touch()
        return {"ok": True, "html": html}

    # ------------------------------------------------------------ 导出
    def build_export_manifest(self, payload):
        self._current_key()
        doc_ids = payload.get("doc_ids") or []
        node_ids = payload.get("node_ids") or []
        if not isinstance(doc_ids, list) or not isinstance(node_ids, list):
            raise ApiError("导出参数无效")
        try:
            return build_manifest(self.store, doc_ids=doc_ids, node_ids=node_ids)
        except ValueError as exc:
            raise ApiError(str(exc))

    def prepare_doc_export(self, doc_id):
        key = self._current_key()
        row = self.store.get_doc(doc_id)
        if not row:
            raise ApiError("文档不存在", 404)
        name = os.path.basename(row["name"]) or "document"
        source = os.path.join(self.store.vault, row["vault_name"])
        if not os.path.isfile(source):
            raise ApiError("文档文件缺失", 404)
        if self.store.is_plain_image(row["ext"]):
            _log_export.debug("准备导出图片资源 #%s：%s", doc_id, name)
            return {
                "path": source,
                "name": name,
                "mime": mimetypes.guess_type(name)[0] or "application/octet-stream",
                "temp_dir": None,
            }
        temp_dir = tempfile.mkdtemp(prefix="docspirit-export-")
        self._protect_temp_dir(temp_dir)
        try:
            os.chmod(temp_dir, 0o700)
        except OSError:
            pass
        temp_path = os.path.join(temp_dir, name)
        try:
            self.provider.decrypt_stream(source, temp_path, key)
            try:
                os.chmod(temp_path, 0o600)
            except OSError:
                pass
        except CipherError:
            self._discard_temp_dir(temp_dir)
            raise ApiError("解密失败：密码错误或文件已损坏")
        except Exception:
            self._discard_temp_dir(temp_dir)
            raise
        _log_export.debug("准备导出文档 #%s：%s", doc_id, name)
        return {
            "path": temp_path,
            "name": name,
            "mime": mimetypes.guess_type(name)[0] or "application/octet-stream",
            "temp_dir": temp_dir,
        }

    def cleanup_export(self, info):
        temp_dir = info.get("temp_dir")
        if temp_dir:
            self._release_temp_dir(temp_dir)
            shutil.rmtree(temp_dir, ignore_errors=True)

    @staticmethod
    def _normalize_zip_name(value):
        name = str(value or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
        name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name).strip(" .")
        if not name:
            name = "文档"
        if not name.lower().endswith(".zip"):
            name += ".zip"
        return name

    def prepare_export_zip(self, payload):
        """把选中的文件或文件夹打成一个 zip 压缩包，供邮件扩展作为单个附件读取。"""
        key = self._current_key()
        manifest = self.build_export_manifest(payload)
        if not manifest["files"]:
            raise ApiError("没有可打包的文档")
        name = self._normalize_zip_name(payload.get("name"))
        temp_dir = tempfile.mkdtemp(prefix="docspirit-zip-")
        self._protect_temp_dir(temp_dir)
        try:
            os.chmod(temp_dir, 0o700)
        except OSError:
            pass
        zip_path = os.path.join(temp_dir, name)
        try:
            build_zip(self.store, manifest, zip_path, self.provider, key)
        except CipherError:
            self._discard_temp_dir(temp_dir)
            raise ApiError("解密失败：密码错误或文件已损坏")
        except ValueError as exc:
            self._discard_temp_dir(temp_dir)
            raise ApiError(str(exc))
        except Exception:
            self._discard_temp_dir(temp_dir)
            raise
        _log_export.info(
            "生成压缩包：%s（%d 个文件，%d 字节）",
            name,
            manifest["total"],
            os.path.getsize(zip_path),
        )
        self.touch()
        return {
            "path": zip_path,
            "name": name,
            "temp_dir": temp_dir,
            "files": manifest["total"],
        }

    def export_to_directory(self, payload):
        key = self._current_key()
        manifest = self.build_export_manifest(payload)
        if not manifest["files"]:
            raise ApiError("没有可导出的文档")
        target_value = str(payload.get("target") or "").strip()
        if target_value:
            target = self._validate_export_directory(target_value)
        else:
            try:
                target = self._choose_directory()
            except DirectoryPickerUnavailable as exc:
                # 系统没有 zenity/kdialog，或当前会话没有桌面权限时，
                # 返回给前端改用网页内的目录浏览器，不让导出直接失败。
                return {
                    "ok": False,
                    "picker_unavailable": True,
                    "error": str(exc),
                }
        if not target:
            return {"ok": True, "canceled": True}
        result = export_manifest(self.store, manifest, target, self.provider, key)
        _log_export.info(
            "导出到目录：%s → 成功 %d 个，失败 %d 个",
            target,
            result.get("exported", 0),
            result.get("failed", 0),
        )
        for message in result.get("errors") or []:
            _log_export.warning("导出失败：%s", message)
        self.touch()
        result["ok"] = True
        return result

    def list_export_directories(self, payload):
        """网页内目录浏览器：只列目录，不暴露文件内容。"""
        self._current_key()
        raw = str(payload.get("path") or "").strip()
        path = os.path.abspath(os.path.expanduser(raw or "~"))
        if not os.path.isdir(path):
            raise ApiError("目录不存在：%s" % path)
        try:
            entries = []
            with os.scandir(path) as iterator:
                for entry in iterator:
                    if entry.name.startswith("."):
                        continue
                    try:
                        if not entry.is_dir():
                            continue
                    except OSError:
                        continue
                    entries.append({"name": entry.name, "path": entry.path})
        except PermissionError:
            raise ApiError("没有权限读取目录：%s" % path)
        except OSError as exc:
            raise ApiError("无法读取目录：%s" % exc)
        entries.sort(key=lambda item: item["name"].casefold())
        parent = os.path.dirname(path)
        if parent == path:
            parent = None
        shortcuts = []
        seen = set()
        for label, candidate in (
            ("主目录", "~"),
            ("桌面", "~/Desktop"),
            ("桌面", "~/桌面"),
            ("文档", "~/Documents"),
            ("文档", "~/文档"),
            ("下载", "~/Downloads"),
            ("下载", "~/下载"),
            ("根目录", "/"),
        ):
            shortcut = os.path.abspath(os.path.expanduser(candidate))
            if shortcut in seen or not os.path.isdir(shortcut):
                continue
            seen.add(shortcut)
            shortcuts.append({"label": label, "path": shortcut})
        self.touch()
        return {
            "ok": True,
            "path": path,
            "parent": parent,
            "dirs": entries,
            "shortcuts": shortcuts,
            "writable": os.access(path, os.W_OK | os.X_OK),
        }

    @staticmethod
    def _validate_export_directory(value):
        path = os.path.abspath(os.path.expanduser(str(value or "").strip()))
        if not os.path.isdir(path):
            raise ApiError("导出目录不存在：%s" % path)
        if not os.access(path, os.W_OK | os.X_OK):
            raise ApiError("没有写入权限：%s" % path)
        return path

    def _choose_directory(self):
        if self.no_open:
            raise ApiError("当前以 --no-open 模式运行，无法打开系统目录选择器")
        prompt = "选择 Doc Spirit 导出目录"
        if sys.platform == "darwin":
            script = 'POSIX path of (choose folder with prompt "%s")' % prompt
            try:
                proc = subprocess.run(
                    ["osascript", "-e", script],
                    capture_output=True, text=True, timeout=600,
                )
            except FileNotFoundError as exc:
                raise DirectoryPickerUnavailable(
                    "当前系统无法打开目录选择器（osascript 不可用）。可以使用网页内目录选择。"
                ) from exc
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ApiError("无法打开目录选择器：%s" % exc)
            if proc.returncode != 0:
                stderr = proc.stderr.strip()
                if "User canceled" in stderr or "(-128)" in stderr or not stderr:
                    return None
                raise DirectoryPickerUnavailable(
                    "无法打开系统目录选择器：%s。可以使用网页内目录选择。" % stderr
                )
            return proc.stdout.strip() or None
        if os.name == "nt":
            script = (
                "Add-Type -AssemblyName System.Windows.Forms;"
                "$d=New-Object System.Windows.Forms.FolderBrowserDialog;"
                "$d.Description='%s';"
                "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) "
                "{ Write-Output $d.SelectedPath }" % prompt
            )
            try:
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-STA", "-Command", script],
                    capture_output=True, text=True, timeout=600,
                )
            except FileNotFoundError as exc:
                raise DirectoryPickerUnavailable(
                    "当前系统无法打开目录选择器（powershell 不可用）。可以使用网页内目录选择。"
                ) from exc
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ApiError("无法打开目录选择器：%s" % exc)
            return proc.stdout.strip() or None
        # Linux: preferentially use a desktop-native picker.
        commands = [
            ["zenity", "--file-selection", "--directory", "--title=" + prompt],
            ["kdialog", "--title", prompt, "--getexistingdirectory", os.path.expanduser("~")],
        ]
        last_error = None
        for command in commands:
            try:
                proc = subprocess.run(
                    command, capture_output=True, text=True, timeout=600
                )
            except FileNotFoundError as exc:
                last_error = exc
                continue
            except subprocess.TimeoutExpired as exc:
                raise ApiError("等待导出目录选择超时：%s" % exc)
            except OSError as exc:
                last_error = exc
                continue
            if proc.returncode == 0:
                return proc.stdout.strip() or None
            if proc.returncode == 1:
                if not proc.stderr.strip():
                    return None
                last_error = RuntimeError(proc.stderr.strip())
                continue
            last_error = RuntimeError(proc.stderr.strip() or "目录选择失败")

        # zenity / kdialog 都没有时，再尝试 Python 自带的 tkinter 目录对话框。
        # 它同样需要 DISPLAY / WAYLAND_DISPLAY，但不需要额外安装 Qt/GTK 工具。
        tk_path, tk_available = self._choose_directory_tk(prompt)
        if tk_available:
            return tk_path

        if isinstance(last_error, FileNotFoundError):
            detail = "当前系统没有安装 zenity / kdialog，且 tkinter 不可用"
        else:
            detail = "无法打开系统目录选择器"
            if last_error and str(last_error).strip():
                detail += "：" + str(last_error).strip()
        raise DirectoryPickerUnavailable(detail + "。可以使用网页内目录选择。")

    @staticmethod
    def _choose_directory_tk(prompt):
        """尝试使用 tkinter 目录对话框；返回 (路径或None, 是否可用)。"""
        script = (
            "import tkinter as tk\n"
            "from tkinter import filedialog\n"
            "root = tk.Tk()\n"
            "root.withdraw()\n"
            "path = filedialog.askdirectory(title=%r)\n"
            "print(path or '')\n"
            "root.destroy()\n" % prompt
        )
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-c", script],
                capture_output=True, text=True, timeout=600,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None, False
        if proc.returncode != 0:
            return None, False
        return proc.stdout.strip() or None, True


    @staticmethod
    def _launch(path):
        if sys.platform == "darwin":
            commands = [["open", path]]
        elif os.name == "nt":
            os.startfile(path)  # noqa: F821 - 仅 Windows 存在
            return
        else:
            commands = [["xdg-open", path], ["gio", "open", path]]
        last_error = None
        for command in commands:
            try:
                subprocess.Popen(command)
                return
            except FileNotFoundError as exc:
                last_error = exc
        raise last_error or OSError("找不到可用的文件打开程序")

    # ------------------------------------------------------------ 监控目录
    def list_watches(self):
        return {"watches": self.store.list_watches()}

    def scan_watch(self, watch_id):
        with self.scan_lock:
            result = self.store.scan_watch(watch_id)
        if result.get("error"):
            _log_watch.warning("扫描监控目录 #%s 失败：%s", watch_id, result["error"])
        elif result.get("created") or result.get("missing"):
            _log_watch.info(
                "扫描监控目录 #%s：共 %d 个文件，新增 %d，失效 %d",
                watch_id,
                result.get("total", 0),
                result.get("created", 0),
                result.get("missing", 0),
            )
        self.touch()
        return result

    def list_tasks(self, watch_id=None, include_all=False):
        return {"tasks": self.store.list_tasks(watch_id=watch_id, include_all=include_all)}

    def rename_task(self, task_id, name):
        result = self.store.rename_task(task_id, name)
        self.touch()
        return result

    def set_task_node(self, task_id, node_id):
        result = self.store.set_task_node(task_id, node_id)
        self.touch()
        return result

    def ignore_tasks(self, task_ids):
        result = self.store.ignore_tasks(task_ids)
        if result.get("ignored"):
            _log_watch.info(
                "忽略监控任务 %d 个，移入回收站 %d 个",
                result.get("ignored", 0),
                result.get("moved", 0),
            )
        if result.get("errors"):
            _log_watch.warning(
                "忽略任务时移入回收站失败：%s", "；".join(result["errors"])[:500]
            )
        self.touch()
        return result

    def start_task_import(self, task_ids, node_id, preserve_structure):
        if not task_ids:
            raise ApiError("没有选择任务")
        key = self._current_key()
        with self.jobs_lock:
            for job in self.jobs.values():
                if job.kind == "import" and job.status == "running":
                    raise ApiError("已有导入任务在进行中", 409)
        def runner(current_job):
            def progress(done, total, current, error):
                current_job.done = done
                current_job.total = total
                current_job.current = current or ""
                current_job.updated_at = time.time()
                if error:
                    current_job.failed += 1
                    if len(current_job.errors) < 200:
                        current_job.errors.append("%s: %s" % (current, error))

            summary = self.store.import_tasks(
                task_ids, node_id, preserve_structure, self.provider, key, progress
            )
            current_job.result = summary
            current_job.done = summary["done"]
            current_job.failed = summary["failed"]
            self.touch()

        job = self._start_job("import", len(task_ids), runner)
        _log_job.info(
            "开始导入任务（job=%s）：%d 个文件 → 层级 %s，保留目录结构=%s",
            job.id[:8],
            len(task_ids),
            node_id if node_id else "根",
            "是" if preserve_structure else "否",
        )
        return {"job_id": job.id, "total": job.total}

    def get_job(self, job_id):
        with self.jobs_lock:
            job = self.jobs.get(job_id)
            if not job:
                raise ApiError("任务不存在", 404)
            return job.snapshot()

    def _start_job(self, kind, total, runner):
        job = Job(uuid.uuid4().hex, kind, total)
        with self.jobs_lock:
            self.jobs[job.id] = job
        with self.state_lock:
            self.active_jobs += 1

        def target():
            started = time.time()
            try:
                runner(job)
                if job.status == "running":
                    job.status = "done"
                _log_job.info(
                    "后台任务完成：%s（job=%s，完成 %d/%d，失败 %d，耗时 %.1f 秒）",
                    kind,
                    job.id[:8],
                    job.done,
                    job.total,
                    job.failed,
                    time.time() - started,
                )
            except Exception as exc:  # pragma: no cover - 兜底
                job.status = "failed"
                job.errors.append(str(exc))
                _log_job.exception("后台任务失败：%s（job=%s）：%s", kind, job.id[:8], exc)
            finally:
                job.updated_at = time.time()
                with self.state_lock:
                    self.active_jobs -= 1

        threading.Thread(target=target, daemon=True).start()
        return job

    # ------------------------------------------------------------ 后台扫描
    def sync_watch_dirs(self):
        """按后台配置同步监控目录，并立即扫描一次。"""
        with self.scan_lock:
            summary = self.store.sync_watches(self.watch_dirs)
            scans = []
            for watch in self.store.list_watches():
                if watch["enabled"]:
                    try:
                        scans.append(
                            {
                                "path": watch["path"],
                                "result": self.store.scan_watch(watch["id"]),
                            }
                        )
                    except Exception as exc:  # pragma: no cover - 防御
                        scans.append({"path": watch["path"], "error": str(exc)})
        summary["scans"] = scans
        _log_watch.info(
            "监控目录同步：新增 %d / 更新 %d / 移除 %d",
            summary.get("added", 0),
            summary.get("updated", 0),
            summary.get("removed", 0),
        )
        for item in scans:
            if item.get("error"):
                _log_watch.warning("扫描监控目录失败（%s）：%s", item.get("path"), item["error"])
        return summary

    def start_scan_loop(self):
        def loop():
            while True:
                try:
                    with self.scan_lock:
                        results = self.store.scan_all_watches()
                    for watch_id, result in results.items():
                        if result.get("error"):
                            _log_watch.warning("监控扫描失败（#%s）：%s", watch_id, result["error"])
                        elif result.get("created") or result.get("missing"):
                            _log_watch.info(
                                "监控扫描 #%s：共 %d 个文件，新增 %d，失效 %d",
                                watch_id,
                                result.get("total", 0),
                                result.get("created", 0),
                                result.get("missing", 0),
                            )
                except Exception as exc:  # pragma: no cover - 防御
                    _log_watch.exception("监控扫描异常：%s", exc)
                time.sleep(self.scan_interval)

        threading.Thread(target=loop, daemon=True).start()

    def start_temp_clean_loop(self):
        """定时清理系统临时目录里遗留的明文临时文件。"""
        def loop():
            while True:
                time.sleep(self.temp_clean_interval)
                try:
                    self.cleanup_stale_temp()
                except Exception as exc:  # pragma: no cover - 防御
                    _log_temp.exception("定时清理异常：%s", exc)

        threading.Thread(target=loop, daemon=True).start()


def _static_path(url_path):
    relative = (url_path.split("?", 1)[0]).lstrip("/") or "index.html"
    full = os.path.normpath(os.path.join(WEB_ROOT, relative))
    if full != WEB_ROOT and not full.startswith(WEB_ROOT + os.sep):
        return None
    return full


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "DocSpirit/1.4.1"

    def log_message(self, fmt, *args):
        # 访问日志由 _dispatch 统一记录；这里只保留底层 HTTP 解析/协议错误。
        message = fmt % args
        if message.startswith('"'):
            _log_http.debug("%s %s", self.address_string(), message)
        else:
            _log_http.warning("%s %s", self.address_string(), message)

    def send_response(self, code, message=None):
        self._status_code = code
        super().send_response(code, message)

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PATCH(self):
        self._dispatch("PATCH")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def do_HEAD(self):
        self._dispatch("HEAD")

    # ------------------------------------------------------------ 输出
    def _send(self, code, body, content_type="application/json; charset=utf-8", headers=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_file(self, code, path, content_type, download_name=None):
        size = os.path.getsize(path)
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if download_name:
            self.send_header(
                "Content-Disposition",
                "attachment; filename*=UTF-8''%s" % quote(download_name),
            )
        self.end_headers()
        if self.command != "HEAD":
            with open(path, "rb") as handle:
                shutil.copyfileobj(handle, self.wfile, 1024 * 1024)

    def _json(self, code, payload):
        self._send(code, json.dumps(payload, ensure_ascii=False))

    def _error(self, code, message):
        self._json(code, {"error": message})

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ApiError("Content-Length 无效")
        if length <= 0:
            return {}
        if length > 2 * 1024 * 1024:
            raise ApiError("请求体过大")
        raw = self.rfile.read(length)
        self._body_consumed = True
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError("请求体不是合法 JSON")
        if not isinstance(payload, dict):
            raise ApiError("请求体必须是对象")
        return payload

    # ------------------------------------------------------------ 路由
    def _dispatch(self, method):
        self._body_consumed = False
        self._status_code = 0
        started = time.time()
        try:
            self._route(method)
        except ApiError as exc:
            if exc.code >= 500:
                _log_http.error(
                    "%s %s -> %d %s（客户端 %s）",
                    method,
                    self.path,
                    exc.code,
                    exc,
                    self.address_string(),
                )
            else:
                _log_http.info(
                    "%s %s -> %d %s（客户端 %s）",
                    method,
                    self.path,
                    exc.code,
                    exc,
                    self.address_string(),
                )
            self._error(exc.code, str(exc))
        except UploadIncomplete as exc:
            _log_http.info(
                "%s %s -> 400 %s（客户端 %s）", method, self.path, exc, self.address_string()
            )
            self._error(400, str(exc))
        except ValueError as exc:
            _log_http.info(
                "%s %s -> 400 %s（客户端 %s）", method, self.path, exc, self.address_string()
            )
            self._error(400, str(exc))
        except BrokenPipeError:
            _log_http.info(
                "客户端中断连接：%s %s（客户端 %s）", method, self.path, self.address_string()
            )
        except Exception as exc:  # pragma: no cover - 兜底
            _log_http.exception("%s %s 处理异常：%s", method, self.path, exc)
            self._error(500, "服务器错误：%s" % exc)
        finally:
            # 防御：如果某个路由没有读取请求体，丢弃它，避免 keep-alive
            # 连接上的残留字节被当成下一个请求行。
            try:
                if not getattr(self, "_body_consumed", True) and not self.close_connection:
                    raw_length = int(self.headers.get("Content-Length") or 0)
                    if raw_length > 2 * 1024 * 1024:
                        self.close_connection = True
                    elif raw_length > 0:
                        self.rfile.read(raw_length)
            except Exception:
                self.close_connection = True
            elapsed = time.time() - started
            _log_http.debug(
                "%s %s -> %s %.0fms",
                method,
                self.path,
                getattr(self, "_status_code", 0),
                elapsed * 1000,
            )
            if elapsed >= 3.0:
                _log_http.warning(
                    "慢请求：%s %s -> %s（%.1f 秒）",
                    method,
                    self.path,
                    getattr(self, "_status_code", 0),
                    elapsed,
                )

    def _route(self, method):
        app = self.server.app
        parsed = urlparse(self.path)
        path = parsed.path

        if method in ("GET", "HEAD") and not path.startswith("/api/"):
            if self._serve_static(path):
                return
            self._error(404, "页面不存在")
            return

        if method == "GET" and path == "/api/status":
            self._json(200, app.status())
            return

        if method == "POST":
            if path == "/api/setup":
                payload = self._read_json()
                self._json(200, app.setup(str(payload.get("password") or "")))
                return
            if path == "/api/unlock":
                payload = self._read_json()
                self._json(200, app.unlock(str(payload.get("password") or "")))
                return
            if path == "/api/lock":
                self._read_json()  # 消费请求体，避免 keep-alive 连接上的残留数据
                self._json(200, app.lock())
                return

        if not app.is_unlocked():
            self._error(401, "未解锁")
            return
        app.touch()

        query = parse_qs(parsed.query)

        # 上传：原始二进制流，必须在读取 JSON 之前处理
        if method == "POST" and path == "/api/upload":
            self.close_connection = True
            try:
                node_id = int((query.get("node_id") or ["0"])[0] or 0)
            except ValueError:
                raise ApiError("node_id 无效")
            name = (query.get("name") or [""])[0]
            rel_path = (query.get("rel_path") or [""])[0]
            raw_length = self.headers.get("Content-Length")
            if raw_length is None:
                raise ApiError("缺少 Content-Length", 411)
            try:
                length = int(raw_length)
            except ValueError:
                raise ApiError("Content-Length 无效")
            if length > app.max_upload_bytes:
                raise ApiError("文件超过上传上限（%d MB）" % (app.max_upload_bytes // 1024 // 1024), 413)
            size_param = (query.get("size") or [""])[0]
            if size_param:
                try:
                    if int(size_param) != length:
                        raise ApiError("文件大小与声明不一致")
                except ValueError:
                    raise ApiError("size 参数无效")
            mtime_param = (query.get("mtime") or [""])[0]
            source_mtime = None
            if mtime_param:
                try:
                    source_mtime = float(mtime_param)
                except ValueError:
                    raise ApiError("mtime 参数无效")
                if not math.isfinite(source_mtime) or source_mtime <= 0:
                    raise ApiError("mtime 参数无效")
            reader = BoundedReader(self.rfile, length)
            doc = app.upload_doc(reader, name, node_id or None, rel_path, length, source_mtime)
            self._json(200, {"ok": True, "doc": doc})
            return

        if method == "POST" and path == "/api/assets":
            self.close_connection = True
            name = (query.get("name") or [""])[0]
            raw_length = self.headers.get("Content-Length")
            if raw_length is None:
                raise ApiError("缺少 Content-Length", 411)
            try:
                length = int(raw_length)
            except ValueError:
                raise ApiError("Content-Length 无效")
            if length > MARKDOWN_ASSET_MAX_BYTES:
                raise ApiError(
                    "图片超过 %d MB，暂不支持插入"
                    % (MARKDOWN_ASSET_MAX_BYTES // 1024 // 1024),
                    413,
                )
            size_param = (query.get("size") or [""])[0]
            if size_param:
                try:
                    if int(size_param) != length:
                        raise ApiError("文件大小与声明不一致")
                except ValueError:
                    raise ApiError("size 参数无效")
            reader = BoundedReader(self.rfile, length)
            result = app.upload_image_asset(reader, name, length)
            self._json(200, result)
            return

        if method == "POST" and path == "/api/markdown/render":
            payload = self._read_json()
            self._json(200, app.render_markdown_text(payload))
            return

        if method == "POST" and path == "/api/export/manifest":
            payload = self._read_json()
            self._json(200, app.build_export_manifest(payload))
            return

        if method == "POST" and path == "/api/export/browse":
            payload = self._read_json()
            self._json(200, app.list_export_directories(payload))
            return

        if method == "POST" and path == "/api/export/directory":
            payload = self._read_json()
            self._json(200, app.export_to_directory(payload))
            return

        if method == "POST" and path == "/api/export/zip":
            payload = self._read_json()
            info = app.prepare_export_zip(payload)
            try:
                self._send_file(200, info["path"], "application/zip", info["name"])
            finally:
                app.cleanup_export(info)
            return

        if method == "POST" and path == "/api/docs":
            payload = self._read_json()
            try:
                node_id = int(payload.get("node_id") or 0)
            except (TypeError, ValueError):
                raise ApiError("node_id 无效")
            name = str(payload.get("name") or "")
            doc = app.create_doc(node_id or None, name)
            self._json(200, {"ok": True, "doc": doc})
            return

        if method == "GET" and path == "/api/tree":
            raw_parent = (query.get("parent_id") or ["0"])[0]
            try:
                parent_id = int(raw_parent) if raw_parent else 0
            except ValueError:
                raise ApiError("parent_id 无效")
            try:
                self._json(200, app.store.tree(parent_id))
            except ValueError as exc:
                raise ApiError(str(exc), 404)
            return

        if method == "GET" and path == "/api/search":
            text = (query.get("q") or [""])[0]
            raw_limit = (query.get("limit") or ["50"])[0]
            try:
                limit = max(1, min(int(raw_limit), 200))
            except ValueError:
                limit = 50
            raw_scope = (query.get("node_id") or ["0"])[0]
            try:
                scope_node_id = int(raw_scope) if raw_scope else 0
            except ValueError:
                raise ApiError("node_id 无效")
            if scope_node_id < 0:
                raise ApiError("node_id 无效")
            if scope_node_id and not app.store.node_info(scope_node_id):
                raise ApiError("当前层级不存在", 404)
            exclude_node_ids = set()
            for raw_id in (query.get("exclude_nodes") or [""])[0].split(","):
                raw_id = raw_id.strip()
                if not raw_id:
                    continue
                try:
                    node_id = int(raw_id)
                except ValueError:
                    continue
                if node_id > 0:
                    exclude_node_ids.add(node_id)
            self._json(
                200,
                app.search.search(
                    text, limit, exclude_node_ids, scope_node_id or None
                ),
            )
            return

        match = API_NODE.match(path)
        if match:
            node_id = int(match.group(1))
            if method == "GET":
                info = app.store.node_info(node_id)
                if not info:
                    raise ApiError("层级不存在", 404)
                self._json(200, info)
                return
            if method == "PATCH":
                payload = self._read_json()
                self._json(200, app.update_node(node_id, payload))
                return
            if method == "DELETE":
                self._json(200, app.delete_node(node_id))
                return

        if method == "POST" and path == "/api/nodes":
            payload = self._read_json()
            parent_id = payload.get("parent_id")
            parent_id = int(parent_id) if parent_id not in (None, 0, "0") else None
            self._json(200, app.create_node(parent_id, str(payload.get("name") or "")))
            return

        match = API_DOC.match(path)
        if match:
            doc_id = int(match.group(1))
            if method == "PATCH":
                payload = self._read_json()
                self._json(200, app.update_doc(doc_id, payload))
                return
            if method == "DELETE":
                self._json(200, app.delete_doc(doc_id))
                return

        match = API_DOC_OPEN.match(path)
        if method == "POST" and match:
            self._read_json()
            self._json(200, app.open_doc(int(match.group(1))))
            return

        match = API_DOC_TEXT.match(path)
        if match:
            doc_id = int(match.group(1))
            if method == "GET":
                self._json(200, app.read_text_doc(doc_id))
                return
            if method == "POST":
                payload = self._read_json()
                self._json(200, app.save_text_doc(doc_id, payload))
                return

        match = API_DOC_PREVIEW.match(path)
        if method == "GET" and match:
            client_only = (query.get("client") or ["0"])[0] in ("1", "true", "yes")
            self._json(200, app.preview_doc(int(match.group(1)), client_only=client_only))
            return

        match = API_DOC_RAW.match(path)
        if method == "GET" and match:
            name, data, mime = app.preview_raw(int(match.group(1)))
            disposition = "inline; filename*=UTF-8''%s" % quote(name or "document")
            self._send(200, data, mime, {"Content-Disposition": disposition})
            return

        match = API_DOC_PDF.match(path)
        if method == "GET" and match:
            name, data = app.preview_pdf(int(match.group(1)))
            disposition = "inline; filename*=UTF-8''%s" % quote(name or "document.pdf")
            self._send(200, data, "application/pdf", {"Content-Disposition": disposition})
            return

        match = API_DOC_EXPORT.match(path)
        if method == "GET" and match:
            info = app.prepare_doc_export(int(match.group(1)))
            try:
                self._send_file(200, info["path"], info["mime"], info["name"])
            finally:
                app.cleanup_export(info)
            return

        match = API_DOC_IMAGE.match(path)
        if method == "GET" and match:
            name, data, mime = app.preview_image(int(match.group(1)))
            disposition = "inline; filename*=UTF-8''%s" % quote(name or "image")
            self._send(200, data, mime, {"Content-Disposition": disposition})
            return

        match = API_ASSET.match(path)
        if method == "GET" and match:
            data, mime, sha256 = app.get_image_asset(match.group(1))
            self._send(200, data, mime, {"ETag": '"%s"' % sha256})
            return

        if method == "GET" and path == "/api/edits":
            self._json(200, app.list_edit_sessions())
            return

        match = API_EDIT_FINISH.match(path)
        if method == "POST" and match:
            self._read_json()
            self._json(200, app.finish_edit_session(match.group(1)))
            return

        if method == "GET" and path == "/api/watch":
            self._json(200, app.list_watches())
            return

        match = API_WATCH_SCAN.match(path)
        if method == "POST" and match:
            self._read_json()
            self._json(200, app.scan_watch(int(match.group(1))))
            return

        if method == "GET" and path == "/api/tasks":
            raw_watch = (query.get("watch_id") or [""])[0]
            watch_id = int(raw_watch) if raw_watch else None
            include_all = (query.get("state") or ["active"])[0] == "all"
            self._json(200, app.list_tasks(watch_id=watch_id, include_all=include_all))
            return

        if method == "POST" and path == "/api/tasks/ignore":
            payload = self._read_json()
            task_ids = [int(item) for item in (payload.get("task_ids") or [])]
            self._json(200, app.ignore_tasks(task_ids))
            return

        if method == "POST" and path == "/api/tasks/import":
            payload = self._read_json()
            task_ids = [int(item) for item in (payload.get("task_ids") or [])]
            raw_node = payload.get("node_id")
            node_id = int(raw_node) if raw_node not in (None, 0, "0") else None
            self._json(
                200,
                app.start_task_import(
                    task_ids, node_id, bool(payload.get("preserve_structure", True))
                ),
            )
            return

        if method == "GET" and path == "/api/trash":
            self._json(200, app.list_trash())
            return

        if method == "POST" and path == "/api/trash/empty":
            self._read_json()
            self._json(200, app.empty_trash())
            return

        if method == "POST" and path == "/api/trash/import":
            payload = self._read_json()
            self._json(200, app.import_trash_file(payload))
            return

        match = API_TASK.match(path)
        if method == "PATCH" and match:
            payload = self._read_json()
            task_id = int(match.group(1))
            result = {"id": task_id}
            changed = False
            if "name" in payload:
                result.update(app.rename_task(task_id, str(payload.get("name") or "")))
                changed = True
            if "node_id" in payload:
                raw_node = payload.get("node_id")
                node_id = int(raw_node) if raw_node not in (None, 0, "0") else None
                result.update(app.set_task_node(task_id, node_id))
                changed = True
            if not changed:
                raise ApiError("没有可更新的字段")
            self._json(200, result)
            return

        if method == "GET" and path.startswith("/api/jobs/"):
            job_id = path.rsplit("/", 1)[-1]
            if not job_id:
                raise ApiError("任务 ID 无效")
            self._json(200, app.get_job(job_id))
            return

        self._error(404, "接口不存在")

    def _serve_static(self, path):
        full = _static_path(path)
        if not full or not os.path.isfile(full):
            return False
        content_type = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in (
            "application/javascript",
            "application/json",
        ):
            content_type += "; charset=utf-8"
        with open(full, "rb") as handle:
            body = handle.read()
        self._send(200, body, content_type)
        return True


class DocSpiritServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, app):
        super().__init__(address, Handler)
        self.app = app


def _configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv=None):
    parser = argparse.ArgumentParser(description="Doc Spirit 文档加密模糊搜索")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认 127.0.0.1")
    parser.add_argument("--port", type=int, default=8765, help="监听端口，默认 8765")
    parser.add_argument("--data-dir", default="./data", help="数据目录，默认 ./data")
    parser.add_argument(
        "--trash-dir",
        default=os.path.join(BASE_DIR, "trash"),
        help="导入完成后源文件移入的目录，默认项目根目录下的 trash",
    )
    parser.add_argument("--timeout", type=int, default=600, help="闲置锁定秒数，默认 600")
    parser.add_argument("--no-open", action="store_true", help="只解密不调起系统程序（测试用）")
    parser.add_argument(
        "--search-mode",
        choices=["auto", "like"],
        default="auto",
        help="auto=自动检测 FTS5 trigram，不支持时回退 LIKE；like=强制 LIKE 检索",
    )
    parser.add_argument("--scan-interval", type=int, default=None, help="监控目录扫描间隔秒数；默认读取 config.py，未配置时为 5")
    parser.add_argument("--status-poll-interval", type=float, default=None, help="页面状态轮询间隔秒数；默认读取 config.py，未配置时为 3")
    parser.add_argument("--max-upload-mb", type=int, default=2048, help="单文件上传上限 MB，默认 2048")
    parser.add_argument(
        "--config",
        default=os.path.join(BASE_DIR, "config.py"),
        help="后台配置文件路径，默认项目目录下的 config.py",
    )
    args = parser.parse_args(argv)

    _configure_stdio()
    config_path = os.path.abspath(os.path.expanduser(args.config))
    config_loaded = os.path.isfile(config_path)
    watch_dirs = []
    document_extensions = None
    show_search_score = True
    search_method = "RECALL_SORT"
    edit_close_grace = 4.0
    edit_min_session = 15.0
    edit_unobserved_timeout = 600.0
    import_readme = True
    scan_interval = 5
    status_poll_interval = 3.0
    temp_clean_interval = 300
    trash_auto_clean = False
    trash_clean_interval = 7 * 24 * 3600
    log_level = "INFO"
    if config_loaded:
        try:
            config_namespace = runpy.run_path(config_path)
            watch_dirs = config_namespace.get("WATCH_DIRS", [])
            document_extensions = config_namespace.get("SUPPORTED_EXTENSIONS")
            if document_extensions is None:
                # 兼容旧配置名。
                document_extensions = config_namespace.get("DOCUMENT_EXTENSIONS")
            show_search_score = bool(config_namespace.get("SHOW_SEARCH_SCORE", True))
            search_method = normalize_search_method(
                config_namespace.get(
                    "SERACH_METHOD",
                    config_namespace.get("SEARCH_METHOD", "RECALL_SORT"),
                )
            )
            try:
                edit_close_grace = max(0.5, float(config_namespace.get("EDIT_CLOSE_GRACE_SECONDS", 4)))
            except (TypeError, ValueError):
                edit_close_grace = 4.0
            try:
                edit_min_session = max(0.0, float(config_namespace.get("EDIT_MIN_SESSION_SECONDS", 15)))
            except (TypeError, ValueError):
                edit_min_session = 15.0
            try:
                edit_unobserved_timeout = max(
                    0.0, float(config_namespace.get("EDIT_UNOBSERVED_TIMEOUT_SECONDS", 600))
                )
            except (TypeError, ValueError):
                edit_unobserved_timeout = 600.0
            import_readme = bool(config_namespace.get("IMPORT_README_ON_FIRST_SETUP", True))
            try:
                scan_interval = max(5, int(config_namespace.get("WATCH_SCAN_INTERVAL_SECONDS", 5)))
            except (TypeError, ValueError):
                scan_interval = 5
            try:
                status_poll_interval = max(
                    1.0, float(config_namespace.get("STATUS_POLL_INTERVAL_SECONDS", 3))
                )
            except (TypeError, ValueError):
                status_poll_interval = 3.0
            try:
                temp_clean_interval = max(
                    5, int(config_namespace.get("TEMP_CLEAN_INTERVAL_SECONDS", 300))
                )
            except (TypeError, ValueError):
                temp_clean_interval = 300
            trash_auto_clean = bool(config_namespace.get("TRASH_AUTO_CLEAN_ENABLED", False))
            try:
                trash_clean_interval = max(
                    5,
                    int(
                        config_namespace.get(
                            "TRASH_AUTO_CLEAN_INTERVAL_SECONDS", 7 * 24 * 3600
                        )
                    ),
                )
            except (TypeError, ValueError):
                trash_clean_interval = 7 * 24 * 3600
            log_level = str(config_namespace.get("LOG_LEVEL", "INFO") or "INFO")
        except Exception as exc:
            _log_app.error("配置文件加载失败：%s\n%s", config_path, exc)
            return 2
    else:
        _log_app.warning("配置文件不存在，保留数据库中的监控目录配置：%s", config_path)

    configure_logging(log_level)

    if args.scan_interval is not None:
        scan_interval = args.scan_interval
    if args.status_poll_interval is not None:
        status_poll_interval = max(1.0, args.status_poll_interval)
    app = App(
        args.data_dir,
        timeout=args.timeout,
        no_open=args.no_open,
        search_mode=args.search_mode,
        scan_interval=scan_interval,
        max_upload_mb=args.max_upload_mb,
        watch_dirs=watch_dirs,
        document_extensions=document_extensions,
        trash_dir=args.trash_dir,
        show_search_score=show_search_score,
        search_method=search_method,
        edit_close_grace=edit_close_grace,
        edit_min_session=edit_min_session,
        edit_unobserved_timeout=edit_unobserved_timeout,
        import_readme=import_readme,
        status_poll_interval=status_poll_interval,
        temp_clean_interval=temp_clean_interval,
        trash_auto_clean=trash_auto_clean,
        trash_clean_interval=trash_clean_interval,
    )
    if config_loaded:
        sync_summary = app.sync_watch_dirs()
        if sync_summary.get("errors"):
            for message in sync_summary["errors"]:
                _log_watch.warning("%s", message)
    else:
        sync_summary = {"added": 0, "updated": 0, "removed": 0, "scans": []}
    app.start_scan_loop()
    app.start_temp_clean_loop()
    app.start_trash_clean_loop()
    server = DocSpiritServer((args.host, args.port), app)
    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host

    print("=" * 62)
    print(" %s v%s" % (APP_NAME, APP_VERSION))
    print(" 访问地址: http://%s:%d" % (display_host, args.port))
    print(" 数据目录: %s" % app.store.data_dir)
    print(" 导入回收: %s" % app.store.trash_dir)
    print(" 搜索方法: %s" % app.search_method)
    print(
        " 搜索索引: %s"
        % (
            "FTS5 trigram"
            if app.store.fts_mode == "trigram"
            else "LIKE 兜底（当前 SQLite 不支持 FTS5 trigram）"
        )
    )
    print(" 监控扫描: 每 %d 秒" % app.scan_interval)
    print(" 页面状态刷新: 每 %.1f 秒" % app.status_poll_interval)
    print(" 临时清理: 每 %d 秒" % app.temp_clean_interval)
    print(
        " 回收站自动清空: %s"
        % ("每 %d 秒" % app.trash_clean_interval if app.trash_auto_clean else "关闭")
    )
    print(" 配置文件: %s" % config_path)
    print(" 监控目录: %d 个（新增 %d / 更新 %d / 移除 %d）" % (
        len(app.store.list_watches()),
        sync_summary.get("added", 0),
        sync_summary.get("updated", 0),
        sync_summary.get("removed", 0),
    ))
    print(" 首次打开页面请设置主密码；Ctrl+C 退出。")
    print("=" * 62)
    _log_app.info(
        "服务启动：%s v%s，监听 %s:%d，数据目录 %s，日志级别 %s",
        APP_NAME,
        APP_VERSION,
        args.host,
        args.port,
        app.store.data_dir,
        log_level.upper(),
    )
    def on_sigterm(signum, frame):
        raise KeyboardInterrupt()

    try:
        signal.signal(signal.SIGTERM, on_sigterm)
    except (AttributeError, ValueError):
        pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在退出…")
        _log_app.info("收到退出信号，正在停止服务")
    except Exception as exc:
        _log_app.exception("服务运行异常：%s", exc)
        raise
    finally:
        server.server_close()
        app.cleanup_temp()
        app.store.close()
        _log_app.info("服务已停止")


if __name__ == "__main__":
    main()
