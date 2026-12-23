# -*- coding: utf-8 -*-
"""数据层：SQLite 表结构、层级/文档管理、加密保险库、监控目录与待导入任务。"""

import hashlib
import io
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_id INTEGER,
    name TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_nodes_parent ON nodes(parent_id);

CREATE TABLE IF NOT EXISTS docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id INTEGER,
    name TEXT NOT NULL,
    ext TEXT,
    size INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    vault_name TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_docs_node ON docs(node_id);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assets (
    sha256 TEXT PRIMARY KEY,
    ext TEXT NOT NULL,
    size INTEGER NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS watch_dirs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    recursive INTEGER NOT NULL DEFAULT 1,
    include_existing INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    last_scan_at REAL,
    last_error TEXT
);

CREATE TABLE IF NOT EXISTS watch_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    watch_id INTEGER NOT NULL REFERENCES watch_dirs(id) ON DELETE CASCADE,
    rel_path TEXT NOT NULL,
    source_path TEXT NOT NULL,
    name TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    state TEXT NOT NULL,
    node_id INTEGER,
    error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    imported_doc_id INTEGER,
    import_name TEXT,
    UNIQUE(watch_id, rel_path)
);
CREATE INDEX IF NOT EXISTS idx_watch_files_watch ON watch_files(watch_id);
CREATE INDEX IF NOT EXISTS idx_watch_files_state ON watch_files(state);
"""

ACTIVE_TASK_STATES = ("pending", "failed", "changed", "missing", "importing")
TASK_STATE_LABELS = {
    "pending": "待处理",
    "failed": "失败",
    "changed": "文件已变化",
    "missing": "源文件缺失",
    "importing": "导入中",
    "imported": "已导入",
    "ignored": "已忽略",
    "baseline": "基线文件",
}
WATCH_SKIP_NAMES = {
    ".ds_store",
    "thumbs.db",
    "desktop.ini",
    "$recycle.bin",
    "system volume information",
    "__macosx",
}
WATCH_SKIP_DIR_NAMES = {"node_modules", "__pycache__", "lost+found", "trash"}
TEMP_FILE_SUFFIXES = (
    ".tmp",
    ".temp",
    ".bak",
    ".swp",
    ".swo",
    ".lock",
    ".crdownload",
    ".part",
    ".partial",
    ".download",
)
IMAGE_EXTENSIONS = (
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg",
    ".ico", ".tiff", ".tif",
)


def detect_image_ext(path):
    """按文件头识别图片类型，返回规范扩展名；非图片返回 None。"""
    try:
        with open(path, "rb") as handle:
            head = handle.read(4096)
    except OSError:
        return None
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    if head.startswith(b"BM"):
        return ".bmp"
    if head.startswith((b"\x00\x00\x01\x00", b"\x00\x00\x02\x00")):
        return ".ico"
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return ".tif"
    lowered = head.lower().lstrip(b"\xef\xbb\xbf\x00 \t\r\n")
    if lowered.startswith(b"<svg") or (
        (lowered.startswith(b"<?xml") or lowered.startswith(b"<!--"))
        and b"<svg" in lowered[:2048]
    ):
        return ".svg"
    return None
class SourceChangedError(Exception):
    """回写时源文件仍在变化，稍后重试。"""


DEFAULT_DOCUMENT_EXTENSIONS = (
    ".doc", ".docx", ".docm", ".dot", ".dotx", ".dotm",
    ".xls", ".xlsx", ".xlsm", ".xlsb", ".xlt", ".xltx", ".xltm", ".csv",
    ".ppt", ".pptx", ".pptm", ".pps", ".ppsx", ".ppsm",
    ".pot", ".potx", ".potm",
    ".pdf", ".ofd",
    ".txt", ".md", ".markdown", ".rtf",
    ".odt", ".ods", ".odp",
    ".wps", ".wpt", ".et", ".ett", ".dps", ".dpt",
    ".epub", ".mht", ".mhtml", ".htm", ".html",
    ".vsd", ".vsdx",
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg",
    ".ico", ".tiff", ".tif",
)


def normalize_document_extensions(values):
    if isinstance(values, str):
        values = [values]
    result = []
    for value in values or []:
        ext = str(value).strip().lower()
        if not ext:
            continue
        if not ext.startswith("."):
            ext = "." + ext
        if ext not in result:
            result.append(ext)
    return tuple(result) if result else DEFAULT_DOCUMENT_EXTENSIONS


def is_document_name(name, extensions):
    ext = os.path.splitext(name or "")[1].lower()
    return bool(ext) and ext in extensions


def is_ignored_upload_segment(name):
    """目录上传中应跳过的隐藏/临时/无关目录或文件名。"""
    name = (name or "").strip()
    lower = name.lower()
    if not name:
        return True
    if name.startswith(".") or name.startswith("~$"):
        return True
    if lower in WATCH_SKIP_NAMES or lower in WATCH_SKIP_DIR_NAMES:
        return True
    return lower.endswith(TEMP_FILE_SUFFIXES)


def _like_escape(text):
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _chunks(items, size=400):
    items = list(items)
    for start in range(0, len(items), size):
        yield items[start:start + size]


class Store:
    def __init__(self, data_dir, search_mode="auto", document_extensions=None, trash_dir=None):
        self.data_dir = os.path.abspath(data_dir)
        self.document_extensions = normalize_document_extensions(document_extensions)
        self._document_extension_set = frozenset(self.document_extensions)
        self.trash_dir = os.path.abspath(
            trash_dir or os.path.join(os.path.dirname(self.data_dir), "trash")
        )
        self._trash_lock = threading.Lock()
        self.vault = os.path.join(self.data_dir, "vault")
        self.images = os.path.join(self.vault, "images")
        self.assets = os.path.join(self.data_dir, "assets")
        os.makedirs(self.vault, exist_ok=True)
        os.makedirs(self.images, exist_ok=True)
        os.makedirs(self.assets, exist_ok=True)
        self._chmod(self.data_dir, 0o700)
        self._chmod(self.vault, 0o700)
        self._chmod(self.images, 0o700)
        self._chmod(self.assets, 0o700)
        self.db_path = os.path.join(self.data_dir, "doc_spirit.db")
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.lock = threading.RLock()
        self.fts_mode = "none"
        with self.lock, self.conn:
            self.conn.executescript(SCHEMA)
            self._migrate_locked()
            self._init_fts_locked(search_mode)
            self.conn.execute(
                "UPDATE watch_files SET state='failed', error=? WHERE state='importing'",
                ("服务重启，导入中断，请重试",),
            )
        self._chmod(self.db_path, 0o600)
        self._cleanup_partial_vault()
        self._cleanup_partial_assets()

    def _migrate_locked(self):
        """为旧数据库补充新增字段。"""
        columns = {
            row["name"] for row in self.conn.execute("PRAGMA table_info(watch_files)").fetchall()
        }
        if "import_name" not in columns:
            self.conn.execute("ALTER TABLE watch_files ADD COLUMN import_name TEXT")

        doc_columns = {
            row["name"] for row in self.conn.execute("PRAGMA table_info(docs)").fetchall()
        }
        if "updated_at" not in doc_columns:
            self.conn.execute("ALTER TABLE docs ADD COLUMN updated_at REAL")
            self.conn.execute(
                "UPDATE docs SET updated_at=created_at WHERE updated_at IS NULL"
            )

    @staticmethod
    def _chmod(path, mode):
        try:
            os.chmod(path, mode)
        except OSError:
            pass

    @staticmethod
    def _fsync_dir(path):
        try:
            fd = os.open(path, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(fd)
        except OSError:
            pass
        finally:
            os.close(fd)

    def close(self):
        with self.lock:
            self.conn.close()

    def _cleanup_partial_vault(self):
        try:
            for name in os.listdir(self.vault):
                if name.endswith(".tmp"):
                    try:
                        os.remove(os.path.join(self.vault, name))
                    except OSError:
                        pass
        except OSError:
            pass

    def _cleanup_partial_assets(self):
        try:
            for name in os.listdir(self.assets):
                if name.startswith(".asset-") and name.endswith(".tmp"):
                    try:
                        os.remove(os.path.join(self.assets, name))
                    except OSError:
                        pass
        except OSError:
            pass

    # ------------------------------------------------------------ meta
    def get_meta(self, key):
        with self.lock:
            row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
            return row["value"] if row else None

    def set_meta(self, key, value):
        with self.lock, self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, value)
            )

    def doc_count(self):
        with self.lock:
            return self.conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]

    # ------------------------------------------------------------ 搜索索引
    def _init_fts_locked(self, search_mode):
        """检测 FTS5 trigram；不可用时退化为 LIKE 检索（Kylin 的 SQLite 3.32 即如此）。"""
        if search_mode == "like":
            self.fts_mode = "none"
            return

        existing = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='docs_fts'"
        ).fetchone()
        if existing:
            sql = (existing["sql"] or "").lower()
            if "trigram" not in sql:
                self.fts_mode = "none"
                return
            try:
                self.conn.execute("SELECT rowid FROM docs_fts LIMIT 0")
                indexed = self.conn.execute("SELECT COUNT(*) FROM docs_fts").fetchone()[0]
                total = self.conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
            except sqlite3.OperationalError:
                indexed, total = -1, 0
            if indexed == total:
                self.fts_mode = "trigram"
                return
            try:
                self.conn.execute("DROP TABLE docs_fts")
            except sqlite3.OperationalError:
                self.fts_mode = "none"
                return

        try:
            self.conn.execute(
                "CREATE VIRTUAL TABLE docs_fts USING fts5("
                "name, doc_id UNINDEXED, tokenize='trigram')"
            )
        except sqlite3.OperationalError:
            self.fts_mode = "none"
            return

        self.fts_mode = "trigram"
        rows = self.conn.execute("SELECT id, name FROM docs").fetchall()
        if rows:
            self.conn.executemany(
                "INSERT INTO docs_fts(name, doc_id) VALUES(?, ?)",
                [(row["name"], row["id"]) for row in rows],
            )

    def _fts_available(self):
        return self.fts_mode == "trigram"

    def _insert_fts_locked(self, doc_id, name):
        if self._fts_available():
            self.conn.execute(
                "INSERT INTO docs_fts(name, doc_id) VALUES(?, ?)", (name, doc_id)
            )

    def _delete_fts_locked(self, doc_ids):
        if not self._fts_available():
            return
        for chunk in _chunks(doc_ids):
            self.conn.executemany(
                "DELETE FROM docs_fts WHERE doc_id=?", [(doc_id,) for doc_id in chunk]
            )

    # ------------------------------------------------------------ 名称校验
    @staticmethod
    def _clean_node_name(name):
        name = (name or "").strip()
        if not name:
            raise ValueError("名称不能为空")
        if len(name) > 120:
            raise ValueError("名称过长")
        if "/" in name or "\0" in name:
            raise ValueError("名称不能包含 /")
        return name

    @staticmethod
    def _clean_doc_name(name):
        name = (name or "").strip()
        if not name:
            raise ValueError("文件名不能为空")
        if len(name) > 255:
            raise ValueError("文件名过长")
        if "/" in name or "\0" in name:
            raise ValueError("文件名不能包含 /")
        return name

    @staticmethod
    def parse_relative_path(rel_path, name=None):
        """解析上传/导入的相对路径，返回 (目录名列表, 文件名)。"""
        raw = (rel_path or "").strip().replace("\\", "/")
        if raw.startswith("/"):
            raise ValueError("相对路径不能是绝对路径")
        parts = raw.split("/") if raw else []
        if any(part in ("", ".", "..") for part in parts):
            raise ValueError("相对路径包含非法片段")
        if len(parts) > 64:
            raise ValueError("目录层级过深")
        if parts:
            file_name = parts[-1]
            dirs = parts[:-1]
        else:
            file_name = name
            dirs = []
        if not file_name:
            raise ValueError("缺少文件名")
        if name is not None and name != file_name:
            raise ValueError("文件名与路径不一致")
        file_name = Store._clean_doc_name(file_name)
        dirs = [Store._clean_node_name(part) for part in dirs]
        return dirs, file_name

    # ------------------------------------------------------------ 层级
    def _add_node_locked(self, parent_id, name):
        cursor = self.conn.execute(
            "INSERT INTO nodes(parent_id, name) VALUES(?, ?)", (parent_id, name)
        )
        return cursor.lastrowid

    def _siblings_locked(self, parent_id):
        if parent_id:
            return self.conn.execute(
                "SELECT id, name FROM nodes WHERE parent_id=?", (parent_id,)
            ).fetchall()
        return self.conn.execute(
            "SELECT id, name FROM nodes WHERE parent_id IS NULL"
        ).fetchall()

    def _find_sibling_locked(self, parent_id, name, exclude_id=None):
        target = name.casefold()
        for row in self._siblings_locked(parent_id):
            if exclude_id and row["id"] == exclude_id:
                continue
            if row["name"].casefold() == target:
                return row
        return None

    def _ensure_child_node_locked(self, parent_id, name):
        name = self._clean_node_name(name)
        existing = self._find_sibling_locked(parent_id, name)
        if existing:
            return existing["id"]
        return self._add_node_locked(parent_id, name)

    def get_node(self, node_id):
        if not node_id:
            return None
        with self.lock:
            row = self.conn.execute(
                "SELECT id, parent_id, name FROM nodes WHERE id=?", (node_id,)
            ).fetchone()
            return dict(row) if row else None

    def node_info(self, node_id):
        if not node_id:
            return {"id": 0, "parent_id": None, "name": "全部文档", "path": []}
        with self.lock:
            row = self.conn.execute(
                "SELECT id, parent_id, name FROM nodes WHERE id=?", (node_id,)
            ).fetchone()
            if not row:
                return None
            return {
                "id": row["id"],
                "parent_id": row["parent_id"],
                "name": row["name"],
                "path": self._node_path_locked(node_id),
            }

    def _descendant_ids_locked(self, node_id):
        result = [node_id]
        queue = [node_id]
        while queue:
            current = queue.pop()
            rows = self.conn.execute(
                "SELECT id FROM nodes WHERE parent_id=?", (current,)
            ).fetchall()
            for row in rows:
                result.append(row["id"])
                queue.append(row["id"])
        return result

    def _is_descendant_locked(self, node_id, ancestor_id):
        current = node_id
        seen = set()
        while current:
            if current == ancestor_id:
                return True
            if current in seen:
                return False
            seen.add(current)
            row = self.conn.execute(
                "SELECT parent_id FROM nodes WHERE id=?", (current,)
            ).fetchone()
            if not row:
                return False
            current = row["parent_id"]
        return False

    def create_node(self, parent_id, name):
        name = self._clean_node_name(name)
        with self.lock, self.conn:
            if parent_id:
                if not self.conn.execute(
                    "SELECT 1 FROM nodes WHERE id=?", (parent_id,)
                ).fetchone():
                    raise ValueError("父层级不存在")
            if self._find_sibling_locked(parent_id, name):
                raise ValueError("同级已存在同名文件夹")
            node_id = self._add_node_locked(parent_id, name)
        return self.node_info(node_id)

    def rename_node(self, node_id, name):
        name = self._clean_node_name(name)
        with self.lock, self.conn:
            row = self.conn.execute(
                "SELECT id, parent_id, name FROM nodes WHERE id=?", (node_id,)
            ).fetchone()
            if not row:
                raise ValueError("层级不存在")
            if self._find_sibling_locked(row["parent_id"], name, exclude_id=node_id):
                raise ValueError("同级已存在同名文件夹")
            self.conn.execute("UPDATE nodes SET name=? WHERE id=?", (name, node_id))
        return self.node_info(node_id)

    def move_node(self, node_id, parent_id):
        if parent_id == 0:
            parent_id = None
        with self.lock, self.conn:
            row = self.conn.execute(
                "SELECT id, parent_id, name FROM nodes WHERE id=?", (node_id,)
            ).fetchone()
            if not row:
                raise ValueError("层级不存在")
            if parent_id is not None:
                if not self.conn.execute(
                    "SELECT 1 FROM nodes WHERE id=?", (parent_id,)
                ).fetchone():
                    raise ValueError("目标层级不存在")
                if parent_id == node_id or self._is_descendant_locked(parent_id, node_id):
                    raise ValueError("不能移动到自身或子层级")
            if self._find_sibling_locked(parent_id, row["name"], exclude_id=node_id):
                raise ValueError("目标层级已存在同名文件夹")
            self.conn.execute(
                "UPDATE nodes SET parent_id=? WHERE id=?", (parent_id, node_id)
            )
        return self.node_info(node_id)

    def delete_node(self, node_id):
        with self.lock, self.conn:
            if not self.conn.execute(
                "SELECT 1 FROM nodes WHERE id=?", (node_id,)
            ).fetchone():
                raise ValueError("层级不存在")
            node_ids = self._descendant_ids_locked(node_id)
            doc_rows = []
            for chunk in _chunks(node_ids):
                marks = ",".join("?" for _ in chunk)
                doc_rows.extend(
                    self.conn.execute(
                        "SELECT id, vault_name FROM docs WHERE node_id IN (%s)" % marks,
                        chunk,
                    ).fetchall()
                )
            doc_ids = [row["id"] for row in doc_rows]
            vault_names = [row["vault_name"] for row in doc_rows]
            self._delete_fts_locked(doc_ids)
            for chunk in _chunks(node_ids):
                marks = ",".join("?" for _ in chunk)
                self.conn.execute(
                    "UPDATE watch_files SET node_id=NULL WHERE node_id IN (%s)" % marks,
                    chunk,
                )
                self.conn.execute(
                    "DELETE FROM docs WHERE node_id IN (%s)" % marks, chunk
                )
                self.conn.execute(
                    "DELETE FROM nodes WHERE id IN (%s)" % marks, chunk
                )
        for vault_name in vault_names:
            self._remove_vault_file(vault_name)
        return {"deleted_nodes": len(node_ids), "deleted_docs": len(doc_ids)}

    # ------------------------------------------------------------ 层级树
    def _node_path_locked(self, node_id):
        chain = []
        seen = set()
        current = node_id
        while current:
            if current in seen:
                break
            seen.add(current)
            row = self.conn.execute(
                "SELECT id, parent_id, name FROM nodes WHERE id=?", (current,)
            ).fetchone()
            if not row:
                break
            chain.append({"id": row["id"], "name": row["name"]})
            current = row["parent_id"]
        chain.reverse()
        return chain

    def node_path(self, node_id):
        if not node_id:
            return []
        with self.lock:
            return self._node_path_locked(node_id)

    def node_paths(self, node_ids):
        result = {}
        with self.lock:
            for node_id in set(n for n in node_ids if n):
                result[node_id] = [n["name"] for n in self._node_path_locked(node_id)]
        return result

    def node_id_paths(self, node_ids):
        """返回每个层级从根到自身的 id 路径，供前端判断祖先关系。"""
        result = {}
        with self.lock:
            for node_id in set(n for n in node_ids if n):
                result[node_id] = [n["id"] for n in self._node_path_locked(node_id)]
        return result

    def descendant_node_ids(self, node_ids):
        """返回这些层级及其全部后代层级 id，用于搜索时排除已选文件夹。"""
        result = set()
        with self.lock:
            for node_id in set(n for n in node_ids if n):
                result.update(self._descendant_ids_locked(node_id))
        return result

    def _has_children_locked(self, node_id):
        row = self.conn.execute(
            "SELECT 1 FROM nodes WHERE parent_id=? "
            "UNION ALL SELECT 1 FROM docs WHERE node_id=? LIMIT 1",
            (node_id, node_id),
        ).fetchone()
        return bool(row)

    def tree(self, parent_id):
        with self.lock:
            if parent_id:
                if not self.conn.execute(
                    "SELECT 1 FROM nodes WHERE id=?", (parent_id,)
                ).fetchone():
                    raise ValueError("层级不存在")
                node_rows = self.conn.execute(
                    "SELECT id, name FROM nodes WHERE parent_id=? ORDER BY name COLLATE NOCASE",
                    (parent_id,),
                ).fetchall()
                doc_rows = self.conn.execute(
                    "SELECT id, node_id, name, ext, size, created_at, updated_at FROM docs "
                    "WHERE node_id=? ORDER BY name COLLATE NOCASE",
                    (parent_id,),
                ).fetchall()
            else:
                node_rows = self.conn.execute(
                    "SELECT id, name FROM nodes WHERE parent_id IS NULL ORDER BY name COLLATE NOCASE"
                ).fetchall()
                doc_rows = self.conn.execute(
                    "SELECT id, node_id, name, ext, size, created_at, updated_at FROM docs "
                    "WHERE node_id IS NULL ORDER BY name COLLATE NOCASE"
                ).fetchall()

            nodes = [
                {
                    "id": row["id"],
                    "name": row["name"],
                    "has_children": self._has_children_locked(row["id"]),
                }
                for row in node_rows
            ]
            docs = [
                {
                    "id": row["id"],
                    "node_id": row["node_id"],
                    "name": row["name"],
                    "ext": row["ext"] or "",
                    "size": row["size"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"] or row["created_at"],
                }
                for row in doc_rows
            ]
            path = self._node_path_locked(parent_id) if parent_id else []
            return {"parent_id": parent_id or 0, "path": path, "nodes": nodes, "docs": docs}

    # ------------------------------------------------------------ 文档
    def get_doc(self, doc_id):
        with self.lock:
            return self.conn.execute("SELECT * FROM docs WHERE id=?", (doc_id,)).fetchone()

    def get_docs(self, doc_ids):
        ids = sorted({int(doc_id) for doc_id in (doc_ids or []) if int(doc_id) > 0})
        if not ids:
            return []
        rows = []
        with self.lock:
            for chunk in _chunks(ids):
                marks = ",".join("?" * len(chunk))
                rows.extend(
                    self.conn.execute(
                        "SELECT id, node_id, name, ext, size, created_at, updated_at, vault_name "
                        "FROM docs WHERE id IN (%s)" % marks,
                        tuple(chunk),
                    ).fetchall()
                )
        return rows

    def docs_in_nodes(self, node_ids):
        ids = sorted({int(node_id) for node_id in (node_ids or []) if int(node_id) > 0})
        if not ids:
            return []
        rows = []
        with self.lock:
            for chunk in _chunks(ids):
                marks = ",".join("?" * len(chunk))
                rows.extend(
                    self.conn.execute(
                        "SELECT id, node_id, name, ext, size, created_at, updated_at, vault_name "
                        "FROM docs WHERE node_id IN (%s)" % marks,
                        tuple(chunk),
                    ).fetchall()
                )
        return rows

    def _insert_doc_locked(self, name, node_id, size, vault_name, updated_at=None):
        ext = os.path.splitext(name)[1].lower()
        now = time.time()
        updated = now if updated_at is None else updated_at
        cursor = self.conn.execute(
            "INSERT INTO docs(node_id, name, ext, size, created_at, updated_at, vault_name) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            (node_id, name, ext, size, now, updated, vault_name),
        )
        doc_id = cursor.lastrowid
        self._insert_fts_locked(doc_id, name)
        return doc_id, ext

    def rename_doc(self, doc_id, name):
        name = self._clean_doc_name(name)
        with self.lock, self.conn:
            row = self.conn.execute(
                "SELECT id, name FROM docs WHERE id=?", (doc_id,)
            ).fetchone()
            if not row:
                raise ValueError("文档不存在")
            ext = os.path.splitext(name)[1].lower()
            self.conn.execute(
                "UPDATE docs SET name=?, ext=? WHERE id=?", (name, ext, doc_id)
            )
            self._delete_fts_locked([doc_id])
            self._insert_fts_locked(doc_id, name)
        return {"id": doc_id, "name": name, "ext": ext}

    def move_doc(self, doc_id, node_id):
        if node_id == 0:
            node_id = None
        with self.lock, self.conn:
            if not self.conn.execute(
                "SELECT 1 FROM docs WHERE id=?", (doc_id,)
            ).fetchone():
                raise ValueError("文档不存在")
            if node_id and not self.conn.execute(
                "SELECT 1 FROM nodes WHERE id=?", (node_id,)
            ).fetchone():
                raise ValueError("目标层级不存在")
            self.conn.execute(
                "UPDATE docs SET node_id=? WHERE id=?", (node_id, doc_id)
            )
        return {"id": doc_id, "node_id": node_id}

    def delete_doc(self, doc_id):
        with self.lock, self.conn:
            row = self.conn.execute(
                "SELECT id, vault_name FROM docs WHERE id=?", (doc_id,)
            ).fetchone()
            if not row:
                raise ValueError("文档不存在")
            self._delete_fts_locked([doc_id])
            self.conn.execute("DELETE FROM docs WHERE id=?", (doc_id,))
        self._remove_vault_file(row["vault_name"])
        return {"deleted_docs": 1}

    def _remove_vault_file(self, vault_name):
        try:
            os.remove(os.path.join(self.vault, vault_name))
        except OSError:
            pass

    @staticmethod
    def is_plain_image(ext):
        """图片一律以明文保存，不参与加解密。"""
        return (ext or "").lower() in IMAGE_EXTENSIONS

    def _store_plain_image(self, source, ext, expected_size=None):
        """把图片原样写入 vault/images，不做加密。返回 (vault_name, size)。"""
        ext = (ext or "").lower()
        if ext not in IMAGE_EXTENSIONS:
            raise ValueError("不是支持的图片类型")
        vault_name = "images/%s%s" % (uuid.uuid4().hex, ext)
        dst = os.path.join(self.vault, vault_name)
        temp_path = os.path.join(self.vault, ".image-" + uuid.uuid4().hex + ".tmp")
        try:
            if hasattr(source, "read"):
                reader = source
                close_reader = False
            else:
                reader = open(source, "rb")
                close_reader = True
            try:
                with open(temp_path, "wb") as out:
                    shutil.copyfileobj(reader, out, 1024 * 1024)
            finally:
                if close_reader:
                    reader.close()
            size = os.path.getsize(temp_path)
            if expected_size is not None and size != expected_size:
                raise ValueError("上传大小不一致")
            self._chmod(temp_path, 0o600)
            os.replace(temp_path, dst)
            self._fsync_dir(self.images)
            return vault_name, size
        except Exception:
            try:
                os.remove(temp_path)
            except OSError:
                pass
            raise


    # ------------------------------------------------------------ Markdown 图片资源
    def import_image_asset(self, reader, expected_size=None):
        """把图片保存到全局资源目录，并按 SHA-256 去重。"""
        temp_path = os.path.join(self.assets, ".asset-" + uuid.uuid4().hex + ".tmp")
        digest = hashlib.sha256()
        size = 0
        final_path = None
        created_file = False
        try:
            with open(temp_path, "wb") as out:
                while True:
                    chunk = reader.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
                    out.write(chunk)
                    size += len(chunk)
            if expected_size is not None and size != expected_size:
                raise ValueError("上传大小不一致")
            ext = detect_image_ext(temp_path)
            if not ext:
                raise ValueError("只支持上传图片文件")
            sha256 = digest.hexdigest()
            with self.lock, self.conn:
                row = self.conn.execute(
                    "SELECT sha256, ext, size, created_at FROM assets WHERE sha256=?",
                    (sha256,),
                ).fetchone()
                if row:
                    existing_path = os.path.join(self.assets, sha256 + row["ext"])
                    if os.path.isfile(existing_path):
                        try:
                            os.remove(temp_path)
                        except OSError:
                            pass
                        return {
                            "sha256": sha256,
                            "ext": row["ext"],
                            "size": row["size"],
                            "dedup": True,
                        }
                    final_path = existing_path
                    ext = row["ext"]
                else:
                    final_path = os.path.join(self.assets, sha256 + ext)
                self._chmod(temp_path, 0o600)
                os.replace(temp_path, final_path)
                created_file = not row
                self._fsync_dir(self.assets)
                if not row:
                    self.conn.execute(
                        "INSERT OR IGNORE INTO assets(sha256, ext, size, created_at) "
                        "VALUES(?, ?, ?, ?)",
                        (sha256, ext, size, time.time()),
                    )
            return {"sha256": sha256, "ext": ext, "size": size, "dedup": False}
        except Exception:
            try:
                os.remove(temp_path)
            except OSError:
                pass
            if created_file and final_path:
                try:
                    os.remove(final_path)
                except OSError:
                    pass
            raise

    def get_image_asset(self, sha256):
        with self.lock:
            row = self.conn.execute(
                "SELECT sha256, ext, size, created_at FROM assets WHERE sha256=?",
                (sha256,),
            ).fetchone()
        if not row:
            return None
        path = os.path.join(self.assets, row["sha256"] + row["ext"])
        if not os.path.isfile(path):
            return None
        return {
            "sha256": row["sha256"],
            "ext": row["ext"],
            "size": row["size"],
            "created_at": row["created_at"],
            "path": path,
        }

    # ------------------------------------------------------------ 导入 / 上传
    def import_upload(self, reader, name, node_id, rel_path, provider, key, expected_size=None,
                      updated_at=None):
        dirs, name = self.parse_relative_path(rel_path, name)
        if not is_document_name(name, self._document_extension_set):
            ext = os.path.splitext(name)[1].lower()
            if ext:
                raise ValueError("不支持的文件类型：%s" % ext)
            raise ValueError("不支持没有扩展名的文件：%s" % name)
        if dirs:
            # 目录上传：跳过隐藏/临时/无关名称。
            if any(is_ignored_upload_segment(part) for part in dirs) or is_ignored_upload_segment(name):
                raise ValueError("目录上传包含隐藏/临时文件或无关目录：%s" % name)
        with self.lock, self.conn:
            if node_id and not self.conn.execute(
                "SELECT 1 FROM nodes WHERE id=?", (node_id,)
            ).fetchone():
                raise ValueError("目标层级不存在")
            parent_id = node_id or None
            for part in dirs:
                parent_id = self._ensure_child_node_locked(parent_id, part)

        ext = os.path.splitext(name)[1].lower()
        if ext in IMAGE_EXTENSIONS:
            try:
                vault_name, size = self._store_plain_image(reader, ext, expected_size)
                with self.lock, self.conn:
                    doc_id, ext = self._insert_doc_locked(
                        name, parent_id, size, vault_name, updated_at=updated_at
                    )
            except Exception:
                if "vault_name" in locals():
                    self._remove_vault_file(vault_name)
                raise
        else:
            vault_name = uuid.uuid4().hex + ".dsp"
            dst = os.path.join(self.vault, vault_name)
            try:
                info = provider.encrypt_stream(reader, dst, key)
                if expected_size is not None and info["size"] != expected_size:
                    raise ValueError("上传大小不一致")
                if not provider.verify_stream(dst, key):
                    raise ValueError("加密校验失败")
                size = info["size"]
                with self.lock, self.conn:
                    doc_id, ext = self._insert_doc_locked(
                        name, parent_id, size, vault_name, updated_at=updated_at
                    )
            except Exception:
                self._remove_vault_file(vault_name)
                raise
        return {
            "id": doc_id,
            "node_id": parent_id,
            "name": name,
            "ext": ext,
            "size": size,
        }

    def replace_doc_bytes(self, doc_id, data, provider, key):
        """用内存中的新内容原子替换文档密文，供页面内纯文本编辑使用。"""
        with self.lock:
            row = self.conn.execute(
                "SELECT id, vault_name FROM docs WHERE id=?", (doc_id,)
            ).fetchone()
            if not row:
                raise ValueError("文档已被删除")
            vault_name = row["vault_name"]
        vault_path = os.path.join(self.vault, vault_name)
        enc_path = os.path.join(self.vault, ".edit-" + uuid.uuid4().hex + ".tmp")
        try:
            info = provider.encrypt_stream(io.BytesIO(data), enc_path, key)
            if not provider.verify_stream(enc_path, key):
                raise ValueError("加密校验失败")
            self._chmod(enc_path, 0o600)
            with self.lock, self.conn:
                row = self.conn.execute(
                    "SELECT vault_name FROM docs WHERE id=?", (doc_id,)
                ).fetchone()
                if not row:
                    raise ValueError("文档已被删除")
                if row["vault_name"] != vault_name:
                    raise ValueError("文档存储已变化，请重试")
                os.replace(enc_path, vault_path)
                self._fsync_dir(self.vault)
                self.conn.execute(
                    "UPDATE docs SET size=?, updated_at=? WHERE id=?",
                    (info["size"], time.time(), doc_id),
                )
        except Exception:
            try:
                os.remove(enc_path)
            except OSError:
                pass
            raise
        return {"id": doc_id, "size": info["size"]}

    def write_back_doc(self, doc_id, source_path, provider, key):
        """把系统程序编辑后的明文加密回写，供打开/编辑流程使用。"""
        with self.lock:
            row = self.conn.execute(
                "SELECT id, vault_name FROM docs WHERE id=?", (doc_id,)
            ).fetchone()
            if not row:
                raise ValueError("文档已被删除")
            vault_name = row["vault_name"]
        vault_path = os.path.join(self.vault, vault_name)
        enc_path = os.path.join(self.vault, ".writeback-" + uuid.uuid4().hex + ".tmp")
        try:
            before = os.stat(source_path)
            info = provider.encrypt_stream(source_path, enc_path, key)
            if not provider.verify_matches_source(enc_path, source_path, key):
                raise SourceChangedError("文件在回写过程中发生变化")
            after = os.stat(source_path)
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise SourceChangedError("文件在回写过程中发生变化")
            self._chmod(enc_path, 0o600)
            with self.lock, self.conn:
                row = self.conn.execute(
                    "SELECT vault_name FROM docs WHERE id=?", (doc_id,)
                ).fetchone()
                if not row:
                    raise ValueError("文档已被删除")
                if row["vault_name"] != vault_name:
                    raise ValueError("文档存储已变化，请重试")
                os.replace(enc_path, vault_path)
                self._fsync_dir(self.vault)
                self.conn.execute(
                    "UPDATE docs SET size=?, updated_at=? WHERE id=?",
                    (info["size"], time.time(), doc_id),
                )
        except Exception:
            try:
                os.remove(enc_path)
            except OSError:
                pass
            raise
        return {"id": doc_id, "size": info["size"]}

    def import_move_file(self, source_path, node_id, provider, key, trash_destination=None, doc_name=None):
        """保存并校验 -> 把源文件移入项目 trash 目录。用于监控目录任务导入；图片不加密。"""
        name = self._clean_doc_name(doc_name or os.path.basename(source_path))
        with self.lock, self.conn:
            if node_id and not self.conn.execute(
                "SELECT 1 FROM nodes WHERE id=?", (node_id,)
            ).fetchone():
                raise ValueError("目标层级不存在")
        ext = os.path.splitext(name)[1].lower()
        is_plain_image = ext in IMAGE_EXTENSIONS
        source_stat = os.stat(source_path)
        source_mtime = source_stat.st_mtime
        if is_plain_image:
            before = source_stat
            try:
                vault_name, size = self._store_plain_image(source_path, ext)
                after = os.stat(source_path)
                if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                    raise ValueError("源文件在导入过程中发生变化，源文件未移动")
            except Exception:
                if "vault_name" in locals():
                    self._remove_vault_file(vault_name)
                raise
        else:
            vault_name = uuid.uuid4().hex + ".dsp"
            dst = os.path.join(self.vault, vault_name)
            try:
                info = provider.encrypt_stream(source_path, dst, key)
                if not provider.verify_matches_source(dst, source_path, key):
                    raise ValueError("加密校验失败，源文件未移动")
                size = info["size"]
            except Exception:
                self._remove_vault_file(vault_name)
                raise
        try:
            with self.lock, self.conn:
                doc_id, ext = self._insert_doc_locked(
                    name, node_id, size, vault_name, updated_at=source_mtime
                )
            try:
                trash_path = self._move_source_to_trash(source_path, trash_destination)
            except Exception as exc:
                with self.lock, self.conn:
                    self._delete_fts_locked([doc_id])
                    self.conn.execute("DELETE FROM docs WHERE id=?", (doc_id,))
                raise ValueError("导入成功，但移动源文件到 trash 失败：%s" % exc)
        except Exception:
            self._remove_vault_file(vault_name)
            raise
        return {
            "id": doc_id,
            "node_id": node_id,
            "name": name,
            "ext": ext,
            "size": size,
            "trash_path": trash_path,
        }

    def _trash_destination_for_task(self, task, batch):
        """为每个导入批次生成唯一目录，并在其中保留监控目录和源相对路径。"""
        watch_path = task.get("watch_path") or ""
        watch_name = os.path.basename(os.path.normpath(watch_path)) if watch_path else ""
        if not watch_name:
            watch_name = "watch"
        watch_part = "watch-%s-%s" % (task["watch_id"], watch_name)
        parts = [
            part for part in str(task.get("rel_path") or "").replace("\\", "/").split("/")
            if part not in ("", ".", "..")
        ]
        if not parts:
            parts = [task["name"]]
        return os.path.join(self.trash_dir, batch, watch_part, *parts)

    def _move_source_to_trash(self, source_path, destination=None):
        """把导入完成的源文件移入 trash；目标重名时追加序号，避免覆盖。"""
        with self._trash_lock:
            os.makedirs(self.trash_dir, exist_ok=True)
            self._chmod(self.trash_dir, 0o700)
            if destination:
                root = os.path.abspath(self.trash_dir)
                target = os.path.abspath(destination)
                try:
                    inside = os.path.commonpath([root, target]) == root
                except ValueError:
                    inside = False
                if not inside:
                    raise ValueError("trash 目标路径越界")
            else:
                target = os.path.join(self.trash_dir, os.path.basename(source_path))
            target = self._unique_trash_path(target)
            parent = os.path.dirname(target)
            os.makedirs(parent, mode=0o700, exist_ok=True)
            self._chmod(parent, 0o700)
            shutil.move(source_path, target)
            return target

    @staticmethod
    def _unique_trash_path(path):
        if not os.path.exists(path):
            return path
        stem, ext = os.path.splitext(path)
        counter = 2
        while True:
            candidate = "%s (%d)%s" % (stem, counter, ext)
            if not os.path.exists(candidate):
                return candidate
            counter += 1

    # ------------------------------------------------------------ 回收站
    @staticmethod
    def _parse_trash_batch_time(batch):
        """从批次目录名（YYYYmmdd-HHMMSS-uuid）解析导入时间；无法解析返回 None。"""
        match = re.match(r"^(\d{8})-(\d{6})-", batch or "")
        if not match:
            return None
        try:
            parsed = time.strptime(
                "%s-%s" % (match.group(1), match.group(2)), "%Y%m%d-%H%M%S"
            )
        except ValueError:
            return None
        return time.mktime(parsed)

    def list_trash(self):
        """列出回收站里历史导入的源文件，按导入时间倒序。"""
        files = []
        total_size = 0
        if os.path.isdir(self.trash_dir):
            with self._trash_lock:
                for entry in os.scandir(self.trash_dir):
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            batch = entry.name
                            imported_at = self._parse_trash_batch_time(batch)
                            for dirpath, _dirnames, filenames in os.walk(entry.path):
                                for name in filenames:
                                    full = os.path.join(dirpath, name)
                                    try:
                                        stat = os.stat(full)
                                    except OSError:
                                        continue
                                    rel = os.path.relpath(full, self.trash_dir)
                                    files.append({
                                        "path": rel.replace(os.sep, "/"),
                                        "name": name,
                                        "size": stat.st_size,
                                        "mtime": stat.st_mtime,
                                        "batch": batch,
                                        "imported_at": imported_at or stat.st_mtime,
                                    })
                                    total_size += stat.st_size
                        elif entry.is_file(follow_symlinks=False):
                            stat = entry.stat(follow_symlinks=False)
                            files.append({
                                "path": entry.name,
                                "name": entry.name,
                                "size": stat.st_size,
                                "mtime": stat.st_mtime,
                                "batch": None,
                                "imported_at": stat.st_mtime,
                            })
                            total_size += stat.st_size
                    except OSError:
                        continue
        files.sort(key=lambda item: (item["imported_at"], item["path"]), reverse=True)
        return {
            "trash_dir": self.trash_dir,
            "count": len(files),
            "total_size": total_size,
            "files": files,
        }

    def empty_trash(self):
        """清空回收站，返回删除的文件数与释放的字节数。"""
        removed_files = 0
        freed_bytes = 0
        errors = []
        if not os.path.isdir(self.trash_dir):
            return {"removed_files": 0, "freed_bytes": 0, "errors": []}
        with self._trash_lock:
            for entry in os.scandir(self.trash_dir):
                try:
                    if entry.is_dir(follow_symlinks=False):
                        for dirpath, _dirnames, filenames in os.walk(entry.path):
                            for name in filenames:
                                try:
                                    freed_bytes += os.stat(
                                        os.path.join(dirpath, name)
                                    ).st_size
                                    removed_files += 1
                                except OSError:
                                    continue
                        shutil.rmtree(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        removed_files += 1
                        freed_bytes += entry.stat(follow_symlinks=False).st_size
                        os.remove(entry.path)
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    errors.append("%s: %s" % (entry.name, exc))
        return {
            "removed_files": removed_files,
            "freed_bytes": freed_bytes,
            "errors": errors,
        }

    def _resolve_trash_file(self, rel_path):
        """把回收站内的相对路径解析为绝对路径，拒绝越界和符号链接。"""
        rel = str(rel_path or "").replace("\\", "/").strip()
        if not rel or rel.startswith("/") or "\x00" in rel:
            raise ValueError("回收站文件路径无效")
        parts = [part for part in rel.split("/") if part not in ("", ".")]
        if not parts or any(part == ".." for part in parts):
            raise ValueError("回收站文件路径无效")
        root = os.path.realpath(self.trash_dir)
        candidate = os.path.realpath(os.path.join(root, *parts))
        if not candidate.startswith(root + os.sep):
            raise ValueError("回收站文件路径越界")
        if os.path.islink(candidate) or not os.path.isfile(candidate):
            raise ValueError("回收站文件不存在")
        return candidate

    def _prune_trash_parents_locked(self, path):
        root = os.path.realpath(self.trash_dir)
        parent = os.path.dirname(os.path.realpath(path))
        while parent != root and parent.startswith(root + os.sep):
            try:
                os.rmdir(parent)
            except OSError:
                break
            parent = os.path.dirname(parent)

    def import_trash_file(self, rel_path, node_id, provider, key, doc_name=None):
        """从回收站重新导入文件为文档；成功后把该文件移出回收站。"""
        path = self._resolve_trash_file(rel_path)
        name = self._clean_doc_name(doc_name or os.path.basename(path))
        stat = os.stat(path)
        with open(path, "rb") as handle:
            doc = self.import_upload(
                handle, name, node_id, "", provider, key,
                expected_size=stat.st_size, updated_at=stat.st_mtime,
            )
        with self._trash_lock:
            try:
                os.remove(path)
                self._prune_trash_parents_locked(path)
            except OSError:
                pass
        return doc

    # ------------------------------------------------------------ 搜索支持
    @staticmethod
    def _scope_sql(scope_node_id, alias="d"):
        """生成“当前层级及全部子层级”的 SQL 片段，根层级不生成限制。"""
        if not scope_node_id:
            return "", "", []
        prefix = (
            "WITH RECURSIVE scope(id) AS ("
            "SELECT ? UNION ALL "
            "SELECT n.id FROM nodes n JOIN scope s ON n.parent_id = s.id"
            ") "
        )
        return prefix, " AND %s.node_id IN (SELECT id FROM scope)" % alias, [scope_node_id]

    def fts_candidates(self, match, limit=500, scope_node_id=None):
        if not self._fts_available():
            return []
        prefix, scope_filter, scope_params = self._scope_sql(scope_node_id)
        sql = (
            prefix
            + "SELECT d.id, d.node_id, d.name, d.ext, d.size, d.created_at, d.updated_at, bm25(docs_fts) AS rank "
            "FROM docs_fts JOIN docs d ON d.id = docs_fts.doc_id "
            "WHERE docs_fts MATCH ?" + scope_filter + " ORDER BY rank LIMIT ?"
        )
        with self.lock:
            try:
                return self.conn.execute(
                    sql, tuple(scope_params + [match, limit])
                ).fetchall()
            except sqlite3.Error:
                return []

    def like_candidates(self, terms, limit=500, scope_node_id=None):
        prefix, scope_filter, scope_params = self._scope_sql(scope_node_id)
        sql = (
            prefix
            + "SELECT id, node_id, name, ext, size, created_at, updated_at, NULL AS rank FROM docs d WHERE "
            + " AND ".join(["d.name LIKE ? ESCAPE '\\'"] * len(terms))
            + scope_filter
            + " LIMIT ?"
        )
        params = scope_params + ["%" + _like_escape(term) + "%" for term in terms] + [limit]
        with self.lock:
            return self.conn.execute(sql, params).fetchall()

    def sample_docs(self, limit=20000, scope_node_id=None):
        prefix, scope_filter, scope_params = self._scope_sql(scope_node_id)
        sql = (
            prefix
            + "SELECT id, node_id, name, ext, size, created_at, updated_at, NULL AS rank FROM docs d "
            "WHERE 1=1" + scope_filter + " LIMIT ?"
        )
        with self.lock:
            return self.conn.execute(
                sql, tuple(scope_params + [limit + 1])
            ).fetchall()

    def iter_docs(self, batch_size=2000, scope_node_id=None):
        """按 id 分批遍历文档，供 FUZZ 子序列扫描；可限定当前层级及子层级。"""
        prefix, scope_filter, scope_params = self._scope_sql(scope_node_id)
        last_id = 0
        while True:
            sql = (
                prefix
                + "SELECT id, node_id, name, ext, size, created_at, updated_at, NULL AS rank FROM docs d "
                "WHERE d.id > ?" + scope_filter + " ORDER BY d.id LIMIT ?"
            )
            with self.lock:
                rows = self.conn.execute(
                    sql, tuple(scope_params + [last_id, batch_size])
                ).fetchall()
            if not rows:
                return
            for row in rows:
                yield row
            last_id = rows[-1]["id"]

    # ------------------------------------------------------------ 监控目录
    def _is_inside_data(self, path):
        try:
            return os.path.commonpath([os.path.abspath(path), self.data_dir]) == self.data_dir
        except ValueError:
            return False

    @staticmethod
    def _skip_watch_name(name):
        lower = name.lower()
        return (
            name.startswith(".")
            or name.startswith("~$")
            or lower in WATCH_SKIP_NAMES
            or lower.endswith(TEMP_FILE_SUFFIXES)
        )

    def _iter_watch_files(self, root, recursive):
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            kept = []
            for name in sorted(dirnames):
                full = os.path.join(dirpath, name)
                if self._skip_watch_name(name) or name.lower() in WATCH_SKIP_DIR_NAMES:
                    continue
                if os.path.islink(full) or self._is_inside_data(full):
                    continue
                kept.append(name)
            dirnames[:] = kept if recursive else []
            for name in sorted(filenames):
                if self._skip_watch_name(name):
                    continue
                if not is_document_name(name, self._document_extension_set):
                    continue
                full = os.path.join(dirpath, name)
                if os.path.islink(full) or self._is_inside_data(full):
                    continue
                try:
                    stat = os.stat(full)
                except OSError:
                    continue
                if not os.path.isfile(full):
                    continue
                rel_path = os.path.relpath(full, root).replace(os.sep, "/")
                yield rel_path, full, stat.st_size, stat.st_mtime

    def list_watches(self):
        with self.lock:
            rows = self.conn.execute(
                "SELECT w.*, (SELECT COUNT(*) FROM watch_files f WHERE f.watch_id=w.id "
                "AND f.state IN ('pending','failed','changed','missing','importing')) AS pending_count "
                "FROM watch_dirs w ORDER BY w.path"
            ).fetchall()
            return [dict(row) for row in rows]

    def sync_watches(self, entries):
        """把 watch_dirs 同步为后台配置中的列表。

        配置是启动时的唯一来源：不在配置里的监控目录会被移除（其
        watch_files 任务随外键级联删除，已导入文档不受影响）。
        允许配置尚不存在的路径；扫描时会在 last_error 中显示“目录不存在”。
        """
        if isinstance(entries, (str, dict)):
            entries = [entries]
        normalized = []
        errors = []
        seen = set()
        for entry in entries or []:
            if isinstance(entry, str):
                item = {"path": entry}
            elif isinstance(entry, dict):
                item = dict(entry)
            else:
                errors.append("忽略无效配置项: %r" % (entry,))
                continue
            raw_path = str(item.get("path") or "").strip()
            if not raw_path:
                errors.append("忽略空路径配置项")
                continue
            path = os.path.abspath(os.path.expanduser(raw_path))
            if path in seen:
                continue
            seen.add(path)
            if self._is_inside_data(path):
                errors.append("监控目录不能位于数据目录内: %s" % path)
                continue
            normalized.append(
                {
                    "path": path,
                    "recursive": bool(item.get("recursive", True)),
                    "include_existing": bool(item.get("include_existing", False)),
                    "enabled": bool(item.get("enabled", True)),
                }
            )

        now = time.time()
        added = 0
        updated = 0
        removed = 0
        with self.lock, self.conn:
            existing = {
                row["path"]: dict(row)
                for row in self.conn.execute("SELECT * FROM watch_dirs").fetchall()
            }
            for path, row in existing.items():
                if path in seen:
                    continue
                self.conn.execute("DELETE FROM watch_dirs WHERE id=?", (row["id"],))
                removed += 1

            for item in normalized:
                row = existing.get(item["path"])
                if row is None:
                    self.conn.execute(
                        "INSERT INTO watch_dirs(path, recursive, include_existing, enabled, created_at) "
                        "VALUES(?, ?, ?, ?, ?)",
                        (
                            item["path"],
                            1 if item["recursive"] else 0,
                            1 if item["include_existing"] else 0,
                            1 if item["enabled"] else 0,
                            now,
                        ),
                    )
                    added += 1
                    continue
                self.conn.execute(
                    "UPDATE watch_dirs SET recursive=?, include_existing=?, enabled=? WHERE id=?",
                    (
                        1 if item["recursive"] else 0,
                        1 if item["include_existing"] else 0,
                        1 if item["enabled"] else 0,
                        row["id"],
                    ),
                )
                updated += 1
                if item["include_existing"] and not row["include_existing"]:
                    # 配置从“仅基线”改为“包含已有文件”时，把基线转为待导入。
                    self.conn.execute(
                        "UPDATE watch_files SET state='pending', error=NULL, updated_at=? "
                        "WHERE watch_id=? AND state='baseline'",
                        (now, row["id"]),
                    )
        return {"added": added, "updated": updated, "removed": removed, "errors": errors}

    def scan_watch(self, watch_id):
        with self.lock:
            watch = self.conn.execute(
                "SELECT * FROM watch_dirs WHERE id=?", (watch_id,)
            ).fetchone()
            if not watch:
                raise ValueError("监控目录不存在")
            watch = dict(watch)
        root = watch["path"]
        if not os.path.isdir(root):
            with self.lock, self.conn:
                self.conn.execute(
                    "UPDATE watch_dirs SET last_scan_at=?, last_error=? WHERE id=?",
                    (time.time(), "目录不存在", watch_id),
                )
            return {"total": 0, "created": 0, "missing": 0, "error": "目录不存在"}

        recursive = bool(watch["recursive"])
        first_scan = watch["last_scan_at"] is None
        include_existing = bool(watch["include_existing"])
        files = list(self._iter_watch_files(root, recursive))
        now = time.time()
        created = 0
        missing = 0
        with self.lock, self.conn:
            existing = {
                row["rel_path"]: row
                for row in self.conn.execute(
                    "SELECT * FROM watch_files WHERE watch_id=?", (watch_id,)
                ).fetchall()
            }
            seen = set()
            for rel_path, full, size, mtime in files:
                seen.add(rel_path)
                name = os.path.basename(full)
                row = existing.get(rel_path)
                if row is None:
                    state = "baseline" if (first_scan and not include_existing) else "pending"
                    self.conn.execute(
                        "INSERT INTO watch_files(watch_id, rel_path, source_path, name, size, mtime, "
                        "state, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (watch_id, rel_path, full, name, size, mtime, state, now, now),
                    )
                    if state == "pending":
                        created += 1
                    continue

                state = row["state"]
                if state == "missing":
                    self.conn.execute(
                        "UPDATE watch_files SET source_path=?, name=?, size=?, mtime=?, state='pending', "
                        "error=NULL, updated_at=? WHERE id=?",
                        (full, name, size, mtime, now, row["id"]),
                    )
                    created += 1
                elif state in ("pending", "importing"):
                    self.conn.execute(
                        "UPDATE watch_files SET source_path=?, name=?, size=?, mtime=?, updated_at=? "
                        "WHERE id=?",
                        (full, name, size, mtime, now, row["id"]),
                    )
                elif state in ("failed", "changed"):
                    new_state = state
                    if size != row["size"] or abs(mtime - row["mtime"]) > 1e-6:
                        new_state = "changed"
                    self.conn.execute(
                        "UPDATE watch_files SET source_path=?, name=?, size=?, mtime=?, state=?, "
                        "updated_at=? WHERE id=?",
                        (full, name, size, mtime, new_state, now, row["id"]),
                    )
                elif state == "imported":
                    # 源文件已被移走；同路径再次出现视为新文件
                    self.conn.execute(
                        "UPDATE watch_files SET source_path=?, name=?, size=?, mtime=?, state='pending', "
                        "error=NULL, imported_doc_id=NULL, import_name=NULL, updated_at=? WHERE id=?",
                        (full, name, size, mtime, now, row["id"]),
                    )
                    created += 1
                elif state in ("baseline", "ignored"):
                    self.conn.execute(
                        "UPDATE watch_files SET updated_at=? WHERE id=?", (now, row["id"])
                    )

            for rel_path, row in existing.items():
                if rel_path in seen:
                    continue
                if row["state"] in ("pending", "failed", "changed"):
                    self.conn.execute(
                        "UPDATE watch_files SET state='missing', error=?, updated_at=? WHERE id=?",
                        ("源文件不存在", now, row["id"]),
                    )
                    missing += 1

            self.conn.execute(
                "UPDATE watch_dirs SET last_scan_at=?, last_error=NULL WHERE id=?",
                (now, watch_id),
            )
        return {"total": len(files), "created": created, "missing": missing}

    def scan_all_watches(self):
        results = {}
        for watch in self.list_watches():
            if not watch["enabled"]:
                continue
            try:
                results[watch["id"]] = self.scan_watch(watch["id"])
            except Exception as exc:  # pragma: no cover - 防御
                with self.lock, self.conn:
                    self.conn.execute(
                        "UPDATE watch_dirs SET last_error=?, last_scan_at=? WHERE id=?",
                        (str(exc), time.time(), watch["id"]),
                    )
                results[watch["id"]] = {"error": str(exc)}
        return results

    def pending_task_count(self):
        with self.lock:
            return self.conn.execute(
                "SELECT COUNT(*) FROM watch_files WHERE state IN "
                "('pending','failed','changed','missing','importing')"
            ).fetchone()[0]

    def list_tasks(self, watch_id=None, include_all=False):
        states = ACTIVE_TASK_STATES if not include_all else None
        sql = (
            "SELECT f.*, w.path AS watch_path FROM watch_files f "
            "JOIN watch_dirs w ON w.id=f.watch_id"
        )
        clauses = []
        params = []
        if states:
            clauses.append("f.state IN (%s)" % ",".join("?" for _ in states))
            params.extend(states)
        if watch_id:
            clauses.append("f.watch_id=?")
            params.append(watch_id)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY f.created_at, f.id"
        with self.lock:
            rows = self.conn.execute(sql, params).fetchall()
            node_ids = [row["node_id"] for row in rows if row["node_id"]]
            path_map = {}
            for node_id in set(node_ids):
                path_map[node_id] = [n["name"] for n in self._node_path_locked(node_id)]
            tasks = []
            for row in rows:
                item = dict(row)
                item["state_label"] = TASK_STATE_LABELS.get(row["state"], row["state"])
                item["display_name"] = row["import_name"] or row["name"]
                parts = row["rel_path"].split("/")
                item["suggested_dirs"] = parts[:-1]
                item["node_path"] = path_map.get(row["node_id"], []) if row["node_id"] else []
                tasks.append(item)
            return tasks

    def rename_task(self, task_id, name):
        """重命名待导入任务导入后的文档名，不修改监控目录中的源文件。"""
        name = self._clean_doc_name(name)
        if not is_document_name(name, self._document_extension_set):
            ext = os.path.splitext(name)[1].lower()
            if ext:
                raise ValueError("不支持的文件类型：%s" % ext)
            raise ValueError("文件名需要包含扩展名")
        with self.lock, self.conn:
            row = self.conn.execute(
                "SELECT id, name, state FROM watch_files WHERE id=?", (task_id,)
            ).fetchone()
            if not row:
                raise ValueError("任务不存在")
            if row["state"] not in ("pending", "failed", "changed", "missing"):
                raise ValueError("该任务当前不可重命名")
            import_name = None if name == row["name"] else name
            self.conn.execute(
                "UPDATE watch_files SET import_name=?, updated_at=? WHERE id=?",
                (import_name, time.time(), task_id),
            )
        return {
            "id": task_id,
            "name": row["name"],
            "display_name": name,
            "import_name": import_name,
        }

    def set_task_node(self, task_id, node_id):
        if node_id == 0:
            node_id = None
        with self.lock, self.conn:
            if not self.conn.execute(
                "SELECT 1 FROM watch_files WHERE id=?", (task_id,)
            ).fetchone():
                raise ValueError("任务不存在")
            if node_id and not self.conn.execute(
                "SELECT 1 FROM nodes WHERE id=?", (node_id,)
            ).fetchone():
                raise ValueError("目标层级不存在")
            self.conn.execute(
                "UPDATE watch_files SET node_id=?, updated_at=? WHERE id=?",
                (node_id, time.time(), task_id),
            )
        return {"id": task_id, "node_id": node_id}

    def ignore_tasks(self, task_ids):
        now = time.time()
        count = 0
        rows = []
        with self.lock, self.conn:
            for task_id in task_ids:
                row = self.conn.execute(
                    "SELECT f.*, w.path AS watch_path FROM watch_files f "
                    "LEFT JOIN watch_dirs w ON w.id=f.watch_id WHERE f.id=?",
                    (task_id,),
                ).fetchone()
                if not row:
                    continue
                cursor = self.conn.execute(
                    "UPDATE watch_files SET state='ignored', error=NULL, updated_at=? "
                    "WHERE id=? AND state IN ('pending','failed','changed','missing')",
                    (now, task_id),
                )
                if cursor.rowcount:
                    count += cursor.rowcount
                    rows.append(dict(row))
        moved = 0
        errors = []
        if rows:
            trash_batch = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
            for task in rows:
                source_path = task.get("source_path")
                if not source_path or not os.path.isfile(source_path):
                    continue
                try:
                    destination = self._trash_destination_for_task(task, trash_batch)
                    self._move_source_to_trash(source_path, destination)
                    moved += 1
                except Exception as exc:
                    label = task.get("import_name") or task.get("name") or task.get("id")
                    errors.append("%s: %s" % (label, exc))
        return {"ignored": count, "moved": moved, "errors": errors}

    def import_tasks(self, task_ids, base_node_id, preserve_structure, provider, key, progress=None):
        with self.lock:
            if base_node_id and not self.conn.execute(
                "SELECT 1 FROM nodes WHERE id=?", (base_node_id,)
            ).fetchone():
                raise ValueError("目标层级不存在")
            tasks = []
            for task_id in task_ids:
                row = self.conn.execute(
                    "SELECT f.*, w.path AS watch_path FROM watch_files f "
                    "LEFT JOIN watch_dirs w ON w.id=f.watch_id WHERE f.id=?",
                    (task_id,),
                ).fetchone()
                if row:
                    tasks.append(dict(row))
        total = len(tasks)
        trash_batch = None
        if total:
            trash_batch = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
        done = 0
        failed = 0
        imported = 0
        errors = []
        seen_sources = set()
        for task in tasks:
            done += 1
            label = task.get("import_name") or task["name"]
            if task["state"] not in ACTIVE_TASK_STATES:
                failed += 1
                if progress:
                    progress(done, total, label, "任务状态不可导入")
                continue
            if task["source_path"] in seen_sources:
                failed += 1
                with self.lock, self.conn:
                    self.conn.execute(
                        "UPDATE watch_files SET state='failed', error=? WHERE id=?",
                        ("与另一个任务指向同一个源文件", task["id"]),
                    )
                if progress:
                    progress(done, total, label, "重复源文件")
                continue
            seen_sources.add(task["source_path"])

            if not os.path.isfile(task["source_path"]):
                failed += 1
                with self.lock, self.conn:
                    self.conn.execute(
                        "UPDATE watch_files SET state='missing', error=? WHERE id=?",
                        ("源文件不存在", task["id"]),
                    )
                if progress:
                    progress(done, total, label, "源文件不存在")
                continue
            try:
                stat = os.stat(task["source_path"])
            except OSError:
                failed += 1
                continue
            if stat.st_size != task["size"] or abs(stat.st_mtime - task["mtime"]) > 1e-6:
                failed += 1
                with self.lock, self.conn:
                    self.conn.execute(
                        "UPDATE watch_files SET state='changed', error=? WHERE id=?",
                        ("文件在扫描后发生变化，请重新扫描后再导入", task["id"]),
                    )
                if progress:
                    progress(done, total, label, "文件已变化")
                continue

            base_for_task = task["node_id"] if task["node_id"] else base_node_id
            dirs = task["rel_path"].split("/")[:-1] if preserve_structure else []
            try:
                with self.lock, self.conn:
                    self.conn.execute(
                        "UPDATE watch_files SET state='importing', error=NULL, updated_at=? WHERE id=?",
                        (time.time(), task["id"]),
                    )
                with self.lock, self.conn:
                    parent = base_for_task
                    for part in dirs:
                        parent = self._ensure_child_node_locked(parent, part)
                trash_destination = self._trash_destination_for_task(task, trash_batch)
                doc = self.import_move_file(
                    task["source_path"], parent, provider, key,
                    trash_destination=trash_destination,
                    doc_name=task.get("import_name") or task["name"],
                )
                with self.lock, self.conn:
                    self.conn.execute(
                        "UPDATE watch_files SET state='imported', imported_doc_id=?, error=NULL, "
                        "updated_at=? WHERE id=?",
                        (doc["id"], time.time(), task["id"]),
                    )
                imported += 1
                if progress:
                    progress(done, total, label, None)
            except Exception as exc:
                failed += 1
                message = str(exc) or "导入失败"
                errors.append("%s: %s" % (label, message))
                with self.lock, self.conn:
                    self.conn.execute(
                        "UPDATE watch_files SET state='failed', error=?, updated_at=? WHERE id=?",
                        (message, time.time(), task["id"]),
                    )
                if progress:
                    progress(done, total, label, message)
        return {
            "total": total,
            "done": done,
            "imported": imported,
            "failed": failed,
            "errors": errors,
        }
