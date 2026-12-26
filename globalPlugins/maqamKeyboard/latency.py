# -*- coding: UTF-8 -*-
"""How long a key takes to become a sound: the setting, the report and the test.

    MODES                       [(id, name, explanation)] for the setting
    connect(board, link, load, save, say)
                                once at start: lets the board use the setting and
                                look for the engine. load(name) -> str and
                                save(name, str) are the add-on's configuration,
                                names "latencyMode" and "latencyDevices";
                                say(sentence) may be called on any thread.
                                Returns the Settings
    settings.mode = id          after this call board.reopen()
    settings.params()           for the engine's device.open
    settings.learn(status)      remember what a device turned out to need
    news(name, data)            a sentence for a device event, or ""
    report(link, board, done)   done(sentences); returns at once
    DeviceTest(link, board, settings, say, done).start() / .cancel()

Nothing here knows NVDA or wx. Sentences go to whoever asked.
"""

import json
import threading
import time

try:
    import addonHandler
    addonHandler.initTranslation()
except Exception:
    def _(s):
        return s

AUTO, LOWEST, BALANCED, SAFEST = "auto", "lowest", "balanced", "safest"

MODES = [
    # Translators: a choice of the setting "Latency", the delay from key to sound.
    (AUTO, _("Automatic (recommended)"),
     # Translators: explains the automatic latency setting.
     _("Starts short, and queues a little more by itself if the sound crackles on "
       "this computer.")),
    # Translators: a choice of the setting "Latency".
    (LOWEST, _("Lowest"),
     # Translators: explains the lowest latency setting.
     _("The shortest your sound card allows, and without Windows' own sound effects "
       "where the driver permits it, so the sound may be plainer than usual.")),
    # Translators: a choice of the setting "Latency".
    (BALANCED, _("Balanced"),
     # Translators: explains the balanced latency setting.
     _("About ten milliseconds in reserve. For computers that do much else meanwhile.")),
    # Translators: a choice of the setting "Latency".
    (SAFEST, _("Safest"),
     # Translators: explains the safest latency setting.
     _("About thirty milliseconds in reserve, in the ordinary Windows way. For when "
       "everything else crackles.")),
]

# What the engine's device.open takes. "queue" is in milliseconds.
_PARAMS = {
    AUTO: {"queue": 5.0},
    LOWEST: {"queue": 0.0, "raw": True},
    BALANCED: {"queue": 10.0, "blockMs": 5.0},
    SAFEST: {"queue": 30.0, "classic": True},
}


class Settings(object):
    KEEP = 12                   # devices remembered

    def __init__(self, load, save):
        self._load, self._save = load, save
        self._lock = threading.Lock()

    @property
    def mode(self):
        try:
            m = str(self._load("latencyMode") or AUTO)
        except Exception:
            m = AUTO
        return m if m in _PARAMS else AUTO

    @mode.setter
    def mode(self, value):
        self._save("latencyMode", value if value in _PARAMS else AUTO)

    def _devices(self):
        try:
            d = json.loads(self._load("latencyDevices") or "{}")
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    def params(self, device_id=""):
        """The default device's number is used while its id is not known yet."""
        p = dict(_PARAMS[self.mode])
        ms = p.pop("blockMs", None)
        known = self._devices().get(device_id or "last") or {}
        if ms:
            p["block"] = int(known.get("rate", 48000) * ms / 1000.0)
        if self.mode in (AUTO, LOWEST):
            entry = known.get(self.mode)
            if isinstance(entry, dict):
                p["queue"] = max(p["queue"], float(entry.get("queue", 0.0)))
                if entry.get("block"):
                    p["block"] = int(entry["block"])
                if entry.get("classic"):
                    p["classic"] = True
        return p

    def learn(self, status, exact=False, classic=None):
        """Keep the queue a device needs. exact: also when that is less than before,
        because it was measured (DeviceTest)."""
        rate = status.get("rate") or 0
        if self.mode not in (AUTO, LOWEST) or not rate or status.get("type") != "wasapi":
            return
        queue = float(status.get("latencyMs") or 0.0)
        with self._lock:
            d = self._devices()
            key = status.get("id") or "last"
            entry = dict(d.pop(key, None) or {})
            entry["rate"] = int(rate)
            old = entry.get(self.mode) or {}
            before = old.get("queue", 0.0)
            entry[self.mode] = {"queue": round(queue if exact else max(queue, before), 2),
                                "block": int(status.get("block") or 0)}
            if (old.get("classic") if classic is None else classic):
                entry[self.mode]["classic"] = True
            d[key] = entry
            d["last"] = entry
            while len(d) > self.KEEP:
                d.pop(next(k for k in d if k != "last"))
            self._save("latencyDevices", json.dumps(d, separators=(",", ":")))


