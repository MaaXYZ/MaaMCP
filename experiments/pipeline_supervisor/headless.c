// Private 640x320 wlroots output for the Qt fixture and MaaFramework.
// No listening sockets, desktop capture, physical input devices or GPU access.
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <wayland-server-core.h>
#include <wlr/backend/headless.h>
#include <wlr/render/allocator.h>
#include <wlr/render/pixman.h>
#include <wlr/types/wlr_compositor.h>
#include <wlr/types/wlr_data_device.h>
#include <wlr/types/wlr_scene.h>
#include <wlr/types/wlr_screencopy_v1.h>
#include <wlr/types/wlr_seat.h>
#include <wlr/types/wlr_subcompositor.h>
#include <wlr/types/wlr_virtual_keyboard_v1.h>
#include <wlr/types/wlr_virtual_pointer_v1.h>
#include <wlr/types/wlr_xdg_shell.h>

enum { WIDTH = 640, HEIGHT = 320 };
static struct wlr_scene *scene;
static struct wlr_scene_output *view;
static struct wlr_xdg_toplevel *window;
static struct wlr_seat *seat;
static struct wl_client *app, *controller;

// Each listener is installed once. The experiment has exactly one top-level
// and one virtual pointer for its lifetime.
#define LISTEN(signal, callback)                                                                   \
    do {                                                                                           \
        static struct wl_listener listener = {.notify = callback};                                 \
        wl_signal_add(&(signal), &listener);                                                       \
    } while (0)

static void frame(struct wl_listener *listener, void *data) {
    struct timespec now;
    if (!wlr_scene_output_commit(view, NULL)) {
        fprintf(stderr, "headless: output commit failed\n");
        exit(1);
    }
    clock_gettime(CLOCK_MONOTONIC, &now);
    wlr_scene_output_send_frame_done(view, &now);
}

static void configure(struct wl_listener *listener, void *data) {
    if (window && window->base->initial_commit) {
        wlr_xdg_toplevel_set_size(window, WIDTH, HEIGHT);
        wlr_xdg_toplevel_set_fullscreen(window, true);
        wlr_xdg_toplevel_set_activated(window, true);
    }
}

static void reply_request(struct wl_listener *listener, void *data) {
    if (window && window->base->initialized)
        wlr_xdg_surface_schedule_configure(window->base);
}

static void gone(struct wl_listener *listener, void *data) { window = NULL; }

static void new_window(struct wl_listener *listener, void *data) {
    static bool assigned;
    struct wlr_xdg_toplevel *top = data;
    if (assigned || wl_resource_get_client(top->resource) != app) {
        wlr_xdg_toplevel_send_close(top);
        return;
    }
    assigned = true;
    window = top;
    wlr_scene_xdg_surface_create(&scene->tree, top->base);
    LISTEN(top->base->surface->events.commit, configure);
    LISTEN(top->events.request_maximize, reply_request);
    LISTEN(top->events.request_fullscreen, reply_request);
    LISTEN(top->events.destroy, gone);
}

static void motion(struct wl_listener *listener, void *data) {
    struct wlr_pointer_motion_absolute_event *point = data;
    if (!window || !window->base->surface->mapped)
        return;
    double x = point->x * WIDTH, y = point->y * HEIGHT;
    if (x < 0 || x >= WIDTH || y < 0 || y >= HEIGHT) {
        wlr_seat_pointer_notify_clear_focus(seat);
        return;
    }
    wlr_seat_pointer_notify_enter(seat, window->base->surface, x, y);
    wlr_seat_pointer_notify_motion(seat, point->time_msec, x, y);
    wlr_seat_pointer_notify_frame(seat);
}

static void button(struct wl_listener *listener, void *data) {
    struct wlr_pointer_button_event *ev = data;
    if (!window || !window->base->surface->mapped)
        return;
    wlr_seat_pointer_notify_button(seat, ev->time_msec, ev->button, ev->state);
    wlr_seat_pointer_notify_frame(seat);
}

static void new_pointer(struct wl_listener *listener, void *data) {
    static bool assigned;
    struct wlr_virtual_pointer_v1_new_pointer_event *ev = data;
    if (assigned || wl_resource_get_client(ev->new_pointer->resource) != controller)
        return;
    assigned = true;
    LISTEN(ev->new_pointer->pointer.events.motion_absolute, motion);
    LISTEN(ev->new_pointer->pointer.events.button, button);
}

#define REQUIRE(test)                                                                              \
    do {                                                                                           \
        if (!(test)) {                                                                             \
            fprintf(stderr, "headless: %s failed\n", #test);                                       \
            return 1;                                                                              \
        }                                                                                          \
    } while (0)

int main(int argc, char **argv) {
    if (argc != 3)
        return 2;
    struct wl_display *display = wl_display_create();
    REQUIRE(display);
    struct wlr_backend *backend = wlr_headless_backend_create(wl_display_get_event_loop(display));
    struct wlr_renderer *renderer = wlr_pixman_renderer_create();
    REQUIRE(backend && renderer && wlr_renderer_init_wl_display(renderer, display));
    struct wlr_allocator *allocator = wlr_allocator_autocreate(backend, renderer);
    REQUIRE(allocator && wlr_compositor_create(display, 5, renderer));
    REQUIRE(wlr_subcompositor_create(display));
    REQUIRE(wlr_data_device_manager_create(display));
    seat = wlr_seat_create(display, "seat0");
    REQUIRE(seat);
    wlr_seat_set_capabilities(seat, WL_SEAT_CAPABILITY_POINTER);
    struct wlr_xdg_shell *shell = wlr_xdg_shell_create(display, 3);
    struct wlr_virtual_pointer_manager_v1 *pointers =
        wlr_virtual_pointer_manager_v1_create(display);
    REQUIRE(shell && pointers && wlr_virtual_keyboard_manager_v1_create(display));
    REQUIRE(wlr_screencopy_manager_v1_create(display));
    LISTEN(shell->events.new_toplevel, new_window);
    LISTEN(pointers->events.new_virtual_pointer, new_pointer);

    struct wlr_output *output = wlr_headless_add_output(backend, WIDTH, HEIGHT);
    REQUIRE(output && wlr_output_init_render(output, allocator, renderer));
    REQUIRE(wlr_backend_start(backend));
    struct wlr_output_state state;
    wlr_output_state_init(&state);
    wlr_output_state_set_enabled(&state, true);
    REQUIRE(wlr_output_commit_state(output, &state));
    wlr_output_state_finish(&state);
    wlr_output_create_global(output, display);
    scene = wlr_scene_create();
    REQUIRE(scene);
    view = wlr_scene_output_create(scene, output);
    REQUIRE(view);
    LISTEN(output->events.frame, frame);
    app = wl_client_create(display, atoi(argv[1]));
    controller = wl_client_create(display, atoi(argv[2]));
    REQUIRE(app && controller);
    wl_display_run(display);
    return 0;
}
