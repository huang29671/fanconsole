#!/bin/bash
# fanconsole 设备侧打包脚本（必须在 aarch64 且装有 fnpack 的飞牛 fnOS 上执行）
# 用法：sudo bash scripts/package.sh [输出目录]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:-$ROOT/../out}"
FNPACK="${FNPACK:-/usr/local/bin/fnpack}"

cd "$ROOT"

if [ "$(uname -m)" != "aarch64" ]; then
  echo "[!] 当前架构 $(uname -m)，fnpack 为 arm64 二进制，请在本机设备上执行" >&2
  exit 1
fi

if [ ! -x "$FNPACK" ]; then
  echo "[!] 找不到 fnpack: $FNPACK" >&2
  exit 1
fi

echo "[1/4] 结构自检"
python3 scripts/validate_repo.py

echo "[2/4] cmd 钩子可执行位"
chmod 755 cmd/*
ls -l cmd/ | sed -n '1,12p'

VER="$(sed -n 's/^version[[:space:]]*=[[:space:]]*//p' manifest | tr -d ' \r')"
APPNAME="$(sed -n 's/^appname[[:space:]]*=[[:space:]]*//p' manifest | tr -d ' \r')"
echo "[3/4] 打包 ${APPNAME} ${VER}"
rm -f ./*.fpk
"$FNPACK" build -d .

mkdir -p "$OUT"
PKG="$(ls -1 ./*.fpk | head -n1)"
cp -f "$PKG" "$OUT/"
echo "[4/4] 产物"
ls -lh "$OUT/$(basename "$PKG")"
md5sum "$OUT/$(basename "$PKG")"
echo "完成：$OUT/$(basename "$PKG")"