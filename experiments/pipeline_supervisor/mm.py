"""Thin wrapper around the pinned CPU llama.cpp bridge. Each classification uses a new sequence."""

import ctypes as C
import os
import time
from pathlib import Path

import numpy as np

_here = Path(__file__).resolve().parent
lib = C.CDLL(str(_here / "bridge.so"))
B, P, I = C.c_char_p, C.c_void_p, C.c_int


def bind(f, result, *args):
    f.restype = result
    f.argtypes = list(args)


bind(lib.mm_create, P, B, B, B, I)
bind(lib.mm_close, None, P)
bind(lib.mm_error, B)
bind(lib.mm_top, I, P, P, I, P, P, I)
bind(lib.mm_commit, I, P, I)
bind(lib.mm_encode, I, P, B, P, I)


def ok(r):
    if r is None or r < 0:
        raise RuntimeError(lib.mm_error().decode())
    return r


class Model:
    def __init__(self, root=None, threads=2):
        root = Path(root or os.getenv("MODEL_ROOT", _here / ".model")).resolve()
        self.ptr = ok(
            lib.mm_create(
                os.fsencode(root / "Qwen3VL-2B-Instruct-Q4_K_M.gguf"),
                os.fsencode(root / "mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf"),
                os.fsencode(root / "llama"),
                threads,
            )
        )

    def close(self):
        if self.ptr:
            lib.mm_close(self.ptr)
            self.ptr = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def tok(self, t):
        a = (I * 128)()
        n = ok(lib.mm_encode(self.ptr, t.encode(), a, len(a)))
        return list(a[:n])

    def peek(self, *pieces):
        a = [self.tok(t) for t in pieces]
        if not all(len(v) == 1 for v in a):
            raise ValueError((pieces, a))
        n = len(a)
        ids = (I * n)(*(k[0] for k in a))
        out = (C.c_float * (n + 1))()
        buf = C.create_string_buffer(1024)
        top = ok(lib.mm_top(self.ptr, ids, n, out, buf, len(buf)))
        return {
            "scores": dict(zip(pieces, [round(x, 5) for x in out[:n]])),
            "top": buf.value.decode(errors="replace"),
            "top_id": top,
            "top_score": round(out[n], 5),
        }

    def commit(self, token):
        ok(lib.mm_commit(self.ptr, token))


bind(lib.mm_prepare, P, P, B, P, I, I, B)
bind(lib.mm_drop, None, P)
bind(lib.mm_times, None, P, P)
bind(lib.mm_insert, I, P, P)
bind(lib.mm_reset_frame, None, P)


class Prepared:
    """Encode on one worker. Hand off exclusively to the single decode owner."""

    def __init__(self, m, rgb, before="", after=""):
        self.model = m
        self.start = time.perf_counter()
        self.ptr = None
        rgb = np.ascontiguousarray(rgb, dtype=np.uint8)
        h, w, c = rgb.shape
        if c != 3:
            raise ValueError("RGB")
        self.ptr = ok(
            lib.mm_prepare(
                m.ptr, before.encode(), rgb.ctypes.data, w, h, after.encode()
            )
        )
        self.ready = time.perf_counter()
        a = (C.c_double * 4)()
        lib.mm_times(self.ptr, a)
        self.codec = list(a[:2])

    def discard(self):
        if self.ptr is not None:
            lib.mm_drop(self.ptr)
            self.ptr = None

    def insert(self):
        if not self.model.ptr or not self.ptr:
            raise RuntimeError("stale frame handle")
        try:
            ok(lib.mm_insert(self.model.ptr, self.ptr))
            a = (C.c_double * 4)()
            lib.mm_times(self.ptr, a)
            self.span = list(a)
        finally:
            self.discard()

    def __del__(self):
        if getattr(self, "ptr", None) is not None:
            self.discard()
