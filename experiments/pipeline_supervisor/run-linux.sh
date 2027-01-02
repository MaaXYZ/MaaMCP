#!/usr/bin/env bash
# 只传递一对 Qt 和一对 MaaFramework 匿名连接。不会连接用户桌面。
set -euo pipefail
if (($# == 0)); then echo "Usage: $0 python main.py [args...]" >&2; exit 2; fi
base=$(cd -- "$(dirname -- "$0")" && pwd)
umask 077
runtime=$(mktemp -d /tmp/maalab.XXXXXXXX)
trap 'rm -rf -- "$runtime"' EXIT
export XDG_RUNTIME_DIR="$runtime"
unset WAYLAND_DISPLAY WAYLAND_SOCKET DISPLAY SWAYSOCK I3SOCK MAALAB_SOCKET MAALAB_FDS
export QT_QPA_PLATFORM=wayland QT_WAYLAND_DISABLE_WINDOWDECORATION=1 QT_SCALE_FACTOR=1
export QT_AUTO_SCREEN_SCALE_FACTOR=0
unset QT_SCREEN_SCALE_FACTORS QT_DEVICE_PIXEL_RATIO

if [[ -n "${MAALAB_PREFIX:-}" ]]; then
    # 可选的本地 Debian 13 amd64 依赖目录，适用于未安装系统开发包的机器。
    p=$MAALAB_PREFIX
    lib=$p/lib/x86_64-linux-gnu
    export LD_LIBRARY_PATH="$lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    "$p/bin/wayland-scanner" server-header "$p/share/wayland-protocols/stable/xdg-shell/xdg-shell.xml" "$runtime/xdg-shell-protocol.h"
    flags=(-I"$p/include" -I"$p/include/wlroots-0.18" -I"$p/include/pixman-1" -I"$p/include/libdrm" -L"$lib" -Wl,-rpath-link,"$lib" -lwlroots-0.18 -l:libwayland-server.so.0)
else
    pkg-config --exists --print-errors wayland-protocols wlroots-0.18 wayland-server
    wayland-scanner server-header "$(pkg-config --variable=pkgdatadir wayland-protocols)/stable/xdg-shell/xdg-shell.xml" "$runtime/xdg-shell-protocol.h"
    read -ra flags <<<"$(pkg-config --cflags --libs wlroots-0.18 wayland-server)"
fi
cc -O2 -std=gnu11 -DWLR_USE_UNSTABLE -I"$runtime" "$base/headless.c" "${flags[@]}" -o "$runtime/headless"
# exec 使包装进程直接收到终止信号。保留标准输入供被测命令使用。
exec python3 -c '
import os, shutil, signal, socket, subprocess, sys

def stop(signum, _frame):
    raise SystemExit(128 + signum)

signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGHUP, stop)
server = child = None
try:
    qt, display_qt = socket.socketpair()
    maa, display_maa = socket.socketpair()
    ports = (display_qt.fileno(), display_maa.fileno())
    server = subprocess.Popen([sys.argv[1], *map(str, ports)], pass_fds=ports)
    display_qt.close()
    display_maa.close()
    env = dict(os.environ, WAYLAND_SOCKET=str(qt.fileno()), MAALAB_FDS=str(maa.fileno()))
    child = subprocess.Popen(sys.argv[2:], env=env, pass_fds=(qt.fileno(), maa.fileno()))
    qt.close()
    maa.close()
    code = child.wait()
    sys.exit(code if code >= 0 else 128 - code)
finally:
    for proc in (child, server):
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    shutil.rmtree(os.environ["XDG_RUNTIME_DIR"])
' "$runtime/headless" "$@"
