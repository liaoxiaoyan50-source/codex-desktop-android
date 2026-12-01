"""Bounded X11 GLX probe.

Default: prove real llvmpipe/Zink clear and readback through an offscreen
pbuffer.  CODEX_PROBE_PRESENTATION=1 instead creates a real 64x64 GLX window,
checks its drawable, swaps and synchronizes.  The second mode is needed because
an offscreen pbuffer can pass while Chromium's real Zink swapchain fails with
VK_ERROR_INITIALIZATION_FAILED (observed as a black desktop with only the
Android overlay and pointer visible).
"""
import ctypes as c
import os
import sys
import time


class XVisualInfo(c.Structure):
    _fields_ = [
        ("visual", c.c_void_p),
        ("visualid", c.c_ulong),
        ("screen", c.c_int),
        ("depth", c.c_int),
        ("klass", c.c_int),
        ("red_mask", c.c_ulong),
        ("green_mask", c.c_ulong),
        ("blue_mask", c.c_ulong),
        ("colormap_size", c.c_int),
        ("bits_per_rgb", c.c_int),
    ]


class XSetWindowAttributes(c.Structure):
    _fields_ = [
        ("background_pixmap", c.c_ulong),
        ("background_pixel", c.c_ulong),
        ("border_pixmap", c.c_ulong),
        ("border_pixel", c.c_ulong),
        ("bit_gravity", c.c_int),
        ("win_gravity", c.c_int),
        ("backing_store", c.c_int),
        ("backing_planes", c.c_ulong),
        ("backing_pixel", c.c_ulong),
        ("save_under", c.c_int),
        ("event_mask", c.c_long),
        ("do_not_propagate_mask", c.c_long),
        ("override_redirect", c.c_int),
        ("colormap", c.c_ulong),
        ("cursor", c.c_ulong),
    ]


