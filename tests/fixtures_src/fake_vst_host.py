# -*- coding: utf-8 -*-
"""The real helper loop with a pretend audio engine behind it, so that the pipe,
the threads and the failure handling can be tested on any machine."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "..", "globalPlugins", "maqamKeyboard"))
import nativehost


class FakeEngine(nativehost.NativeEngine):
    def __init__(self):
        super(FakeEngine, self).__init__()
        self.log = []

    def load(self, dirs=None):
        self.ready = True
        return dict(self.status(), bits=32)

    def vst_load_instrument(self, path, replace=None):
        name = os.path.basename(path)       # test folders carry the test's name
        if "slow" in name:
            time.sleep(1.0)
        if "hang" in name:
            time.sleep(60)
        if "crash" in name:
            os._exit(3)
        print("a plug-in prints", '{"ok": false, "id_": 1}')
        os.write(1, b"straight to the descriptor\n")
        return {"ok": True, "id": 1, "info": {"name": path}, "params": [],
                "programs": []}

    def vst_note(self, *args):
        self.log.append(["note"] + list(args))
        return {"ok": True}

    def vst_pitch_wheel(self, vid, semitones):
        if semitones == 99:
            time.sleep(60)
        self.log.append(["wheel", vid, semitones])
        return {"ok": True}

    def vst_params(self, vid):
        return self.log


if __name__ == "__main__":
    nativehost.serve(FakeEngine(), *nativehost._private_pipes())
    os._exit(0)
