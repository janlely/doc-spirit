# Doc Spirit

内网文档加密 + 分级管理 + 文件名模糊搜索工具。仅使用 Python 3 标准库，后端基于 `http.server`，前端为原生 HTML/CSS/JS，无任何第三方依赖。

当前版本 **0.7.3**，已经包含完整的 V1 交互：层级管理、浏览器上传、批量选择 / 移动 / 删除、监控目录增量扫描、待导入任务、后台移动导入、加密打开与 docx / PDF / XLSX 页面内预览。

## 目录结构

```
doc-spirit/
├── server.py             # 入口：HTTP 路由、静态文件、解锁状态、任务编排
├── cipher.py             # 加密模块：Provider 接口 + SimpleCipher（可替换）
├── store.py              # 数据层：SQLite、层级树、文档记录、保险库、监控任务
├── search.py             # 搜索：FTS5 trigram / LIKE 召回 + difflib 重排
├── preview.py            # docx / xlsx -> HTML 页面内预览
├── dep_check.py          # 目标机环境 / 依赖 / 功能自检
├── config.py             # 后台配置：监控目录 WATCH_DIRS
├── run.sh                # 启动脚本
├── web/
│   ├── index.html        # 页面结构
│   ├── style.css         # 样式（含深色模式）
│   └── app.js            # 原生 JS 交互
├── tests/
│   └── smoke_test.py     # 端到端冒烟测试
├── scripts/
│   ├── package.sh        # 生成可拷贝到目标机的源码包
│   └── check_kylin.sh    # 在麒麟 arm64 容器中跑自检 + 冒烟测试
├── data/                 # 运行时生成：doc_spirit.db + vault/
└── README.md
```

## 快速开始

```bash
python3 server.py
# 打开 http://127.0.0.1:8765
```

内网其他机器访问：

```bash
python3 server.py --host 0.0.0.0 --port 8765
# 浏览器打开 http://<运行机器的内网IP>:8765
```

首次打开页面设置主密码。密码只保存在进程内存中，服务重启后需要重新解锁；忘记密码后已导入的文档无法解密。

监控目录不在页面上配置，编辑服务器端的 `config.py` 后重启服务即可，详见下文「监控目录」。

### 命令行参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--host` | `127.0.0.1` | 监听地址 |
| `--port` | `8765` | 监听端口 |
| `--data-dir` | `./data` | 数据目录（数据库 + 密文保险库） |
| `--trash-dir` | 项目目录下 `trash` | 监控目录导入完成后的源文件移入这里 |
| `--timeout` | `600` | 闲置自动锁定秒数 |
| `--no-open` | 关闭 | 只解密、不调起系统程序（测试 / 服务器环境用） |
| `--search-mode` | `auto` | `auto` 自动检测 FTS5 trigram，不支持时回退 LIKE；`like` 强制 LIKE |
| `--scan-interval` | `30` | 后台扫描监控目录的间隔秒数 |
| `--max-upload-mb` | `2048` | 单文件上传上限（MB） |
| `--config` | 项目目录下 `config.py` | 后台配置文件路径 |

## 功能与交互

### 层级

- 第 0 级根目录固定为「全部文档」。
- 内容区顶部的面包屑显示当前目录的完整路径，点击任意一级可直接返回。
- 内容区只显示当前层级的子目录和文档；点击子目录进入下一层，面包屑会自动累积路径。例如当前目录是「2026 汇报」时，面包屑为 `全部文档 / 项目资料 / 2026 汇报`。
- 层级不限深度；导航、新建文件夹、上传文件和目录都在中间内容区完成，页面不再设置左侧目录树。
- 文件夹行悬停的 `⋯` 菜单提供新建子文件夹、上传到此层级、移动、重命名、删除等操作。
- 新建、重命名、移动、删除文件夹；同级文件夹名不区分大小写且唯一。
- 删除文件夹会级联删除所有子文件夹、文档记录和保险库密文，不可恢复。
- 文件夹行可以接收拖放的文档。

