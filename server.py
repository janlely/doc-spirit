#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Doc Spirit 服务入口。

职责：HTTP 路由、静态文件、解锁状态、上传、层级/文档管理、
监控目录任务编排。算法见 cipher.py，数据层见 store.py，搜索见 search.py。
"""

import argparse
import json
import mimetypes
import os
import re
import runpy
import shutil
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
from preview import PreviewError, render_docx, render_xlsx
from search import SearchEngine
from store import Store

APP_NAME = "Doc Spirit"
APP_VERSION = "0.7.3"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_ROOT = os.path.join(BASE_DIR, "web")

API_NODE = re.compile(r"^/api/nodes/(\d+)$")
API_DOC = re.compile(r"^/api/docs/(\d+)$")
API_DOC_OPEN = re.compile(r"^/api/docs/(\d+)/open$")
API_DOC_PREVIEW = re.compile(r"^/api/docs/(\d+)/preview$")
API_DOC_PDF = re.compile(r"^/api/docs/(\d+)/pdf$")
API_WATCH_SCAN = re.compile(r"^/api/watch/(\d+)/scan$")
API_TASK = re.compile(r"^/api/tasks/(\d+)$")


class ApiError(Exception):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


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
                 document_extensions=None, trash_dir=None):
        self.store = Store(
            data_dir,
            search_mode=search_mode,
            document_extensions=document_extensions,
            trash_dir=trash_dir,
        )
        self.watch_dirs = watch_dirs or []
        self.search = SearchEngine(self.store)
        self.timeout = max(30, int(timeout))
        self.no_open = no_open
        self.scan_interval = max(5, int(scan_interval))
        self.max_upload_bytes = max(1, int(max_upload_mb)) * 1024 * 1024

        self.provider = default_provider()
        self.key = None
        self.last_active = 0.0
        self.state_lock = threading.Lock()
        self.tempdirs = []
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
            return self.active_jobs > 0 or self.active_uploads > 0

    def _maybe_lock(self):
        expired = False
        with self.state_lock:
            busy = self.active_jobs > 0 or self.active_uploads > 0
            if not busy and self.key is not None and (time.time() - self.last_active) > self.timeout:
                self.key = None
                expired = True
        if expired:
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
            "python": sys.version.split()[0],
            "sqlite": sqlite3.sqlite_version,
            "timeout": self.timeout,
            "scan_interval": self.scan_interval,
            "active_jobs": active_jobs,
            "active_uploads": active_uploads,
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
        return self._unlock_with_key(key)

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
            raise ApiError("密码错误", 401)
        return self._unlock_with_key(key)

    def _unlock_with_key(self, key):
        with self.state_lock:
            self.key = key
            self.last_active = time.time()
        return {"ok": True, "locked": False}

    def lock(self):
        if self.is_busy():
            raise ApiError("有上传或导入任务进行中，请完成后再锁定", 409)
        with self.state_lock:
            self.key = None
        self.cleanup_temp()
        return {"ok": True, "locked": True}

    def cleanup_temp(self):
        with self.state_lock:
            dirs = self.tempdirs
            self.tempdirs = []
        for path in dirs:
            shutil.rmtree(path, ignore_errors=True)

    def _current_key(self):
        with self.state_lock:
            key = self.key
        if key is None:
            raise ApiError("未解锁", 401)
        return key

    # ------------------------------------------------------------ 节点 / 文档
    def create_node(self, parent_id, name):
        result = self.store.create_node(parent_id, name)
        self.touch()
        return result

    def update_node(self, node_id, payload):
        result = None
        if "name" in payload:
            result = self.store.rename_node(node_id, str(payload.get("name") or ""))
        if "parent_id" in payload:
            parent_id = payload.get("parent_id")
            parent_id = int(parent_id) if parent_id not in (None, 0, "0") else None
            result = self.store.move_node(node_id, parent_id)
        if result is None:
            raise ApiError("没有可更新的字段")
        self.touch()
        return result

    def delete_node(self, node_id):
        result = self.store.delete_node(node_id)
        self.touch()
        return result

    def update_doc(self, doc_id, payload):
        result = None
        if "name" in payload:
            result = self.store.rename_doc(doc_id, str(payload.get("name") or ""))
        if "node_id" in payload:
            node_id = payload.get("node_id")
            node_id = int(node_id) if node_id not in (None, 0, "0") else None
            result = self.store.move_doc(doc_id, node_id)
        if result is None:
            raise ApiError("没有可更新的字段")
        self.touch()
        return result

    def delete_doc(self, doc_id):
        result = self.store.delete_doc(doc_id)
        self.touch()
        return result

    # ------------------------------------------------------------ 上传 / 打开
    def upload_doc(self, reader, name, node_id, rel_path, expected_size):
        key = self._current_key()
        with self.state_lock:
            self.active_uploads += 1
        try:
            doc = self.store.import_upload(
                reader, name, node_id, rel_path, self.provider, key, expected_size
            )
        finally:
            with self.state_lock:
                self.active_uploads -= 1
        self.touch()
        return doc

    def open_doc(self, doc_id):
        key = self._current_key()
        row = self.store.get_doc(doc_id)
        if not row:
            raise ApiError("文档不存在", 404)

        self.cleanup_temp()
        temp_dir = tempfile.mkdtemp(prefix="docspirit-")
        try:
            os.chmod(temp_dir, 0o700)
        except OSError:
            pass
        safe_name = os.path.basename(row["name"]) or "document"
        temp_path = os.path.join(temp_dir, safe_name)
        try:
            self.provider.decrypt_stream(
                os.path.join(self.store.vault, row["vault_name"]), temp_path, key
            )
        except CipherError:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise ApiError("解密失败：密码错误或文件已损坏")
        except Exception:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise

        with self.state_lock:
            self.tempdirs.append(temp_dir)

        launched = False
        if not self.no_open:
            try:
                self._launch(temp_path)
                launched = True
            except Exception:
                launched = False
        self.touch()
        return {
            "ok": True,
            "name": safe_name,
            "launched": launched,
            "temp": temp_path if self.no_open else None,
        }

    def _decrypted_document(self, doc_id, max_bytes):
        key = self._current_key()
        row = self.store.get_doc(doc_id)
        if not row:
            raise ApiError("文档不存在", 404)
        vault_path = os.path.join(self.store.vault, row["vault_name"])
        try:
            if os.path.getsize(vault_path) > max_bytes:
                raise ApiError("文件过大，暂不支持页面内预览")
            with open(vault_path, "rb") as handle:
                blob = handle.read()
        except OSError:
            raise ApiError("文档文件缺失", 404)
        try:
            data = self.provider.decrypt_bytes(blob, key)
        except CipherError:
            raise ApiError("解密失败：密码错误或文件已损坏")
        return row, data

    def preview_doc(self, doc_id):
        row, data = self._decrypted_document(doc_id, 50 * 1024 * 1024)
        ext = (row["ext"] or "").lower()
        if ext == ".docx":
            try:
                html = render_docx(data)
            except PreviewError as exc:
                raise ApiError(str(exc))
            self.touch()
            return {
                "ok": True,
                "kind": "docx",
                "name": row["name"],
                "html": html,
                "size": row["size"],
            }
        if ext in (".xlsx", ".xlsm"):
            try:
                workbook = render_xlsx(data)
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
            }
        raise ApiError("该格式暂不支持页面内预览")

    def preview_pdf(self, doc_id):
        row, data = self._decrypted_document(doc_id, 100 * 1024 * 1024)
        if (row["ext"] or "").lower() != ".pdf":
            raise ApiError("该文档不是 PDF")
        self.touch()
        return row["name"], data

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
        count = self.store.ignore_tasks(task_ids)
        self.touch()
        return {"ignored": count}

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
            try:
                runner(job)
                if job.status == "running":
                    job.status = "done"
            except Exception as exc:  # pragma: no cover - 兜底
                job.status = "failed"
                job.errors.append(str(exc))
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
        return summary

    def start_scan_loop(self):
        def loop():
            while True:
                try:
                    with self.scan_lock:
                        self.store.scan_all_watches()
                except Exception as exc:  # pragma: no cover - 防御
                    sys.stderr.write("[scan] %s\n" % exc)
                time.sleep(self.scan_interval)

        threading.Thread(target=loop, daemon=True).start()


def _static_path(url_path):
    relative = (url_path.split("?", 1)[0]).lstrip("/") or "index.html"
    full = os.path.normpath(os.path.join(WEB_ROOT, relative))
    if full != WEB_ROOT and not full.startswith(WEB_ROOT + os.sep):
        return None
    return full


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "DocSpirit/0.7.3"

    def log_message(self, fmt, *args):
        if args and str(args[0]).startswith(("4", "5")):
            sys.stderr.write("[http] %s - %s\n" % (self.address_string(), fmt % args))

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
        try:
            self._route(method)
        except ApiError as exc:
            self._error(exc.code, str(exc))
        except UploadIncomplete as exc:
            self._error(400, str(exc))
        except ValueError as exc:
            self._error(400, str(exc))
        except BrokenPipeError:
            pass
        except Exception as exc:  # pragma: no cover - 兜底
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
            reader = BoundedReader(self.rfile, length)
            doc = app.upload_doc(reader, name, node_id or None, rel_path, length)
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
            self._json(200, app.search.search(text, limit))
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

        match = API_DOC_PREVIEW.match(path)
        if method == "GET" and match:
            self._json(200, app.preview_doc(int(match.group(1))))
            return

        match = API_DOC_PDF.match(path)
        if method == "GET" and match:
            name, data = app.preview_pdf(int(match.group(1)))
            disposition = "inline; filename*=UTF-8''%s" % quote(name or "document.pdf")
            self._send(200, data, "application/pdf", {"Content-Disposition": disposition})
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
    parser.add_argument("--scan-interval", type=int, default=30, help="监控目录扫描间隔秒数，默认 30")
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
    if config_loaded:
        try:
            config_namespace = runpy.run_path(config_path)
            watch_dirs = config_namespace.get("WATCH_DIRS", [])
            document_extensions = config_namespace.get("SUPPORTED_EXTENSIONS")
            if document_extensions is None:
                # 兼容旧配置名。
                document_extensions = config_namespace.get("DOCUMENT_EXTENSIONS")
        except Exception as exc:
            sys.stderr.write("配置文件加载失败：%s\n%s\n" % (config_path, exc))
            return 2
    else:
        sys.stderr.write("配置文件不存在，保留数据库中的监控目录配置：%s\n" % config_path)

    app = App(
        args.data_dir,
        timeout=args.timeout,
        no_open=args.no_open,
        search_mode=args.search_mode,
        scan_interval=args.scan_interval,
        max_upload_mb=args.max_upload_mb,
        watch_dirs=watch_dirs,
        document_extensions=document_extensions,
        trash_dir=args.trash_dir,
    )
    if config_loaded:
        sync_summary = app.sync_watch_dirs()
        if sync_summary.get("errors"):
            for message in sync_summary["errors"]:
                sys.stderr.write("[watch] %s\n" % message)
    else:
        sync_summary = {"added": 0, "updated": 0, "removed": 0, "scans": []}
    app.start_scan_loop()
    server = DocSpiritServer((args.host, args.port), app)
    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host

    print("=" * 62)
    print(" %s v%s" % (APP_NAME, APP_VERSION))
    print(" 访问地址: http://%s:%d" % (display_host, args.port))
    print(" 数据目录: %s" % app.store.data_dir)
    print(" 导入回收: %s" % app.store.trash_dir)
    print(
        " 搜索索引: %s"
        % (
            "FTS5 trigram"
            if app.store.fts_mode == "trigram"
            else "LIKE 兜底（当前 SQLite 不支持 FTS5 trigram）"
        )
    )
    print(" 监控扫描: 每 %d 秒" % app.scan_interval)
    print(" 配置文件: %s" % config_path)
    print(" 监控目录: %d 个（新增 %d / 更新 %d / 移除 %d）" % (
        len(app.store.list_watches()),
        sync_summary.get("added", 0),
        sync_summary.get("updated", 0),
        sync_summary.get("removed", 0),
    ))
    print(" 首次打开页面请设置主密码；Ctrl+C 退出。")
    print("=" * 62)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在退出…")
    finally:
        server.server_close()
        app.cleanup_temp()
        app.store.close()


if __name__ == "__main__":
    main()
