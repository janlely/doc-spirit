#!/usr/bin/env bash
# 诊断 Doc Spirit 所在机器的桌面环境、目录选择器和 systemd 服务环境。
# 用法：
#   bash scripts/desktop-check.sh          # 只打印信息
#   bash scripts/desktop-check.sh --test   # 再实际打开一次系统目录选择器
set -u

echo "=============================================="
echo " 1. 当前终端会话"
echo "=============================================="
for name in XDG_CURRENT_DESKTOP XDG_SESSION_TYPE DESKTOP_SESSION \
    DISPLAY WAYLAND_DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS \
    XDG_RUNTIME_DIR; do
    eval "value=\${$name-}"
    printf '%-26s %s\n' "$name" "${value:-（未设置）}"
done

echo
echo "=============================================="
echo " 2. 显示服务器 / 桌面进程"
echo "=============================================="
ps -e -o pid=,comm=,args= 2>/dev/null \
    | grep -E 'Xorg|Xwayland|wayland|ukui|kwin|gnome-shell|plasmashell|xfwm|mutter|peony' \
    | grep -v grep || echo "未发现常见的显示服务器或桌面进程。"

echo
echo "=============================================="
echo " 3. 会话定义文件"
echo "=============================================="
for dir in /usr/share/xsessions /usr/share/wayland-sessions; do
    echo "[$dir]"
    if [ -d "$dir" ]; then
        find "$dir" -maxdepth 1 -type f -name '*.desktop' -printf '%f\n' 2>/dev/null || true
    else
        echo "（目录不存在）"
    fi
done

echo
echo "=============================================="
echo " 4. 可用的目录选择器"
echo "=============================================="
for cmd in zenity kdialog yad qarma; do
    path=$(command -v "$cmd" 2>/dev/null || true)
    if [ -n "$path" ]; then
        echo "OK      $cmd -> $path"
    else
        echo "MISSING $cmd"
    fi
done
if python3 - <<'PY' >/dev/null 2>&1
import tkinter
PY
then
    echo "OK      Python tkinter（可作为备用选择器）"
else
    echo "MISSING Python tkinter（python3-tk 未安装）"
fi

echo
echo "=============================================="
echo " 5. systemd 用户服务环境"
echo "=============================================="
if command -v systemctl >/dev/null 2>&1; then
    echo "[systemctl --user show-environment]"
    systemctl --user show-environment 2>/dev/null \
        | grep -E '^(XDG_CURRENT_DESKTOP|XDG_SESSION_TYPE|DESKTOP_SESSION|DISPLAY|WAYLAND_DISPLAY|XAUTHORITY|DBUS_SESSION_BUS_ADDRESS|XDG_RUNTIME_DIR)=' \
        || echo "（未取到相关环境变量）"

    pid=$(systemctl --user show doc-spirit -p MainPID --value 2>/dev/null || true)
    if [ -n "${pid:-}" ] && [ "$pid" != "0" ] && [ -r "/proc/$pid/environ" ]; then
        echo
        echo "[doc-spirit MainPID=$pid 的实际环境]"
        tr '\0' '\n' <"/proc/$pid/environ" \
            | grep -E '^(XDG_CURRENT_DESKTOP|XDG_SESSION_TYPE|DESKTOP_SESSION|DISPLAY|WAYLAND_DISPLAY|XAUTHORITY|DBUS_SESSION_BUS_ADDRESS|XDG_RUNTIME_DIR)=' \
            || echo "（服务进程没有 DISPLAY / WAYLAND_DISPLAY 等图形环境变量）"
    else
        echo
        echo "未找到正在运行的 doc-spirit 用户服务（或无法读取 /proc/$pid/environ）。"
    fi
else
    echo "systemctl 不可用。"
fi

echo
echo "=============================================="
echo " 6. 桌面相关软件包"
echo "=============================================="
if command -v dpkg >/dev/null 2>&1; then
    dpkg -l 2>/dev/null \
        | grep -E 'zenity|kdialog|python3-tk|ukui|kylin|peony|xdg-desktop-portal' \
        | awk '{print $2, $3}' | head -60 || true
else
    echo "dpkg 不可用，跳过。"
fi

if [ "${1:-}" = "--test" ]; then
    echo
    echo "=============================================="
    echo " 7. 实际打开目录选择器"
    echo "=============================================="
    for cmd in zenity kdialog yad qarma; do
        if command -v "$cmd" >/dev/null 2>&1; then
            echo "尝试 $cmd ..."
            case "$cmd" in
                zenity) "$cmd" --file-selection --directory --title="Doc Spirit 选择器测试" ;;
                kdialog) "$cmd" --title "Doc Spirit 选择器测试" --getexistingdirectory "$HOME" ;;
                yad) "$cmd" --file --directory --title="Doc Spirit 选择器测试" ;;
                qarma) "$cmd" --file-selection --directory --title="Doc Spirit 选择器测试" ;;
            esac
            code=$?
            if [ "$code" -eq 0 ] || [ "$code" -eq 1 ]; then
                echo "$cmd 返回码：$code（0=已选择，1=取消/关闭）"
                exit 0
            fi
            echo "$cmd 返回码：$code（可能是无法连接桌面）"
        fi
    done

    if python3 - <<'PY'
import tkinter as tk
from tkinter import filedialog
root = tk.Tk()
root.withdraw()
print(filedialog.askdirectory(title="Doc Spirit 选择器测试") or "")
root.destroy()
PY
    then
        echo "tkinter 选择器返回正常。"
        exit 0
    fi
    echo "没有可用的系统目录选择器。请检查 DISPLAY / WAYLAND_DISPLAY / XAUTHORITY，或安装 zenity / kdialog。"
fi