### 上传（复制）

- 内容工具栏的 `上传到此层级` 会打开通用上传弹层，目标目录默认为当前目录，也可以在弹层中重新选择目标层级。
- 文件夹行的 `⋯` 菜单里也有 `上传到此层级`，可直接把文件和目录导入该文件夹。
- 弹层顶部说明上传是复制操作；选择文件 / 文件夹、目标层级和目录结构选项集中在同一张卡片中。
- 支持多文件选择，也支持文件夹选择（浏览器 `webkitdirectory`）。
- 选择整个文件夹后，已选内容按目录汇总显示：目录名、文档数和总大小，不再逐条列出目录内的文件；单独选择的文件仍逐条显示，每个目录条目都可以单独移除。
- 通用上传可关闭“保留目录结构”，便于把整个目录直接放入目标层级；直接上传到指定文件夹时固定保留目录结构。
- 所有上传（包括逐文件选择和文件夹选择）都只接收 `config.py` 中 `SUPPORTED_EXTENSIONS` 列出的扩展名；没有扩展名的文件一律忽略，服务端也会再次校验，无法绕过前端。
- 选择文件夹时还会跳过隐藏文件/目录、`~$` 开头的 Office/WPS 临时文件、`.tmp/.bak/.swp` 等临时后缀；弹层会显示已过滤的无关文件数量。
- 逐文件选择同样执行扩展名校验，扩展名不在支持列表中的文件不会被上传。
- 文件直接流式加密写入保险库，不产生明文临时文件；原文件保留在用户电脑上。
- 顺序上传，显示逐文件进度与总进度，可取消；同名文档允许存在多份。
- 上传完成后进度卡汇总成功 / 失败数量，底部只保留一个主按钮 `关闭`，不再同时显示“取消”和“上传完成”。

### 批量操作

- 当前目录有内容时，工具栏会显示 `批量操作`。
- 点击后，文件夹和文档行前会出现复选框，工具栏切换为 `全选`、`移动到…`、`删除所选`、`取消`。
- 可以点击行或复选框选择项目，也可以全选；工具栏右侧显示已选数量。
- `移动到…` 会打开层级选择器，可以把选中的文件夹和文档一起移动到目标目录；选择器内同样支持新建目录。
- 批量移动逐项执行：个别项目失败不会中断其他项目，完成后会汇总提示成功数和失败原因。
- `删除所选` 需要确认；删除文件夹会级联删除其中的所有子目录和文档，无法恢复。
- 批量模式只作用于当前目录列表；按 `Esc` 或点击 `取消` 可退出。

### 监控目录（增量扫描，后台配置）

监控目录只通过服务器端 `config.py` 配置，页面不提供新增/修改/删除入口。

```python
# config.py
WATCH_DIRS = [
    "/srv/doc-spirit/incoming",
    {"path": "/srv/doc-spirit/archive", "recursive": False},
    {"path": "/srv/doc-spirit/扫描件", "include_existing": True},
]
```

- 支持字符串或字典；字典字段：`path`、`recursive`（默认 `True`）、`include_existing`（默认 `False`）、`enabled`（默认 `True`）。
- 启动时以配置为唯一来源同步：新增配置目录、更新已有目录参数、移除不在配置中的目录（其待处理任务一并移除，已导入文档保留），然后立即扫描一次。
- `include_existing=False`（默认）时，首次扫描把已有文件记为基线，不生成任务；设为 `True` 则已有文件也生成待导入任务。
- 后台每 `--scan-interval` 秒扫描一次；页面顶部右侧的 `监控` 入口会列出只读的监控目录，显示路径、待处理数和上次扫描时间/错误，点击可查看该目录的任务，菜单内也可以立即扫描。
- 新文件自动生成待导入任务；文件被修改、删除会在任务上标记 `changed` / `missing`。
- 扫描只读取元数据；忽略隐藏文件/目录、`~$` 临时文件、`Thumbs.db`、`desktop.ini`、符号链接、常见无关目录（`node_modules`、`__pycache__`、`lost+found`、`trash`）和数据目录本身。
- 监控扫描同样只接收 `SUPPORTED_EXTENSIONS` 中配置的文件类型。
- 修改 `config.py` 后需要重启服务；服务启动信息会打印配置文件路径和监控目录同步结果。

