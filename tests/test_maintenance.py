from pathlib import Path
from contextlib import redirect_stdout
import io
import json
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from sr7410.maintenance import apply_script, render_files, upgrade

ROOT = Path(__file__).resolve().parents[1]


class StandardSSH:
    def __init__(self, lan=True):
        self.lan = lan
        self.calls = []
        self.files = {
            '/Plugin/sr7410-larktun/start.sh': (ROOT/'router/larktun/start.sh').read_bytes(),
            '/Plugin/sr7410-larktun/stop.sh': (ROOT/'router/larktun/stop.sh').read_bytes(),
            '/Plugin/sr7410-larktun/uninstall.sh': (ROOT/'router/larktun/uninstall.sh').read_bytes(),
            '/Plugin/sr7410-larktun/larktund.state': b'synthetic node state',
            '/Plugin/sr7410-ssh/start.sh': (ROOT/'router/start.sh').read_bytes(),
            '/Plugin/sr7410-ssh/stop.sh': (ROOT/'router/stop.sh').read_bytes(),
            '/var/sr7410-larktun/daemon.log': b'synthetic daemon log',
            '/var/sr7410-ssh/ssh.log': b'synthetic SSH log',
        }

    def run(self, command, timeout=30):
        self.calls.append(command)
        if 'SSH_CONNECTION' in command:
            return b'192.168.1.2 12345 192.168.1.1 22\n' if self.lan else b'100.64.0.2 12345 100.64.0.3 22\n'
        if command.startswith('ip -4'):
            return b'192.168.1.1\n'
        if 'serve status' in command:
            return b'{}'
        if 'status --json' in command:
            return json.dumps({'BackendState':'Running','Self':{'ID':'synthetic','TailscaleIPs':['100.64.0.99']}}).encode()
        if 'debug prefs' in command:
            return b'{"AdvertiseRoutes":["192.168.1.0/24"]}'
        if 'diagnostics.sh status' in command:
            return b'diagnostics running\nrecording\n'
        if command.startswith('if test -f') and command.endswith('/result; fi'):
            return b'applied\n'
        if command.startswith('if test -f'):
            match=re.match(r'if test -f (\S+)',command)
            return b'yes\n' if match and match[1] in self.files else b'no\n'
        if command.startswith('df -k'):
            return b'7000\n'
        if command.startswith('wc -c < '):
            return str(len(self.files[command.removeprefix('wc -c < ')])).encode()
        if command.startswith('cat '):
            return self.files[command[4:]]
        return b''

    def read(self, path):
        return self.files[path]

    def upload(self, path, data):
        self.calls.append('UPLOAD '+path)


