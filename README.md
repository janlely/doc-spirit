# Doc Spirit

内网文档加密 + 分级管理 + 文件名模糊搜索工具。仅使用 Python 3 标准库，后端基于 `http.server`，前端为原生 HTML/CSS/JS，无任何第三方依赖。

当前版本 **0.9.19**，已经包含完整的 V1 交互：层级管理、浏览器上传、新建文档、批量选择 / 移动 / 删除 / 导出、监控目录增量扫描、待导入任务、后台移动导入、加密打开、编辑关闭后自动加密回写、Markdown 实时预览 / 全局图片资源插入（SHA-256 去重），以及 docx / xlsx / pptx / Markdown / PDF / 图片页面内预览。

## 目录结构

```
doc-spirit/
├── server.py             # 入口：HTTP 路由、静态文件、解锁状态、任务编排
├── cipher.py             # 加密模块：Provider 接口 + SimpleCipher（可替换）
├── store.py              # 数据层：SQLite、层级树、文档记录、保险库、监控任务
├── search.py             # 搜索：RECALL_SORT（FTS/LIKE + difflib）/ FUZZ（fzf 式子序列）
├── exporter.py           # 导出路径清单与解密写入
├── mathrender.py         # Markdown 数学公式的轻量 LaTeX -> HTML 渲染
├── newdoc.py             # 新建 docx / xlsx / pptx / txt / md 的初始内容
├── preview.py            # docx / xlsx / pptx / Markdown -> HTML 页面内预览
├── dep_check.py          # 目标机环境 / 依赖 / 功能自检
├── config.py             # 后台配置：监控目录、搜索方法、扩展名等
├── templates/            # 新建 Office 文档使用的空白模板
├── run.sh                # 启动脚本
├── install.sh            # 安装到 ~/.doc-spirit 并注册 systemd 用户服务
├── web/
│   ├── index.html        # 页面结构
│   ├── style.css         # 样式（含深色模式）
│   └── app.js            # 原生 JS 交互
├── tests/
│   └── smoke_test.py     # 端到端冒烟测试
├── scripts/
│   ├── package.sh        # 生成可拷贝到目标机的源码包
│   ├── check_kylin.sh    # 在麒麟 arm64 容器中跑自检 + 冒烟测试
│   └── doc-spirit.service # Kylin systemd 用户服务
├── data/                 # 运行时生成：doc_spirit.db + vault/（加密文档 + 明文图片）+ assets/（Markdown 图片资源）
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
| `--data-dir` | `./data` | 数据目录（数据库 + 保险库；图片以明文保存） |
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
- 顶部工具栏不放置 `刷新` 和 `重命名`；重命名统一在文件夹 / 文档行的 `⋯` 菜单中完成，刷新可通过重新进入目录或浏览器刷新完成。
- 非批量模式工具栏不显示全局 `删除` 按钮；删除统一通过文件夹 / 文档行的 `⋯` 菜单或批量操作完成。
- 内容列表页隐藏滚动条，鼠标滚轮、触控板和键盘滚动仍然可用。
- 进入 `待导入任务` 后，面包屑左侧提供 `← 返回文档库`，可回到之前的文档目录。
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
- 非图片文件直接流式加密写入保险库，不产生明文临时文件；图片文件不加密，原样写入 `data/vault/images/`。原文件保留在用户电脑上。
- 普通上传的图片仍作为文档出现在目录中；Markdown 编辑器里「插入图片」使用独立流程，图片不进入目录，而是保存到全局 `data/assets/`，不会出现在目录或搜索结果中。
- 顺序上传，显示逐文件进度与总进度，可取消；同名文档允许存在多份。
- 上传完成后进度卡汇总成功 / 失败数量，底部只保留一个主按钮 `关闭`，不再同时显示“取消”和“上传完成”。

### 新建文档

- 目录浏览工具栏和搜索结果工具栏都有 `＋ 新建文档`。
- 新建弹层支持 `docx`、`pptx`、`xlsx`、`txt`、`md`；只显示当前 `SUPPORTED_EXTENSIONS` 允许的类型。
- 默认保存到当前目录，也可以点 `选择目录` 用层级选择器指定其他目录。
- 文件名输入不含扩展名，弹层会按所选类型自动追加扩展名；服务端会再次校验类型、路径分隔符和扩展名白名单。
- Office 文档使用 `templates/` 中的空白文档模板，纯文本和 Markdown 从空内容开始。
- 新建 `txt` / `md` 后直接在页面内打开文本编辑器；新建 `docx` / `pptx` / `xlsx` 后调用系统默认程序打开。
- 页面内文本编辑保存时立即加密写回，不产生明文临时文件；Office 文档沿用原有编辑会话，关闭编辑器后自动回写。

### 批量操作

- 当前目录或搜索结果有内容时，工具栏会显示 `批量操作`；可以从目录列表或搜索结果页直接进入批量模式。
- 点击后，文件夹和文档行前会出现复选框，工具栏切换为 `全选`、`移动到…`、`删除所选`、`取消`。
- 选择状态在整个批量会话中保留：可以切换目录、使用面包屑、搜索或从搜索结果跳转，之前选中的项目不会丢失。
- 批量模式下文件夹行右侧有 `进入` 按钮；点击它可以在保留选择的情况下进入其他目录。
- 工具栏下方固定显示批量选择托盘：`已选 N 项`、文件夹 / 文档数量、`查看已选` 和 `清空`。切换目录或搜索后托盘仍然可见，用来明确提示选择仍然有效。
- `查看已选` 会列出整个批量会话中跨目录选中的所有项目，可以逐项移除；移除后当前搜索结果会自动刷新。
- 被选中的文件夹会显示 `锁` 图标和 `已选中 · 批量操作期间锁定`，`进入` 按钮变为 `已锁定`，不能继续进入其内部，避免把文件夹和其中的文档重复选中。
- 选择时会检查包含关系：如果文件夹已选，其内部项目不能选；如果某个文件夹内部已有选中项目，该文件夹本身也不能选，并会提示冲突原因。
- 搜索结果会自动跳过已选文件夹及其全部子目录；后端通过 `exclude_nodes` 在截断结果前过滤，避免先截断再过滤导致漏结果。
- `全选` 只对当前目录或当前搜索结果生效，不会清空其他目录中已经选中的项目；因包含关系无法选择的行会自动跳过并提示。
- `移动到…` 会打开层级选择器，可以把选中的文件夹和文档一起移动到目标目录；已选文件夹在目标选择器中会被锁定，不能作为移动目标。
- `导出` 会把选中的文档和文件夹导出到用户选择的本机目录；选中的文件夹会递归导出其中所有文档，并从该文件夹自身开始保留内部层级。
- 批量移动逐项执行：个别项目失败不会中断其他项目，完成后会汇总提示成功数和失败原因。
- `删除所选` 需要确认；删除文件夹会级联删除其中的所有子目录和文档，无法恢复。
- 按 `Esc` 或点击 `取消` 会结束整个批量会话并清空选择。

### 导出

- 文档行和搜索结果行的 `⋯` 菜单都有 `导出到…`；批量操作工具栏有 `导出`，两处共用同一套导出清单。
- 导出的路径规则按用户实际选中的条目计算：
  - 选中一个或多个文档：只导出文件名本身，不创建文档所在的目录层级。例如 `项目A/子目录/方案.docx` 导出后是 `方案.docx`。
  - 选中文件夹：从该文件夹自身这一级开始导出，不包含它的父目录。例如选中 `财务/往来`，其中文档导出到 `往来/说明.txt`，不会创建 `财务` 这一层。
  - 同时选中文档和文件夹时，文档按文件名平铺，文件夹按自身为根保留内部结构。
- 同一目标目录存在同名文档时，后续文件会自动追加 ` (2)`、` (3)` 等后缀；多个不同父目录下同名文件夹一起导出时，顶层文件夹也会分配不冲突的名称。
- 文件 / 文件夹名中的跨平台非法字符会被安全替换。
- 导出提示和结果不使用弹窗或底部 Toast，而是显示在页面顶部导航栏右侧：选择目录和写入期间显示进行中状态，完成后显示成功 / 失败数量并自动收起。
- 支持在选择目录前取消操作；部分文件失败不会中断其他文件，最后汇总成功和失败数量。
- 导出统一由服务器弹出系统目录选择器后直接写入目标目录（Linux `zenity` / `kdialog`，macOS `osascript`，Windows PowerShell），不触发浏览器的文件系统权限确认弹窗。
- `--no-open` 启动时不可用；无桌面环境或没有目录选择程序时会在页头状态区显示明确错误。
- 导出会把文档解密后写入目标目录，生成的是明文文件；请自行保护导出目录。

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
- 搜索范围跟随当前所在目录：只返回当前目录及其全部子目录中的文档；在根目录（全部文档）搜索时返回整个文档库。搜索标题会显示当前范围，例如 `项目A 及子目录`。
- 结果展示高亮后的完整文件名、完整层级路径（可点击跳转）、大小和相关度分数；文档行右侧同样提供预览 / 编辑 / 打开按钮和 `⋯` 菜单。
- 关键词不是连续子串时按“按序子序列”高亮；例如搜索“建设方案”会在“建设实施方案”中高亮“建设”和“方案”，并使用独立的高对比色。
- 相关度分数默认显示，可在 `config.py` 中设置 `SHOW_SEARCH_SCORE = False` 隐藏；排序和召回逻辑不受影响。
- SQLite 支持 trigram 时走 FTS5 子串召回；较旧 SQLite 自动退化为 `LIKE` 召回。
- 两种模式都会用 `difflib` 做错字 / 近似匹配重排。
- 默认 `RECALL_SORT` 方法支持非连续关键词匹配：例如文件名包含“建设实施方案”时，搜索“建设方案”也能命中；打分优先看完整字符覆盖率、双字覆盖率和字符顺序，滑动相似度只用于容忍错字，因此“建设实施方案”会排在缺字的“设计方案”之前。
- 可在 `config.py` 中设置 `SERACH_METHOD = "FUZZ"` 切换到 fzf 式子序列搜索：查询字符必须按顺序出现，连续命中和文件名开头命中得分更高；不做错字替换，因此不会命中缺少查询字符的文件名。

### 打开与预览

- 文档行右侧按类型显示「预览」/「编辑」/「打开」：txt 和 Markdown 都有预览和编辑，Office / PDF / 图片按原有方式显示预览或系统打开。
- 图片文档不再加密：上传和监控导入时原样保存到 `data/vault/images/<随机ID>.<扩展名>`，预览接口直接读取原始字节；图片不参与加解密，也不做旧加密图片兼容。图片「打开」直接调起系统程序，不创建编辑会话，也没有加密回写。
- 点击文档行本身不再预览或打开；搜索结果里的文档行也使用同样的按钮。
- `.txt` / `.md` / `.markdown` 不再调用系统默认程序，而是打开页面内文本编辑器；编辑器读取时在内存中解密，保存时直接加密并原子替换保险库文件，不产生明文临时文件。
- Markdown 编辑器采用左右分栏：左侧编辑，右侧在停止输入约 220 ms 后通过 `/api/markdown/render` 实时渲染；保存前即可看到标题、公式、表格和图片效果。
- Markdown 编辑器工具栏提供「插入图片」：只接受图片内容（按文件头校验，伪装成图片的其他文件会被拒绝），单张上限 50 MB；图片保存到全局 `data/assets/<sha256>.<扩展名>`，编辑器在光标处插入 `![名称](/api/assets/{sha256})`，右侧预览立即显示。
- 全局图片资源按内容 SHA-256 去重：同一张图片重复上传时不会写入新文件，而是直接返回并引用已有资源。资源目录没有目录浏览、列表或搜索入口，只能通过 Markdown 中的资源地址读取；删除 Markdown 或取消编辑不会自动清理资源。
- 页面内编辑器保留原文件的 UTF-8 / UTF-8 BOM / GB18030 编码和 LF / CRLF 换行风格；单文件上限 5 MB，保存后立即更新文档大小。
- 如果同一文档正在系统编辑器中打开，页面内编辑会拒绝读取和保存，避免两份内容互相覆盖。
- 非文本文件「打开」会把文件解密到权限 `0700` 的私有目录，明文文件权限为 `0600`，然后调用系统默认程序。
- 系统程序关闭后自动加密回写：服务端通过进程文件句柄、命令行参数以及 Office/WPS 锁文件判断文件是否仍在使用；确认关闭并静默一段时间后，把最新内容流式加密到新的保险库文件，校验通过后原子替换旧密文，再删除明文临时目录。
- 如果文件没有实际修改，只删除明文临时文件，不做无意义的重新加密。
- 同一文档的并发打开会复用同一个编辑会话，不会生成多份明文副本互相覆盖。
- 编辑期间页面顶部出现 `编辑中` 徽标，可以查看正在编辑的文档，并手动执行 `完成并加密`；手动完成会立即回写并清理，请确认系统程序已经关闭。
- 临时目录中出现编辑器“另存为”产生的额外文件时，不会直接删除；会话会保留文件并报错，处理后再重试清理。
- 有文档正在编辑时禁止锁定，避免在明文仍存在时清除内存密钥。
- 回写失败（磁盘满、校验失败等）时不会删除明文临时文件，而是保留内容并在 `编辑中` 面板显示错误，用户可以重试，避免修改丢失。
- 服务正常退出（Ctrl+C / SIGTERM）时会先尝试回写所有编辑会话，再清理临时目录。
- 页面内预览支持 `.txt`、`.docx`、`.xlsx` / `.xlsm`、`.pptx` / `.pptm` / `.ppsx` / `.ppsm` / `.potx` / `.potm`、`.md` / `.markdown`、`.pdf`。
- `.txt`：服务端按 UTF-8（兼容 GB18030）解码，使用保留空格和换行的 `<pre>` 样式展示，内容全部 HTML 转义。
- `.md` / `.markdown`：服务端按 UTF-8（兼容 GB18030）解码，用标准库实现标题、段落、粗体 / 斜体、行内代码、代码块、引用、列表、分隔线、简单表格、链接和图片渲染；原文 HTML 一律转义，不执行脚本。图片仅允许 `/api/`、`http://`、`https://` 地址，其他地址显示占位提示。
- Markdown 数学公式：支持行内 `$...$`、`\(...\)` 和块级 `$$...$$`、`\[...\]`；支持分数 `\frac`、根号 `\sqrt`、上下标、希腊字母、常用运算符、函数名和基础文本样式。公式渲染同样只使用标准库，不加载外部 MathJax / KaTeX。
- `.docx`：服务端在内存中解密，用 `zipfile + ElementTree` 解析 WordprocessingML 并转成经过转义的 HTML；图片显示为占位符。
- `.xlsx` / `.xlsm`：服务端在内存中解密，用 `zipfile + ElementTree` 读取 workbook、sharedStrings、styles 和 worksheet，渲染成 HTML 表格；支持多工作表页签、共享字符串、数字、日期和公式缓存值。
- XLSX 预览限制为最多 8 个工作表、每个工作表 200 行 × 50 列；不完整还原合并单元格、图表、条件格式和复杂样式。
- `.pptx` / `.pptm` / `.ppsx` / `.ppsm` / `.potx` / `.potm`：服务端用 `zipfile + ElementTree` 读取 presentation、slide、文本、表格、图片关系和形状；按幻灯片拆成 HTML 卡片，支持粗体、斜体、下划线、字号、项目符号、表格和常见位图。不还原母版、主题、动画、SmartArt、图表和精确坐标。
- PPTX 预览限制为最多 60 页、每页 400 个形状 / 600 个段落、每张表 50 行 × 20 列；图片最多 24 张、单张 2 MB、合计 12 MB，超出部分显示占位符。
- `.wps` / `.wpt`、`.et` / `.ett`、`.dps` / `.dpt`：**仅对实际为 OOXML 包的兼容文件做 best-effort 预览**，分别尝试按 docx / xlsx / pptx 解析。WPS 原生二进制格式（OLE 等）无法用 Python 标准库可靠解析，会提示使用系统程序打开。
- `.pdf`：服务端解密后通过 `/api/docs/{id}/pdf` 返回 `application/pdf`，前端用 Blob URL 和浏览器内置 PDF 阅读器显示；不产生明文临时文件，关闭预览时释放 Blob URL。
- PDF 预览依赖浏览器内置 PDF 阅读器；如果目标浏览器不支持，仍可从预览弹层或右键菜单选择“用系统程序打开”。
- 支持页面内预览的格式会显示右键菜单“页面内预览”入口；WPS 原生格式可能提示“暂不支持页面内预览”。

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