### 待导入任务（移动）

- 页面顶部右侧的 `待导入任务` 徽标显示待处理数量，点击进入任务列表。
- 任务列表显示文件、来源监控目录、建议子目录、状态和当前目标层级。
- 每条任务都可以单独 `重命名`：只修改导入后的文档名，不修改监控目录中的源文件；任务列表会同时标注源文件路径。
- 重命名后的扩展名仍需在 `SUPPORTED_EXTENSIONS` 中；没有扩展名或不受支持的扩展名会被拒绝。
- 设置批量目标或单个任务目标时，可以在层级选择器里点 `＋ 新建文件夹`，输入名称后直接创建并选中该目录。
- 可以给单个任务指定层级，也可以设置批量目标层级；默认保留源相对目录结构。
- 任务页的“立即扫描全部”或顶部监控菜单里的“立即扫描”都可以手动触发所有监控目录扫描。
- 导入在后台执行：加密 → 校验密文（CRC + 与源文件逐字节比对）→ 写入数据库 → 把源文件移入项目根目录的 `trash/`。
- 每个导入批次使用独立目录，并保留监控目录和源相对路径，例如：
  `trash/20261215-153006-78b19ea5/watch-1-incoming/sub/report.docx`。
  第一级是批次时间 + 随机串，第二级是监控目录 ID/名称，后面是源文件相对路径。
- 即使以后重复导入同名、同相对路径的文件，也只会进入新的批次目录；批次内再冲突时还会自动追加序号，因此不会覆盖任何已有回收文件。
- 可用 `--trash-dir` 修改回收目录，默认是项目根目录下的 `trash/`；监控扫描会跳过名为 `trash` 的目录，避免重复导入。
- 导入失败时源文件保留在原位，任务标记 `failed`；可修正后重试。
- 可以忽略任务；忽略只移出待导入列表，不移动也不删除源文件。

### 搜索

- 只搜索文件名（不搜索文件夹名和正文）。
- 结果展示高亮后的完整文件名、完整层级路径（可点击跳转）、大小和相关度分数。
- SQLite 支持 trigram 时走 FTS5 子串召回；较旧 SQLite 自动退化为 `LIKE` 召回。
- 两种模式都会用 `difflib` 做错字 / 近似匹配重排。

### 打开与预览

- 文档行右侧固定显示「预览」「打开」按钮；支持页面内预览的格式才显示「预览」，不支持的格式只显示「打开」。
- 点击文档行本身不再预览或打开；搜索结果里的文档行也使用同样的两个按钮。
- 「打开」会把文件解密到权限 `0700` 的私有临时目录，并调用系统默认程序；进程退出时清理。
- 页面内预览支持 `.docx`、`.xlsx`、`.xlsm`、`.pdf`。
- `.docx`：服务端在内存中解密，用 `zipfile + ElementTree` 解析 WordprocessingML 并转成经过转义的 HTML；图片显示为占位符。
- `.xlsx` / `.xlsm`：服务端在内存中解密，用 `zipfile + ElementTree` 读取 workbook、sharedStrings、styles 和 worksheet，渲染成 HTML 表格；支持多工作表页签、共享字符串、数字、日期和公式缓存值。
- XLSX 预览限制为最多 8 个工作表、每个工作表 200 行 × 50 列；不完整还原合并单元格、图表、条件格式和复杂样式。
- `.pdf`：服务端解密后通过 `/api/docs/{id}/pdf` 返回 `application/pdf`，前端用 Blob URL 和浏览器内置 PDF 阅读器显示；不产生明文临时文件，关闭预览时释放 Blob URL。
- PDF 预览依赖浏览器内置 PDF 阅读器；如果目标浏览器不支持，仍可从预览弹层或右键菜单选择“用系统程序打开”。
- 支持页面内预览的格式会显示右键菜单“页面内预览”入口。

