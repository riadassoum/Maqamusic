# -*- coding: utf-8 -*-
"""Stand-ins for the parts of NVDA and wxPython that the add-on uses, so the
whole plug-in can be imported and driven on any machine, with no sound.

    import nvda_stubs
    mod, env = nvda_stubs.load_plugin(tmpdir)   # the maqamKeyboard module
    plugin = env.new_plugin()
    env.chord("NVDA+shift+p")                    # really goes through the key hook
    env.press("q"); env.release("q")
    env.pump()                                   # run wx.CallAfter + NVDA queue
    env.spoken                                   # everything said so far

What is modelled, because the add-on depends on it:
  * keys arrive on a separate hook thread, exactly as NVDA delivers them, and
    keyboardHandler follows NVDA 2026.1's own bookkeeping (currentModifiers,
    trapped keys, the double press of the NVDA key);
  * Env.os_keys lists what would have reached the focused application, and
    Env.os_down what Windows still believes is held;
  * speech, wx and gesture calls made off the main thread are noted in
    Env.thread_violations;
  * config.conf validates against the add-on's own spec, like NVDA.
"""
import importlib
import os
import sys
import threading
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN_DIR = os.path.join(ROOT, "globalPlugins", "maqamKeyboard")


# --------------------------------------------------------------------- wx ---
class Event(object):
    def __init__(self, **kw):
        self.skipped = False
        self.vetoed = False
        self.__dict__.update(kw)

    def Skip(self, skip=True):
        self.skipped = skip

    def Veto(self):
        self.vetoed = True

    def CanVeto(self):
        return True

    def GetId(self):
        return self.__dict__.get("id", 0)

    def GetKeyCode(self):
        return self.__dict__.get("key", 0)

    def GetUnicodeKey(self):
        return self.__dict__.get("unicode", self.GetKeyCode())

    def ControlDown(self):
        return self.__dict__.get("ctrl", False)
    CmdDown = ControlDown

    def ShiftDown(self):
        return self.__dict__.get("shift", False)

    def AltDown(self):
        return self.__dict__.get("alt", False)

    def HasModifiers(self):
        return self.ControlDown() or self.AltDown()

    def GetModifiers(self):
        return 0

    def GetActive(self):
        return self.__dict__.get("active", True)

    def GetSelection(self):
        return self.__dict__.get("selection", 0)

    def GetEventObject(self):
        return self.__dict__.get("object")


