from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from sr7410.router import public_key


class PublicKeyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.pub"
        self.path.write_text("ssh-ed25519 AAAA private-comment\n")

    @patch("sr7410.router.subprocess.run")
    def test_error_reports_status_and_redacts_key(self, run):
        run.return_value = subprocess.CompletedProcess(
            [], 1, "fingerprint private-comment",
            f"{self.path} is not a public key file.\n{self.path.read_text()}")
        with self.assertRaises(ValueError) as caught:
            public_key(self.path)
        message = str(caught.exception)
        self.assertIn("ssh-keygen -l -f", message)
        self.assertIn("退出码 1", message)
        self.assertIn("is not a public key file", message)
        for private in (str(self.path), "AAAA", "private-comment", "fingerprint"):
            self.assertNotIn(private, message)

    @patch("sr7410.router.subprocess.run")
    def test_empty_stderr(self, run):
        run.return_value = subprocess.CompletedProcess([], 2, "", "")
        with self.assertRaisesRegex(ValueError, "无错误输出"):
            public_key(self.path)

    @patch("sr7410.router.subprocess.run", side_effect=FileNotFoundError)
    def test_missing_keygen(self, run):
        with self.assertRaisesRegex(ValueError, "找不到 ssh-keygen"):
            public_key(self.path)