### 锁定

- 手动锁定；闲置 `--timeout` 秒自动锁定。
- 上传、后台导入等忙碌操作进行中时，锁定会返回 `409`，避免中断写入。
- 所有浏览器会话共享同一个全局解锁状态。

## 后台配置

```python
# config.py
WATCH_DIRS = [
    # 最简单的写法：递归扫描，已有文件只建立基线
    "/srv/doc-spirit/incoming",
    # 完整写法
    {
        "path": "/srv/doc-spirit/archive",
        "recursive": False,
        "include_existing": False,
        "enabled": True,
    },
]
```

- 路径使用服务器上的绝对路径，支持 `~`。
- 不在 `WATCH_DIRS` 中的监控目录会在下次启动时被移除；只删除任务记录，不删除已导入文档。
- 配置目录不存在不会阻止启动，监控列表会显示“目录不存在”错误。

系统支持的文件扩展名在 `config.py` 中配置，上传、目录上传和监控扫描统一使用这一列表：

```python
SUPPORTED_EXTENSIONS = [
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".pdf", ".ofd", ".txt", ".md", ".rtf", ".csv",
    ".wps", ".et", ".dps", ".odt", ".ods", ".odp",
]
```

- 没有扩展名的文件会被忽略；扩展名不在列表中的文件不会被上传或导入。
- 如需支持图片、压缩包等，把对应扩展名加入列表；不区分大小写，可以带或不带前导点。
- 旧配置名 `DOCUMENT_EXTENSIONS` 仍可作为后备读取，但新配置请使用 `SUPPORTED_EXTENSIONS`。
- 隐藏文件/目录、`~$` 开头的 Office/WPS 临时文件、`.tmp/.bak/.swp/.lock` 等临时后缀始终跳过，不受扩展名列表影响。

## 打包到目标机（推荐）

`preview.py`、`cipher.py` 等是项目源码，不是 pip 依赖；发布包必须包含全部 `.py` 和 `web/`。

```bash
./scripts/package.sh
# 产出：dist/doc-spirit-<时间>.tar.gz 和同名 .sha256
```

目标机：

```bash
tar xzf doc-spirit-<时间>.tar.gz
cd doc-spirit-<时间>
python3 dep_check.py          # 必须全部通过
./run.sh --host 0.0.0.0 --port 8765
```

发布包包含 `config.py`，但不包含 `data/`、`encrypted_test/`、`dist/`、`venv/` 和缓存文件。

### 关于 uv / 虚拟环境

- 本项目零第三方依赖，**运行时不需要 uv、pip 或 venv**。
- Mac 上由 uv 创建的环境或下载的 Python 是 macOS 二进制，**不能拷贝到 Linux 运行**。
- `uv venv`（包括 `--relocatable`）仍然依赖目标机上的基础解释器；把容器里的 venv 直接拷到另一台机器并不能保证可用。
- `uv build` 生成的是 wheel/sdist，不是自带运行时的应用；目标机仍需 Python。
- 如果目标机确实没有可用的 Python，正确做法是**在 Linux aarch64 环境（麒麟容器）里**下载/构建独立 Python，再随项目一起发布并**在目标机实测**；不要在 Mac 上生成运行时再拷过去。

## 测试

```bash
python3 tests/smoke_test.py   # 端到端冒烟测试（临时目录，独立实例）
python3 dep_check.py          # 目标机器依赖 / 环境 / 功能自检
```

`tests/smoke_test.py` 当前覆盖 83 项检查：静态前端、初始化、后台支持扩展名、层级与文档增删改移、上传单文件 / 同名文件 / 目录结构、上传扩展名过滤（无扩展名/不支持类型）与目录上传过滤（隐藏/临时/非文档）、加密落盘无明文、FTS / 短词 / 错字搜索、完整层级路径、docx / xlsx 页面内预览、PDF 预览接口、解密打开、后台 `config.py` 监控目录同步 / 基线 / include_existing / 新文件 / 扫描过滤、任务层级 / 任务重命名 / 后台导入使用重命名 / trash 唯一批次 / 重复导入同名文件 / 忽略、级联删除、锁定 / 错误密码 / keep-alive 解锁。

