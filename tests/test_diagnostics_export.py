from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest

from sr7410.larktun import export_diagnostics

RECORD = (b"v=1 t=1000 up=300 avail=333000 unrec=127000 slab=134000 cpu=365 idle=210 "
          b"load=0.50 rss=38000 threads=6 log=100 varfree=26000 flashfree=7000 ct=150\n")


class DiagnosticSSH:
    def __init__(self, data):
        self.data = data
        self.calls = []

    def run(self, command, timeout=30):
        self.calls.append(command)
        if command.startswith("if test -f") and "/metrics.log;" in command:
            return b"yes\n"
        return b""

    def read(self, path, limit):
        if len(self.data) > limit:
            raise ValueError("Unexpected remote file size")
        return self.data


class DiagnosticsExportTests(unittest.TestCase):
    def test_export_only_bounded_numeric_records(self):
        ssh = DiagnosticSSH(RECORD)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "export"
            with redirect_stdout(io.StringIO()):
                export_diagnostics(ssh, output)
            self.assertEqual((output / "metrics.log").read_bytes(), RECORD)
            self.assertEqual((output / "metrics.log").stat().st_mode & 0o777, 0o600)
            self.assertEqual(output.stat().st_mode & 0o777, 0o700)
            self.assertTrue(any("diagnostics-write.lock" in command and "trap" in command for command in ssh.calls))
            self.assertTrue(ssh.calls[-1].startswith("rm -rf /var/"))

    def test_private_extra_fields_and_oversized_files_are_rejected(self):
        for data in (RECORD + b"private account data\n", RECORD.replace(b"ct=150", b"address=192.168.1.1"),
                     RECORD.replace(b"ct=150", b"hostname=123"), RECORD + b"0" * 65536):
            with self.subTest(size=len(data)), tempfile.TemporaryDirectory() as directory:
                ssh = DiagnosticSSH(data)
                output = Path(directory) / "export"
                with self.assertRaises(ValueError):
                    export_diagnostics(ssh, output)
                self.assertFalse(output.exists())
                self.assertTrue(ssh.calls[-1].startswith("rm -rf /var/"))
