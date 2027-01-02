#!/usr/bin/env bash
# Linux x86_64。首次运行需要约 1.6 GB 的模型和运行库。--check 只做离线校验。
set -euo pipefail
export LC_ALL=C
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
root=${MODEL_ROOT:-"$here/.model"}
headers=${HEADERS_DIR:-"$root/headers"}
mode=${1:-setup}
if [[ "$mode" != setup && "$mode" != --check ]]; then
    echo "usage: bash setup.sh [--check]" >&2
    exit 2
fi
tmp=
cleanup() { if [[ -n "$tmp" ]]; then rm -rf -- "$tmp"; fi; }
trap cleanup EXIT

check_file() {
    local actual
    actual=$(sha256sum < "$1")
    if [[ ${actual%% *} != "$2" ]]; then
        echo "SHA-256 mismatch: $1" >&2
        return 1
    fi
}
fetch() {
    local dest=$1 url=$2 sha=$3
    if [[ ! -f "$dest" ]]; then
        if [[ "$mode" == --check ]]; then echo "missing: $dest" >&2; return 1; fi
        mkdir -p -- "$(dirname -- "$dest")"
        tmp=$(mktemp -- "$dest.part.XXXXXX")
        curl --fail --location --retry 2 -o "$tmp" "$url"
        check_file "$tmp" "$sha"
        mv -- "$tmp" "$dest"
        tmp=
    else
        check_file "$dest" "$sha"
    fi
}

# 头文件与二进制都固定为 llama.cpp b13909。
src=https://raw.githubusercontent.com/ggml-org/llama.cpp/b13909
while read -r sha path; do
    fetch "$headers/${path##*/}" "$src/$path" "$sha"
done <<'HEADERS'
d759012aa9a7ec0bc9b23a690d17bb42d56d839b2131d7ac3e65d45f764eac84 ggml/include/ggml-alloc.h
9c6ae50c00c698b4433166dc2e938863c84245a57ab2db4c99601466d8b80482 ggml/include/ggml-backend.h
316279e004cdeb8e6ef78599acb602bf79a8abdf897fed9fd1914808c1518c6e ggml/include/ggml-cpu.h
3586de1bc8a934b5c72339e2b6937b0641e8f149b512231e666f67de0736eea2 ggml/include/ggml-opt.h
08e576b8622d7b44f1c790ff0b64caa986c557e977c350a9e9df999ecd1ac159 ggml/include/ggml.h
108cb431b4e2c04e1ff1f1f21a8588a019da7d1f24ceca610d0d1ff0e24769fa ggml/include/gguf.h
5709e3079e193accfc386c84cd7b0955aab0aa24278c50ef276efc4c33172191 include/llama.h
470f495cd4e9e4202745517bcd8c659b89c780bbe387ac3893e30e73ad7415ef tools/mtmd/mtmd-helper.h
63a128f49db876604ddad2ddf74dcbba260635a0d4fe9fb45e9d65ee83014e24 tools/mtmd/mtmd.h
HEADERS

if [[ ! -d "$root/llama" && "$mode" == setup ]]; then
    archive=$root/llama-build.tar.gz
    fetch "$archive" https://github.com/ggml-org/llama.cpp/releases/download/b13909/llama-b13909-bin-ubuntu-x64.tar.gz \
        ae933cbf556e0d220ff7d7c5601c01a8eb3639bab289240753082ab6749a686f
    tmp=$(mktemp -d -- "$root/.unpack.XXXXXX")
    tar -xzf "$archive" -C "$tmp"
    mv -T -- "$tmp/llama-b13909" "$root/llama"
    rmdir -- "$tmp"
    tmp=
fi
# 已解压的库也校验，按文件名排序，含运行时加载的 CPU 后端。
libs=$(cd -- "$root/llama" && sha256sum libggml*.so* libllama.so* libmtmd.so* | sha256sum)
if [[ ${libs%% *} != 1e4d6decb6de5546f8bf4b81b3e00aad7d054fb9df9375319e501728647b7f02 ]]; then
    echo "unexpected b13909 libraries: $root/llama" >&2
    exit 1
fi

src=https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/resolve/52d6c8ffea26cc873ac5ad116f8631268d7eb503
name=Qwen3VL-2B-Instruct-Q4_K_M.gguf
fetch "$root/$name" "$src/$name" 089d75c52f4b7ffc56ba998ffc50aae89fcafc755f9e7208aacca281dca6c2ae
name=mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf
fetch "$root/$name" "$src/$name" f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82
echo "Verified llama.cpp b13909 and Qwen3-VL-2B: $root"
