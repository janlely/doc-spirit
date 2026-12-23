# -*- coding: utf-8 -*-
"""Doc Spirit 后台配置。

监控目录只在服务器端配置，页面不提供新增/修改/删除入口。
修改本文件后重启服务生效。

SUPPORTED_EXTENSIONS 控制系统接收的文件类型：所有上传、目录上传
和监控扫描都会按这个列表过滤，没有扩展名的文件一律忽略。
隐藏文件/目录、WPS/Office 临时文件始终会被跳过。
图片扩展名（jpg/png/gif/webp/bmp/svg/ico/tiff 等）会以明文保存到
data/vault/images/，其余文件仍然加密保存。Markdown 编辑器插入的图片
单独保存到全局 data/assets/，按 SHA-256 去重，不出现在目录和搜索中。

SHOW_SEARCH_SCORE 控制搜索结果中是否显示相关度分数，默认 True。

IMPORT_README_ON_FIRST_SETUP 控制首次设置主密码时，是否自动把项目根目录的
README.md 作为文档放到“全部文档”下。只在首次初始化时生效；已有数据库的
升级安装不会重复添加。默认 True。

WATCH_SCAN_INTERVAL_SECONDS 控制监控目录的轮询间隔，默认 5 秒。
目录很大或网络盘较慢时可以调大。

STATUS_POLL_INTERVAL_SECONDS 控制页面状态（编辑中、待导入任务等）的
轮询间隔，默认 3 秒，最小 1 秒。调小可以让状态变化更及时，但会增加请求频率。

TEMP_CLEAN_INTERVAL_SECONDS 控制定时清理遗留明文临时文件的间隔，默认 300 秒
（每 5 分钟）。清理时会跳过正在编辑/等待回写的会话目录、正在处理的导出/打包
目录，以及仍被进程打开或存在编辑器锁文件的目录。

TRASH_AUTO_CLEAN_ENABLED 控制是否自动清空回收站（监控目录导入后源文件会移入
trash/），默认 False 关闭。开启后服务按 TRASH_AUTO_CLEAN_INTERVAL_SECONDS
的周期自动清空整个回收站，默认 7 天一次。页面“回收站”中也提供手动清空入口。

LOG_LEVEL 控制服务日志级别，可选 DEBUG / INFO / WARNING / ERROR，默认 INFO。
日志统一带时间戳输出到 stderr（由 systemd 或终端负责收集）。

SERACH_METHOD 控制搜索方法（变量名沿用 SERACH_METHOD）：
  "RECALL_SORT"  FTS/LIKE 召回后用 difflib 等规则重排，支持错字容错，默认
  "FUZZ"         fzf 式子序列匹配，查询字符必须按顺序出现，不做错字替换

EDIT_CLOSE_GRACE_SECONDS 和 EDIT_MIN_SESSION_SECONDS 控制系统程序打开文档后
多久判定为“已关闭”并自动加密回写、删除明文临时文件。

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

from pathlib import Path

WATCH_DIRS = [
    # 在这里配置监控目录，例如：
    f"{Path.home()}/doc-spirit/Downloads",
    # "/home/user/incoming",
]

# 监控目录轮询间隔（秒）。目录很大时可调大。
WATCH_SCAN_INTERVAL_SECONDS = 5

# 页面状态轮询间隔（秒），控制“编辑中”角标、待导入任务等状态刷新。
STATUS_POLL_INTERVAL_SECONDS = 3

# 定时清理遗留明文临时文件的间隔（秒），默认每 5 分钟执行一次。
TEMP_CLEAN_INTERVAL_SECONDS = 300

# 回收站自动清空：默认关闭。开启后按下面的周期自动清空整个回收站
# （trash/ 中监控导入后移入的源文件），默认 7 天执行一次。
TRASH_AUTO_CLEAN_ENABLED = False
TRASH_AUTO_CLEAN_INTERVAL_SECONDS = 7 * 24 * 3600

# 服务日志级别：DEBUG / INFO / WARNING / ERROR。
LOG_LEVEL = "INFO"

# 系统支持的文件扩展名（不区分大小写）。
# 所有上传、目录上传和监控扫描都只接收这些扩展名；没有扩展名的文件会被忽略。
# 如果需要接收图片、压缩包等，把扩展名加到这里即可。
# 隐藏文件/目录、WPS/Office 临时文件（~$、.tmp、.bak 等）始终会被跳过。
# 搜索结果中是否显示相关度分数。设为 False 后只显示文件名、路径和操作按钮。
SHOW_SEARCH_SCORE = False

# 首次设置主密码时，把项目 README.md 放入“全部文档”；已有数据库不会重复添加。
IMPORT_README_ON_FIRST_SETUP = True

# 搜索方法：
#   RECALL_SORT - 当前方法，FTS/LIKE 召回 + difflib 模糊重排，支持错字容错
#   FUZZ        - fzf 式子序列匹配，字符必须按顺序出现，连续命中得分更高
SERACH_METHOD = "FUZZ"

# 系统程序打开文档后，检测到编辑器已释放文件并保持静默多少秒，
# 才自动把最新内容加密回写并删除明文临时文件。
EDIT_CLOSE_GRACE_SECONDS = 4
# 打开后的最短保护时间，避免编辑器启动较慢时被误判为已关闭。
EDIT_MIN_SESSION_SECONDS = 15
# 如果编辑器既不持有文件句柄、也不创建锁文件，至少等待多少秒才按静默回写。
# 设为 0 表示这类“无法观测”的编辑只能手动完成或等服务退出时处理。
EDIT_UNOBSERVED_TIMEOUT_SECONDS = 600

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
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg",
    ".ico", ".tiff", ".tif",
]