`dep_check.py` 用于在目标机器上逐项检查 Python 版本、标准库、项目文件、模块 import、SQLite/FTS5/trigram、加解密、数据层、搜索、docx / xlsx 预览和端口；失败会打印完整 Traceback。脚本自动把所在目录加入 `sys.path`，因此请在项目根目录运行，或用 `--root` 指定。

> 在 Python 交互环境里直接 `import cipher` 只有在项目根目录（或已设置 `PYTHONPATH`）时才有效，从其他目录运行报 `ModuleNotFoundError` 属于正常现象，不是代码问题。

## 加密模块

- 文件头：`magic(4) | 算法ID(1) | 版本(1) | 保留(2) | 原始大小(8) | CRC32(4)`，共 20 字节。
- 当前 `SimpleCipher`（id=1）为混淆级：密码派生分块替换表，`bytes.translate` 做流式变换；按 8 MB 分块，支持流式加解密和校验。
- 新增算法（如 AES）的步骤：
  1. 继承 `CipherProvider`，实现 `derive_key / encrypt_stream / decrypt_stream / encrypt_bytes / decrypt_bytes / verify_stream / verify_matches_source`；
  2. 分配新 id 并注册到 `PROVIDERS`；
  3. 文件头已带算法 id，读取时按 id 选择 provider；
  4. 后续补充批量重加密迁移。
- 已知限制：算法只保证直接打开密文是乱码，**不具备抗破解能力**；忘记密码不可恢复。

## 数据模型

```sql
nodes(id, parent_id, name)                         -- 自引用树，层级不限
docs(id, node_id, name, ext, size, created_at, vault_name)
meta(key, value)                                   -- 密码验证标记、算法 ID
watch_dirs(id, path, recursive, include_existing,
           enabled, created_at, last_scan_at, last_error)  -- 启动时按 config.py 同步
watch_files(id, watch_id, rel_path, source_path, name, size, mtime,
            state, node_id, error, created_at, updated_at, imported_doc_id,
            UNIQUE(watch_id, rel_path))
docs_fts USING fts5(name, doc_id UNINDEXED, tokenize='trigram')  -- 可用时创建
```

文件名和层级为明文（搜索/展示需要），文件内容加密后存放在 `data/vault/<随机ID>.dsp`。

监控目录导入完成后，源文件会以明文移入项目根目录的 `trash/`（可用 `--trash-dir` 修改）。`trash/` 用于误导入后的找回，不会被加密；请限制它的访问权限并定期清理。

## API 一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/status` | 初始化 / 锁定状态、文档数、环境版本、待处理任务数 |
| POST | `/api/setup` | `{password}` 首次设置主密码 |
| POST | `/api/unlock` / `/api/lock` | 解锁 / 锁定 |
| GET | `/api/tree?parent_id=0` | 子层级 + 当前层级文档 + 路径 |
| GET | `/api/search?q=&limit=50` | 文件名模糊搜索 |
| POST | `/api/upload?node_id=&name=&rel_path=&size=` | 原始二进制流上传 |
| POST | `/api/nodes` | `{parent_id, name}` 新建文件夹 |
| PATCH / DELETE | `/api/nodes/{id}` | 重命名 / 移动 / 删除（级联） |
| PATCH / DELETE | `/api/docs/{id}` | 重命名 / 移动 / 删除文档 |
| POST | `/api/docs/{id}/open` | 解密并交给系统程序 |
| GET | `/api/docs/{id}/preview` | docx / xlsx 页面内预览，返回 HTML 或工作表数据 |
| GET | `/api/docs/{id}/pdf` | PDF 页面内预览，返回 `application/pdf` |
| GET | `/api/watch` | 列出配置中的监控目录及待处理数 |
| POST | `/api/watch/{id}/scan` | 立即扫描某个监控目录 |
| GET | `/api/tasks?watch_id=&state=` | 待导入任务列表 |
| PATCH | `/api/tasks/{id}` | `{node_id}` 设置目标层级，`{name}` 重命名导入后的文档 |
| POST | `/api/tasks/ignore` | `{task_ids}` 忽略任务 |
| POST | `/api/tasks/import` | `{task_ids, node_id, preserve_structure}` 启动后台导入 |
| GET | `/api/jobs/{id}` | 查询后台任务进度 |

