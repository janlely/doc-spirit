# Doc Spirit 内网文档库

Doc Spirit 是一个部署在内网的文档管理、预览和检索工具。后端只使用 Python 3 标准库，前端为原生 HTML/CSS/JS，不需要安装第三方 Python 包，也不依赖外部数据库服务。

它适合管理大量制度、方案、报告、表格、演示文稿和扫描件：按文件夹组织，按文件名搜索，在浏览器里预览，或调用本机的 WPS / Office 编辑，关闭后自动加密回写。

当前版本：**1.4.1**

## 主要功能

- **无限层级文件夹**：自由新建、重命名、移动文件夹，手动浏览。
- **文件名搜索**：支持中文、短词、非连续关键词和少量错字；默认只搜索当前目录及其子目录。
- **加密文档库**：非图片文档加密保存；密码只在服务运行内存中，闲置后自动锁定。
- **页面内预览**：docx、xlsx、pptx、PDF、Markdown、txt、图片，以及 OOXML 兼容的 WPS / ET / DPS。
- **新建文档**：直接新建 docx、xlsx、pptx、txt、md，并打开对应编辑器。
- **页面内编辑**：txt / Markdown 直接在网页里编辑；Markdown 支持实时渲染、数学公式和插入图片。
- **系统程序编辑**：Office / WPS 文档可调用本机默认程序打开，关闭后自动加密回写。
- **批量操作**：跨目录、跨搜索结果保持选择，批量移动、删除、导出或发送邮件。
- **导出**：选择文件或文件夹，导出到本机目录；进度显示在页面顶部，不使用弹窗。
- **邮件附件**：配合浏览器扩展，把选中文件自动加入 AnyMacro WebMail 写信页附件。
- **监控目录**：后台扫描指定目录，生成待导入任务；确认后导入并加密保存。
- **图片与 Markdown 资源**：图片明文保存；Markdown 插入的图片按 SHA-256 去重，放入全局资源目录，不出现在目录和搜索中。

## 运行环境

- Python 3.6 及以上，推荐 3.7+；
- SQLite 3（Python 自带）；支持 FTS5 trigram 时使用全文检索，否则自动退化为 LIKE 模糊检索；
- 浏览器：Chrome、Edge、Chromium、Firefox 等现代浏览器；
- 已在麒麟 V10 SP1 / aarch64 环境验证，也可运行在常见 Linux / macOS。

Doc Spirit 后端只使用 Python 标准库，`preview.py`、`cipher.py`、`store.py` 等都是项目源码，不需要 `pip install`。页面内的 docx / pptx / xlsx 预览使用随项目分发的浏览器端库，不需要访问公网 CDN。

## 快速开始

### 直接运行

```bash
python3 server.py
```

然后打开：

```text
http://127.0.0.1:8765
```

内网其他机器访问时，可以监听所有网卡：

```bash
python3 server.py --host 0.0.0.0 --port 8765
# 或者
./run.sh --host 0.0.0.0 --port 8765
```

### 安装到用户目录并注册 systemd 服务

在项目或发布包根目录执行：

```bash
./install.sh
```

安装位置为 `~/doc-spirit`，并注册 systemd 用户服务 `doc-spirit.service`：

```bash
systemctl --user status doc-spirit.service
systemctl --user restart doc-spirit.service
```

升级时重新运行 `install.sh` 即可。脚本会覆盖代码文件，但保留：

- `~/doc-spirit/data/`：数据库、加密文档、图片和 Markdown 资源；
- `~/doc-spirit/config.py`：本机配置。

不会自动迁移其他目录的数据。升级前请确认服务和数据都指向 `~/doc-spirit`。

### 发布包

```bash
./scripts/package.sh
```

生成 `dist/doc-spirit-<时间>.tar.gz` 和同名 `.sha256`。目标机解压后：

```bash
python3 dep_check.py
./install.sh
# 或者直接运行
./run.sh
```

## 首次使用

