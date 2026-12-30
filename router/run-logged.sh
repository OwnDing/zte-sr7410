#!/bin/sh
# PID file always names the real foreground server, never the pipe reader.
set -eu
umask 077
PIDFILE=${1:?PID file required}
LOG_PATH=${2:?log path required}
LOG_LIMIT=${3:?per-file byte limit required}
shift 3
[ "$#" -gt 0 ] && [ -x "$1" ] || exit 1
TOOLS=${0%/*}
case "$PIDFILE" in /*) ;; *) exit 1;; esac
[ ! -L "$PIDFILE" ] || exit 1
mkdir "$PIDFILE.launch.lock" 2>/dev/null || exit 1
trap 'rmdir "$PIDFILE.launch.lock"' EXIT
if [ -s "$PIDFILE" ]; then
    old_pid=$(cat "$PIDFILE")
    case "$old_pid" in ''|*[!0-9]*) exit 1;; esac
    if kill -0 "$old_pid" 2>/dev/null; then exit 1; fi
    rm -f "$PIDFILE"
fi
# Validate/truncate legacy logs before starting a producer. No bytes are logged.
"$TOOLS/log-writer.sh" "$LOG_PATH" "$LOG_LIMIT" </dev/null
LOG_END=__SR7410_LOG_END_$(hexdump -n 12 -v -e '1/1 "%02x"' /dev/urandom)
(
    trap '' HUP
    "$@" </dev/null &
    server_pid=$!
    printf '%s\n' "$server_pid" > "$PIDFILE"
    server_rc=0
    wait "$server_pid" || server_rc=$?
    # Dropbear session children may keep stderr open after the listener exits.
    # End this reader explicitly rather than waiting for all sessions to close.
    printf '\n%s\n' "$LOG_END"
    exit "$server_rc"
) 2>&1 | "$TOOLS/log-writer.sh" "$LOG_PATH" "$LOG_LIMIT" "$LOG_PATH.lock" "$LOG_END" >/dev/null 2>&1
