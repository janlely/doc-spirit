#!/usr/bin/env bash
# 在麒麟 arm64 Docker 镜像中跑完整自检与冒烟测试。
# 用法：IMAGE=macrosan/kylin:v10-sp1 ./scripts/check_kylin.sh
set -euo pipefail

IMAGE="${IMAGE:-macrosan/kylin:v10-sp1}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

echo "镜像: $IMAGE (linux/arm64)"
echo "项目: $ROOT"

echo
echo "== 1/2 依赖与环境自检 =="
docker run --rm --platform linux/arm64 -v "$ROOT":/app -w /app "$IMAGE" python3 dep_check.py

echo
echo "== 2/2 端到端冒烟测试 =="
docker run --rm --platform linux/arm64 -v "$ROOT":/app -w /app "$IMAGE" python3 tests/smoke_test.py
