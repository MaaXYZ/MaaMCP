#!/usr/bin/env bash
# 离线编译。首次使用先运行 bash setup.sh，已有完整依赖可指定两个目录。
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
root=${MODEL_ROOT:-"$here/.model"}
headers=${HEADERS_DIR:-"$root/headers"}
bash "$here/setup.sh" --check

# 从 bridge.so 所在目录定位动态库，允许将默认安装目录整体移动。
libdir=$(realpath -e -- "$root/llama")
relative=$(realpath --relative-to="$here" -- "$libdir")
out=$(mktemp -- "$here/.bridge.XXXXXX")
trap 'rm -f -- "$out"' EXIT
"${CXX:-g++}" -std=c++17 -Wall -O2 -shared -fPIC -I "$headers" "$here/bridge.cpp" \
    -L "$libdir" -Wl,-z,defs "-Wl,-rpath,\$ORIGIN/$relative" \
    -lmtmd -lllama -lggml -lggml-base -o "$out"
mv -f -- "$out" "$here/bridge.so"
echo "Built $here/bridge.so"
