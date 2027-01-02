// Single-owner llama.cpp b13909 bridge. RGB buffers are not retained.
#include "mtmd-helper.h"
#include <algorithm>
#include <time.h>
static double stamp() {
    timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}
#include <cstring>
#include <memory>
#include <stdexcept>
#include <string>

struct Session {
    llama_model *model = nullptr;
    llama_context *ctx = nullptr;
    mtmd_context *vision = nullptr;
    llama_batch_ext *batch = nullptr;
    llama_pos past = 0;

    int used = 0;
    ~Session() {
        if (batch)
            llama_batch_ext_free(batch);
        if (vision)
            mtmd_free(vision);
        if (ctx)
            llama_free(ctx);
        if (model)
            llama_model_free(model);
    }
};
static thread_local std::string why;
static void check(bool ok, const char *what) {
    if (!ok)
        throw std::runtime_error(what);
}
#define FAIL_RET(x)                                                                                \
    catch (const std::exception &e) {                                                              \
        why = e.what();                                                                            \
        return x;                                                                                  \
    }
static constexpr int BS = 512;
extern "C" {
const char *mm_error() { return why.c_str(); }
Session *mm_create(const char *path, const char *projector, const char *libdir, int threads) try {
    static bool loaded = false;
    if (!loaded) {
        ggml_backend_load_all_from_path(libdir);
        llama_backend_init();
        loaded = true;
    }
    auto s = std::make_unique<Session>();
    auto mp = llama_model_default_params();
    mp.n_gpu_layers = 0;
    s->model = llama_model_load_from_file(path, mp);
    check(s->model, "model load");
    auto cp = llama_context_default_params();
    cp.n_ctx = 4096;
    cp.n_batch = BS;
    cp.n_ubatch = BS;
    cp.n_seq_max = 1;
    cp.n_threads = cp.n_threads_batch = threads;
    s->ctx = llama_init_from_model(s->model, cp);
    check(s->ctx, "context");
    s->batch = llama_batch_ext_init(s->ctx);
    check(s->batch, "batch");
    auto vp = mtmd_context_params_default();
    vp.use_gpu = false;
    vp.n_threads = threads;
    vp.warmup = false;
    s->vision = mtmd_init_from_file(projector, s->model, vp);
    check(s->vision && mtmd_support_vision(s->vision), "vision init");
    return s.release();
}
FAIL_RET(nullptr)
void mm_close(Session *s) { delete s; }
int mm_encode(Session *s, const char *v, int *out, int cap) {
    return llama_tokenize(llama_model_get_vocab(s->model), v, strlen(v), out, cap, false, false);
}
int mm_top(Session *s, const int *ids, int n, float *out, char *piece, int size) try {
    const auto *v = llama_model_get_vocab(s->model);
    const int count = llama_vocab_n_tokens(v);
    const float *l = llama_get_logits_ith(s->ctx, -1);
    check(l, "logits");
    for (int i = 0; i < n; i++) {
        check(ids[i] >= 0 && ids[i] < count, "invalid token");
        out[i] = l[ids[i]];
    }
    int best = std::max_element(l, l + count) - l;
    int k = llama_token_to_piece(v, best, piece, size - 1, 0, true);
    check(k >= 0, "token piece");
    piece[k] = '\0';
    out[n] = l[best];
    return best;
}
FAIL_RET(-1)
int mm_commit(Session *s, int id) try {
    check(s->used + 1 < (int)llama_n_ctx(s->ctx), "context full");
    auto b = s->batch;
    llama_batch_ext_clear(b);
    int i = llama_batch_ext_add_token(b, 0, id);
    check(i >= 0, "add token");
    check(llama_batch_ext_set_pos(b, i, &s->past), "set position");
    check(llama_batch_ext_set_output_logits(b, i, true), "logits flag");
    check(!llama_process(s->ctx, LLAMA_PROCESS_TYPE_DECODE, b), "decode");
    llama_synchronize(s->ctx);
    ++s->past;
    return ++s->used;
}
FAIL_RET(-1)
}

