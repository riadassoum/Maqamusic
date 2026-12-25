# -*- coding: utf-8 -*-
"""Shared pieces of the Windows tests: pinned downloads and a results list."""

import hashlib
import json
import os
import sys
import time
import traceback
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))


def fetch(name, folder):
    """Download a pinned file and refuse it unless its SHA-256 matches."""
    with open(os.path.join(HERE, "downloads.json"), encoding="utf-8") as f:
        entry = json.load(f)[name]
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, entry["url"].rsplit("/", 1)[1])
    if not os.path.isfile(path):
        for attempt in range(3):
            try:
                urllib.request.urlretrieve(entry["url"], path + ".part")
                break
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(5)
        os.replace(path + ".part", path)
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != entry["sha256"]:
        os.remove(path)
        raise SystemExit("%s: SHA-256 is %s, expected %s"
                         % (name, digest.hexdigest(), entry["sha256"]))
    print("%s: SHA-256 verified (%s)" % (name, entry["hash_source"]))
    return path


def fetch_unzipped(name, folder):
    path = fetch(name, folder)
    out = os.path.join(folder, name)
    if not os.path.isdir(out):
        with zipfile.ZipFile(path) as z:
            z.extractall(out)
    return out


class Skip(Exception):
    """Raised by a check that does not apply to this build."""


# the runner prints in a Western code page; speech can be Arabic
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


class Results:
    def __init__(self, title):
        self.title = title
        self.rows = []

    def add(self, name, state, detail=""):
        detail = str(detail)
        self.rows.append({"name": name, "state": state, "detail": detail})
        print("%-4s %s%s" % (state.upper(), name, ": " + detail if detail else ""),
              flush=True)

    def check(self, name, fn, *args):
        """Run fn; its return value is the detail. Exceptions are failures."""
        try:
            self.add(name, "pass", fn(*args) or "")
            return True
        except Skip as e:
            self.add(name, "skip", e)
        except AssertionError as e:
            self.add(name, "fail", e or traceback.format_exc(limit=-1))
        except Exception:
            self.add(name, "fail", traceback.format_exc(limit=-3))
        return False

    def finish(self, folder):
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "results.json"), "w", encoding="utf-8") as f:
            json.dump({"title": self.title, "rows": self.rows}, f, indent=1,
                      ensure_ascii=False)
        count = {s: sum(r["state"] == s for r in self.rows)
                 for s in ("pass", "fail", "skip", "info")}
        head = "%s: %d passed, %d failed, %d skipped" % (
            self.title, count["pass"], count["fail"], count["skip"])
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as f:
                f.write("### %s\n\n| Check | Result | Detail |\n|---|---|---|\n" % head)
                for r in self.rows:
                    d = r["detail"].replace("|", "\\|").replace("\n", "<br>")
                    f.write("| %s | %s | %s |\n" % (r["name"], r["state"], d[:900]))
                f.write("\n")
        print("\n" + head)
        return 1 if count["fail"] else 0


def wait_for(what, fn, timeout=10.0, every=0.1):
    """Poll fn until it is true; say what was missing when it never is."""
    end = time.monotonic() + timeout
    value = None
    while time.monotonic() < end:
        value = fn()
        if value:
            return value
        time.sleep(every)
    raise AssertionError("%s did not happen within %g s (last value %r)"
                         % (what, timeout, value))