def _make_wx(env):
    wx = types.ModuleType("wx")
    wx.__path__ = []
    ids = [6000]

    def next_id():
        ids[0] += 1
        return ids[0]

    class EvtHandler(object):
        def Bind(self, event, handler, source=None, id=-1, **kw):
            self.__dict__.setdefault("_binds", []).append((event, handler, source, id))

        def Unbind(self, event, source=None, id=-1, handler=None, **kw):
            binds = self.__dict__.setdefault("_binds", [])
            keep = [b for b in binds if not (b[0] == event and handler in (None, b[1]))]
            found = len(keep) != len(binds)
            self._binds = keep
            return found

        def fire(self, event, **kw):
            """Test helper: deliver an event to the handlers, newest first."""
            kw.setdefault("object", self)
            evt = Event(**kw)
            for ev, handler, source, _id in reversed(list(self.__dict__.get("_binds", []))):
                if ev != event or (source is not None and source is not kw["object"]):
                    continue
                evt.skipped = False
                handler(evt)
                if not evt.skipped:
                    break
            return evt

    class Window(EvtHandler):
        def __init__(self, parent=None, id=-1, *args, **kw):
            env.check_thread("wx.%s()" % type(self).__name__)
            self._parent = parent
            self._id = next_id() if id in (-1, None) or not isinstance(id, int) else id
            self._label = kw.get("label", kw.get("title", kw.get("message", "")))
            self._value = kw.get("value", kw.get("initial", None))
            self._items = [str(i) for i in kw.get("choices", [])]
            self._sel = kw.get("selection", -1)
            self._shown = False
            self._enabled = True
            self._dead = False
            self.children = []
            if isinstance(parent, Window):
                parent.children.append(self)
            env.windows.append(self)

        # life
        def Show(self, show=True):
            self._shown = show
            return True

        def Hide(self):
            self._shown = False

        def IsShown(self):
            return self._shown

        def Close(self, force=False):
            evt = self.fire(wx.EVT_CLOSE)
            if not evt.vetoed and not self.has_bind(wx.EVT_CLOSE):
                self.Destroy()
            return not evt.vetoed

        def has_bind(self, event):
            return any(b[0] == event for b in self.__dict__.get("_binds", []))

        def Destroy(self):
            if self._dead:
                return False
            self._dead = True
            self._shown = False
            # Real wx has already let go of the Python object by now, so the event
            # carries a different one; only the window id still tells whose it is.
            self.fire(wx.EVT_WINDOW_DESTROY, object=EvtHandler(), id=self._id)
            for c in list(self.children):
                c.Destroy()
            return True

        def DestroyLater(self):
            return self.Destroy()

        def IsBeingDeleted(self):
            return self._dead

        def __bool__(self):
            return not self._dead

        # generic state
        def GetId(self):
            return self._id

        def GetParent(self):
            return self._parent

        def GetHandle(self):
            return self._id

        def SetLabel(self, text):
            self._label = text

        def GetLabel(self):
            return self._label
        SetTitle = SetLabel
        GetTitle = GetLabel
        SetLabelText = SetLabel

        def Enable(self, on=True):
            self._enabled = on

        def Disable(self):
            self._enabled = False

        def IsEnabled(self):
            return self._enabled

        def SetValue(self, v):
            self._value = v

        def GetValue(self):
            return "" if self._value is None else self._value
        ChangeValue = SetValue

        def IsChecked(self):
            return bool(self._value)

        def SetFocus(self):
            env.wx_focus = self

        def HasFocus(self):
            return env.wx_focus is self

        def GetPosition(self):
            return (0, 0)

        def GetSize(self):
            return (400, 300)
        GetClientSize = GetSize
        GetBestSize = GetSize

        # item containers
        def GetSelection(self):
            return self._sel

        def SetSelection(self, a, b=None):
            self._sel = a

        def GetStringSelection(self):
            return self._items[self._sel] if 0 <= self._sel < len(self._items) else ""

        def GetCount(self):
            return len(self._items)

        def GetString(self, i):
            return self._items[i]

        def GetItems(self):
            return list(self._items)

        def SetItems(self, items):
            self._items = [str(i) for i in items]
            self._sel = -1
        Set = SetItems

        def Append(self, item, *a):
            self._items.append(str(item))
            return len(self._items) - 1

        def Clear(self):
            self._items = []
            self._sel = -1
            self._value = ""

        # modal
        def ShowModal(self):
            env.check_thread("ShowModal")
            self._shown = True
            self._ret = None
            env.modals.append(self)
            answer = env.answer_modal(self)
            self._shown = False
            return answer if self._ret is None else self._ret

        def EndModal(self, code):
            self._ret = code

        def IsModal(self):
            return self._shown

        def GetPath(self):
            return env.next_path

        def GetFilename(self):
            return os.path.basename(env.next_path)

        def GetPaths(self):
            return [env.next_path]

        def __getattr__(self, name):
            # Layout, fonts, colours, sizers: accepted and ignored.
            if name.startswith("_") or not name[:1].isupper():
                raise AttributeError(name)
            return lambda *a, **k: None

    class MenuItem(object):
        def __init__(self, label, sub=None):
            self.label, self.sub, self.id = label, sub, next_id()

        def GetId(self):
            return self.id

        def Enable(self, on=True):
            pass

        def Check(self, on=True):
            pass

        def GetItemLabelText(self):
            return self.label.split("\t")[0].replace("&", "")

    class Menu(EvtHandler):
        def __init__(self, *a):
            self.items = []

        def Append(self, id=-1, label="", *a, **k):
            mi = MenuItem(label)
            if id not in (-1, None):
                mi.id = id
            self.items.append(mi)
            return mi
        AppendCheckItem = Append
        AppendRadioItem = Append

        def AppendSubMenu(self, sub, label, *a):
            self.items.append(MenuItem(label, sub))
            return self.items[-1]

        def AppendSeparator(self):
            pass

        def Destroy(self):
            pass

        def __getattr__(self, name):
            if not name[:1].isupper():
                raise AttributeError(name)
            return lambda *a, **k: None

    class MenuBar(Menu):
        def Append(self, menu, label):
            self.items.append(MenuItem(label, menu))
            return True

    class Timer(EvtHandler):
        def __init__(self, owner=None, *a):
            self.running = False

        def Start(self, *a, **k):
            env.check_thread("wx.Timer.Start")
            self.running = True
            return True

        def Stop(self):
            self.running = False

        def IsRunning(self):
            return self.running

    class CallLater(object):
        def __init__(self, ms, fn, *a, **k):
            env.check_thread("wx.CallLater")
            self.alive = True
            env.later.append((time.time() + ms / 1000.0, self, fn, a, k))

        def Stop(self):
            self.alive = False

        def IsRunning(self):
            return self.alive

    class _Clipboard(object):
        text = None

        def Open(self):
            return True

        def Close(self):
            pass

        def Flush(self):
            pass

        def SetData(self, d):
            _Clipboard.text = getattr(d, "text", None)
            return True

    class TextDataObject(object):
        def __init__(self, text=""):
            self.text = text

    def generic(name):
        return type(name, (Window,), {})

    for n in ("Frame Dialog Panel Button CheckBox Choice ListBox ComboBox StaticText TextCtrl "
              "SpinCtrl Slider Gauge FileDialog DirDialog TextEntryDialog MessageDialog "
              "SingleChoiceDialog StaticBox ScrolledWindow Notebook ListCtrl TreeCtrl RadioBox "
              "StatusBar CheckListBox PopupWindow MiniFrame Control App SplitterWindow").split():
        setattr(wx, n, generic(n))

    def text_entry_init(self, parent, message="", caption="", value="", *a, **k):
        Window.__init__(self, parent, message=message, value=value)
    wx.TextEntryDialog.__init__ = text_entry_init

    def message_init(self, parent, message="", caption="", style=0, *a, **k):
        Window.__init__(self, parent, message=message)
    wx.MessageDialog.__init__ = message_init

    def label_init(self, parent, id=-1, label="", *a, **k):
        Window.__init__(self, parent, id=id, label=label, **k)
    wx.StaticText.__init__ = label_init
    wx.CheckBox.__init__ = label_init
    wx.Button.__init__ = label_init

    class Sizer(object):
        def __init__(self, *a, **k):
            self.items = []

        def Add(self, item, *a, **k):
            self.items.append(item)
            return item

        def __getattr__(self, name):
            if not name[:1].isupper():
                raise AttributeError(name)
            return lambda *a, **k: None

    for n in ("BoxSizer", "FlexGridSizer", "GridSizer", "StaticBoxSizer", "WrapSizer",
              "StdDialogButtonSizer", "GridBagSizer"):
        setattr(wx, n, type(n, (Sizer,), {}))

    class Loose(object):
        def __init__(self, *a, **k):
            pass

        def __getattr__(self, name):
            if name.startswith("__"):
                raise AttributeError(name)
            return lambda *a, **k: self
    for n in "Font FontInfo Size Point Colour Bitmap Icon Rect AcceleratorTable AcceleratorEntry".split():
        setattr(wx, n, type(n, (Loose,), {}))

    wx.EvtHandler, wx.Window, wx.Event = EvtHandler, Window, Event
    wx.Menu, wx.MenuBar, wx.MenuItem = Menu, MenuBar, MenuItem
    wx.Timer, wx.CallLater = Timer, CallLater
    wx.TheClipboard, wx.TextDataObject = _Clipboard(), TextDataObject
    wx.CallAfter = lambda fn, *a, **k: env.after.append((fn, a, k))
    wx.IsMainThread = lambda: threading.get_ident() == env.main_thread
    wx.GetApp = lambda: None
    wx.NewIdRef = next_id
    wx.Bell = lambda: None
    wx.Yield = lambda: None
    wx.PyDeadObjectError = RuntimeError
    wx.ID_ANY = -1
    wx.NOT_FOUND = -1
    for i, n in enumerate("ID_OK ID_CANCEL ID_YES ID_NO ID_CLOSE ID_SAVE ID_OPEN ID_EXIT".split()):
        setattr(wx, n, 5100 + i)
    wx.YES, wx.NO, wx.OK, wx.CANCEL, wx.YES_NO = 2, 8, 4, 16, 10
    for i in range(1, 13):
        setattr(wx, "WXK_F%d" % i, 339 + i)
    wx.WXK_ESCAPE, wx.WXK_RETURN, wx.WXK_SPACE, wx.WXK_TAB = 27, 13, 32, 9
    wx.WXK_BACK, wx.WXK_DELETE = 8, 127
    flags = [1]

    def module_getattr(name):
        if name.startswith("__"):
            raise AttributeError(name)
        if name.startswith("EVT_"):
            val = name
        elif name.startswith("WXK_"):
            val = 400 + len(vars(wx))
        elif name.isupper():
            flags[0] <<= 1
            val = flags[0]
        else:
            # A name that is really missing must fail as it would in wxPython.
            raise AttributeError("wx stub has no %s" % name)
        setattr(wx, name, val)
        return val
    wx.__getattr__ = module_getattr
    return wx


