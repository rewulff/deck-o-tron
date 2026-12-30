"""A transparent window over the running game in Gaming Mode, drawn with cairo. Standard library plus libX11 and libcairo,
which SteamOS ships.

gamescope puts every window on its first X display that carries GAMESCOPE_EXTERNAL_OVERLAY above the game, beside its own
performance display, and gives it neither focus nor input (checked in gamescope 3.17.2, steamcompmgr.cpp).
While hidden the window is unmapped, so gamescope has nothing to compose.
"""
import ctypes as c
import ctypes.util
import time

_LONG, _VOID, _INT, _DOUBLE = c.c_ulong, c.c_void_p, c.c_int, c.c_double


class _VisualInfo(c.Structure):
    _fields_ = [("visual", _VOID), ("visualid", _LONG), ("screen", _INT), ("depth", _INT), ("klass", _INT), ("red", _LONG),
                ("green", _LONG), ("blue", _LONG), ("colormap_size", _INT), ("bits", _INT)]


class _Attributes(c.Structure):
    _fields_ = [("background_pixmap", _LONG), ("background_pixel", _LONG), ("border_pixmap", _LONG), ("border_pixel", _LONG),
                ("bit_gravity", _INT), ("win_gravity", _INT), ("backing_store", _INT), ("backing_planes", _LONG),
                ("backing_pixel", _LONG), ("save_under", _INT), ("event_mask", c.c_long), ("do_not_propagate", c.c_long),
                ("override_redirect", _INT), ("colormap", _LONG), ("cursor", _LONG)]


class _Extents(c.Structure):
    _fields_ = [(n, _DOUBLE) for n in ("x_bearing", "y_bearing", "width", "height", "x_advance", "y_advance")]


def _library(name: str, functions: dict):
    lib = c.CDLL(ctypes.util.find_library(name) or f"lib{name}.so")
    for function, (result, *arguments) in functions.items():
        f = getattr(lib, function)
        f.restype, f.argtypes = result, arguments
    return lib


def _x11():
    return _library("X11", {
        "XOpenDisplay": (_VOID, c.c_char_p), "XDefaultScreen": (_INT, _VOID), "XRootWindow": (_LONG, _VOID, _INT),
        "XMatchVisualInfo": (_INT, _VOID, _INT, _INT, _INT, _VOID), "XCreateColormap": (_LONG, _VOID, _LONG, _VOID, _INT),
        "XCreateWindow": (_LONG, _VOID, _LONG, _INT, _INT, c.c_uint, c.c_uint, c.c_uint, _INT, c.c_uint, _VOID, _LONG, _VOID),
        "XInternAtom": (_LONG, _VOID, c.c_char_p, _INT), "XStoreName": (_INT, _VOID, _LONG, c.c_char_p),
        "XChangeProperty": (_INT, _VOID, _LONG, _LONG, _LONG, _INT, _INT, _VOID, _INT), "XMapWindow": (_INT, _VOID, _LONG),
        "XUnmapWindow": (_INT, _VOID, _LONG), "XSync": (_INT, _VOID, _INT), "XDestroyWindow": (_INT, _VOID, _LONG),
        "XCloseDisplay": (_INT, _VOID)})


def _cairo():
    d = _DOUBLE
    return _library("cairo", {
        "cairo_xlib_surface_create": (_VOID, _VOID, _LONG, _VOID, _INT, _INT), "cairo_create": (_VOID, _VOID),
        "cairo_image_surface_create": (_VOID, _INT, _INT, _INT), "cairo_surface_write_to_png": (_INT, _VOID, c.c_char_p),
        "cairo_surface_flush": (None, _VOID), "cairo_surface_destroy": (None, _VOID), "cairo_destroy": (None, _VOID),
        "cairo_set_operator": (None, _VOID, _INT), "cairo_set_source_rgba": (None, _VOID, d, d, d, d), "cairo_paint": (None, _VOID),
        "cairo_push_group": (None, _VOID), "cairo_pop_group_to_source": (None, _VOID), "cairo_new_path": (None, _VOID),
        "cairo_close_path": (None, _VOID), "cairo_arc": (None, _VOID, d, d, d, d, d), "cairo_rectangle": (None, _VOID, d, d, d, d),
        "cairo_fill": (None, _VOID), "cairo_fill_preserve": (None, _VOID), "cairo_stroke": (None, _VOID), "cairo_set_line_width": (None, _VOID, d),
        "cairo_clip": (None, _VOID), "cairo_save": (None, _VOID), "cairo_restore": (None, _VOID), "cairo_move_to": (None, _VOID, d, d),
        "cairo_line_to": (None, _VOID, d, d), "cairo_curve_to": (None, _VOID, d, d, d, d, d, d), "cairo_select_font_face": (None, _VOID, c.c_char_p, _INT, _INT),
        "cairo_set_font_size": (None, _VOID, d), "cairo_show_text": (None, _VOID, c.c_char_p),
        "cairo_text_extents": (None, _VOID, c.c_char_p, _VOID)})