搜索结果是否显示相关度分数也在 `config.py` 中配置：

```python
SHOW_SEARCH_SCORE = True
```

- 设为 `False` 时，结果行只显示文件名、层级路径和预览 / 打开按钮。
- 该开关只影响页面展示，搜索召回和排序仍然使用相同的相关度计算。

搜索方法在 `config.py` 中配置，修改后重启服务：

```python
# RECALL_SORT：FTS/LIKE 召回 + difflib 模糊重排，支持错字容错（默认）
# FUZZ：fzf 式子序列匹配，查询字符必须按顺序出现
SERACH_METHOD = "RECALL_SORT"
```

- `FUZZ` 会扫描当前搜索范围内的文件名，文档量特别大时比 FTS 召回慢；它只接受按序子序列，不做错字替换。

系统程序编辑文档后的自动回写节奏也在 `config.py` 中配置：

```python
EDIT_CLOSE_GRACE_SECONDS = 4
EDIT_MIN_SESSION_SECONDS = 15
EDIT_UNOBSERVED_TIMEOUT_SECONDS = 600
```

- `EDIT_MIN_SESSION_SECONDS`：打开后的最短保护时间，避免桌面程序启动较慢时被误判为已关闭。
- `EDIT_CLOSE_GRACE_SECONDS`：检测到文件不再被占用后，继续保持静默多少秒才回写；文件仍在变化时会重新计时。
- `EDIT_UNOBSERVED_TIMEOUT_SECONDS`：如果编辑器既不持有文件句柄、也不创建锁文件，服务端无法确认它何时关闭；至少等待这么久才按静默回写。设为 `0` 表示只通过 `编辑中` 面板手动完成或等服务退出时处理。
- 正常关闭后，明文临时目录会自动删除；回写失败是唯一会保留明文的情况，同时会在页面上显示错误。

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
./install.sh                  # 安装到 ~/.doc-spirit，注册并启动 systemd 用户服务
# 或者直接运行：./run.sh --host 0.0.0.0 --port 8765
```

发布包包含 `install.sh`、`config.py`、`exporter.py`、`mathrender.py`、`newdoc.py`、`templates/` 和 `scripts/doc-spirit.service`，但不包含 `data/`、`encrypted_test/`、`dist/`、`venv/` 和缓存文件。`install.sh` 会保留目标机已有的 `data/` 和 `config.py`。

### Kylin systemd 用户服务（登录后自动启动）

`scripts/doc-spirit.service` 是 **systemd 用户服务**，在用户登录、systemd 用户实例启动后自动运行；服务异常退出会按 `Restart=on-failure` 自动重启。

下面按项目放在 `~/doc-spirit`、服务监听本机 `127.0.0.1:8765` 编写：

```bash
# 1. 确认项目目录（服务文件默认使用 ~/doc-spirit）
cd ~/doc-spirit