# ----------------------------------------------------------------- config ---
def _parse_spec(spec):
    """'integer(default=5,min=0,max=9)' -> (kind, keywords, options)"""
    kind, _, rest = spec.partition("(")
    rest = rest.rsplit(")", 1)[0]
    parts, buf, quote = [], "", None
    for ch in rest:
        if quote:
            quote = None if ch == quote else quote
            buf += ch
        elif ch in "'\"":
            quote = ch
            buf += ch
        elif ch == ",":
            parts.append(buf.strip())
            buf = ""
        else:
            buf += ch
    if buf.strip():
        parts.append(buf.strip())
    kw, options = {}, []
    for p in parts:
        k, eq, v = p.partition("=")
        if eq:
            kw[k.strip()] = v.strip().strip("'\"")
        else:
            options.append(p.strip("'\""))
    return kind.strip(), kw, options


def _validate(spec, value):
    kind, kw, options = _parse_spec(spec)
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        text = str(value).lower()
        if text not in ("true", "false", "yes", "no", "on", "off", "1", "0"):
            raise ValueError("not a boolean: %r" % (value,))
        return text in ("true", "yes", "on", "1")
    if kind in ("integer", "float"):
        num = int(value) if kind == "integer" else float(value)
        if "min" in kw and num < float(kw["min"]):
            raise ValueError("%r is too small" % (value,))
        if "max" in kw and num > float(kw["max"]):
            raise ValueError("%r is too big" % (value,))
        return num
    if kind == "option":
        if value not in options:
            raise ValueError("%r is not one of %r" % (value, options))
        return value
    if not isinstance(value, str):
        raise ValueError("not a string: %r" % (value,))
    return value


