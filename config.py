# -*- coding: utf-8 -*-
"""Doc Spirit 后台配置。

监控目录只在服务器端配置，页面不提供新增/修改/删除入口。
修改本文件后重启服务生效。

SUPPORTED_EXTENSIONS 控制系统接收的文件类型：所有上传、目录上传
和监控扫描都会按这个列表过滤，没有扩展名的文件一律忽略。
隐藏文件/目录、WPS/Office 临时文件始终会被跳过。

旧配置名 DOCUMENT_EXTENSIONS 仍可作为后备读取，新配置请使用
SUPPORTED_EXTENSIONS。

WATCH_DIRS 支持字符串或字典；字典可选字段：
  path             服务器上的绝对路径（必填）
  recursive        是否递归扫描子目录，默认 True
  include_existing 首次扫描是否把已有文件也生成待导入任务，默认 False
                   默认 False 时已有文件只记为基线，不产生任务
  enabled          是否启用，默认 True

示例：
WATCH_DIRS = [
    "/srv/doc-spirit/incoming",
    {"path": "/srv/doc-spirit/archive", "recursive": False},
    {"path": "/srv/doc-spirit/扫描件", "include_existing": True},
]
"""

WATCH_DIRS = [
    # 在这里配置监控目录，例如：
    "/Users/jinjunjie/Documents/doc-spirit/waiting",
    # "/home/user/incoming",
]

# 系统支持的文件扩展名（不区分大小写）。
# 所有上传、目录上传和监控扫描都只接收这些扩展名；没有扩展名的文件会被忽略。
# 如果需要接收图片、压缩包等，把扩展名加到这里即可。
# 隐藏文件/目录、WPS/Office 临时文件（~$、.tmp、.bak 等）始终会被跳过。
SUPPORTED_EXTENSIONS = [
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
]
