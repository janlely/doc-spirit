# -*- coding: utf-8 -*-
"""导出：构建相对路径清单，并把文档解密写入用户选择的目录。"""

import os
import re
import shutil
import tempfile
import uuid
import zipfile

MAX_EXPORT_FILES = 5000


WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
}


def safe_export_part(value):
    """把层级名 / 文件名转换成可安全写入常见文件系统的单段名称。"""
    value = str(value or "").replace("\\", "/").replace("\x00", "")
    value = value.rsplit("/", 1)[-1].strip()
    value = re.sub(r'[<>:"|?*\x00-\x1f]', "_", value).rstrip(" .")
    if value in ("", ".", ".."):
        value = "未命名"
    if os.path.splitext(value)[0].upper() in WINDOWS_RESERVED:
        value = "_" + value
    return value


def _unique_path(parts, used):
    dirs = list(parts[:-1])
    filename = parts[-1]
    stem, ext = os.path.splitext(filename)
    candidate = dirs + [filename]
    index = 2
    while tuple(part.casefold() for part in candidate) in used:
        candidate = dirs + ["%s (%d)%s" % (stem, index, ext)]
        index += 1
    used.add(tuple(part.casefold() for part in candidate))
    return candidate


def _positive_ints(values):
    result = set()
    for value in values or []:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number > 0:
            result.add(number)
    return result


def build_manifest(store, doc_ids=None, node_ids=None):
    """构建导出清单。

    直接选中的文件只导出文件名本身；选中的文件夹从该文件夹自身这一级
    开始保留相对结构，不包含它的父目录。
    """
    doc_ids = _positive_ints(doc_ids)
    node_ids = _positive_ints(node_ids)
    if not doc_ids and not node_ids:
        return {"files": [], "total": 0, "total_size": 0}

    selected_nodes = {}
    for node_id in node_ids:
        info = store.node_info(node_id)
        if not info:
            raise ValueError("文件夹不存在或已被删除")
        path = info.get("path") or []
        selected_nodes[node_id] = {
            "id_path": [item["id"] for item in path],
            "name_path": [item["name"] for item in path],
            "export_root": None,
        }

    rows = {}
    direct_doc_ids = set()
    if doc_ids:
        for row in store.get_docs(doc_ids):
            rows[row["id"]] = row
            direct_doc_ids.add(row["id"])

    doc_root = {}
    for node_id, node in selected_nodes.items():
        scope = store.descendant_node_ids([node_id])
        for row in store.docs_in_nodes(scope):
            rows[row["id"]] = row
            previous = doc_root.get(row["id"])
            if previous is None or len(selected_nodes[node_id]["id_path"]) > len(
                selected_nodes[previous]["id_path"]
            ):
                doc_root[row["id"]] = node_id

    if len(rows) > MAX_EXPORT_FILES:
        raise ValueError("导出文件过多（最多 %d 个）" % MAX_EXPORT_FILES)

    # 多个同名文件夹分别导出时，保证目标目录中的顶层文件夹不互相合并。
    root_names_used = {
        row["name"].casefold() for row in rows.values() if row["id"] in direct_doc_ids
    }
    for node_id in sorted(
        selected_nodes, key=lambda item: tuple(selected_nodes[item]["name_path"])
    ):
        node = selected_nodes[node_id]
        base = safe_export_part(
            node["name_path"][-1] if node["name_path"] else "未命名"
        )
        candidate = base
        index = 2
        while candidate.casefold() in root_names_used:
            candidate = "%s (%d)" % (base, index)
            index += 1
        root_names_used.add(candidate.casefold())
        node["export_root"] = candidate

    node_path_names = store.node_paths({row["node_id"] for row in rows.values()})
    raw_entries = []
    for row in rows.values():
        if row["id"] in direct_doc_ids:
            parts = [row["name"]]
        else:
            root_node_id = doc_root.get(row["id"])
            node = selected_nodes.get(root_node_id)
            if not node:
                continue
            doc_node_names = node_path_names.get(row["node_id"], [])
            relative = doc_node_names[len(node["name_path"]):]
            parts = [node["export_root"]] + relative + [row["name"]]
        raw_entries.append({
            "doc_id": row["id"],
            "name": row["name"],
            "size": row["size"],
            "raw_path": [safe_export_part(part) for part in parts],
        })
    raw_entries.sort(key=lambda item: [part.casefold() for part in item["raw_path"]])

    used = set()
    files = []
    total_size = 0
    for entry in raw_entries:
        path = _unique_path(entry["raw_path"], used)
        total_size += entry["size"]
        files.append({
            "doc_id": entry["doc_id"],
            "name": entry["name"],
            "path": path,
            "size": entry["size"],
        })
    return {"files": files, "total": len(files), "total_size": total_size}


def export_manifest(store, manifest, target_dir, provider, key):
    """把清单中的文档解密写入 target_dir，保留清单里的相对目录。"""
    target = os.path.abspath(target_dir)
    if not os.path.isdir(target):
        raise ValueError("导出目录不存在")
    exported = 0
    errors = []
    for item in manifest.get("files", []):
        row = store.get_doc(item["doc_id"])
        if not row:
            errors.append(item["name"] + "：文档已被删除")
            continue
        source = os.path.join(store.vault, row["vault_name"])
        if not os.path.isfile(source):
            errors.append(item["name"] + "：文档文件缺失")
            continue
        parts = [safe_export_part(part) for part in item.get("path") or [row["name"]]]
        dest_dir = os.path.join(target, *parts[:-1])
        dest = os.path.join(dest_dir, parts[-1])
        try:
            if os.path.commonpath([target, os.path.abspath(dest)]) != target:
                raise ValueError("导出路径越界")
            os.makedirs(dest_dir, exist_ok=True)
            temp_path = os.path.join(
                dest_dir, ".docspirit-export-" + uuid.uuid4().hex + ".tmp"
            )
            try:
                if store.is_plain_image(row["ext"]):
                    shutil.copyfile(source, temp_path)
                else:
                    provider.decrypt_stream(source, temp_path, key)
                os.replace(temp_path, dest)
            except Exception:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
                raise
            exported += 1
        except Exception as exc:
            errors.append(item["name"] + "：" + str(exc))
    return {
        "exported": exported,
        "failed": len(errors),
        "errors": errors,
        "target": target,
    }


def build_zip(store, manifest, dest_path, provider, key):
    """把清单中的文档解密打包为 zip，保留清单里的相对目录。"""
    files = manifest.get("files", [])
    if not files:
        raise ValueError("没有可打包的文档")
    temp_dir = tempfile.mkdtemp(prefix="docspirit-zip-src-")
    try:
        written = 0
        with zipfile.ZipFile(dest_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for index, item in enumerate(files):
                row = store.get_doc(item["doc_id"])
                if not row:
                    raise ValueError(item["name"] + "：文档已被删除")
                source = os.path.join(store.vault, row["vault_name"])
                if not os.path.isfile(source):
                    raise ValueError(item["name"] + "：文档文件缺失")
                parts = [safe_export_part(part) for part in item.get("path") or [row["name"]]]
                arcname = "/".join(parts)
                if store.is_plain_image(row["ext"]):
                    archive.write(source, arcname)
                else:
                    temp_path = os.path.join(temp_dir, str(index))
                    provider.decrypt_stream(source, temp_path, key)
                    try:
                        archive.write(temp_path, arcname)
                    finally:
                        try:
                            os.remove(temp_path)
                        except OSError:
                            pass
                written += 1
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
    return {"file_count": written}