1. 打开 `http://127.0.0.1:8765`；
2. 首次进入时会要求设置主密码；
3. 设置完成后，系统会自动把项目里的 `README.md` 放到“全部文档”下，方便随时查看使用说明；
4. 之后从左侧进入各个文件夹，或点击“全部文档”开始使用。

只有首次初始化会导入 README.md。已有数据库的升级安装不会重复添加。

> 主密码只保存在服务运行内存中，不会写入磁盘。忘记主密码后，已加密文档无法恢复；请自行妥善保管。

服务默认闲置 10 分钟后自动锁定。顶部可以手动锁定；有文档正在编辑或后台任务进行时，锁定会被拒绝。

## 界面与日常使用

### 全部文档和文件夹

- 顶部面包屑可以快速返回上级；
- 工具栏可以新建文件夹、新建文档、上传到此层级、进入批量操作；
- 文档列表支持按更新时间升序或降序排列（选择会被记住），文件夹始终排在最前；
- 面包屑和工具栏固定不动，只有下方文件列表滚动；
- 常见格式（Word / Excel / PPT / PDF / txt / md / WPS / ET / csv / jpg / jpeg / png / webp，含各版本变体）的文档在列表中显示对应的格式图标，文件夹显示文件夹图标，其余格式回退为文字图标；
- 每个文档用图标标注文件大小和最近更新时间，数值使用不同的颜色和字体以便快速识别，悬停可查看完整时间；
- 文件夹行右侧的 `⋯` 菜单提供新建子文件夹、上传、重命名、移动、导出和删除等操作；
- 文档行右侧的 `⋯` 菜单提供预览、打开、重命名、移动、导出、邮件发送和删除等操作；
- 支持把文档拖动到文件夹行上移动。

### 上传文件

- “上传到此层级”支持选择单个文件或多个文件；
- 支持选择整个文件夹上传，并保留相对目录结构；
- 上传会复制文件，不移动原文件；
- 上传时会保留源文件的修改时间作为文档的更新时间（列表显示与排序使用该时间）；
- 系统只接收 `config.py` 中 `SUPPORTED_EXTENSIONS` 列出的扩展名；
- 隐藏文件、WPS/Office 临时文件（`~$`、`.tmp`、`.bak` 等）会被跳过；
- 默认单文件上传上限 2048 MB，可通过 `--max-upload-mb` 调整。

### 新建文档

支持新建：

- Word：`.docx`
- Excel：`.xlsx`
- PowerPoint：`.pptx`
- 纯文本：`.txt`
- Markdown：`.md` / `.markdown`

新建后：

- Office 文档自动调用本机默认程序打开，关闭后自动写回；
- txt / Markdown 直接在页面编辑器中打开。

### 搜索

- 搜索框按**文件名**搜索；
- 默认范围是当前目录及其所有子目录；
- 在根目录搜索时覆盖全部文档；
- 支持中文短词、非连续关键词和少量错字；
- 搜索结果会显示文件名、层级路径和操作按钮；
- 搜索结果行也有 `⋯` 菜单，可以直接预览、编辑、导出、发送邮件或进入批量模式。

搜索方法在 `config.py` 中配置：

```python
SERACH_METHOD = "RECALL_SORT"  # FTS/LIKE 召回 + difflib 模糊重排，支持错字
# 或
SERACH_METHOD = "FUZZ"         # fzf 式子序列匹配，字符必须按顺序出现
```

`SHOW_SEARCH_SCORE = False` 可以隐藏搜索结果中的相关度分数。

### 预览

直接在页面内预览：

- Word：`.docx`（以及 OOXML 兼容的 `.wps`）
- Excel：`.xlsx`（以及 OOXML 兼容的 `.et`）
- PowerPoint：`.pptx`（以及 OOXML 兼容的 `.dps`）
- PDF
- Markdown
- 纯文本 `.txt`
- 图片：jpg、png、gif、webp、bmp、svg、ico、tiff 等

原生二进制 WPS 文档如果无法页面内解析，会提示使用系统程序打开。

docx、pptx、xlsx 优先使用随项目分发的浏览器端库渲染：

