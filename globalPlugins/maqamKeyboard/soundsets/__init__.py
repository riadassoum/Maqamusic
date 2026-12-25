# -*- coding: UTF-8 -*-
"""Keyboard sound sets: opens what arrangers, workstations and samplers save and
turns any sound in it into an SFZ or SF2 instrument, any style into notes.

    s = soundsets.open("Oriental.SET")
    path = s.export_sfz(s.items[0])

Nothing here speaks, draws or imports NVDA, so all of it may run on a thread.
Protected files are recognised and refused with the reason; no protection is
ever worked around."""

import hashlib
import os
import shutil
import struct
import tempfile
import threading
import zipfile
import zlib

from . import export, korgksf, korgpa, wavset, yamahastyle, yamahavoice
from .style import CHORDS, ChannelInfo, Section, Style  # noqa: F401
from .model import (Cancelled, Item, Layer, Program, Sample, SoundSetError, Zone, _, damaged,
                    protected)

VERSION = 1             # raise it when a conversion changes, so that old ones are redone
MAX_FILES = 20000
MAX_UNPACKED = 6 << 30

# id, name for the user, extensions
FORMATS = [
    # Translators: kind of keyboard sound file, in the file dialog
    ("korg_pa", _("Korg Pa sets"), (".kst",)),
    # Translators: kind of keyboard sound file, in the file dialog
    ("korg_ksf", _("Korg multisamples"), korgksf.EXT),
    # Translators: kind of keyboard sound file, in the file dialog
    ("yamaha_voice", _("Yamaha voices and drum kits"), yamahavoice.EXT + (yamahavoice.LIBRARY,)),
    # Translators: kind of keyboard sound file, in the file dialog
    ("yamaha_style", _("Yamaha styles"), yamahastyle.EXT),
    # Translators: kind of keyboard sound file, in the file dialog
    ("wav_folder", _("Folder of WAV files"), ()),
]
_NAMES = {f[0]: f[1] for f in FORMATS}

_cache = [os.path.join(tempfile.gettempdir(), "maqamusic-soundsets")]
_cache_lock = threading.Lock()


def set_cache_folder(path):
    _cache[0] = path


def cache_size():
    total = 0
    for base, _d, names in os.walk(_cache[0]):
        for n in names:
            try:
                total += os.path.getsize(os.path.join(base, n))
            except OSError:
                pass
    return total


def clear_cache():
    """Files in use by a player stay; everything else goes."""
    shutil.rmtree(_cache[0], ignore_errors=True)


def _walk(folder):
    """Every file under a folder, in the order a person would sort them."""
    out = []
    for base, dirs, names in os.walk(folder):
        dirs.sort(key=str.lower)
        for n in sorted(names, key=str.lower):
            if not n.startswith("._"):          # left behind by a Mac
                out.append(os.path.join(base, n))
        if len(out) > MAX_FILES:
            # Translators: the user chose a folder with far too much in it
            raise SoundSetError(_("There are too many files in this folder. Choose the folder "
                                  "of the sound set itself."), "unsupported")
    return out


def _head(path, n=64):
    try:
        with open_file(path, "rb") as f:
            return f.read(n)
    except OSError:
        return b""


open_file = open        # open() below is the package's own


# Files recognised only to say why they cannot be used.
_REFUSED = {
    ".cpf": "protected", ".cpi": "protected", ".ppi": "protected", ".ppf": "protected",
    ".vce": "rom_only", ".rgt": "rom_only", ".reg": "rom_only",
    ".yep": "unsupported", ".gig": "unsupported", ".nki": "unsupported", ".nkx": "protected",
    ".x3a": "unsupported", ".x6a": "unsupported", ".x7l": "unsupported", ".x8l": "unsupported",
}


def _refusal(path):
    """A SoundSetError saying why, or None for a file that is simply unknown."""
    name = os.path.basename(path)
    code = _REFUSED.get(os.path.splitext(name)[1].lower())
    if code == "protected":
        return protected(name)
    if code == "rom_only":
        # Translators: a file with keyboard settings; {name} is the file
        return SoundSetError(_("{name} only holds settings for sounds built into the keyboard, "
                               "not the sounds themselves.").format(name=name), code)
    if code:
        # Translators: a file of a kind that is known, but whose contents cannot be read
        return SoundSetError(_("{name} is a kind of sound file that Maqamusic cannot read "
                               "yet.").format(name=name), code)
    return None