// Own the tokenized chunks and the encoded batch together. Destruction order
// matters: the batch borrows the image chunk. Each frame has its own buffer.
struct Frame {
    mtmd_context *owner;
    std::unique_ptr<mtmd_input_chunks, decltype(&mtmd_input_chunks_free)> chunks{
        mtmd_input_chunks_init(), mtmd_input_chunks_free};
    std::unique_ptr<mtmd_batch, decltype(&mtmd_batch_free)> batch{nullptr, mtmd_batch_free};
    double span[4] = {};
    int vi = 0;
    bool spent = false;
};
extern "C" {
// Encoder thread never touches the language context, its position, or its batch.
Frame *mm_prepare(Session *s, const char *before, const unsigned char *rgb, int w, int h,
                  const char *after) try {
    check(rgb && w > 0 && h > 0, "empty frame");
    auto f = std::make_unique<Frame>();
    f->owner = s->vision;
    std::unique_ptr<mtmd_bitmap, decltype(&mtmd_bitmap_free)> img(mtmd_bitmap_init(w, h, rgb),
                                                                  mtmd_bitmap_free);
    check(img && f->chunks, "frame allocation");
    const mtmd_bitmap *ptr = img.get();
    std::string text = std::string(before) + mtmd_default_marker() + after;
    mtmd_input_text in{text.c_str(), text.size(), false, true};
    auto c = f->chunks.get();
    check(!mtmd_tokenize(f->owner, c, &in, &ptr, 1), "vision tokenize");
    f->batch.reset(mtmd_batch_init(f->owner));
    check(f->batch != nullptr, "vision batch");
    for (size_t i = 0; i < mtmd_input_chunks_size(c); i++) {
        const auto *chunk = mtmd_input_chunks_get(c, i);
        if (mtmd_input_chunk_get_type(chunk) == MTMD_INPUT_CHUNK_TYPE_TEXT)
            continue;
        check(!f->vi && mtmd_input_chunk_get_tokens_image(chunk), "expect one image");
        f->vi = mtmd_input_chunk_get_n_tokens(chunk);
        check(!mtmd_batch_add_chunk(f->batch.get(), chunk), "vision add");
        f->span[0] = stamp();
        check(!mtmd_batch_encode(f->batch.get()), "vision encode");
        f->span[1] = stamp(); // b13909 CPU encode is synchronous
    }
    check(f->vi > 0, "missing image");
    return f.release();
}
FAIL_RET(nullptr)
void mm_times(Frame *f, double *out) { std::copy(f->span, f->span + 4, out); }
void mm_drop(Frame *f) { delete f; }
// Only the decode owner can call this. Late-bind M-RoPE positions to the
// current sequence after any overlapping tokens have been committed.
int mm_insert(Session *s, Frame *f) try {
    check(f && !f->spent && f->owner == s->vision, "wrong frame owner or reused frame");
    f->spent = true;
    auto c = f->chunks.get();
    const int n = mtmd_helper_get_n_tokens(c);
    check(s->used + n < (int)llama_n_ctx(s->ctx), "context full");
    const int span = mtmd_helper_get_n_pos(c);
    llama_pos next = s->past;
    const size_t count = mtmd_input_chunks_size(c);
    for (size_t i = 0; i < count; i++) {
        const auto *chunk = mtmd_input_chunks_get(c, i);
        int r;
        if (mtmd_input_chunk_get_type(chunk) == MTMD_INPUT_CHUNK_TYPE_TEXT) {
            r = mtmd_helper_eval_chunk_single(f->owner, s->ctx, chunk, next, 0, BS, i + 1 == count,
                                              &next);
        } else {
            llama_synchronize(s->ctx);
            f->span[2] = stamp();
            r = mtmd_helper_decode_batch_chunk(f->owner, s->ctx, chunk, f->batch.get(), next, 0, BS,
                                               &next, nullptr, nullptr);
            llama_synchronize(s->ctx);
            f->span[3] = stamp();
        }
        check(!r, "insert failed; abandon context");
    }
    llama_synchronize(s->ctx);
    check(next == s->past + span, "position mismatch");
    s->past = next;
    s->used += n;
    return n;
}
FAIL_RET(-1)
void mm_reset_frame(Session *s) {
    llama_synchronize(s->ctx);
    llama_memory_clear(llama_get_memory(s->ctx), false);
    s->past = s->used = 0;
}
}