- Word：`docx-preview`，保留段落、字体、表格、图片、页眉页脚和分页；
- PowerPoint：`PPTXjs v2`，保留形状位置、主题色、图片、表格和图表；
- Excel：`ExcelJS`，保留单元格样式、合并单元格、列宽、行高和常用数字/日期格式。

首次打开对应类型的预览时才加载这些库。浏览器端渲染失败时会自动回退到服务端简化预览。Excel 含有超过 8 个工作表，或工作表 XML 解压后超过 16 MB 时，会直接使用服务端简化预览，避免大工作簿卡住页面。

### 编辑

**纯文本 / Markdown**

- 点击“编辑”进入页面编辑器；
- Markdown 支持左右分栏实时预览；
- 支持标题、列表、表格、代码块、链接等常用语法；
- 支持行内公式和块级公式；
- 可以插入本机图片，图片会进入全局资源库并按 SHA-256 去重。

**Office / WPS**

- 点击“打开”调用本机默认程序；
- 服务会记录编辑会话，关闭编辑器后检测静默并自动加密回写；
- 正常关闭后删除明文临时文件；
- 如果回写失败，明文会保留并显示错误，不会静默删除；
- 顶部“编辑中”可以看到当前编辑会话，也可以手动完成回写。

编辑相关的时间参数在 `config.py`：

```python
EDIT_CLOSE_GRACE_SECONDS = 4
EDIT_MIN_SESSION_SECONDS = 15
EDIT_UNOBSERVED_TIMEOUT_SECONDS = 600
```

### 批量操作

在目录浏览或搜索结果中点击“批量操作”：

- 可以跨目录、跨搜索结果继续选择；
- 切换目录或搜索不会丢失已选内容；
- 已选文件夹会锁定，避免重复选择其内部文档；
- 支持批量移动、删除、导出、以邮件发送、压缩后以邮件发送；
- 底部托盘可以查看已选项目并逐个移除。

### 导出

- 文档菜单、文件夹菜单或批量工具栏都可以“导出”；
- 选中文件时，只导出文件本身，不附带它所在的目录层级；
- 选中文件夹时，从该文件夹自身这一级开始导出，不包含父目录；
- 导出统一使用网页内的服务器目录选择器；
- 选择器为横向长方形窗口：左侧是快捷位置和上一级，右侧是当前位置和目录列表；
- 选择服务器上的目录后，页面把绝对路径提交给后端，由后端完成解密和文件复制；
- 不依赖浏览器 File System Access API，也不依赖服务端 `zenity` / `kdialog` / `tkinter` 或 `DISPLAY`；
- 进度和结果显示在页面顶部 header；
- `--no-open` 模式不影响导出。

### 以邮件发送

“以邮件发送”需要浏览器扩展配合，适用于只开放 WebMail 页面、没有开放 IMAP/SMTP 的 AnyMacro 邮箱。

扩展会：

1. 从 Doc Spirit 读取选中文件；
2. 打开 AnyMacro WebMail；
3. 点击“写信”；
4. 把文件写入写信页附件控件；
5. 高亮“邮件密级”下拉框。

扩展**不会保存邮箱密码、不会自动点击发送、不会自动选择密级**。密级、收件人和正文仍由用户在 AnyMacro 页面确认后发送。

直接选中的文件保留原文件名；选中文件夹时，文件夹内文件逐个附加，文件名前加文件夹路径前缀，避免重名。

批量操作还提供“压缩后以邮件发送”：点击后提示设置压缩包文件名（未填写 `.zip` 会自动补全），由后端把所选文件按导出清单的目录结构打成一个 zip 压缩包，再作为单个附件添加到邮件。该功能需要重新加载邮件助手扩展到最新代码。

安装扩展：

1. 打开 Chrome / Edge / Chromium 的 `chrome://extensions`；
2. 开启“开发者模式”；
3. 点击“加载已解压的扩展程序”，选择项目里的 `extension/` 目录；
4. 点击扩展图标，填写 Doc Spirit 地址和 WebMail 地址；
5. 点击“保存并授权”，允许访问这两个地址；
6. 刷新 Doc Spirit 页面。