class Section(object):
    """One config section. It checks a value when it is READ and keeps whatever
    was written, so an out-of-range write shows up on reading."""

    def __init__(self, conf, name):
        self._conf, self._name, self.raw = conf, name, {}

    def __getitem__(self, key):
        spec = self._conf.spec.get(self._name, {})
        if key in self.raw:
            return _validate(spec[key], self.raw[key]) if key in spec else self.raw[key]
        if key not in spec:
            raise KeyError(key)
        return _validate(spec[key], _parse_spec(spec[key])[1]["default"])

    def __setitem__(self, key, value):
        self.raw[key] = value

    def __contains__(self, key):
        return key in self.raw or key in self._conf.spec.get(self._name, {})

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def keys(self):
        return list(set(self.raw) | set(self._conf.spec.get(self._name, {})))


class Conf(object):
    def __init__(self):
        self.spec = {}
        self.sections = {}
        self.saves = 0

    def __getitem__(self, name):
        if name not in self.sections:
            if name not in self.spec:
                raise KeyError(name)
            self.sections[name] = Section(self, name)
        return self.sections[name]

    def save(self):
        self.saves += 1


# ------------------------------------------------------------ key tables ---
_SCANS = {
    "escape": 0x01, "minus": 0x0C, "equal": 0x0D, "backspace": 0x0E, "tab": 0x0F,
    "leftbracket": 0x1A, "rightbracket": 0x1B, "enter": 0x1C, "semicolon": 0x27,
    "quote": 0x28, "grave": 0x29, "backslash": 0x2B, "comma": 0x33, "period": 0x34,
    "slash": 0x35, "space": 0x39,
}
for _i, _c in enumerate("1234567890"):
    _SCANS[_c] = 0x02 + _i
for _first, _row in ((0x10, "qwertyuiop"), (0x1E, "asdfghjkl"), (0x2C, "zxcvbnm")):
    for _i, _c in enumerate(_row):
        _SCANS[_c] = _first + _i
for _i in range(10):
    _SCANS["f%d" % (_i + 1)] = 0x3B + _i
_SCANS["f11"], _SCANS["f12"] = 0x57, 0x58
_VKS = {
    "escape": 0x1B, "minus": 0xBD, "equal": 0xBB, "backspace": 0x08, "tab": 0x09,
    "leftbracket": 0xDB, "rightbracket": 0xDD, "enter": 0x0D, "semicolon": 0xBA,
    "quote": 0xDE, "grave": 0xC0, "backslash": 0xDC, "comma": 0xBC, "period": 0xBE,
    "slash": 0xBF, "space": 0x20,
}
_NAV = {  # name: (scan, vk)
    "home": (0x47, 0x24), "uparrow": (0x48, 0x26), "pageup": (0x49, 0x21),
    "leftarrow": (0x4B, 0x25), "rightarrow": (0x4D, 0x27), "end": (0x4F, 0x23),
    "downarrow": (0x50, 0x28), "pagedown": (0x51, 0x22), "insert": (0x52, 0x2D),
    "delete": (0x53, 0x2E),
}
_MODS = {  # name: (scan, vk, extended)
    "shift": (0x2A, 0xA0, False), "rshift": (0x36, 0xA1, False),
    "control": (0x1D, 0xA2, False), "rcontrol": (0x1D, 0xA3, True),
    "alt": (0x38, 0xA4, False), "ralt": (0x38, 0xA5, True),
    "windows": (0x5B, 0x5B, True), "capslock": (0x3A, 0x14, False),
    "numpadinsert": (0x52, 0x2D, False), "numpad0": (0x52, 0x60, False),
}


def key_code(name):
    """(vkCode, scanCode, extended) of a key named as in an NVDA gesture."""
    name = name.lower()
    if name in _MODS:
        scan, vk, ext = _MODS[name]
        return vk, scan, ext
    if name in _NAV:
        scan, vk = _NAV[name]
        return vk, scan, True
    scan = _SCANS[name]
    if name in _VKS:
        vk = _VKS[name]
    elif name[0] == "f" and name[1:].isdigit():
        vk = 0x6F + int(name[1:])
    else:
        vk = ord(name.upper())
    return vk, scan, False


# ------------------------------------------------------------ environment ---
class Decider(object):
    def __init__(self):
        self.handlers = []

    def register(self, fn):
        if fn not in self.handlers:
            self.handlers.append(fn)

    def unregister(self, fn):
        if fn not in self.handlers:
            return False
        self.handlers.remove(fn)
        return True

    def decide(self, **kw):
        for fn in list(self.handlers):
            if not fn(**kw):
                return False
        return True


class FocusObject(object):
    def __init__(self, role=0, parent=None, name="", windowClassName=""):
        self.role, self.parent, self.name = role, parent, name
        self.windowClassName = windowClassName
        self.processID = 0
        self.appModule = None