def function(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype = result
    fn.argtypes = list(args)
    return fn


def expected_renderer(name):
    expected = os.environ.get("CODEX_EXPECT_RENDERER", "").strip().lower()
    if not expected:
        return True
    text = name.decode(errors="replace").lower() if name else ""
    if expected == "llvmpipe":
        return "llvmpipe" in text
    if expected == "zink":
        return "zink" in text and "adreno" in text
    return expected in text


def load_libraries():
    return c.CDLL("libX11.so.6"), c.CDLL("libGL.so.1")


# Xlib's default error handler exits the process. A bounded probe needs to
# report a server refusal (for example XGetImage on some Xwayland windows) as a
# normal failure, not SIGABRT.
X_ERROR_HANDLER = c.CFUNCTYPE(c.c_int, c.c_void_p, c.c_void_p)


def install_error_handler(x):
    def handler(_display, _event):
        return 0
    callback = X_ERROR_HANDLER(handler)
    function(x, "XSetErrorHandler", c.c_void_p, X_ERROR_HANDLER)(callback)
    return callback


def check_renderer(gl):
    glGetString = function(gl, "glGetString", c.c_char_p, c.c_uint)
    renderer = glGetString(0x1F01)
    version = glGetString(0x1F02)
    text = renderer.decode(errors="replace") if renderer else "unavailable"
    print("OpenGL renderer=%s version=%s" % (
        text, version.decode(errors="replace") if version else "unavailable"), flush=True)
    if not expected_renderer(renderer):
        raise RuntimeError("renderer does not match CODEX_EXPECT_RENDERER=%s" %
                           os.environ.get("CODEX_EXPECT_RENDERER", ""))
    return renderer


def pbuffer_probe():
    x, gl = load_libraries()
    error_handler = install_error_handler(x)
    ptr, integer, ulong = c.c_void_p, c.c_int, c.c_ulong
    display = function(x, "XOpenDisplay", ptr, c.c_char_p)(None)
    if not display:
        raise RuntimeError("X11 display unavailable")
    screen = function(x, "XDefaultScreen", integer, ptr)(display)
    count = integer()
    attrs = (integer * 9)(0x8010, 4, 0x8011, 1, 8, 8, 9, 8, 0)
    configs = function(gl, "glXChooseFBConfig", c.POINTER(ptr), ptr, integer,
                       c.POINTER(integer), c.POINTER(integer))(display, screen, attrs, c.byref(count))
    if not configs or count.value < 1:
        raise RuntimeError("No GLX pbuffer configuration")
    context = function(gl, "glXCreateNewContext", ptr, ptr, ptr, integer, ptr, integer)(
        display, configs[0], 0x8014, None, 1)
    if not context:
        raise RuntimeError("No direct GLX context")
    sizes = (integer * 5)(0x8041, 16, 0x8040, 16, 0)
    buffer = function(gl, "glXCreatePbuffer", ulong, ptr, ptr, c.POINTER(integer))(
        display, configs[0], sizes)
    if not buffer or not function(gl, "glXMakeContextCurrent", integer, ptr, ulong, ulong, ptr)(
            display, buffer, buffer, context):
        raise RuntimeError("Cannot make the offscreen GLX context current")
    check_renderer(gl)
    function(gl, "glViewport", None, integer, integer, integer, integer)(0, 0, 16, 16)
    function(gl, "glClearColor", None, c.c_float, c.c_float, c.c_float, c.c_float)(0, 1, 0, 1)
    function(gl, "glClear", None, c.c_uint)(0x4000)
    pixels = (c.c_ubyte * (16 * 16 * 4))()
    function(gl, "glReadPixels", None, integer, integer, integer, integer, c.c_uint, c.c_uint, ptr)(
        0, 0, 16, 16, 0x1908, 0x1401, pixels)
    if function(gl, "glGetError", c.c_uint)() or bytes(pixels) != bytes([0, 255, 0, 255]) * 256:
        raise RuntimeError("Software OpenGL pixel readback failed")
    function(gl, "glXMakeContextCurrent", integer, ptr, ulong, ulong, ptr)(display, 0, 0, None)
    function(gl, "glXDestroyPbuffer", None, ptr, ulong)(display, buffer)
    function(gl, "glXDestroyContext", None, ptr, ptr)(display, context)
    function(x, "XFree", integer, ptr)(configs)
    function(x, "XCloseDisplay", integer, ptr)(display)
    print("PASS: offscreen GLX pixel readback", flush=True)


def presentation_probe():
    x, gl = load_libraries()
    error_handler = install_error_handler(x)
    ptr, integer, ulong, uint = c.c_void_p, c.c_int, c.c_ulong, c.c_uint
    XOpenDisplay = function(x, "XOpenDisplay", ptr, c.c_char_p)
    XDefaultScreen = function(x, "XDefaultScreen", integer, ptr)
    XRootWindow = function(x, "XRootWindow", ulong, ptr, integer)
    XCreateColormap = function(x, "XCreateColormap", ulong, ptr, ulong, ptr, integer)
    XCreateWindow = function(x, "XCreateWindow", ulong, ptr, ulong, integer, integer,
                             uint, uint, uint, integer, uint, ptr, ulong,
                             c.POINTER(XSetWindowAttributes))
    XStoreName = function(x, "XStoreName", integer, ptr, ulong, c.c_char_p)
    XMapRaised = function(x, "XMapRaised", integer, ptr, ulong)
    XSync = function(x, "XSync", integer, ptr, integer)
    XDestroyWindow = function(x, "XDestroyWindow", integer, ptr, ulong)
    XFreeColormap = function(x, "XFreeColormap", integer, ptr, ulong)
    XFree = function(x, "XFree", integer, ptr)
    XCloseDisplay = function(x, "XCloseDisplay", integer, ptr)

    glXChooseFBConfig = function(gl, "glXChooseFBConfig", c.POINTER(ptr), ptr, integer,
                                 c.POINTER(integer), c.POINTER(integer))
    glXGetVisualFromFBConfig = function(gl, "glXGetVisualFromFBConfig", c.POINTER(XVisualInfo), ptr, ptr)
    glXCreateWindow = function(gl, "glXCreateWindow", ulong, ptr, ptr, ulong, ptr)
    glXCreateNewContext = function(gl, "glXCreateNewContext", ptr, ptr, ptr, integer, ptr, integer)
    glXMakeContextCurrent = function(gl, "glXMakeContextCurrent", integer, ptr, ulong, ulong, ptr)
    glXSwapBuffers = function(gl, "glXSwapBuffers", None, ptr, ulong)
    glXDestroyContext = function(gl, "glXDestroyContext", None, ptr, ptr)
    glXDestroyWindow = function(gl, "glXDestroyWindow", None, ptr, ulong)
    glViewport = function(gl, "glViewport", None, integer, integer, integer, integer)
    glClearColor = function(gl, "glClearColor", None, c.c_float, c.c_float, c.c_float, c.c_float)
    glClear = function(gl, "glClear", None, uint)
    glFinish = function(gl, "glFinish", None)
    glGetError = function(gl, "glGetError", uint)

    display = XOpenDisplay(None)
    if not display:
        raise RuntimeError("X11 display unavailable")
    screen = XDefaultScreen(display)
    root = XRootWindow(display, screen)
    count = integer(0)
    attrs = (integer * 19)(
        0x8010, 1,          # GLX_X_RENDERABLE
        0x8011, 1,          # GLX_DRAWABLE_TYPE = GLX_WINDOW_BIT
        0x8012, 0x0001,     # GLX_RENDER_TYPE = GLX_RGBA_BIT
        0x0005, 1,          # GLX_DOUBLEBUFFER
        0x0008, 8,          # red
        0x0009, 8,          # green
        0x000A, 8,          # blue
        0x000B, 8,          # alpha
        0)
    configs = glXChooseFBConfig(display, screen, attrs, c.byref(count))
    if not configs or count.value < 1:
        raise RuntimeError("No GLX window configuration")
    visual_info = glXGetVisualFromFBConfig(display, configs[0])
    if not visual_info:
        raise RuntimeError("No X visual for GLX window configuration")
    visual = visual_info.contents
    colormap = XCreateColormap(display, root, visual.visual, 0)
    settings = XSetWindowAttributes()
    settings.colormap = colormap
    settings.override_redirect = 1
    window = XCreateWindow(display, root, 0, 0, 64, 64, 0, visual.depth, 1,
                           visual.visual, 0x2000 | 0x0002, c.byref(settings))
    if not window:
        raise RuntimeError("XCreateWindow failed")
    XStoreName(display, window, b"Codex GLX presentation probe")
    drawable = glXCreateWindow(display, configs[0], window, None)
    context = glXCreateNewContext(display, configs[0], 0x8014, None, 1)
    if not drawable or not context:
        raise RuntimeError("GLX window/context creation failed")
    XMapRaised(display, window)
    XSync(display, 0)
    time.sleep(0.05)
    if not glXMakeContextCurrent(display, drawable, drawable, context):
        raise RuntimeError("Cannot make the GLX window current")
    check_renderer(gl)
    glViewport(0, 0, 64, 64)
    glClearColor(0, 1, 0, 1)
    glClear(0x4000)
    glFinish()
    # Verify the actual GLX window drawable (not a pbuffer) before the swap.
    glReadBuffer = function(gl, "glReadBuffer", None, uint)
    glReadPixels = function(gl, "glReadPixels", None, integer, integer, integer, integer,
                            uint, uint, ptr)
    glReadBuffer(0x0405)  # GL_BACK
    pixels = (c.c_ubyte * (64 * 64 * 4))()
    glReadPixels(0, 0, 64, 64, 0x1908, 0x1401, pixels)
    if glGetError() != 0:
        raise RuntimeError("GLX window readback failed")
    if bytes(pixels) != bytes([0, 255, 0, 255]) * (64 * 64):
        raise RuntimeError("GLX window readback mismatch; first pixels=" +
                           repr(list(bytes(pixels)[:8])))
    # This is the operation that fails on the affected device: Zink creates
    # its Vulkan swapchain here and logs VK_ERROR_INITIALIZATION_FAILED.
    glXSwapBuffers(display, drawable)
    glFinish()
    XSync(display, 0)
    if glGetError() != 0:
        raise RuntimeError("GLX swap failed")
    print("PASS: GLX window drawable readback and swap verified", flush=True)
    glXMakeContextCurrent(display, 0, 0, None)
    glXDestroyContext(display, context)
    glXDestroyWindow(display, drawable)
    XDestroyWindow(display, window)
    XFreeColormap(display, colormap)
    XFree(visual_info)
    XFree(configs)
    XCloseDisplay(display)


def main():
    if os.environ.get("CODEX_PROBE_PRESENTATION") == "1":
        presentation_probe()
    else:
        pbuffer_probe()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("Graphics probe failed: %s" % error, file=sys.stderr)
        sys.exit(1)