def connect(board, link, load, save, say):
    settings = Settings(load, save)

    def heard(name, data):
        if name in ("device.tuned", "device.recovered"):
            settings.learn(data)
        text = news(name, data)
        if text:
            say(text)
    board.device_params = settings.params
    board.on_event = heard
    board.start(link)
    return settings


def _ms(x):
    """A number of milliseconds fit to be spoken."""
    return "%d" % round(x) if x >= 10 else ("%.1f" % x).rstrip("0").rstrip(".")


def is_bluetooth(name):
    n = (name or "").lower()
    return any(w in n for w in ("bluetooth", "hands-free", "airpods", "buds", " bt "))


def news(name, data):
    """What to say when the engine tells something about the device, or ""."""
    if name == "device.tuned":
        # Translators: spoken when the sound crackled and the delay was raised a little
        # by itself. {ms} is a number of milliseconds.
        return _("The sound broke up, so I now keep {ms} milliseconds in reserve.").format(
            ms=_ms(data.get("latencyMs") or 0))
    return ""


def describe(status, live, board_live):
    """Sentences about the present delay. status: device.status, live: the answer
    to live.board stat."""
    if not status.get("open") or not board_live:
        # Translators: latency report when the add-on's own slower players are at work.
        return [_("The audio engine is not playing at the moment. Maqamusic is using its "
                  "own players, which take about 60 to 110 milliseconds. Switch the "
                  "keyboard on and ask again.")]
    out = []
    key = live.get("key") or {}
    queue = float(status.get("latencyMs") or 0.0)
    after = float(status.get("afterMs") or 0.0)
    measured = float(status.get("measuredMs") or 0.0)
    conv = float(live.get("converterMs") or 0.0)
    # A note begins at the front of the block it is put in, so the block itself is
    # not in its way.
    block = 1000.0 * float(status.get("block") or 0) / float(status.get("rate") or 48000)
    card = max(0.0, (measured if measured > 0 else queue + after) - block)
    if key.get("n"):
        total = float(key["ms"]) + conv + card
        # Translators: latency report. {ms} is a number of milliseconds.
        out.append(_("From key to sound card: {ms} milliseconds.").format(ms=_ms(total)))
        out.append(
            # Translators: latency report: the first part of the delay.
            _("Of that, Maqamusic took {ms} on average and {most} at most over {n} notes.").format(
                ms=_ms(float(key["ms"]) + conv), most=_ms(float(key["maxMs"]) + conv),
                n=int(key["n"])))
        if measured > 0:
            # Translators: latency report: the last part of the delay.
            out.append(_("Windows and the sound card took {ms}, by the card's own clock.").format(
                ms=_ms(card)))
        else:
            # Translators: latency report: the last part of the delay.
            out.append(_("Windows and the sound card take {ms}, by their own account.").format(
                ms=_ms(card)))
    else:
        # Translators: latency report before any note was played.
        out.append(_("The sound card is {ms} milliseconds behind. Play a few notes and ask "
                     "again for the whole way from key to sound.").format(ms=_ms(card + conv)))
    path = status.get("path")
    if path == "low-latency":
        # Translators: latency report. {block} is a number of milliseconds.
        out.append(_("The card works in steps of {block} milliseconds, the fast way.").format(
            block=_ms(1000.0 * status["block"] / status["rate"])))
    elif path == "exclusive":
        # Translators: latency report.
        out.append(_("The device is used exclusively."))
    elif path == "standard":
        # Translators: latency report. {block} is a number of milliseconds.
        out.append(_("The driver offers nothing shorter than steps of {block} milliseconds.").format(
            block=_ms(1000.0 * status["block"] / status["rate"])))
    n = int(status.get("xruns") or 0)
    if n:
        # Translators: latency report. {n} is how often the sound had a gap.
        out.append(_("The sound broke up {n} times since the device was opened.").format(n=n))
    if status.get("name"):
        # Translators: latency report. {name} is the sound device.
        out.append(_("Device: {name}.").format(name=status["name"]))
    if is_bluetooth(status.get("name")):
        # Translators: latency report for wireless headphones.
        out.append(_("This looks like a Bluetooth device. Those add 100 to 300 milliseconds of "
                     "their own, which nothing here can shorten: use a cable for playing."))
    return out


def report(link, board, done):
    """Ask the engine and hand done() the sentences, on another thread."""
    def run():
        status, live = {}, {}
        try:
            if board.live:
                status = link.request("device.status", {}).wait(3.0)
                live = link.request("live.board", {"o": "stat"}).wait(3.0)
                # Asking starts the count afresh; asked twice, tell the same again.
                if (live.get("key") or {}).get("n"):
                    board.last_key = live["key"]
                elif getattr(board, "last_key", None):
                    live["key"] = board.last_key
        except Exception:
            status = {}
        if not board.live and getattr(board, "no_device", False):
            done([_("No sound device is open.")])
            return
        done(describe(status, live, board.live))
    threading.Thread(target=run, daemon=True, name="maqamLatencyReport").start()