def _identify(path, files):
    """(format id, reason). files: what lies in the folder, or [path]."""
    if not os.path.isdir(path):
        ext = os.path.splitext(path)[1].lower()
        head = _head(path)
        if not head:
            # Translators: a file with nothing in it
            return "", _("The file is empty or cannot be read.")
        if ext == ".ksc" or head[:4] in (b"MSP1", b"SMP1"):
            return "korg_ksf", ""
        if yamahastyle.is_style(_head(path, 4096)) or (head[:4] == b"MThd" and ext in yamahastyle.EXT):
            return "yamaha_style", ""
        if yamahavoice.is_voice(head) or ext == yamahavoice.LIBRARY:
            return "yamaha_voice", ""
        why = _refusal(path)
        if why is not None:
            return "", str(why)
        # Translators: a file is not any kind of keyboard sound that can be read
        return "", _("This is not a keyboard sound file that Maqamusic can read.")
    exts = {os.path.splitext(f)[1].lower() for f in files}
    if exts & {".pcg", ".pcm", ".prf"} and any(korgpa.is_korf(_head(f)) for f in files):
        return "korg_pa", ""
    if exts & {".kmp", ".ksc", ".ksf"}:
        return "korg_ksf", ""
    if exts & set(yamahavoice.EXT):
        return "yamaha_voice", ""
    if exts & set(yamahastyle.EXT):
        return "yamaha_style", ""
    if ".wav" in exts:
        return "wav_folder", ""
    refused = [f for f in files if _refusal(f) is not None]
    if refused:
        return "", str(_refusal(refused[0]))
    # Translators: a folder holds no keyboard sounds that can be read
    return "", _("There are no keyboard sounds in this folder that Maqamusic can read.")


def _is_zip(path):
    return _head(path, 4) == b"PK\3\4"


def detect(path):
    """(format id, reason); the id is "" when nothing here can read it."""
    try:
        if not os.path.exists(path):
            return "", _("The file {name} is missing.").format(name=os.path.basename(path))
        if os.path.isdir(path):
            return _identify(path, _walk(path))
        if _is_zip(path):
            with zipfile.ZipFile(path) as z:
                return _identify_zip(z.namelist())
        return _identify(path, [path])
    except SoundSetError as e:
        return "", str(e)
    except (OSError, zipfile.BadZipFile, ValueError, struct.error):
        return "", str(damaged(os.path.basename(path)))


def _identify_zip(names):
    exts = {os.path.splitext(n)[1].lower() for n in names}
    if exts & {".pcg", ".pcm", ".prf"} and exts & {".kmp", ".pcg", ".sty"}:
        return "korg_pa", ""
    if exts & {".kmp", ".ksc", ".ksf"}:
        return "korg_ksf", ""
    if exts & set(yamahavoice.EXT):
        return "yamaha_voice", ""
    if exts & set(yamahastyle.EXT):
        return "yamaha_style", ""
    if ".wav" in exts:
        return "wav_folder", ""
    return "", _("There are no keyboard sounds in this folder that Maqamusic can read.")


class _Context(object):
    """Progress, cancelling and warnings, for the readers."""

    def __init__(self, root, progress, cancelled):
        self.root, self._progress, self._cancelled = root, progress, cancelled
        self.warnings = []

    def step(self, done, total, label=""):
        if self._cancelled is not None and self._cancelled():
            raise Cancelled()
        if self._progress is not None:
            self._progress(done, total, label)

    def warn(self, sentence):
        if sentence not in self.warnings and len(self.warnings) < 50:
            self.warnings.append(sentence)

    def rel(self, path):
        return os.path.relpath(path, self.root).replace("\\", "/")


