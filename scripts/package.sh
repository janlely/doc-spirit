#!/usr/bin/env bash
# 生成可拷贝到目标机的源码发布包（不包含数据、测试密文、venv、缓存）。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:-$ROOT/dist}"
STAMP="$(date +%Y%m%d-%H%M%S)"
NAME="doc-spirit-$STAMP"
ARCHIVE="$OUT/$NAME.tar.gz"

mkdir -p "$OUT"
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/doc-spirit-pkg.XXXXXX")"
trap 'rm -rf "$STAGE"' EXIT
DEST="$STAGE/$NAME"
mkdir -p "$DEST"
for item in cipher.py exporter.py mathrender.py newdoc.py preview.py search.py store.py server.py dep_check.py config.py \
    run.sh install.sh README.md tests web templates extension; do
    cp -R "$ROOT/$item" "$DEST/"
done
mkdir -p "$DEST/scripts"
cp "$ROOT/scripts/check_kylin.sh" "$ROOT/scripts/desktop-check.sh" "$ROOT/scripts/doc-spirit.service" "$DEST/scripts/"
find "$DEST" -type d -name '__pycache__' -prune -exec rm -rf {} +
find "$DEST" -type f \( -name '*.pyc' -o -name '.DS_Store' \) -delete
tar -czf "$ARCHIVE" -C "$STAGE" "$NAME"

if command -v shasum >/dev/null 2>&1; then
    (cd "$OUT" && shasum -a 256 "$NAME.tar.gz" > "$NAME.tar.gz.sha256")
else
    (cd "$OUT" && sha256sum "$NAME.tar.gz" > "$NAME.tar.gz.sha256")
fi

echo "发布包: $ARCHIVE"
echo "校验值: $OUT/$NAME.tar.gz.sha256"
echo
echo "目标机执行："
echo "  tar xzf $(basename "$ARCHIVE")"
echo "  cd $NAME && python3 dep_check.py"
echo "  ./install.sh                 # 安装到 ~/doc-spirit 并注册 systemd 用户服务"
echo "  # 或直接运行：python3 server.py"