默认选择器按当前 AnyMacro 页面配置：

```text
写信按钮       a.send
附件输入框     input.uploadfile
添加附件按钮   a.sel_upfile
密级选择框     select.sel_mj
```

扩展只会点击一次“写信”。如果写信 tab 或附件控件还没有创建，扩展会等待，并在需要时自动点击“添加附件”创建控件；不会重复打开写信页，也不会重复注入同一个附件。失败时页面右下角会显示“重试注入”和页面元素统计。

## 监控目录

监控目录只在服务器端 `config.py` 中配置，页面不提供新增/修改/删除入口。修改后重启服务生效。

```python
WATCH_DIRS = [
    "/srv/doc-spirit/incoming",
    {"path": "/srv/doc-spirit/archive", "recursive": False},
    {"path": "/srv/doc-spirit/扫描件", "include_existing": True},
]
```

字段说明：

- `path`：服务器上的绝对路径，必填；
- `recursive`：是否递归扫描子目录，默认 `True`；
- `include_existing`：首次扫描是否把已有文件也生成待导入任务，默认 `False`；
- `enabled`：是否启用，默认 `True`。

默认每 5 秒扫描一次，可在 `config.py` 中用 `WATCH_SCAN_INTERVAL_SECONDS` 调整。页面工具栏的“立即扫描全部”和监控菜单里的“立即扫描”可以手动触发。前端状态轮询间隔由 `STATUS_POLL_INTERVAL_SECONDS` 控制，默认 3 秒，所以文件放入监控目录后通常数秒内会看到待导入任务。

扫描发现新文件后，会生成“待导入任务”。可以在页面中：

- 为任务指定导入层级；
- 重命名导入后的文档名；
- 批量导入；
- 忽略任务。

导入成功并校验后，源文件会移动到 `trash/` 下的唯一批次目录，不会直接删除。用户主动忽略待导入任务时，源文件同样会移入回收站，之后可从回收站重新导入。导入后的文档会保留源文件的修改时间作为更新时间。待导入任务页面会提示这一点，并且：

- 在监控菜单或待导入任务工具栏打开「回收站」，可以查看历史导入和被忽略的源文件（路径、批次、导入时间、大小、源修改时间）；
- 回收站中的每个文件都提供「重新导入」按钮，可选择目标文件夹重新导入文档库，成功后该文件移出回收站并保留源文件修改时间；
- 回收站页面提供「清空回收站」按钮，手动一次性永久删除全部文件；
- 在 `config.py` 中开启 `TRASH_AUTO_CLEAN_ENABLED` 后，服务会按 `TRASH_AUTO_CLEAN_INTERVAL_SECONDS` 周期自动清空回收站，默认关闭。

## 配置说明

编辑 `config.py` 后重启服务生效。常用配置：

| 配置 | 说明 |
|---|---|
| `WATCH_DIRS` | 监控目录列表 |
| `WATCH_SCAN_INTERVAL_SECONDS` | 监控目录轮询间隔，默认 5 秒；目录很大时可调大 |
| `STATUS_POLL_INTERVAL_SECONDS` | 页面状态轮询间隔，默认 3 秒，最小 1 秒 |
| `TEMP_CLEAN_INTERVAL_SECONDS` | 定时清理遗留明文临时文件的间隔，默认 300 秒；跳过编辑中/待回写/打开中的文件 |
| `TRASH_AUTO_CLEAN_ENABLED` | 是否自动清空回收站（监控导入后的源文件），默认 `False` 关闭 |
| `TRASH_AUTO_CLEAN_INTERVAL_SECONDS` | 自动清空回收站的执行周期，默认 7 天一次；仅在开关开启时生效 |
| `LOG_LEVEL` | 服务日志级别：`DEBUG` / `INFO` / `WARNING` / `ERROR`，默认 `INFO` |
| `SUPPORTED_EXTENSIONS` | 系统接收的文件扩展名，所有上传、目录上传和监控扫描都按它过滤 |
| `SHOW_SEARCH_SCORE` | 是否在搜索结果中显示相关度分数 |
| `SERACH_METHOD` | `RECALL_SORT` 或 `FUZZ` |
| `EDIT_CLOSE_GRACE_SECONDS` | 编辑器释放文件后等待多久自动回写 |
| `EDIT_MIN_SESSION_SECONDS` | 打开后的最短保护时间 |
| `EDIT_UNOBSERVED_TIMEOUT_SECONDS` | 无法观测编辑器时的最长等待时间 |
| `IMPORT_README_ON_FIRST_SETUP` | 首次设置密码时是否导入 README.md，默认 `True` |