def _unzip(path, ctx):
    """Unpacks into a folder of its own, never outside it, and never endlessly."""
    folder = tempfile.mkdtemp(prefix="maqamusic-set-")
    try:
        with zipfile.ZipFile(path) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            total = sum(i.file_size for i in infos)
            if len(infos) > MAX_FILES or total > MAX_UNPACKED:
                # Translators: a zip archive is too big to open
                raise SoundSetError(_("This archive is too large."), "unsupported")
            if total > shutil.disk_usage(folder).free - (200 << 20):
                # Translators: no room on the disk to unpack or convert sounds
                raise SoundSetError(_("There is not enough free space on the disk."), "io")
            done = 0
            for i in infos:
                if i.flag_bits & 1:
                    # Translators: a zip archive asks for a password
                    raise SoundSetError(_("This archive is locked with a password. Unpack it "
                                          "first, then open the folder."), "protected")
                parts = [p for p in i.filename.replace("\\", "/").split("/")
                         if p not in ("", ".", "..")]
                parts = [export.safe_name(p, "file") if len(p) > 60 or set(p) & set('<>:"|?*')
                         else p.rstrip(" .") or "file" for p in parts]
                if not parts:
                    continue
                target = os.path.join(folder, *parts)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                left = i.file_size
                with z.open(i) as src, open_file(target, "wb") as dst:
                    while left > 0:
                        block = src.read(min(1 << 20, left))
                        if not block:
                            break
                        dst.write(block)
                        left -= len(block)
                        done += len(block)
                        ctx.step(done, total, parts[-1])
        return folder
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def _stamp(path):
    """Changes when a file, or anything in a folder, changes."""
    h = hashlib.sha1(("%d|%s" % (VERSION, os.path.normcase(os.path.abspath(path)))).encode(
        "utf-8", "surrogatepass"))
    for f in (_walk(path) if os.path.isdir(path) else [path]):
        try:
            st = os.stat(f)
        except OSError:
            continue
        h.update(("|%s|%d|%d" % (os.path.basename(f), st.st_size, st.st_mtime_ns)).encode(
            "utf-8", "surrogatepass"))
    return h.hexdigest()