class Env(object):
    """Everything a test may look at or steer."""

    def __init__(self, config_path):
        self.config_path = config_path
        self.main_thread = threading.get_ident()
        self.nvda_key = "capslock"
        self.lang = "en"
        self.plugins = []
        self.hook_errors = []
        self.reset()

    def reset(self):
        self.after, self.later, self.queue = [], [], []
        self.windows, self.modals = [], []
        self.modal_answers = []     # results (or callables taking the dialog)
        self.message_boxes = []
        self.box_answers = []
        self.next_path = ""
        self.wx_focus = None
        self.spoken = []
        self.beeps = []
        self.log = []
        self.thread_violations = []
        self.focus = FocusObject(name="editor")
        self.os_keys, self.os_down = [], set()
        self.really_up = set()      # generic modifier codes Windows says are up
        self.urls = []
        self.nvda_commands = []     # gestures that reached NVDA's own command layer

    def check_thread(self, what):
        if threading.get_ident() != self.main_thread:
            self.thread_violations.append((what, threading.current_thread().name))

    def focus_ancestors(self):
        out, o = [], self.focus.parent
        while o is not None:
            out.insert(0, o)
            o = o.parent
        return out

    def set_focus(self, obj):
        """Move the focus as NVDA does: api first, then the plug-ins are told."""
        self.focus = obj
        for p in list(self.plugins):
            fn = getattr(p, "event_gainFocus", None)
            if fn is not None:
                fn(obj, lambda: None)

    def answer_modal(self, dlg):
        if not self.modal_answers:
            return sys.modules["wx"].ID_CANCEL
        a = self.modal_answers.pop(0)
        return a(dlg) if callable(a) else a

    # -- main loop
    def pump(self, seconds=0.0):
        """Run everything waiting for NVDA's main thread. With seconds, keep
        going that long so background threads can hand work over."""
        end = time.time() + seconds
        while True:
            busy = False
            while self.after or self.queue:
                busy = True
                src = self.after if self.after else self.queue
                fn, a, k = src.pop(0)
                fn(*a, **k)
            now = time.time()
            for item in list(self.later):
                if item[0] <= now or seconds == 0.0:
                    self.later.remove(item)
                    if item[1].alive:
                        item[1].alive = False
                        busy = True
                        item[2](*item[3], **item[4])
            if busy:
                continue
            if now >= end:
                return
            time.sleep(0.002)

    # -- keys
    def _on_hook_thread(self, fn, *a):
        out = []

        def run():
            try:
                out.append(fn(*a))
            except BaseException as e:   # shown by the test, not lost in a thread
                self.hook_errors.append(e)
                out.append(True)
        t = threading.Thread(target=run, name="winInputHook")
        t.start()
        t.join(10)
        if not out:
            raise RuntimeError("the key hook did not return within 10 seconds")
        return out[0]

    def key(self, name, pressed):
        """One physical key movement. True if Windows and the app received it."""
        if name.lower() == "nvda":
            name = self.nvda_key
        vk, scan, ext = key_code(name)
        kh = sys.modules["keyboardHandler"]
        fn = kh.internal_keyDownEvent if pressed else kh.internal_keyUpEvent
        passed = self._on_hook_thread(fn, vk, scan, ext, False)
        if passed:
            self.os_keys.append((name.lower(), pressed))
            (self.os_down.add if pressed else self.os_down.discard)(name.lower())
        return passed

    def press(self, name):
        return self.key(name, True)

    def release(self, name):
        return self.key(name, False)

    def tap(self, name, pump=True):
        r = self.press(name)
        self.release(name)
        if pump:
            self.pump()
        return r

    def chord(self, spec, pump=True):
        """'NVDA+shift+p': press in order, release in reverse, run the result."""
        names = spec.split("+")
        for n in names:
            self.press(n)
        for n in reversed(names):
            self.release(n)
        if pump:
            self.pump()

    def new_plugin(self):
        plugin = sys.modules["maqamKeyboard"].GlobalPlugin()
        self.plugins.append(plugin)
        return plugin

    def last(self):
        return self.spoken[-1] if self.spoken else None


# ---------------------------------------------------------- silent engines ---
class SilentVoice(object):
    def __init__(self, freq, what, looping, velocity=None):
        self.freq, self.what, self.looping = freq, what, looping
        self.velocity = velocity
        self.released = False


class SilentEngineMixin(object):
    """Replaces only what would make a sound; keeps a list of ringing voices so
    a test can ask whether a note is stuck."""

    def _voice(self, freq, what, looping=False, velocity=None):
        v = SilentVoice(freq, what, looping, velocity)
        self.log.append(v)
        if looping:
            self.ringing.append(v)
        return v

    def _let_go(self, v):
        if v in self.ringing:
            self.ringing.remove(v)
        if v is not None:
            v.released = True


def silent_synth_class(base):
    class SilentSynth(SilentEngineMixin, base):
        def __init__(self):
            base.__init__(self)
            self.log, self.ringing, self.bend = [], [], 0.0

        def play(self, inst_idx, freq, short=False, loop=False, pan=0.0, velocity=None):
            v = self._voice(freq, inst_idx, loop, velocity)
            return v if loop else None

        def play_tone(self, freq, *a, **k):
            looping = bool(k.get("loop"))
            v = self._voice(freq, "tone", looping)
            return v if looping else None

        def play_drum(self, midi_key, velocity=100, pan=0.0):
            self._voice(midi_key, "drum", False, velocity)

        def release(self, handle):
            self._let_go(handle)

        def stop_all(self):
            self.ringing = []

        def set_pitch_bend(self, semitones):
            self.bend = semitones
    return SilentSynth