# 2. 安装为用户服务
mkdir -p ~/.config/systemd/user
cp scripts/doc-spirit.service ~/.config/systemd/user/

# 3. 启用并立即启动（以后每次登录会自动启动）
systemctl --user daemon-reload
systemctl --user enable --now doc-spirit.service

# 4. 查看状态和日志
systemctl --user status doc-spirit.service
journalctl --user -u doc-spirit.service -f
```

- 如果项目不在 `~/doc-spirit`，修改 `WorkingDirectory`、`ExecStart` 中的路径，或安装后编辑 `~/.config/systemd/user/doc-spirit.service`。
- 如果要从内网其他机器访问，把 `ExecStart` 中的 `--host 127.0.0.1` 改成 `--host 0.0.0.0`，并按需配置防火墙。
- 不要同时手动运行 `python3 server.py` 和 systemd 服务，否则 8765 端口会冲突；可先用 `ss -ltnp | grep 8765` 检查。
- 服务使用用户自己的图形会话打开 WPS/Office。如果页面中“打开”无法调起桌面程序，取消服务文件中 `DISPLAY` / `XAUTHORITY` 两行的注释，并按实际会话修改，然后执行：
  ```bash
  systemctl --user daemon-reload
  systemctl --user restart doc-spirit.service
  ```
- 如果希望**不登录也启动**，可执行 `loginctl enable-linger $USER`；但桌面程序打开仍需要图形登录会话。
- `Restart=on-failure` 连续失败超过 5 次/60 秒会进入 failed 状态，修复配置或端口后执行 `systemctl --user reset-failed doc-spirit.service && systemctl --user restart doc-spirit.service`。
- 停止服务前应先关闭所有正在编辑的文档。服务停止时会尝试完成加密回写；`TimeoutStopSec=120` 为回写预留时间，大文件可适当调大。
- `KillMode=process` 只向 Python 主进程发送停止信号，避免 systemd 连带杀掉已由 Doc Spirit 调起的编辑器；但停止服务期间仍不建议继续编辑。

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

`tests/smoke_test.py` 当前覆盖 179 项检查：静态前端、初始化、后台支持扩展名、搜索打分显示配置、搜索高亮、批量选择跨目录/搜索状态、搜索结果页进入批量模式、新建文档 / 新建文档打开编辑会话、txt / md 页面内读取保存、txt 页面内预览、Markdown 页面内预览 / 数学公式 / 图片 / 未保存实时渲染、全局图片资源上传 / SHA-256 去重 / 非图片拒绝 / 目录与搜索隔离、当前目录及子目录范围搜索 / 根目录全库搜索 / 非法层级拒绝、文档 / 文件夹导出清单 / 选中文件仅保留文件名 / 选中文件夹从自身一级开始 / 单文档原始内容 / 图片导出 / 空清单 / 非法层级、层级与文档增删改移、上传单文件 / 同名文件 / 目录结构、上传扩展名过滤（无扩展名/不支持类型）与目录上传过滤（隐藏/临时/非文档）、加密落盘无明文、图片明文落盘与原始字节预览 / 直接打开、FTS / 短词 / 错字 / 非连续关键词搜索、FUZZ 子序列排序 / 非法方法回退 / SERACH_METHOD=FUZZ 配置、完整层级路径、docx / xlsx / pptx 页面内预览、WPS OOXML 兼容预览与原生格式提示、PDF 预览接口、解密打开 / 编辑关闭后自动加密回写 / 编辑期间禁止锁定 / 手动完成编辑 / 并发打开复用会话 / 另存为文件保护、后台 `config.py` 监控目录同步 / 基线 / include_existing / 新文件 / 扫描过滤、任务层级 / 任务重命名 / 后台导入使用重命名 / trash 唯一批次 / 重复导入同名文件 / 忽略、级联删除、锁定 / 错误密码 / keep-alive 解锁。

`dep_check.py` 用于在目标机器上逐项检查 Python 版本、标准库、项目文件、模块 import、SQLite/FTS5/trigram、加解密、数据层、搜索、txt / docx / xlsx / pptx / Markdown 预览、数学公式渲染、新建文档模板和端口；失败会打印完整 Traceback。脚本自动把所在目录加入 `sys.path`，因此请在项目根目录运行，或用 `--root` 指定。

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
assets(sha256, ext, size, created_at)             -- Markdown 图片资源索引，按内容哈希去重
docs_fts USING fts5(name, doc_id UNINDEXED, tokenize='trigram')  -- 可用时创建
```