服务日志统一带时间戳输出到 stderr（systemd 服务可用 `journalctl --user -u doc-spirit -f` 查看），记录启动/停止、解锁/锁定、文档增删改与上传、编辑会话与加密回写、导入任务、监控扫描、导出与压缩包生成、临时目录清理以及请求异常和慢请求。将 `LOG_LEVEL` 设为 `DEBUG` 可额外查看每次 API 访问日志。

常用命令行参数：

```bash
python3 server.py \
  --host 0.0.0.0 \
  --port 8765 \
  --data-dir ./data \
  --trash-dir ./trash \
  --config ./config.py \
  --max-upload-mb 2048
```

- `--no-open`：只解密，不调用系统程序，适合测试；
- `--timeout`：闲置自动锁定时间，默认 600 秒；
- `--scan-interval`：监控目录扫描间隔，默认读取 `config.py` 的 `WATCH_SCAN_INTERVAL_SECONDS`（默认 5 秒）；命令行参数优先；
- `--status-poll-interval`：页面状态轮询间隔，默认读取 `config.py` 的 `STATUS_POLL_INTERVAL_SECONDS`（默认 3 秒）；命令行参数优先。

## 数据、安全与备份

默认数据目录：`./data`；通过 `install.sh` 安装时为 `~/doc-spirit/data`。

```text
data/
├── doc_spirit.db          # SQLite 数据库、层级、文档元数据、搜索索引
├── vault/                 # 文档密文
│   └── images/            # 图片明文
└── assets/                # Markdown 插入的图片资源，按 SHA-256 去重
trash/                     # 监控导入后的源文件批次目录
```

注意：

- 非图片文档以自定义 `SimpleCipher` 密文保存；
- 图片按设计**不加密**，以明文存放在 `vault/images/`；
- Markdown 图片资源也以明文存放在 `assets/`；
- 主密码只保存在进程内存中，忘记后无法解密；
- 备份时建议停止服务，完整备份 `data/` 和 `trash/`；
- 本系统面向内网使用，不内置 HTTPS。需要加密传输时，请在前面加反向代理。

## 常见问题

**忘记主密码怎么办？**

无法恢复。数据库里的文档是加密的，只能从备份恢复或重新导入原始文件。

**安装后看不到以前的数据？**

确认服务使用的是 `~/doc-spirit/data`。`install.sh` 安装到 `~/doc-spirit`，不会自动迁移其他目录的数据；如果旧数据在别处，请把它复制到 `~/doc-spirit/data` 后再启动服务。

**端口 8765 被占用？**

```bash
python3 server.py --port 8766
```

或者停止占用该端口的旧实例。

**搜索不到文件？**

- 默认只搜索当前目录及其子目录，可以回到“全部文档”再搜索；
- 检查文件名是否包含搜索词；
- SQLite 不支持 trigram 时会自动使用 LIKE 兜底，结果仍然可用但排序会简化。

**预览打不开？**

- 原生二进制 WPS / 加密文档可能需要用系统程序打开；
- docx / pptx / xlsx 的增强预览需要较新的 Chrome / Edge / Firefox / Safari；库加载失败时会显示简化预览；
- 检查浏览器是否支持对应的预览类型；
- 查看服务端日志中的错误信息。

**点击“打开”没有调起 WPS / LibreOffice？**