class Canvas:
    """The few drawing operations the face needs, on any cairo surface."""

    def __init__(self, cairo, surface: int, width: int, height: int) -> None:
        self._cairo, self.surface, self.width, self.height = cairo, surface, width, height
        self._cr = cairo.cairo_create(surface)
        cairo.cairo_select_font_face(self._cr, b"monospace", 0, 0)

    @classmethod
    def image(cls, width: int, height: int) -> "Canvas":
        cairo = _cairo()
        return cls(cairo, cairo.cairo_image_surface_create(0, width, height), width, height)

    def __getattr__(self, name):
        function, cr = getattr(self._cairo, f"cairo_{name}"), self._cr
        return lambda *arguments: function(cr, *arguments)

    def begin(self) -> None:
        self.push_group()

    def end(self) -> None:
        """Replace the whole surface in one step, transparency included."""
        self.pop_group_to_source()
        self.set_operator(1)        # SOURCE
        self.paint()
        self.set_operator(2)        # OVER
        self._cairo.cairo_surface_flush(self.surface)

    def rounded(self, x: float, y: float, w: float, h: float, r: float) -> None:
        r, pi = min(r, w / 2, h / 2), 3.141592653589793
        self.new_path()
        self.arc(x + w - r, y + r, r, -pi / 2, 0)
        self.arc(x + w - r, y + h - r, r, 0, pi / 2)
        self.arc(x + r, y + h - r, r, pi / 2, pi)
        self.arc(x + r, y + r, r, pi, 1.5 * pi)
        self.close_path()

    def text(self, x: float, y: float, text: str) -> None:
        self.move_to(x, y)
        self.show_text(text.encode())

    def text_width(self, text: str) -> float:
        extents = _Extents()
        self.text_extents(text.encode(), c.byref(extents))
        return extents.x_advance

    def save_png(self, path: str) -> None:
        self._cairo.cairo_surface_write_to_png(self.surface, path.encode())


class Overlay:
    def __init__(self, width: int = 1280, height: int = 800, x: int = 0, y: int = 0, display: str = ":0") -> None:
        self._x, self._cairo = _x11(), _cairo()
        self._display = self._x.XOpenDisplay(display.encode())
        if not self._display:
            raise RuntimeError(f"no X display {display}: Gaming Mode is not running")
        screen = self._x.XDefaultScreen(self._display)
        root = self._x.XRootWindow(self._display, screen)
        info = _VisualInfo()
        if not self._x.XMatchVisualInfo(self._display, screen, 32, 4, c.byref(info)):
            raise RuntimeError("no transparent visual")
        attributes = _Attributes(colormap=self._x.XCreateColormap(self._display, root, info.visual, 0))
        # 0x2008: border pixel, background pixel and colormap are set
        self._window = self._x.XCreateWindow(self._display, root, x, y, width, height, 0, 32, 1, info.visual, 0x2 | 0x8 | 0x2000, c.byref(attributes))
        self._x.XStoreName(self._display, self._window, b"deck-o-tron")
        for name in (b"GAMESCOPE_NO_FOCUS", b"GAMESCOPE_EXTERNAL_OVERLAY"):
            value = _LONG(1)
            self._x.XChangeProperty(self._display, self._window, self._x.XInternAtom(self._display, name, 0), 6, 32, 0, c.byref(value), 1)
        surface = self._cairo.cairo_xlib_surface_create(self._display, self._window, info.visual, width, height)
        self.canvas, self.visible = Canvas(self._cairo, surface, width, height), False

    def show(self) -> None:
        if not self.visible:
            self._x.XMapWindow(self._display, self._window)
            self.visible = True
            self.flush()

    def hide(self) -> None:
        """Present an empty frame before unmapping, or gamescope may keep showing the last one."""
        if self.visible:
            self.canvas.begin()
            self.canvas.end()
            self.flush()
            time.sleep(0.05)
            self._x.XUnmapWindow(self._display, self._window)
            self.visible = False
            self.flush()

    def flush(self) -> None:
        self._x.XSync(self._display, 0)

    def close(self) -> None:
        self.hide()
        self._x.XDestroyWindow(self._display, self._window)
        self._x.XCloseDisplay(self._display)