class SoundSet(object):
    def __init__(self, path, format_id, items, warnings, unpacked, stamp):
        self.path, self.format, self.items = path, format_id, items
        self.format_name = _NAMES.get(format_id, format_id)
        base = os.path.basename(os.path.abspath(path))
        self.name = base if os.path.isdir(path) and not base.lower().endswith((".set", ".kst")) \
            else os.path.splitext(base)[0]
        self.warnings = warnings
        self._unpacked, self._stamp = unpacked, stamp
        self._ids = {i.id: i for i in items}

    def find(self, id):
        return self._ids.get(id)

    def program(self, item):
        """The layers and zones of a program or kit."""
        if item.problem:
            raise SoundSetError(item.problem, "unsupported")
        if item.kind == "style":
            # Translators: a style was used where an instrument is needed
            raise SoundSetError(_("This is a style, not an instrument."), "unsupported")
        return _guard(item.load, item.name)

    def style(self, item):
        if item.problem:
            raise SoundSetError(item.problem, "unsupported")
        if item.kind != "style":
            # Translators: an instrument was used where a style is needed
            raise SoundSetError(_("This is an instrument, not a style."), "unsupported")
        return _guard(item.load, item.name)

    def _export(self, write, ext, item, folder, progress, cancelled):
        if folder is not None:
            program = self.program(item)
            return _guard(lambda: write(program, folder, progress, cancelled), item.name)
        key = hashlib.sha1((self._stamp + "|" + item.id + "|" + ext).encode(
            "utf-8", "surrogatepass")).hexdigest()[:24]
        home = os.path.join(_cache[0], key)

        def ready():
            try:
                return next((os.path.join(home, n) for n in os.listdir(home)
                             if n.endswith(ext)), None)
            except OSError:
                return None
        with _cache_lock:
            done = ready()
            if done:
                return done
            program = self.program(item)
            # Written beside its place and moved when whole, so that a stop or a
            # crash half-way never leaves something that looks finished.
            work = home + ".part"
            shutil.rmtree(work, ignore_errors=True)
            try:
                _guard(lambda: write(program, work, progress, cancelled), item.name)
                shutil.rmtree(home, ignore_errors=True)
                os.replace(work, home)
            except OSError as e:
                raise _disk(e)
            finally:
                shutil.rmtree(work, ignore_errors=True)
            return ready()

    def export_sfz(self, item, folder=None, progress=None, cancelled=None):
        return self._export(export.write_sfz, ".sfz", item, folder, progress, cancelled)

    def export_sf2(self, item, folder=None, progress=None, cancelled=None):
        return self._export(export.write_sf2, ".sf2", item, folder, progress, cancelled)

    def close(self):
        folder, self._unpacked = self._unpacked, None
        if folder:
            shutil.rmtree(folder, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.close()


def _disk(e):
    # Translators: reading or writing sounds failed; {reason} comes from Windows
    return SoundSetError(_("The disk reported a problem: {reason}").format(
        reason=e.strerror or e), "io")


def _guard(work, name):
    """Damaged files may break a reader in any way. The user gets a sentence."""
    try:
        return work()
    except SoundSetError:
        raise
    except OSError as e:
        raise _disk(e) from e
    except (struct.error, ValueError, IndexError, KeyError, TypeError, OverflowError,
            ZeroDivisionError, EOFError, MemoryError, RecursionError, zlib.error,
            zipfile.BadZipFile, NotImplementedError, AttributeError, RuntimeError) as e:
        raise damaged(name) from e


def _read(ctx, format_id, path, files):
    if format_id == "korg_ksf":
        return korgksf.items(ctx, path, files)
    if format_id == "korg_pa":
        return korgpa.items(ctx, path, files)
    if format_id == "yamaha_voice":
        if path.lower().endswith(yamahavoice.LIBRARY):
            files = yamahavoice.listed(path)
        voices = [f for f in files if yamahavoice.is_voice(_head(f, 8))]
        out, own = [], {}
        for n, f in enumerate(voices):
            ctx.step(n, len(voices), os.path.basename(f))
            out.append(yamahavoice.item(ctx, f))
            if not out[-1].problem:
                own.setdefault(yamahavoice.slot(f), out[-1].id)
        return out + [yamahastyle.item(ctx, f, own) for f in files
                      if f.lower().endswith(yamahastyle.EXT) and _head(f, 4) == b"MThd"]
    if format_id == "yamaha_style":
        return [yamahastyle.item(ctx, f) for f in files
                if f.lower().endswith(yamahastyle.EXT) and _head(f, 4) == b"MThd" or f == path]
    return wavset.items(ctx, path, files)


def open(path, progress=None, cancelled=None):
    """SoundSet of a file, a folder or a .zip that holds one."""
    name = os.path.basename(path)
    if not os.path.exists(path):
        raise SoundSetError(_("The file {name} is missing.").format(name=name), "missing")

    def work():
        ctx = _Context(path if os.path.isdir(path) else os.path.dirname(path),
                       progress, cancelled)
        unpacked, where = None, path
        if os.path.isfile(path) and _is_zip(path):
            unpacked = where = ctx.root = _unzip(path, ctx)
        try:
            files = _walk(where) if os.path.isdir(where) else [path]
            format_id, reason = _identify(where, files)
            if not format_id:
                raise _refusal(path) or SoundSetError(reason, "unsupported")
            if not os.path.isdir(where) and format_id == "korg_ksf":
                files = _walk(os.path.dirname(os.path.abspath(where)))      # its samples
            items = _read(ctx, format_id, where, files)
            if not items:
                raise SoundSetError(ctx.warnings[0] if ctx.warnings else
                                    _("There are no sounds in this file."), "empty")
            seen = {}
            for i in items:                     # ids must be unique to be of use
                n = seen[i.id] = seen.get(i.id, 0) + 1
                if n > 1:
                    i.id = "%s~%d" % (i.id, n)
            return SoundSet(path, format_id, items, ctx.warnings, unpacked, _stamp(path))
        except BaseException:
            if unpacked:
                shutil.rmtree(unpacked, ignore_errors=True)
            raise
    return _guard(work, name)
