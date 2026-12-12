"""Bounded real GLX probes for the selected X server.

Without --presentation this proves offscreen clear/readback. With it, a real
override-redirect window is mapped, swapped, and read back from the X server;
that catches drivers whose pbuffer path works but whose on-screen swapchain
does not (the Android Zink/KGSL black-screen case).
"""
import argparse
import ctypes as c
import sys
import time


class XSetWindowAttributes(c.Structure):
    _fields_ = [
        ("background_pixmap", c.c_void_p), ("background_pixel", c.c_ulong),
        ("border_pixmap", c.c_void_p), ("border_pixel", c.c_ulong),
        ("bit_gravity", c.c_int), ("win_gravity", c.c_int),
        ("backing_store", c.c_int), ("backing_planes", c.c_ulong),
        ("backing_pixel", c.c_ulong), ("save_under", c.c_int),
        ("event_mask", c.c_long), ("do_not_propagate_mask", c.c_long),
        ("override_redirect", c.c_int), ("colormap", c.c_ulong),
        ("cursor", c.c_void_p),
    ]


class XVisualInfo(c.Structure):
    _fields_ = [
        ("visual", c.c_void_p), ("visualid", c.c_ulong), ("screen", c.c_int),
        ("depth", c.c_int), ("klass", c.c_int), ("red_mask", c.c_ulong),
        ("green_mask", c.c_ulong), ("blue_mask", c.c_ulong),
        ("colormap_size", c.c_int), ("bits_per_rgb", c.c_int),
    ]


def fn(lib, name, result, *args):
    value = getattr(lib, name)
    value.restype = result
    value.argtypes = list(args)
    return value


def load():
    x = c.CDLL("libX11.so.6")
    gl = c.CDLL("libGL.so.1")
    p, i, u, l = c.c_void_p, c.c_int, c.c_ulong, c.c_long
    return x, gl, {
        "open": fn(x, "XOpenDisplay", p, c.c_char_p),
        "screen": fn(x, "XDefaultScreen", i, p),
        "root": fn(x, "XRootWindow", u, p, i),
        "cmap": fn(x, "XCreateColormap", u, p, u, p, i),
        "win": fn(x, "XCreateWindow", u, p, u, i, i, i, i, i, i, i,
                  p, u, c.POINTER(XSetWindowAttributes)),
        "map": fn(x, "XMapWindow", i, p, u),
        "name": fn(x, "XStoreName", i, p, u, c.c_char_p),
        "sync": fn(x, "XSync", i, p, i),
        "destroy": fn(x, "XDestroyWindow", i, p, u),
        "free": fn(x, "XFree", i, p),
        "image": fn(x, "XGetImage", p, p, u, i, i, i, i, u, i),
        "image_free": fn(x, "XDestroyImage", i, p),
        "pixel": fn(x, "XGetPixel", u, p, i, i),
        "visual": fn(gl, "glXChooseVisual", p, p, i, c.POINTER(i)),
        "context": fn(gl, "glXCreateContext", p, p, p, p, i),
        "current": fn(gl, "glXMakeCurrent", i, p, u, p),
        "swap": fn(gl, "glXSwapBuffers", None, p, u),
        "destroy_context": fn(gl, "glXDestroyContext", None, p, p),
        "string": fn(gl, "glGetString", c.c_char_p, c.c_uint),
        "viewport": fn(gl, "glViewport", None, i, i, i, i),
        "clear_color": fn(gl, "glClearColor", None, c.c_float, c.c_float,
                          c.c_float, c.c_float),
        "clear": fn(gl, "glClear", None, c.c_uint),
        "finish": fn(gl, "glFinish", None),
        "error": fn(gl, "glGetError", c.c_uint),
    }


