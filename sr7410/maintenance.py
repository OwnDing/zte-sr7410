"""LAN-only, backed-up logging upgrade; no binary or node-state replacement."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import ipaddress
import json
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import time

from .config import private_write
from .larktun import SSH
from .runtime import ROOT


def render_files(legacy: bool, old_start: bytes, old_ssh_start: bytes) -> dict[str, bytes]:
    base = "/Plugin/larktun" if legacy else "/Plugin/sr7410-larktun"
    run = "/var/larktun" if legacy else "/var/sr7410-larktun"
    ssh_base = base + "/ssh" if legacy else "/Plugin/sr7410-ssh"
    ssh_run = run if legacy else "/var/sr7410-ssh"
    if b'--tun=userspace-networking' not in old_start or b'$BASE/sbin/dropbear' not in old_ssh_start:
        raise ValueError("Unknown installed startup scripts; no automatic modification")
    files = {}
    for name in ("log-writer.sh", "run-logged.sh"):
        data = (ROOT / "router" / name).read_bytes()
        files[base + "/" + name] = data
        files[ssh_base + "/" + name] = data
    for name in ("diagnostics.sh", "stop.sh"):
        data = (ROOT / "router/larktun" / name).read_bytes()
        data = data.replace(b"/Plugin/sr7410-larktun", base.encode()).replace(b"/var/sr7410-larktun", run.encode())
        files[base + "/" + name] = data
    ssh_stop = (ROOT / "router/stop.sh").read_bytes()
    files[ssh_base + "/stop.sh"] = ssh_stop.replace(b"/Plugin/sr7410-ssh", ssh_base.encode()).replace(
        b"/var/sr7410-ssh", ssh_run.encode())
    if not legacy:
        files[base + "/start.sh"] = (ROOT / "router/larktun/start.sh").read_bytes()
        files[base + "/uninstall.sh"] = (ROOT / "router/larktun/uninstall.sh").read_bytes()
        files[ssh_base + "/start.sh"] = (ROOT / "router/start.sh").read_bytes()
        return files
    # Preserve every original environment, PTY, listen-address and auth setting.
    # Only the old logging/launch tail is replaced, never personal values.
    start = old_start.decode()
    if '"$BASE/run-logged.sh"' not in start:
        tail = re.search(r'(?m)^"\$RUN/larktund" .* > "\$RUN/daemon.log" 2>&1 &\n'
                         r'echo "\$!" > "\$RUN/larktund.pid"\s*\Z', start)
        if tail is None:
            raise ValueError("Unknown original Larktun launch tail")
        source = (ROOT / "router/larktun/start.sh").read_text()
        launch = source[source.index('"$BASE/run-logged.sh"'):]
        start = start[:tail.start()] + launch
        guard = 'if [ -f "$RUN/larktund.pid" ]'
        if guard not in start:
            raise ValueError("Unknown original PID guard")
        start = start.replace(guard, '"$BASE/diagnostics.sh" start || echo "Diagnostics unavailable" >&2\n' + guard, 1)
    files[base + "/start.sh"] = start.encode()
    ssh_start = old_ssh_start.decode()
    if '"$BASE/run-logged.sh"' not in ssh_start:
        tail = re.search(r'(?m)^"\$BASE/sbin/dropbear" (.*) > "\$RUN/ssh.log" 2>&1 &\s*\Z', ssh_start)
        if tail is None:
            raise ValueError("Unknown original SSH launch tail")
        ssh_start = (ssh_start[:tail.start()] +
                     '"$BASE/run-logged.sh" "$RUN/dropbear.pid" "$RUN/ssh.log" 32768 \\\n'
                     '    "$BASE/sbin/dropbear" ' + tail.group(1) + ' </dev/null >/dev/null 2>&1 &\n'
                     'attempt=0\nuntil [ -s "$RUN/dropbear.pid" ]; do\n'
                     '    attempt=$((attempt+1))\n    [ "$attempt" -lt 10 ] || exit 1\n    sleep 1\ndone\n'
                     'kill -0 "$(cat "$RUN/dropbear.pid")"\n')
    files[ssh_base + "/start.sh"] = ssh_start.encode()
    return files


def snapshot(ssh, base: str, run: str) -> dict:
    cli = run + "/larktun --socket=" + run + "/larktund.sock"
    node = json.loads(ssh.run(cli + " status --json"))
    own = node.get("Self") or {}
    return {
        "state": node.get("BackendState"),
        "identity": {key: own.get(key) for key in ("ID", "PublicKey", "TailscaleIPs")},
        "prefs": json.loads(ssh.run(cli + " debug prefs")),
        "serve": json.loads(ssh.run(cli + " serve status --json")),
    }


def apply_script(remote: str, base: str, run: str, ssh_base: str, files: list[str], present: set[str]) -> bytes:
    restore, install = [], []
    for index, path in enumerate(files):
        quoted = shlex.quote(path)
        temporary = shlex.quote(path + ".new-" + remote.rsplit("/", 1)[-1])
        install.append(f"(set -C; : > {temporary}) && printf 'owned\\n' > {remote}/created-{index} && "
                       f"cp {remote}/new-{index} {temporary} && chmod 700 {temporary} && mv -f {temporary} {quoted}")
        restore.append(f"if [ -f {remote}/created-{index} ]; then rm -f {temporary} || return 1; fi")
        if path in present:
            restore.append(f"cp -p {remote}/old-{index} {quoted} || return 1")
        else:
            restore.append(f"rm -f {quoted} || return 1")
    text = f'''#!/bin/sh
set -eu
umask 077
trap '' HUP
restore_files() {{
{chr(10).join(restore)}
}}
stop_lark() {{
    if [ -x {base}/diagnostics.sh ]; then {base}/diagnostics.sh stop || :; fi
    if [ -f {base}/stop.sh ]; then
        {base}/stop.sh
    else
        pid=$(cat {run}/larktund.pid)
        case "$pid" in ''|*[!0-9]*) return 1;; esac
        tr '\\000' ' ' < /proc/"$pid"/cmdline | grep -Fq '{run}/larktund' || return 1
        kill "$pid"
        i=0
        while kill -0 "$pid" 2>/dev/null; do i=$((i+1)); [ "$i" -lt 15 ] || return 1; sleep 1; done
        rm -f {run}/larktund.pid {run}/larktund.sock
    fi
}}
stop_ssh() {{
    if [ -f {ssh_base}/stop.sh ]; then
        {ssh_base}/stop.sh
    else
        pid=$(cat {run}/dropbear.pid)
        case "$pid" in ''|*[!0-9]*) return 1;; esac
        tr '\\000' ' ' < /proc/"$pid"/cmdline | grep -Fq '{ssh_base}/sbin/dropbear' || return 1
        kill "$pid"
        i=0
        while kill -0 "$pid" 2>/dev/null; do i=$((i+1)); [ "$i" -lt 15 ] || return 1; sleep 1; done
        rm -f {run}/dropbear.pid
    fi
}}
rollback() {{
    trap - EXIT
    set +e
    rollback_ok=1
    stop_lark || rollback_ok=0
    stop_ssh || rollback_ok=0
    restore_files || rollback_ok=0
    {ssh_base}/start.sh || rollback_ok=0
    {base}/start.sh || rollback_ok=0
    if [ "$rollback_ok" = 1 ]; then
        printf 'rolledback\\n' > {remote}/result
    else
        printf 'rollback_failed\\n' > {remote}/result
    fi
}}
if [ "${{1:-apply}}" = rollback ]; then rollback; exit 0; fi
trap rollback EXIT
stop_lark
{chr(10).join(install)}
{base}/start.sh
stop_ssh
{ssh_base}/start.sh
printf 'applied\\n' > {remote}/result
trap - EXIT
'''
    return text.encode()


def upgrade(ssh, backup: Path, legacy=False):
    base = "/Plugin/larktun" if legacy else "/Plugin/sr7410-larktun"
    run = "/var/larktun" if legacy else "/var/sr7410-larktun"
    ssh_base = base + "/ssh" if legacy else "/Plugin/sr7410-ssh"
    ssh_run = run if legacy else "/var/sr7410-ssh"
    ssh.run(f'test "$(id -u)" = 0 && test ! -L {base} && test ! -L {ssh_base} && '
            f'test -f {base}/start.sh && test -f {ssh_base}/start.sh')
    if not legacy:
        ssh.run(f"test -f {base}/VERSION && test -f {ssh_base}/VERSION && "
                f"test -f {base}/stop.sh && test -f {ssh_base}/stop.sh")
    ssh.run("command -v setsid >/dev/null && command -v hexdump >/dev/null")
    connection = ssh.run('printf "%s\\n" "$SSH_CONNECTION"').decode().split()
    lan = ssh.run("ip -4 addr show br0 | awk '/inet / {print $2; exit}' | cut -d/ -f1").decode().strip()
    if len(connection) != 4 or connection[2] != lan:
        raise ValueError("Upgrade requires the router's LAN SSH connection")
    ranges = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
    if not any(ipaddress.ip_address(connection[0]) in n for n in ranges):
        raise ValueError("Upgrade requires a private LAN client")
    if backup.resolve().is_relative_to(ROOT) and not backup.resolve().is_relative_to(ROOT / "private"):
        raise ValueError("Keep private backups under private/ or outside this repository")
    before = snapshot(ssh, base, run)
    if before["state"] != "Running":
        raise ValueError("Larktun must be Running before this maintenance")
    old_start, old_ssh_start = ssh.read(base + "/start.sh"), ssh.read(ssh_base + "/start.sh")
    files = render_files(legacy, old_start, old_ssh_start)
    backup.mkdir(mode=0o700, parents=True, exist_ok=False)
    private_write(backup / "before.json", (json.dumps(before, indent=2) + "\n").encode())
    private_write(backup / "node-state.backup", ssh.read(base + "/larktund.state"))
    present = set()
    remote = "/var/sr7410-logupdate-" + secrets.token_hex(8)
    ssh.run("umask 077; mkdir " + remote)
    private_write(backup / "deployment.json", (json.dumps({"remote_staging": remote,
                  "layout": "legacy" if legacy else "standard"}, indent=2) + "\n").encode())
    terminal = False
    try:
        for index, (path, data) in enumerate(files.items()):
            exists = ssh.run(f"if test -f {path} && test ! -L {path}; then echo yes; "
                             f"elif test -e {path} || test -L {path}; then exit 1; else echo no; fi").strip() == b"yes"
            if exists:
                present.add(path)
                private_write(backup / f"old-{index}.txt", ssh.read(path))
                ssh.run(f"cp -p {path} {remote}/old-{index}")
            ssh.upload(remote + f"/new-{index}", data)
            ssh.run(f"sh -n {remote}/new-{index}")
        private_write(backup / "paths.json", (json.dumps(list(files), indent=2) + "\n").encode())
        free = ssh.run("df -k /Plugin | awk 'END {print $4}'").strip()
        if not free.isdigit() or int(free) < 4608:
            raise ValueError("At least 4.5 MiB free flash required before maintenance")
        # Full original runtime log is a private host backup, not another flash copy.
        for name, path in (("daemon.log", run + "/daemon.log"), ("ssh.log", ssh_run + "/ssh.log")):
            if ssh.run(f"if test -f {path} && test ! -L {path}; then echo yes; fi").strip() == b"yes":
                size = ssh.run(f"wc -c < {path}").strip()
                if not size.isdigit() or int(size) > 128 * 1024 * 1024:
                    raise ValueError("Unexpected log size; preserve it separately before upgrading")
                content = ssh.run("cat " + path, timeout=90)
                private_write(backup / name, content)
        script = apply_script(remote, base, run, ssh_base, list(files), present)
        private_write(backup / "apply.sh", script)
        ssh.upload(remote + "/apply.sh", script)
        ssh.run(f"sh -n {remote}/apply.sh")
        print("已备份脚本、偏好与原日志；开始有限日志升级，Larktun 与 SSH 监听会短暂重启。", flush=True)
        ssh.run(f"setsid sh {remote}/apply.sh </dev/null >{remote}/apply.log 2>&1 &")
        result = b""
        for _ in range(60):
            time.sleep(1)
            try:
                result = ssh.run(f"if test -f {remote}/result; then cat {remote}/result; fi", timeout=12).strip()
            except (OSError, RuntimeError, subprocess.SubprocessError):
                continue
            if result:
                terminal = result in (b"applied", b"rolledback")
                break
        if result != b"applied":
            raise RuntimeError("Maintenance did not apply; inspect the private backup and retained RAM staging")
        after = None
        for _ in range(30):
            try:
                after = snapshot(ssh, base, run)
                if after["state"] == "Running": break
            except (RuntimeError, ValueError, subprocess.SubprocessError):
                pass
            time.sleep(1)
        try:
            diag_status = ssh.run(base + "/diagnostics.sh status").decode()
        except (RuntimeError, subprocess.SubprocessError):
            diag_status = ""
        if after != before or "diagnostics running" not in diag_status:
            terminal = False
            ssh.run(f"setsid sh {remote}/apply.sh rollback </dev/null >{remote}/rollback.log 2>&1 &")
            raise RuntimeError("Node identity/preferences/Serve verification failed; rollback launched")
        private_write(backup / "after.json", (json.dumps(after, indent=2) + "\n").encode())
        print(diag_status.strip())
        print("通过：原节点身份、全部偏好和 Serve 设置一致。", flush=True)
    finally:
        if terminal:
            try:
                audit_log = ssh.run(f"if test -f {remote}/apply.log; then cat {remote}/apply.log; fi")
                private_write(backup / "apply.log", audit_log)
                ssh.run("rm -rf " + remote)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                pass


def main():
    parser = argparse.ArgumentParser(description="通过 LAN SSH 为已有安装升级有限日志与持久诊断")
    parser.add_argument("--client-dir", type=Path, default=Path("private/ssh"))
    parser.add_argument("--ssh-alias", help="使用已配置且固定主机密钥的本机 SSH 别名")
    parser.add_argument("--legacy", action="store_true", help="仅用于原始 /Plugin/larktun 试装布局")
    parser.add_argument("--backup-dir", type=Path, default=Path("private/maintenance") /
                        (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)))
    args = parser.parse_args()
    try:
        if args.ssh_alias:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.ssh_alias):
                raise ValueError("Invalid SSH alias")
            ssh = object.__new__(SSH)
            ssh.arguments = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                             "-o", "ConnectTimeout=8", args.ssh_alias]
        else:
            ssh = SSH(args.client_dir.expanduser())
        upgrade(ssh, args.backup_dir.expanduser(), args.legacy)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"维护停止：{exc}\n如已创建备份，请查看：{args.backup_dir}\n")
    print(f"私有备份：{args.backup_dir}")


if __name__ == "__main__":
    main()
