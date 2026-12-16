#!/usr/bin/env bash
# Doc Spirit 安装脚本
# 把项目安装到 $HOME/.doc-spirit 并以 systemd 用户服务运行。
set -euo pipefail

INSTALL_DIR="$HOME/.doc-spirit"
SERVICE_SRC="scripts/doc-spirit.service"
SYSTEMD_DIR="$HOME/.config/systemd/user"

# -------------------------------------------------- 颜色输出
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

info()  { printf "${GREEN}[INFO]${NC} %s\n" "$*"; }
warn()  { printf "${YELLOW}[WARN]${NC} %s\n" "$*"; }
error() { printf "${RED}[ERROR]${NC} %s\n" "$*"; exit 1; }

# -------------------------------------------------- 1. 检查
if [ ! -f "server.py" ] || [ ! -f "$SERVICE_SRC" ]; then
    error "请在项目根目录下运行此脚本（需要 server.py 和 $SERVICE_SRC）"
fi

if systemctl --user is-active --quiet doc-spirit.service 2>/dev/null; then
    warn "doc-spirit.service 正在运行，先停止…"
    systemctl --user stop doc-spirit.service
fi

# -------------------------------------------------- 2. 安装文件
info "安装项目文件到 $INSTALL_DIR …"

if [ -d "$INSTALL_DIR" ]; then
    warn "$INSTALL_DIR 已存在，将保留 data/ 和 config.py，覆盖其他文件"
fi

mkdir -p "$INSTALL_DIR"

# 要拷贝的文件和目录（排除 .git、运行时数据等）
COPY_ITEMS=(
    server.py cipher.py store.py search.py preview.py dep_check.py
    run.sh README.md
    web
    tests
    scripts
)

for item in "${COPY_ITEMS[@]}"; do
    if [ ! -e "$item" ]; then
        warn "跳过不存在的条目: $item"
        continue
    fi
    if [ -d "$item" ]; then
        # 目录：如果目标已存在则先删除再拷贝
        if [ -d "$INSTALL_DIR/$item" ]; then
            rm -rf "$INSTALL_DIR/$item"
        fi
        cp -r "$item" "$INSTALL_DIR/"
    else
        cp "$item" "$INSTALL_DIR/"
    fi
done

# config.py：如果目标已有则跳过，否则拷贝
if [ -f "$INSTALL_DIR/config.py" ]; then
    info "保留已有 config.py（不会覆盖）"
else
    cp config.py "$INSTALL_DIR/config.py"
    info "已复制 config.py"
fi

# data / trash 目录骨架
mkdir -p "$INSTALL_DIR/data"
mkdir -p "$INSTALL_DIR/trash"

chmod 700 "$INSTALL_DIR/data"
chmod 700 "$INSTALL_DIR/trash" 2>/dev/null || true

info "项目文件安装完成"

# -------------------------------------------------- 3. 安装 systemd 服务
info "安装 systemd 用户服务…"

mkdir -p "$SYSTEMD_DIR"

# 复制服务文件并替换路径
sed \
    -e 's|%h/doc-spirit|%h/.doc-spirit|g' \
    -e 's|WorkingDirectory=.*|WorkingDirectory=%h/.doc-spirit|' \
    "$SERVICE_SRC" > "$SYSTEMD_DIR/doc-spirit.service"

info "服务文件已写入 $SYSTEMD_DIR/doc-spirit.service"

# -------------------------------------------------- 4. 启动服务
info "重载 systemd 并启动服务…"

systemctl --user daemon-reload
systemctl --user enable --now doc-spirit.service

sleep 1

if systemctl --user is-active --quiet doc-spirit.service; then
    info "doc-spirit.service 已启动"
else
    warn "服务可能未正常启动，检查日志："
    echo ""
    echo "  systemctl --user status doc-spirit.service"
    echo "  journalctl --user -u doc-spirit.service -n 30"
    echo ""
fi

# -------------------------------------------------- 5. 完成
echo ""
printf "${GREEN}============================================${NC}\n"
printf "${GREEN}  Doc Spirit 安装完成${NC}\n"
printf "${GREEN}============================================${NC}\n"
echo ""
echo "  安装目录: $INSTALL_DIR"
echo "  访问地址: http://127.0.0.1:8765"
echo ""
echo "  常用命令:"
echo "    systemctl --user status doc-spirit.service   # 查看状态"
echo "    journalctl --user -u doc-spirit.service -f   # 实时日志"
echo "    systemctl --user restart doc-spirit.service  # 重启服务"
echo "    systemctl --user stop doc-spirit.service     # 停止服务"
echo ""
echo "  修改配置后重启:"
echo "    vim $INSTALL_DIR/config.py"
echo "    systemctl --user restart doc-spirit.service"
echo ""