def offscreen(api):
    x, gl, f = api
    display = f["open"](None)
    if not display:
        raise RuntimeError("X11 display unavailable")
    attrs = (c.c_int * 9)(0x8010, 4, 0x8011, 1, 8, 8, 9, 8, 0)
    count = c.c_int()
    configs = fn(gl, "glXChooseFBConfig", c.POINTER(c.c_void_p), c.c_void_p,
                 c.c_int, c.POINTER(c.c_int), c.POINTER(c.c_int))(
                     display, f["screen"](display), attrs, c.byref(count))
    if not configs or count.value < 1:
        raise RuntimeError("No GLX pbuffer configuration")
    context = fn(gl, "glXCreateNewContext", c.c_void_p, c.c_void_p,
                 c.c_void_p, c.c_int, c.c_void_p, c.c_int)(
                     display, configs[0], 0x8014, None, 1)
    if not context:
        raise RuntimeError("No software GLX context")
    sizes = (c.c_int * 5)(0x8041, 16, 0x8040, 16, 0)
    buffer = fn(gl, "glXCreatePbuffer", c.c_ulong, c.c_void_p, c.c_void_p,
                c.POINTER(c.c_int))(display, configs[0], sizes)
    if not f["current"](display, buffer, buffer, context):
        raise RuntimeError("Cannot bind GLX context")
    renderer = f["string"](0x1F01)
    f["viewport"](0, 0, 16, 16)
    f["clear_color"](0, 1, 0, 1)
    f["clear"](0x4000)
    pixels = (c.c_ubyte * (16 * 16 * 4))()
    fn(gl, "glReadPixels", None, c.c_int, c.c_int, c.c_int, c.c_int,
       c.c_uint, c.c_uint, c.c_void_p)(0, 0, 16, 16, 0x1908, 0x1401, pixels)
    if f["error"]() or bytes(pixels) != bytes([0, 255, 0, 255]) * 256:
        raise RuntimeError("Offscreen GLX pixel readback failed")
    f["current"](display, 0, 0, None)
    fn(gl, "glXDestroyPbuffer", None, c.c_void_p, c.c_ulong)(display, buffer)
    f["destroy_context"](display, context)
    f["free"](configs)
    fn(x, "XCloseDisplay", c.c_int, c.c_void_p)(display)
    return renderer.decode(errors="replace") if renderer else "unavailable"


def presentation(api, width=0, height=0):
    x, gl, f = api
    display = f["open"](None)
    if not display:
        raise RuntimeError("X11 display unavailable")
    screen = f["screen"](display)
    root = f["root"](display, screen)
    attrs = (c.c_int * 7)(4, 5, 12, 24, 13, 1, 0)  # RGBA, double, depth 24
    visual = f["visual"](display, screen, attrs)
    if not visual:
        raise RuntimeError("No GLX window visual")
    info = c.cast(visual, c.POINTER(XVisualInfo)).contents
    colormap = f["cmap"](display, root, info.visual, 0)
    settings = XSetWindowAttributes()
    settings.colormap = colormap
    settings.override_redirect = 1
    if width <= 0:
        width = fn(x, "XDisplayWidth", c.c_int, c.c_void_p, c.c_int)(display, screen)
    if height <= 0:
        height = fn(x, "XDisplayHeight", c.c_int, c.c_void_p, c.c_int)(display, screen)
    if width < 16 or height < 16 or width > 8192 or height > 8192:
        raise RuntimeError("Invalid presentation probe size")
    window = f["win"](display, root, 0, 0, width, height, 0, info.depth,
                     1, info.visual, 0x2000 | 0x0200, c.byref(settings))
    f["name"](display, window, b"Codex presentation probe")
    f["map"](display, window)
    f["sync"](display, 0)
    time.sleep(0.3)
    context = f["context"](display, visual, None, 1)
    if not context:
        raise RuntimeError("No GLX window context")
    if not f["current"](display, window, context):
        raise RuntimeError("Cannot bind GLX window context")
    renderer = f["string"](0x1F01)
    f["viewport"](0, 0, width, height)
    f["clear_color"](0, 1, 0, 1)
    f["clear"](0x4000)
    f["finish"]()
    f["swap"](display, window)
    f["sync"](display, 0)
    time.sleep(0.3)
    image = f["image"](display, window, 0, 0, width, height, 0xFFFFFFFF, 2)
    if not image:
        raise RuntimeError("X server window readback failed")
    pixel = f["pixel"](image, 10, 10)
    f["image_free"](image)
    f["current"](display, 0, None)
    f["destroy_context"](display, context)
    f["destroy"](display, window)
    f["free"](visual)
    fn(x, "XCloseDisplay", c.c_int, c.c_void_p)(display)
    if pixel & 0x00FFFFFF != 0x0000FF00:
        raise RuntimeError("Presented window pixel is %06x, expected 00ff00"
                           % (pixel & 0x00FFFFFF))
    return renderer.decode(errors="replace") if renderer else "unavailable"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--presentation", action="store_true")
    parser.add_argument("--expect", default="llvmpipe")
    parser.add_argument("--width", type=int, default=0)
    parser.add_argument("--height", type=int, default=0)
    args = parser.parse_args()
    api = load()
    renderer = presentation(api, args.width, args.height) if args.presentation else offscreen(api)
    print("OpenGL renderer:", renderer, flush=True)
    if args.expect.lower() not in renderer.lower():
        raise RuntimeError("Renderer is not " + args.expect)
    print("PASS: " + ("window presentation" if args.presentation
                      else "offscreen") + " GLX pixel readback")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("Graphics probe unavailable:", error, file=sys.stderr)
        sys.exit(1)
