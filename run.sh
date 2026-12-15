#!/usr/bin/env bash
# 在项目目录内用系统 python3 启动 Doc Spirit。
set -euo pipefail
cd "$(dirname "$0")"
exec python3 server.py "$@"
