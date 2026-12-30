import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class LoggingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="sr7410-logs-")
        self.root = Path(self.temp.name)
        for name in ("log-writer.sh", "run-logged.sh"):
            path = self.root / name
            path.write_bytes((ROOT / "router" / name).read_bytes())
            path.chmod(0o700)
        self.log = self.root / "daemon.log"

    def tearDown(self):
        self.temp.cleanup()

    def writer(self, data, limit=1024):
        return subprocess.run([str(self.root / "log-writer.sh"), str(self.log), str(limit)],
                              input=data, capture_output=True, timeout=10)

    def test_rotation_limits_bytes_and_keeps_latest_unicode_record(self):
        data = "".join(f"日志 {i:05d} " + "x" * 120 + "\n" for i in range(5000)).encode()
        result = self.writer(data)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"04999", self.log.read_bytes())
        self.assertTrue(Path(str(self.log) + ".1").is_file())
        self.assertTrue(all(p.stat().st_size <= 1024 for p in self.root.glob("*.log*")))
        self.assertFalse(Path(str(self.log) + ".lock").exists())
        self.assertEqual(self.log.stat().st_mode & 0o777, 0o600)

    def test_oversized_record_and_legacy_files_are_bounded(self):
        self.log.write_bytes(b"old" * 5000)
        Path(str(self.log) + ".1").write_bytes(b"older" * 5000)
        result = self.writer(b"x" * (2 * 1024 * 1024))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"[truncated]", self.log.read_bytes())
        self.assertLessEqual(sum(p.stat().st_size for p in self.root.glob("*.log*")), 2048)

    def test_symlinks_unsafe_paths_and_invalid_limits_are_rejected(self):
        sentinel = self.root / "foreign"
        sentinel.write_bytes(b"preserve")
        for target in (self.log, Path(str(self.log) + ".1")):
            target.symlink_to(sentinel)
            self.assertNotEqual(self.writer(b"data\n").returncode, 0)
            self.assertEqual(sentinel.read_bytes(), b"preserve")
            target.unlink()
        for limit in (0, 999999, "invalid"):
            self.assertNotEqual(self.writer(b"data\n", limit).returncode, 0)
        result = subprocess.run([str(self.root / "log-writer.sh"), str(self.root / "unsafe;name"), "1024"],
                                input=b"data\n", capture_output=True)
        self.assertNotEqual(result.returncode, 0)

    def test_two_writers_cannot_own_one_log(self):
        first = subprocess.Popen([str(self.root / "log-writer.sh"), str(self.log), "1024"],
                                 stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            for _ in range(100):
                if Path(str(self.log) + ".lock").exists():
                    break
                time.sleep(0.01)
            self.assertNotEqual(self.writer(b"second\n").returncode, 0)
        finally:
            first.communicate(b"first\n", timeout=5)
        self.assertEqual(self.log.read_bytes(), b"first\n")

    def test_launcher_records_actual_server_pid_and_reaps_logger(self):
        pidfile = self.root / "server.pid"
        actual = self.root / "actual.pid"
        program = self.root / "synthetic-server"
        program.write_text(f'#!/bin/sh\nprintf "%s\\n" "$$" > "{actual}"\n'
                           'i=0\nwhile [ "$i" -lt 100 ]; do echo "synthetic line $i"; i=$((i+1)); done\n'
                           'sleep 1\necho final-record\n')
        program.chmod(0o700)
        child = subprocess.Popen([str(self.root / "run-logged.sh"), str(pidfile), str(self.log),
                                  "1024", str(program)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stdout, stderr = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 0, stderr)
        self.assertEqual(pidfile.read_text(), actual.read_text())
        self.assertIn(b"final-record", self.log.read_bytes())
        self.assertFalse(Path(str(pidfile) + ".launch.lock").exists())
        self.assertFalse(Path(str(self.log) + ".lock").exists())

    def test_launcher_will_not_replace_a_live_pid(self):
        pidfile = self.root / "server.pid"
        pidfile.write_text(str(os.getpid()) + "\n")
        result = subprocess.run([str(self.root / "run-logged.sh"), str(pidfile), str(self.log),
                                 "1024", "/bin/sh", "-c", "echo should-not-run"], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(pidfile.read_text().strip(), str(os.getpid()))
        self.assertFalse(self.log.exists())

    def test_listener_exit_releases_reader_even_if_a_session_keeps_pipe_open(self):
        pidfile = self.root / "server.pid"
        descendant = self.root / "session.pid"
        program = self.root / "listener"
        program.write_text(f'#!/bin/sh\nsleep 30 &\nprintf "%s\\n" "$!" > "{descendant}"\necho listener-exiting\n')
        program.chmod(0o700)
        child = subprocess.Popen([str(self.root / "run-logged.sh"), str(pidfile), str(self.log),
                                  "1024", str(program)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            _, stderr = child.communicate(timeout=5)
            self.assertEqual(child.returncode, 0, stderr)
            self.assertFalse(Path(str(pidfile) + ".launch.lock").exists())
            self.assertFalse(Path(str(self.log) + ".lock").exists())
            self.assertNotIn(b"__SR7410_LOG_END_", self.log.read_bytes())
        finally:
            if descendant.exists():
                try:
                    os.kill(int(descendant.read_text()), 15)
                except ProcessLookupError:
                    pass


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="sr7410-diag-")
        self.root = Path(self.temp.name)
        self.base = self.root / "Plugin/sr7410-larktun"
        self.run = self.root / "var/sr7410-larktun"
        self.proc = self.root / "proc"
        for path in (self.base, self.run, self.proc / "99", self.root / "tools",
                     self.proc / "sys/net/netfilter"):
            path.mkdir(parents=True, exist_ok=True)
        self.script = self.base / "diagnostics.sh"
        text = (ROOT / "router/larktun/diagnostics.sh").read_text()
        text = re.sub(r"(?<![A-Za-z0-9_/])/(?:Plugin|var|proc)\b",
                      lambda m: str(self.root) + m.group(), text)
        self.script.write_text(text)
        self.script.chmod(0o700)
        writer = self.base / "log-writer.sh"
        writer.write_bytes((ROOT / "router/log-writer.sh").read_bytes())
        writer.chmod(0o700)
        self.free = self.root / "free-kib"
        self.free.write_text("7000\n")
        df = self.root / "tools/df"
        df.write_text(f'#!/bin/sh\necho "Filesystem blocks used available percent mount"\n'
                      f'printf "fixture 10000 3000 %s 30%% fixture\\n" "$(cat {self.free})"\n')
        df.chmod(0o700)
        self.env = dict(os.environ, PATH=str(df.parent) + os.pathsep + os.environ["PATH"])
        (self.proc / "meminfo").write_text("MemAvailable: 333000 kB\nSUnreclaim: 127000 kB\nSlab: 134000 kB\n")
        (self.proc / "stat").write_text("cpu 100 0 50 200 10 0 5 0 0 0\n")
        (self.proc / "uptime").write_text("300.12 400.50\n")
        (self.proc / "loadavg").write_text("0.50 0.40 0.30 1/20 99\n")
        (self.proc / "99/comm").write_text("larktund\n")
        (self.proc / "99/status").write_text("VmRSS: 38000 kB\nThreads: 6\n")
        (self.proc / "sys/net/netfilter/nf_conntrack_count").write_text("150\n")
        (self.run / "larktund.pid").write_text("99\n")
        (self.run / "daemon.log").write_bytes(b"public synthetic log\n")

    def tearDown(self):
        self.temp.cleanup()

    def sample(self):
        return subprocess.run([str(self.script), "sample"], capture_output=True, env=self.env, timeout=10)

    def test_only_numeric_metrics_and_private_permissions(self):
        (self.base / "secret-state").write_text("synthetic-secret-must-not-appear")
        result = self.sample()
        self.assertEqual(result.returncode, 0, result.stderr)
        directory = self.base / "diagnostics"
        line = (directory / "metrics.log").read_text().strip()
        values = dict(field.split("=", 1) for field in line.split())
        self.assertEqual(values["avail"], "333000")
        self.assertEqual(values["rss"], "38000")
        self.assertEqual(values["cpu"], "365")
        self.assertEqual(values["idle"], "210")
        self.assertTrue(all(re.fullmatch(r"[0-9.]+", v) for v in values.values()))
        self.assertLess(len(line), 384)
        self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual((directory / "metrics.log").stat().st_mode & 0o777, 0o600)

    def test_low_flash_pauses_without_creating_or_growing_records(self):
        self.free.write_text("4000\n")
        self.assertEqual(self.sample().returncode, 0)
        self.assertFalse((self.base / "diagnostics").exists())
        self.free.write_text("7000\n")
        self.assertEqual(self.sample().returncode, 0)
        path = self.base / "diagnostics/metrics.log"
        before = path.read_bytes()
        self.free.write_text("4200\n")
        self.assertEqual(self.sample().returncode, 0)
        self.assertEqual(path.read_bytes(), before)
        self.assertIn("paused", (self.run / "diagnostics.status").read_text())

    def test_stock_proc_counter_without_final_newline(self):
        (self.proc / "sys/net/netfilter/nf_conntrack_count").write_bytes(b"157")
        result = self.sample()
        self.assertEqual(result.returncode, 0, result.stderr)
        line = (self.base / "diagnostics/metrics.log").read_text()
        self.assertIn("ct=157\n", line)

    def test_records_rotate_under_128_kib_and_reject_foreign_directory(self):
        self.assertEqual(self.sample().returncode, 0)
        directory = self.base / "diagnostics"
        (directory / "metrics.log").write_bytes(b"0" * 65530)
        (directory / "metrics.log.1").write_bytes(b"older" * 10000)
        self.assertEqual(self.sample().returncode, 0)
        self.assertLessEqual(sum(p.stat().st_size for p in directory.glob("metrics.log*")), 131072)
        (directory / "OWNER").write_text("someone-else\n")
        before = (directory / "metrics.log").read_bytes()
        self.assertEqual(self.sample().returncode, 0)
        self.assertEqual((directory / "metrics.log").read_bytes(), before)
