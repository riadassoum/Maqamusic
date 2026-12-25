# -*- coding: UTF-8 -*-
"""A Studio for tests, with its own little event loop instead of a window."""

import os
import queue
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir, "globalPlugins", "maqamKeyboard"))

import enginelink  # noqa: E402
from studio import actions, model  # noqa: E402

FAKE = [sys.executable, "-u", os.path.join(HERE, "fake_engine.py")]


class Bench(object):
    def __init__(self, folder, engine=True, command=None):
        self.queue = queue.Queue()
        self.said = []
        self.link = enginelink.EngineLink(command or FAKE)
        self.folder = str(folder)
        self.studio = self.make()
        if engine:
            self.start()

    def make(self):
        return actions.Studio(self.link, self.folder, say=self.said.append, post=self.queue.put)

    def start(self):
        done = []
        self.studio.start(done.append)
        assert self.until(lambda: done) and done == [True]
        self.settle()

    def until(self, test, seconds=10.0):
        end = time.monotonic() + seconds
        while not test():
            left = end - time.monotonic()
            if left <= 0:
                return False
            try:
                self.queue.get(timeout=min(left, 0.02))()
            except queue.Empty:
                pass
        return True

    def ask(self, method, params=None):
        reply = self.link.request(method, params or {})
        assert self.until(lambda: reply.done)
        return reply.wait(0)

    def settle(self):
        """Wait until the engine answered everything asked so far."""
        for _i in range(4):         # an answer may lead to another question
            self.ask("device.status")
            while not self.queue.empty():
                self.queue.get()()

    def dump(self):
        self.settle()
        return self.ask("test.dump")

    def close(self):
        self.link.stop(5)


def melody(studio, notes, length=4.0, pos=0.0, name="Oud"):
    """A track with one item; notes are (p, len, key, cents[, vel])."""
    studio.add_track(name)
    c = model.Clip(model.Take("midi"), pos, length)
    c.take.notes = [model.Note(*n) for n in notes]
    t = studio.project.track(studio.track_id)
    t.clips.append(c)
    studio.item_id, studio.selected = c.id, {c.id}
    studio.history.commit("test")
    return t, c


def recording(studio, seconds=4.0, pos=0.0, name="Voice", file="/tmp/none.wav"):
    studio.add_track(name)
    take = model.Take("audio", name)
    take.file, take.seconds = file, seconds
    c = model.Clip(take, pos, studio.project.beats_after(pos, seconds))
    t = studio.project.track(studio.track_id)
    t.clips.append(c)
    studio.item_id, studio.selected = c.id, {c.id}
    studio.history.commit("test")
    return t, c