未解锁时除 `/api/status`、`/api/setup`、`/api/unlock` 外均返回 `401`。

## 环境要求与兼容性

- Python 3.6+（推荐 3.7+）。纯 Python 实现，无编译依赖，aarch64 / x86_64 均可直接运行。
- 数据库使用 Python 自带的 `sqlite3`：
  - SQLite 3.34+：启用 FTS5 `trigram`，中文子串检索最快；
  - SQLite 较旧或未编译 FTS5：自动退化为 `LIKE + difflib`，服务照常启动和搜索，只是大库检索变慢；
  - 启动时会打印当前索引模式，也可用 `--search-mode like` 强制兜底。
- 系统打开文件：Linux 依次尝试 `xdg-open`、`gio open`；都不可用时 docx 仍可在页面内预览。
- 浏览器：较新的 Firefox / Chromium / Safari 均可；文件夹上传依赖 `webkitdirectory`，不支持时只显示“选择文件”。

在目标机器（例如麒麟 V10 SP1 / aarch64）上先运行：

```bash
python3 dep_check.py
# 脚本不在项目根目录时：
python3 dep_check.py --root /path/to/doc-spirit
```

自检通过后直接 `python3 server.py`。如果启动信息显示“LIKE 兜底”，说明当前 SQLite 不支持 trigram，属于正常降级，无需额外安装。

### 已在麒麟镜像中验证

使用 `macrosan/kylin:v10-sp1`（linux/arm64）实测：

| 项目 | 结果 |
|---|---|
| Python | 3.7.9 |
| SQLite | 3.32.3，FTS5 可用，无 trigram |
| 搜索引擎 | 自动退化为 LIKE + difflib（`search: none`） |
| `dep_check.py` | 全部通过 |
| `tests/smoke_test.py` | 83 项全部通过 |
| 真实 docx / xlsx / PDF | 导入、解密、docx / xlsx 页面内预览、PDF 接口通过 |

复现：

```bash
./scripts/check_kylin.sh
# 或指定镜像
IMAGE=macrosan/kylin:v10-sp1 ./scripts/check_kylin.sh
```

注意：Docker 镜像只能证明“用户态 Python 环境”一致；内核、桌面默认程序、防火墙、浏览器等仍需在真机上用 `dep_check.py` 和一次浏览器操作确认。

## 已知限制 / 路线图

- 加密算法是混淆级，不抵抗密码分析；后续增加 AES Provider + 批量重加密迁移。
- 暂不支持修改主密码、按会话隔离解锁、trash 恢复界面、导入去重。
- 搜索只覆盖文件名；正文 / PDF / Office 文本索引后续再做。
- 页面内预览覆盖 docx、xlsx / xlsm、PDF；xlsx 不完整还原合并单元格、图表、条件格式和复杂样式，公式显示缓存值。
- 老式 `.doc` / `.xls` / `.ppt` 及 WPS 私有格式仍使用系统程序打开；PDF 预览依赖浏览器内置阅读器。
- Markdown / 纯文本等轻量格式的页面内预览尚未加入。
- 上传是复制语义；只有监控目录导入是移动 + 校验 + 把源文件移入 `trash/`。
- 所有上传、目录上传和监控扫描都按 `SUPPORTED_EXTENSIONS` 过滤；无扩展名的文件一律忽略。
- 文件名、层级名和路径在数据库中是明文，这是搜索与展示的需要；敏感文件名请自行评估。