class SilentSF(SilentEngineMixin):
    """Stands where the SoundFont engine goes."""

    def __init__(self):
        self.log, self.ringing, self.bend = [], [], 0.0
        self.program, self.master, self.closed = 0, 1.0, False
        self.last_error = None

    def note_on(self, freq, velocity=None, program=None, bank=None, pan=None, key=None):
        return self._voice(freq, program, True, velocity)

    def note_off(self, handle):
        self._let_go(handle)

    def stop_all(self):
        self.ringing = []

    def set_program(self, program, bank=0):
        self.program = program

    def set_pitch_bend(self, semitones):
        self.bend = semitones

    def set_master(self, level):
        self.master = level

    def set_external_render(self, fn):
        self.external = fn

    def close(self):
        self.closed = True

    def has_drum_kit(self):
        return True

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *a, **k: None


# --------------------------------------------------------------- install ---
def install(config_path, lang="en"):
    """Put the stub modules in sys.modules and return the Env."""
    env = Env(config_path)
    env.lang = lang

    def module(name, **attrs):
        m = types.ModuleType(name)
        m.__dict__.update(attrs)
        sys.modules[name] = m
        return m

    wx = _make_wx(env)
    sys.modules["wx"] = wx

    def writer(level):
        def write(self, msg="", *a, **k):
            text = str(msg) % a if a else str(msg)
            if k.get("exc_info") and sys.exc_info()[1] is not None:
                text += ": %r" % (sys.exc_info()[1],)
            env.log.append((level, text))
        return write
    levels = "debug info warning debugWarning error exception io critical".split()
    log = type("Logger", (), {n: writer("error" if n == "exception" else n) for n in levels})()
    module("logHandler", log=log)

    import builtins

    catalogue = os.path.join(os.path.dirname(os.path.dirname(PLUGIN_DIR)), "locale", lang,
                             "LC_MESSAGES", "nvda.mo")
    translate = lambda s: s     # noqa: E731
    if os.path.isfile(catalogue):
        import gettext
        with open(catalogue, "rb") as f:
            translate = gettext.GNUTranslations(f).gettext

    def init_translation():
        builtins._ = translate
        builtins.ngettext = lambda a, b, n: a if n == 1 else b
        builtins.pgettext = lambda c, s: s
    init_translation()
    module("addonHandler", initTranslation=init_translation,
           getCodeAddon=lambda *a, **k: None)
    module("languageHandler", getLanguage=lambda: env.lang)
    module("globalVars", appArgs=types.SimpleNamespace(configPath=config_path, secure=False))

    def say(text, *a, **k):
        env.check_thread("speech")
        if not isinstance(text, str) or not text:
            env.log.append(("error", "nothing to say: %r" % (text,)))
        env.spoken.append(text)

    speech = module("speech", speakMessage=say, speakText=say,
                    cancelSpeech=lambda: env.check_thread("cancelSpeech"),
                    speak=lambda seq, *a, **k: say(" ".join(s for s in seq if isinstance(s, str))))
    speech.__path__ = []
    speech.priorities = module("speech.priorities",
                               Spri=types.SimpleNamespace(NORMAL=0, NEXT=1, NOW=2))
    module("braille", handler=types.SimpleNamespace(message=lambda t: None))
    module("ui", message=say, browseableMessage=say)
    module("tones", beep=lambda hz, ms, *a, **k: env.beeps.append((hz, ms)))
    module("api", getFocusObject=lambda: env.focus, getForegroundObject=lambda: env.focus,
           getFocusAncestors=env.focus_ancestors, getDesktopObject=lambda: None,
           copyToClip=lambda t, notify=False: True)

    class Role(object):
        DIALOG = 4
        EDITABLETEXT = 8
        WINDOW = 1
    module("controlTypes", Role=Role, State=types.SimpleNamespace())
    module("eventHandler", queueEvent=lambda *a, **k: None)

    def queue_function(q, fn, *a, **k):
        k.pop("_immediate", None)
        env.queue.append((fn, a, k))
    module("queueHandler", eventQueue=object(), queueFunction=queue_function)
    module("core", callLater=lambda ms, fn, *a, **k: wx.CallLater(ms, fn, *a, **k),
           postNvdaStartup=Decider())

    conf = Conf()
    conf.spec["keyboard"] = {
        "NVDAModifierKeys": "integer(default=7)",
        "handleInjectedKeys": "boolean(default=true)",
        "multiPressTimeout": "integer(default=500)",
    }
    module("config", conf=conf, post_configProfileSwitch=Decider(),
           post_configReset=Decider())
    env.conf = conf

    # keyboard: the bookkeeping of NVDA 2026.1's keyboardHandler
    decider = Decider()
    env.decider = decider
    module("inputCore", decide_handleRawKey=decider, decide_executeGesture=Decider(),
           manager=types.SimpleNamespace(isInputHelpActive=False),
           NoInputGestureAction=type("NoInputGestureAction", (LookupError,), {}))

    def keybd_event(vk, scan, flags, extra):
        env.os_keys.append(("mask" if vk == 0xFF else "vk%02x" % vk, not flags & 2))
    module("winUser", VK_NONE=0xFF, VK_MENU=0x12, VK_CONTROL=0x11, VK_SHIFT=0x10,
           KEYEVENTF_KEYUP=2, getKeyState=lambda vk: 0, keybd_event=keybd_event)
    kh = module("keyboardHandler", currentModifiers=set(), trappedKeys=set(),
                lastNVDAModifier=None, lastNVDAModifierReleaseTime=None,
                bypassNVDAModifier=False)
    normal = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}

    def is_nvda(vk, ext):
        flags = conf["keyboard"]["NVDAModifierKeys"]
        return ((vk == 0x14 and bool(flags & 1)) or
                (vk == 0x2D and not ext and bool(flags & 2)) or
                (vk == 0x2D and ext and bool(flags & 4)))
    kh.isNVDAModifierKey = is_nvda

    class ignoreInjection(object):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    kh.ignoreInjection = ignoreInjection

    def down(vk, scan, ext, injected):
        if not decider.decide(vkCode=vk, scanCode=scan, extended=ext, pressed=True):
            return False
        code = (vk, ext)
        nv = is_nvda(vk, ext)
        if kh.bypassNVDAModifier or (
                code == kh.lastNVDAModifier and kh.lastNVDAModifierReleaseTime and
                time.time() - kh.lastNVDAModifierReleaseTime < 0.5):
            kh.bypassNVDAModifier = True
            nv = False
        kh.lastNVDAModifierReleaseTime = None
        kh.lastNVDAModifier = code if nv else None
        if nv or vk in normal:
            kh.currentModifiers.add(code)
            if nv:
                kh.trappedKeys.add(code)
                return False
            return True
        mods = set()
        for mvk, mext in kh.currentModifiers:
            if is_nvda(mvk, mext):
                mods.add("nvda")
            for family, name in (((0x10, 0xA0, 0xA1), "shift"), ((0x11, 0xA2, 0xA3), "control"),
                                 ((0x12, 0xA4, 0xA5), "alt"), ((0x5B, 0x5C), "windows")):
                if mvk in family:
                    mods.add(name)
        ident = (frozenset(mods), scan, ext)
        for plugin in env.plugins:
            for bound, name in list(plugin._gestureMap.items()):
                if _gesture_ident(bound) == ident:
                    if "alt" in mods or "windows" in mods:
                        keybd_event(0xFF, 0, 0, 0)      # as NVDA's executeScript does
                        keybd_event(0xFF, 0, 2, 0)
                    queue_function(None, getattr(plugin, "script_" + name),
                                   types.SimpleNamespace(send=lambda: None))
                    kh.trappedKeys.add(code)
                    return False
        env.nvda_commands.append("+".join(sorted(mods)) + ":%02x%s" % (scan, "e" if ext else ""))
        if "nvda" in mods:      # treat every NVDA chord as one of NVDA's own
            kh.trappedKeys.add(code)
            return False
        return True

    def up(vk, scan, ext, injected):
        if not decider.decide(vkCode=vk, scanCode=scan, extended=ext, pressed=False):
            return False
        code = (vk, ext)
        if kh.lastNVDAModifier and code == kh.lastNVDAModifier:
            kh.lastNVDAModifierReleaseTime = time.time()
        kh.bypassNVDAModifier = False
        kh.currentModifiers.discard(code)
        if code in kh.trappedKeys:
            kh.trappedKeys.discard(code)
            return False
        return True
    kh.internal_keyDownEvent, kh.internal_keyUpEvent = down, up

    # gui
    class MainFrame(wx.Frame):
        def __init__(self):
            wx.Frame.__init__(self, None)
            self.popups = 0

        def prePopup(self):
            env.check_thread("prePopup")
            self.popups += 1

        def postPopup(self):
            env.check_thread("postPopup")
            self.popups -= 1

        def popupSettingsDialog(self, *a, **k):
            pass
        _popupSettingsDialog = popupSettingsDialog

    def message_box(message, caption="", style=4, parent=None, **k):
        env.check_thread("messageBox")
        env.message_boxes.append((caption, message))
        return env.box_answers.pop(0) if env.box_answers else wx.OK

    def run_modal(dialog, callback=None):
        def run():
            env.gui.mainFrame.prePopup()
            res = dialog.ShowModal()
            env.gui.mainFrame.postPopup()
            if callback:
                callback(res)
            dialog.Destroy()
        wx.CallAfter(run)

    class SettingsPanel(wx.Panel):
        title = ""

        def makeSettings(self, sizer):
            raise NotImplementedError

        def onPanelActivated(self):
            pass

        def onPanelDeactivated(self):
            pass

        def isValid(self):
            return True

        def postSave(self):
            pass

        def onDiscard(self):
            pass

    class NVDASettingsDialog(wx.Dialog):
        categoryClasses = []

    class BoxSizerHelper(object):
        def __init__(self, parent, orientation=None, sizer=None):
            self.parent, self.sizer = parent, sizer or wx.BoxSizer()

        def addItem(self, item, *a, **k):
            return item

        def addLabeledControl(self, label, cls, *a, **k):
            c = cls(self.parent, *a, **k)
            c._label = label
            if "min" in k:
                c.min, c.max = k["min"], k["max"]
            return c

        def addDialogDismissButtons(self, *a, **k):
            pass
    gui = module("gui", messageBox=message_box, runScriptModalDialog=run_modal)
    gui.__path__ = []
    gui.settingsDialogs = module("gui.settingsDialogs", SettingsPanel=SettingsPanel,
                                 NVDASettingsDialog=NVDASettingsDialog,
                                 SettingsDialog=wx.Dialog)
    gui.SettingsPanel = SettingsPanel
    gui.guiHelper = module("gui.guiHelper", BoxSizerHelper=BoxSizerHelper,
                           ButtonHelper=BoxSizerHelper, BORDER_FOR_DIALOGS=0,
                           SPACE_BETWEEN_ASSOCIATED_CONTROL_VERTICAL=0)
    env.gui = gui
    gui.mainFrame = MainFrame()

    # scripts and plug-ins
    def script(description="", category=None, gesture=None, gestures=None, **kw):
        def wrap(fn):
            fn.__doc__ = description
            fn.category = category
            fn.gestures = ([gesture] if gesture else []) + list(gestures or [])
            fn.__dict__.update(kw)
            return fn
        return wrap
    module("scriptHandler", script=script, getLastScriptRepeatCount=lambda: 0,
           isScriptWaiting=lambda: False)

    class AutoProperties(type):
        """As in NVDA: a class with a method _get_NAME or _set_NAME gets a
        property NAME, and one that can only be set cannot be read."""
        def __init__(cls, name, bases, space):
            super().__init__(name, bases, space)
            for x in {k[5:] for k in space if k.startswith(("_get_", "_set_"))}:
                def reader(self, x=x):
                    if not hasattr(type(self), "_get_" + x):
                        raise AttributeError("property of %r object has no getter"
                                             % type(self).__name__)
                    return getattr(self, "_get_" + x)()

                def writer(self, value, x=x):
                    if not hasattr(type(self), "_set_" + x):
                        raise AttributeError("property of %r object has no setter"
                                             % type(self).__name__)
                    getattr(self, "_set_" + x)(value)
                setattr(cls, x, property(reader, writer))

    class BasePlugin(object, metaclass=AutoProperties):
        def __init__(self, *a, **k):
            self._gestureMap = {}
            for name in dir(type(self)):
                if name.startswith("script_"):
                    for g in getattr(getattr(type(self), name), "gestures", ()):
                        self.bindGesture(g, name[len("script_"):])

        def bindGesture(self, gesture, name):
            env.check_thread("bindGesture")
            if not hasattr(self, "script_" + name):
                raise LookupError("No such script: %s" % name)
            self._gestureMap[gesture.lower()] = name

        def clearGestureBindings(self):
            env.check_thread("clearGestureBindings")
            self._gestureMap.clear()

        def removeGestureBinding(self, gesture):
            del self._gestureMap[gesture.lower()]

        def terminate(self):
            if self in env.plugins:
                env.plugins.remove(self)
    module("globalPluginHandler", GlobalPlugin=BasePlugin)

    class WavePlayer(object):
        """Swallows audio at the speed it would have played."""

        def __init__(self, channels, samplesPerSec, bitsPerSample, *a, **k):
            self.rate = samplesPerSec * channels * bitsPerSample // 8

        def feed(self, data, *a, **k):
            time.sleep(len(data) / float(self.rate))

        def stop(self):
            pass

        def close(self):
            pass

        def __getattr__(self, name):
            if name.startswith("_"):
                raise AttributeError(name)
            return lambda *a, **k: None
    module("nvwave", WavePlayer=WavePlayer, playWaveFile=lambda *a, **k: None)
    return env


def _gesture_ident(bound):
    names = bound.split(":", 1)[1].split("+")
    _vk, scan, ext = key_code(names[-1])
    return frozenset(names[:-1]), scan, ext


def load_plugin(config_path, silent=True, lang="en"):
    """Install the stubs and import the add-on fresh. Returns (module, env)."""
    env = install(str(config_path), lang)
    for name, mod in list(sys.modules.items()):
        f = getattr(mod, "__file__", None) or ""
        if name.split(".")[0] == "maqamKeyboard" or (
                f and os.path.dirname(os.path.abspath(f)) == PLUGIN_DIR):
            del sys.modules[name]
    parent = os.path.dirname(PLUGIN_DIR)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    mod = importlib.import_module("maqamKeyboard")
    if silent:
        mod.SYNTH.Synth = silent_synth_class(mod.SYNTH.Synth)
    # Nothing may open a browser or a program from a test, or be swayed by the
    # real keyboard of the machine it runs on.
    mod._windows_says_up = lambda vk: vk in env.really_up
    mod.GlobalPlugin._open_url = lambda self, url: env.urls.append(url) or True
    env.mod = mod
    return mod, env