class DeviceTest(object):
    """Finds the shortest queue this device plays without a gap, by playing soft
    notes on ever longer ones. Takes 10 to 40 seconds. say(sentence) for progress,
    done(sentence) once at the end; both on the test's own thread."""

    SECONDS = 4.0
    PROOF = 6.0

    def __init__(self, link, board, settings, say, done, clock=time.monotonic, sleep=None):
        self._link, self._board, self._settings = link, board, settings
        self._say, self._done = say, done
        self._clock = clock
        self._stop = threading.Event()
        self._sleep = sleep or self._stop.wait

    def start(self):
        t = threading.Thread(target=self._run, daemon=True, name="maqamDeviceTest")
        t.start()
        return t

    def cancel(self):
        self._stop.set()

    def _open(self, queue, block, raw, classic=False):
        p = {"queue": queue, "adaptive": False}
        if classic:
            p["classic"] = True
        if block:
            p["block"] = block
        if raw:
            p["raw"] = True
        return self._link.request("device.open", p).wait(15.0)

    def _gaps(self, seconds):
        """How often the sound broke up while soft notes are played."""
        ask = self._link.request
        before = int(ask("device.status", {}).wait(5.0).get("xruns") or 0)
        bus = 1000000
        self._link.notify("live.board", {"o": "bus", "b": bus, "kind": MIXER_KIND})
        self._link.notify("live.board", {"o": "set", "b": bus, "master": 0.5})
        end = self._clock() + seconds
        n = 0
        # Twelve notes at a time, so that the queue is tried with real work.
        while self._clock() < end and not self._stop.is_set():
            hz = 220.0 * 2.0 ** ((0, 2, 3.5, 5, 7, 9, 10.5, 12)[n % 8] / 12.0)
            for k in range(2):
                self._link.notify("live.board", {
                    "o": "m", "b": bus, "v": 1 + n * 2 + k,
                    "a": [hz * (1 + k), 1.2, 0, 0, 0.05, 0, 0.004, 0, 2.5, 0, 0, 0, 0, 0],
                    "pt": [1, 0.5, 0.3, 0.2]})
            n += 1
            self._sleep(0.15)
        self._link.notify("live.board", {"o": "bye", "b": bus})
        self._sleep(0.5)                    # a gap is certain a third of a second later
        return int(ask("device.status", {}).wait(5.0).get("xruns") or 0) - before

    def _run(self):
        text = ""
        try:
            text = self._find()
        except Exception as e:
            # Translators: the sound device test failed. {reason} is a sentence.
            text = _("The test could not be finished: {reason}").format(reason=e)
        finally:
            self._board.reopen()
        self._done(text)

    def _find(self):
        raw = self._settings.mode == LOWEST
        first = self._open(0.0, 0, raw)
        rate, step = first["rate"], first["block"]
        if first.get("type") != "wasapi":
            # Translators: the sound device test cannot run on this device.
            return _("This device has no adjustable delay.")
        queue = float(first["latencyMs"])
        # Translators: spoken when the sound device test begins.
        self._say(_("Testing {name}. You will hear soft notes for up to 40 seconds.").format(
            name=first.get("name") or ""))
        status, classic = first, False
        while True:
            if self._stop.is_set():
                # Translators: the user stopped the sound device test.
                return _("Test stopped. Nothing was changed.")
            if not self._gaps(self.SECONDS) and not self._stop.is_set():
                if not self._gaps(self.PROOF) and not self._stop.is_set():
                    break
            if self._stop.is_set():
                continue
            before = queue
            queue = max(queue * 1.4, queue + 1000.0 * step / rate)
            if queue > 60.0:
                # Translators: result of the sound device test.
                return _("The sound breaks up on this device whatever is tried, so something else "
                         "is wrong: close other programs, or look for a newer sound driver. "
                         "Nothing was changed.")
            status = self._open(queue, 0, raw)
            # The card's buffer may be too small for this queue in its smallest
            # steps; then the steps must grow with it.
            if status["latencyMs"] < queue - 0.5:
                step = min(step * 2, status.get("maxBlock") or step * 2)
                status = self._open(queue, step, raw)
            if classic or status["latencyMs"] < before + 0.5:
                # As full as the fast way gets; the ordinary one has more room.
                classic = True
                status = self._open(queue, 0, raw, True)
            else:
                queue = float(status["latencyMs"])
        if self._settings.mode not in (AUTO, LOWEST):
            self._settings.mode = AUTO
        self._settings.learn(status, exact=True, classic=classic)
        # Translators: result of the sound device test. {ms} is a number of milliseconds.
        return _("Done. {ms} milliseconds in reserve are enough on this device, and I will use "
                 "that from now on. If NVDA's speech crackles, choose Balanced.").format(
                     ms=_ms(status["latencyMs"]))


MIXER_KIND = 0                  # livesound.MIXER, without importing it
