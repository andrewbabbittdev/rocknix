#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest


HELPER = os.environ["PEANUTS_PROGRESS_HELPER"]
ENV = dict(os.environ, QT_QPA_PLATFORM="offscreen")


def running(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
    except FileNotFoundError:
        return False


def wait_until(predicate):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("timed out waiting for process state")


class PrepareProgressTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = Path(self.tmp.name) / "prepare.log"

    def start(self, code, *args):
        process = subprocess.Popen(
            [HELPER, str(self.log), sys.executable, "-u", "-c", code, *map(str, args)],
            env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        self.addCleanup(lambda: process.poll() is None and process.kill())
        return process

    def test_success_preserves_complete_output(self):
        data = b"stage: gathering the shaders: 10 of 100\nprogress 64 200 translate\npartial"
        process = self.start("import os; os.write(1, %r)" % data)
        _, error = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 0, error)
        self.assertEqual(self.log.read_bytes(), data)

    def test_failure_does_not_report_success(self):
        process = self.start("import sys; print('[RED] example failure', flush=True); sys.exit(7)")
        _, error = process.communicate(timeout=20)
        self.assertNotEqual(process.returncode, 0, error)
        self.assertIn(b"[RED] example failure", self.log.read_bytes())

    def test_unwritable_log_does_not_start_preparation(self):
        self.log = Path(self.tmp.name) / "missing" / "prepare.log"
        marker = Path(self.tmp.name) / "started"
        process = self.start("from pathlib import Path; Path(%r).touch()" % str(marker))
        _, error = process.communicate(timeout=20)
        self.assertNotEqual(process.returncode, 0, error)
        self.assertFalse(marker.exists())

    def test_termination_stops_preparation_and_workers(self):
        child_pid = Path(self.tmp.name) / "child"
        code = ("import os, subprocess, sys, time; "
                "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                "open(sys.argv[1], 'w').write(str(p.pid)); time.sleep(60)")
        process = self.start(code, child_pid)
        wait_until(child_pid.exists)
        pid = int(child_pid.read_text())
        process.send_signal(signal.SIGTERM)
        process.communicate(timeout=10)
        self.assertNotEqual(process.returncode, 0)
        wait_until(lambda: not running(pid))

    def test_parent_exit_stops_preparation(self):
        child_pid = Path(self.tmp.name) / "child"
        code = ("import os, time; open(%r, 'w').write(str(os.getpid())); time.sleep(60)" % str(child_pid))
        starter = (
            "import os, subprocess, sys, time; "
            "p = subprocess.Popen([sys.argv[1], sys.argv[2], sys.executable, '-c', sys.argv[3]], "
            "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
            "print(p.pid, flush=True); "
            "path = sys.argv[4]; "
            "exec('while not os.path.exists(path) or not os.path.getsize(path):\\n time.sleep(0.05)'); "
            "os._exit(0)"
        )
        parent = subprocess.run(
            [sys.executable, "-c", starter, HELPER, str(self.log), code, str(child_pid)],
            env=ENV, capture_output=True, text=True, timeout=10, check=True,
        )
        helper_pid = int(parent.stdout.strip())
        pid = int(child_pid.read_text())
        wait_until(lambda: not running(helper_pid) and not running(pid))


if __name__ == "__main__":
    unittest.main()