文件名和层级为明文（搜索/展示需要）。非图片文件内容加密后存放在 `data/vault/<随机ID>.dsp`；图片按原格式明文存放在 `data/vault/images/<随机ID>.<扩展名>`，不加密。Markdown 插图单独保存在 `data/assets/<sha256>.<扩展名>`，只建立 `assets` 索引，不写入 `docs`，因此不会出现在目录树或搜索结果中。

监控目录导入完成后，源文件会以明文移入项目根目录的 `trash/`（可用 `--trash-dir` 修改）。`trash/` 用于误导入后的找回，不会被加密；请限制它的访问权限并定期清理。

## API 一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/status` | 初始化 / 锁定状态、文档数、环境版本、待处理任务数 |
| POST | `/api/setup` | `{password}` 首次设置主密码 |
| POST | `/api/unlock` / `/api/lock` | 解锁 / 锁定 |
| GET | `/api/tree?parent_id=0` | 子层级 + 当前层级文档 + 路径 |
| GET | `/api/search?q=&limit=50&node_id=1&exclude_nodes=1,2` | 文件名模糊搜索；`node_id` 限定当前层级及其全部子目录（0 或省略为全库），`exclude_nodes` 会排除这些文件夹及其全部子目录 |
| POST | `/api/upload?node_id=&name=&rel_path=&size=` | 原始二进制流上传 |
| POST | `/api/nodes` | `{parent_id, name}` 新建文件夹 |
| PATCH / DELETE | `/api/nodes/{id}` | 重命名 / 移动 / 删除（级联） |
| PATCH / DELETE | `/api/docs/{id}` | 重命名 / 移动 / 删除文档 |
| POST | `/api/docs/{id}/open` | 解密并交给系统程序 |
| POST | `/api/docs` | `{node_id, name}` 新建空白 docx / xlsx / pptx / txt / md |
| GET | `/api/docs/{id}/text` | 读取可页面内编辑的 txt / md 文本 |
| POST | `/api/docs/{id}/text` | `{text, encoding, newline}` 直接加密保存页面编辑内容 |
| GET | `/api/docs/{id}/preview` | docx / xlsx / pptx / Markdown / txt / 图片页面内预览，返回 HTML、工作表数据或图片元信息 |
| GET | `/api/docs/{id}/pdf` | PDF 页面内预览，返回 `application/pdf` |
| GET | `/api/docs/{id}/image` | 图片预览，直接返回原始字节和对应 MIME 类型 |
| POST | `/api/markdown/render` | `{text}` 渲染未保存的 Markdown 文本，供编辑器实时预览 |
| POST | `/api/assets?name=&size=` | 原始二进制流上传 Markdown 插图；只接受图片，按 SHA-256 去重，返回 `{asset:{sha256,url,...}}` |
| GET | `/api/assets/{sha256}` | 读取全局图片资源，返回原始字节和图片 MIME 类型 |
| GET | `/api/docs/{id}/export` | 解密并流式返回单个文档，用于导出 |
| POST | `/api/export/manifest` | `{doc_ids, node_ids}` 生成导出文件清单和相对路径 |
| POST | `/api/export/directory` | 服务器端弹出目录选择器并直接写入导出文件；`--no-open` 模式不可用 |
| GET | `/api/watch` | 列出配置中的监控目录及待处理数 |
| POST | `/api/watch/{id}/scan` | 立即扫描某个监控目录 |
| GET | `/api/edits` | 正在编辑的文档会话 |
| POST | `/api/edits/{id}/finish` | 立即加密回写并清理指定编辑会话 |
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
- 系统打开文件：Linux 依次尝试 `xdg-open`、`gio open`；都不可用时 docx / xlsx / pptx 仍可在页面内预览。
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
| `tests/smoke_test.py` | 179 项全部通过 |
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
- 页面内预览覆盖 txt、docx、xlsx / xlsm、pptx / pptm / ppsx / ppsm、Markdown、PDF、常见图片；Markdown 是常用语法子集，不执行原始 HTML；数学公式是轻量 LaTeX 子集，不保证复杂宏包、矩阵、多行对齐和完整排版；xlsx / pptx 不完整还原合并单元格、图表、条件格式、母版、动画和精确坐标，公式显示缓存值。
- `.wps` / `.et` / `.dps` 原生二进制格式没有公开的稳定标准库解析方案；只有实际为 OOXML 包的文件可以 best-effort 预览，其余请使用系统程序打开。
- 老式 `.doc` / `.xls` / `.ppt` 及 WPS 私有格式仍使用系统程序打开；PDF 预览依赖浏览器内置阅读器。
- 用系统程序编辑期间，明文临时文件是桌面程序工作的必要条件；服务端用 `0700` 目录和 `0600` 文件权限限制访问，并在关闭后自动回写清理。
- “文件已关闭”依赖文件句柄、命令行和常见 Office/WPS 锁文件判断；无法识别的编辑器可能需要使用 `编辑中` 面板手动完成。
- “另存为”到一个新的目录时，新文件不受 Doc Spirit 管理，也不会被自动加密；保存到原临时目录时会触发额外文件保护。
- 多个服务进程不要共享同一个 `--data-dir`；编辑回写按进程内会话协调，多实例同时编辑同一文档仍可能互相覆盖。
- 停止服务前应关闭所有系统编辑程序；服务退出时会保存当时的快照，但退出之后编辑器再保存的修改无法再被捕获。
- 进程被强制杀死或机器断电时，`/tmp/docspirit-*` 可能残留明文临时目录，且未回写的修改无法自动恢复；这是异常终止下的已知风险，正常退出会自动处理。
- 删除临时文件是普通文件系统 unlink，不保证在 SSD、日志文件系统或备份中做物理擦除。
- 纯文本 `.txt` 支持页面内预览和编辑；Markdown 支持常用语法子集、轻量数学公式预览、实时渲染和从系统选择图片插入。
- 图片不加密是明确的产品选择：能直接看到 `data/vault/images/` 和 `data/assets/` 中的原图，请依赖操作系统文件权限保护数据目录；备份或拷贝这些目录时也会得到明文图片。
- 全局图片资源没有管理界面，也没有引用计数或自动清理；删除 Markdown 后资源文件仍会保留，后续相同 SHA-256 的图片仍会复用。需要清理时请直接处理 `data/assets/` 和 `assets` 表。
- 新建 Office 文档依赖 `templates/` 中的空白模板；模板缺失时新建会报错。新建后能否自动打开取决于目标机是否有关联的 Office / WPS / 文本编辑器。
- 导出会在目标目录产生明文文件；目录选择由服务器桌面弹窗完成（`zenity` / `kdialog` / `osascript` / PowerShell），`--no-open` 或无桌面环境时不会弹出系统窗口。
- 上传是复制语义；只有监控目录导入是移动 + 校验 + 把源文件移入 `trash/`。
- 所有上传、目录上传和监控扫描都按 `SUPPORTED_EXTENSIONS` 过滤；无扩展名的文件一律忽略。
- 文件名、层级名和路径在数据库中是明文，这是搜索与展示的需要；敏感文件名请自行评估。