systemd 用户服务默认没有图形会话环境。编辑 `~/.config/systemd/user/doc-spirit.service`，按实际情况取消注释并设置：

```ini
Environment=DISPLAY=:0
Environment=XAUTHORITY=%h/.Xauthority
```

然后重启服务。

**导出时为什么没有弹出系统文件选择框？**

Doc Spirit 的导出统一使用网页内的服务器目录选择器，不再调用浏览器原生选择器，也不会让服务端弹起 `zenity` / `kdialog` / `tkinter`。这样在任何浏览器和访问地址下都能工作，并且由后端完成解密和复制。

在导出窗口中：

- 左侧“快捷位置”可以快速进入主目录、桌面、文档、下载和根目录；
- 右侧单击文件夹进入，点击“导出到此目录”开始导出；
- 当前目录不可写时，“导出到此目录”会保持禁用。

**扩展提示“未检测到 Doc Spirit 邮件助手”？**

确认扩展已加载，并在扩展设置里点击“保存并授权”，然后刷新 Doc Spirit 页面。

**扩展提示“未找到附件上传控件”？**

扩展会等待写信 tab 创建、跨 frame 查找控件，并在需要时自动点击“添加附件”创建控件。如果仍然失败：

1. 点击右下角的“重试注入”；
2. 确认 AnyMacro 页面已经登录；
3. 如果浏览器较旧，可能不支持自动拦截文件选择框，请升级 Chromium 内核或反馈浏览器版本。

**如何确认 Kylin 桌面环境？**

在桌面终端运行项目自带诊断脚本：

```bash
bash ~/doc-spirit/scripts/desktop-check.sh
```

它会显示：

- `XDG_CURRENT_DESKTOP`、`XDG_SESSION_TYPE`、`DISPLAY`、`WAYLAND_DISPLAY`、`XAUTHORITY`；
- 当前运行的 `Xorg` / `Xwayland` / `ukui-session` / `peony` 等进程；
- `/usr/share/xsessions`、`/usr/share/wayland-sessions` 中的会话定义；
- 是否安装了 `zenity`、`kdialog`、`yad`、`qarma`，以及 Python `tkinter`；
- `doc-spirit` systemd 用户服务进程实际拿到的图形环境变量。

加 `--test` 会实际打开一次系统目录选择器：

```bash
bash ~/doc-spirit/scripts/desktop-check.sh --test
```

Kylin V10 的 UKUI 桌面基于 Qt，但 `kdialog` 是 KDE 提供的命令行工具，`zenity` 是 GTK 工具，两者都不保证随系统预装；UKUI 的文件管理器 Peony 也没有稳定的命令行目录选择接口。因此服务端不一定能拉起系统选择框。

导出不再依赖服务端图形环境。以上信息主要用于排查“用系统程序打开文档”和桌面环境问题。诊断脚本里的 `--test` 只用于测试系统目录选择器是否可用，导出流程不会调用它。

**批量操作时为什么不能进入某个文件夹？**

该文件夹已经被选中，系统会锁定它，避免重复选择其内部文档。取消选择后即可进入。

## 自检与测试

目标机可以先运行依赖自检：

```bash
python3 dep_check.py
```

它会检查 Python 版本、标准库、项目文件、SQLite/FTS5、加解密、数据层、预览、搜索、扩展 manifest 和端口。

运行端到端冒烟测试：

```bash
python3 tests/smoke_test.py
```

测试使用临时目录和独立服务实例，不会修改正式数据。

## 发布包内容

发布包包含：

- 后端源码：`server.py`、`store.py`、`cipher.py`、`search.py`、`preview.py`、`exporter.py`、`mathrender.py`、`newdoc.py`、`dep_check.py`、`config.py`；
- 前端：`web/`；
- 浏览器扩展：`extension/`；
- 新建 Office 文档模板：`templates/`；
- 启动和安装脚本：`run.sh`、`install.sh`；
- 测试与部署脚本：`tests/`、`scripts/`；
- 本说明文档：`README.md`。

不包含 `data/`、`trash/`、`dist/`、`venv/` 和缓存文件。
