#!/bin/sh
# Two byte-bounded files. Works with the stock BusyBox; no FIFO or logrotate.
set -eu
umask 077
LOG_PATH=${1:?log path required}
LOG_LIMIT=${2:?per-file byte limit required}
LOG_LOCK=${3:-$LOG_PATH.lock}
LOG_END=${4:-}
case "$LOG_PATH:$LOG_LOCK" in *[!A-Za-z0-9_./:-]*) exit 1;; esac
case "$LOG_PATH" in /*) ;; *) exit 1;; esac
case "$LOG_LOCK" in /*) ;; *) exit 1;; esac
case "$LOG_LIMIT" in ''|*[!0-9]*) exit 1;; esac
case "$LOG_END" in *[!A-Za-z0-9_]*) exit 1;; esac
[ "$LOG_LIMIT" -ge 1024 ] && [ "$LOG_LIMIT" -le 131072 ] || exit 1
[ -d "${LOG_PATH%/*}" ] && [ ! -L "${LOG_PATH%/*}" ] || exit 1
mkdir "$LOG_LOCK" 2>/dev/null || exit 1
trap 'rmdir "$LOG_LOCK"' EXIT
for log_file in "$LOG_PATH" "$LOG_PATH.1"; do
    [ ! -L "$log_file" ] || exit 1
    if [ -e "$log_file" ]; then
        [ -f "$log_file" ] || exit 1
        chmod 600 "$log_file"
        # A legacy unbounded file must not become an oversized rotated file.
        # Back it up before upgrading. Existing bounded files are preserved.
        log_bytes=$(wc -c < "$log_file")
        [ "$log_bytes" -le "$LOG_LIMIT" ] || : > "$log_file"
    fi
done
log_bytes=0
[ ! -f "$LOG_PATH" ] || log_bytes=$(wc -c < "$LOG_PATH")
LC_ALL=C awk -v path="$LOG_PATH" -v cap="$LOG_LIMIT" -v used="$log_bytes" -v end="$LOG_END" '
{
    if (end != "" && $0 == end) exit
    line = $0
    if (length(line) > 4096) line = substr(line, 1, 4080) " [truncated]"
    if (length(line) + 1 > cap) line = substr(line, 1, cap - 15) " [truncated]"
    size = length(line) + 1
    if (used + size > cap) {
        close(path)
        if (system("mv -f " path " " path ".1") != 0) exit 1
        used = 0
    }
    print line >> path
    # close also flushes on old BusyBox awk, without relying on fflush().
    if (close(path) != 0) exit 1
    used += size
}'