class MaintenanceTests(unittest.TestCase):
    def test_standard_upgrade_backs_up_both_separate_runtime_logs(self):
        ssh=StandardSSH()
        with tempfile.TemporaryDirectory() as directory:
            backup=Path(directory)/'backup'
            with patch('sr7410.maintenance.time.sleep'), redirect_stdout(io.StringIO()):
                upgrade(ssh,backup)
            self.assertEqual((backup/'daemon.log').read_bytes(),b'synthetic daemon log')
            self.assertEqual((backup/'ssh.log').read_bytes(),b'synthetic SSH log')
            self.assertEqual((backup/'node-state.backup').read_bytes(),b'synthetic node state')
            self.assertTrue(ssh.calls[-1].startswith('rm -rf /var/'))

    def test_non_lan_upgrade_stops_before_backup_or_upload(self):
        ssh=StandardSSH(lan=False)
        with tempfile.TemporaryDirectory() as directory:
            backup=Path(directory)/'backup'
            with self.assertRaisesRegex(ValueError,'LAN SSH'):
                upgrade(ssh,backup)
            self.assertFalse(backup.exists())
            self.assertFalse(any(x.startswith('UPLOAD') for x in ssh.calls))

    def test_standard_upgrade_contains_all_logging_helpers(self):
        files = render_files(False, (ROOT / "router/larktun/start.sh").read_bytes(),
                             (ROOT / "router/start.sh").read_bytes())
        for base in ("/Plugin/sr7410-larktun", "/Plugin/sr7410-ssh"):
            for name in ("log-writer.sh", "run-logged.sh", "start.sh", "stop.sh"):
                self.assertIn(base + "/" + name, files)
        self.assertIn("/Plugin/sr7410-larktun/diagnostics.sh", files)
        self.assertTrue(all(name.endswith(".sh") for name in files))

    def test_original_install_preserves_launch_parameters_and_prefix(self):
        prefix = ('#!/bin/sh\nBASE=/Plugin/larktun\nRUN=/var/larktun\n'
                  'if [ -f "$RUN/larktund.pid" ]; then exit 0; fi\n'
                  'export GOMEMLIMIT=128MiB\n')
        lark = (prefix + '"$RUN/larktund" --tun=userspace-networking --state="$BASE/larktund.state" '
                '--socket="$RUN/larktund.sock" --port=41641 > "$RUN/daemon.log" 2>&1 &\n'
                'echo "$!" > "$RUN/larktund.pid"\n').encode()
        ssh = ('#!/bin/sh\nBASE=/Plugin/larktun/ssh\nRUN=/var/larktun\n'
               '"$BASE/sbin/dropbear" -F -E -s -D "$BASE" -p 192.168.1.1:22 -p 127.0.0.1:22 '
               '-P "$RUN/dropbear.pid" > "$RUN/ssh.log" 2>&1 &\n').encode()
        files = render_files(True, lark, ssh)
        new = files["/Plugin/larktun/start.sh"].decode()
        self.assertIn('BASE=/Plugin/larktun\nRUN=/var/larktun\n', new)
        self.assertIn('export GOMEMLIMIT=128MiB', new)
        self.assertIn('--state="$BASE/larktund.state"', new)
        self.assertIn('-p 192.168.1.1:22 -p 127.0.0.1:22', files["/Plugin/larktun/ssh/start.sh"].decode())
        self.assertNotIn('/Plugin/sr7410-', new)
        self.assertNotIn('/var/sr7410-', files["/Plugin/larktun/diagnostics.sh"].decode())
        with tempfile.TemporaryDirectory() as directory:
            for i, data in enumerate(files.values()):
                path = Path(directory) / f"script-{i}"
                path.write_bytes(data)
                result = subprocess.run(["sh", "-n", str(path)], capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_unknown_original_tail_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "launch tail"):
            render_files(True, b'--tun=userspace-networking\nunknown', b'$BASE/sbin/dropbear')

    def transaction(self, fail=None, missing_backup=False):
        temporary = tempfile.TemporaryDirectory(prefix="sr7410-maintenance-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        base, ssh_base, run, stage = [root / n for n in ("lark", "ssh", "run", "stage")]
        for directory in (base, ssh_base, run, stage):
            directory.mkdir()
        marker = root / "events"
        originals = {}
        for folder, label in ((base, "lark"), (ssh_base, "ssh")):
            for name in ("start", "stop"):
                script = folder / (name + ".sh")
                data = f'#!/bin/sh\necho old-{label}-{name} >> "{marker}"\n'.encode()
                script.write_bytes(data)
                script.chmod(0o700)
                originals[str(script)] = data
        (base / "larktund.state").write_bytes(b"synthetic node identity")
        files = [str(base / "start.sh"), str(ssh_base / "start.sh"), str(base / "diagnostics.sh")]
        for i, path in enumerate(files):
            if path in originals:
                (stage / f"old-{i}").write_bytes(originals[path])
                (stage / f"old-{i}").chmod(0o700)
            body = "exit 1" if fail == i else f'echo new-{i} >> "{marker}"'
            (stage / f"new-{i}").write_text('#!/bin/sh\n' + body + '\n')
        apply = stage / "apply.sh"
        if missing_backup:
            (stage / "old-0").unlink()
        apply.write_bytes(apply_script(str(stage), str(base), str(run), str(ssh_base), files, set(originals)))
        result = subprocess.run(["sh", str(apply)], capture_output=True, timeout=10)
        self.assertEqual((base / "larktund.state").read_bytes(), b"synthetic node identity")
        return stage, base, ssh_base, originals, result

    def test_apply_success(self):
        stage, base, ssh, _, result = self.transaction()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((stage / "result").read_text(), "applied\n")
        self.assertIn(b"new-0", (base / "start.sh").read_bytes())

    def test_start_failure_rolls_back_scripts_without_replacing_node_state(self):
        for failure in (0, 1):
            with self.subTest(failure=failure):
                stage, base, ssh, originals, result = self.transaction(fail=failure)
                self.assertEqual((stage / "result").read_text(), "rolledback\n", result.stderr)
                for path, data in originals.items():
                    self.assertEqual(Path(path).read_bytes(), data)
                self.assertFalse((base / "diagnostics.sh").exists())

    def test_failed_rollback_is_never_reported_as_success(self):
        stage, _, _, _, _ = self.transaction(fail=0, missing_backup=True)
        self.assertEqual((stage / "result").read_text(), "rollback_failed\n")
