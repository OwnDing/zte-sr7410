#!/bin/sh
# Numeric flight recorder: two 64-KiB files, 5-minute interval, no identities.
set -eu
umask 077
BASE=/Plugin/sr7410-larktun
RUN=/var/sr7410-larktun
DIAG=$BASE/diagnostics
PIDFILE=$RUN/diagnostics.pid
ACTION=${1:-status}
[ ! -L "$PIDFILE" ] || exit 1

owned_process() {
    [ -f "$PIDFILE" ] && [ ! -L "$PIDFILE" ] || return 1
    diag_pid=$(cat "$PIDFILE")
    case "$diag_pid" in ''|*[!0-9]*) return 1;; esac
    kill -0 "$diag_pid" 2>/dev/null || return 1
    tr '\000' ' ' < "/proc/$diag_pid/cmdline" | grep -Fq "$BASE/diagnostics.sh run"
}

prepare_directory() {
    flash_kib=$(df -k "$BASE" | awk 'END {print $4}')
    case "$flash_kib" in ''|*[!0-9]*) return 1;; esac
    # 4 MiB reserve plus room for both files and filesystem metadata.
    [ "$flash_kib" -ge 4352 ] || return 1
    [ ! -L "$DIAG" ] || return 1
    if [ ! -d "$DIAG" ]; then
        mkdir -m 700 "$DIAG" || return 1
        printf 'sr7410-diagnostics-1\n' > "$DIAG/OWNER" || return 1
    fi
    [ -f "$DIAG/OWNER" ] && [ ! -L "$DIAG/OWNER" ] || return 1
    [ "$(cat "$DIAG/OWNER")" = sr7410-diagnostics-1 ] || return 1
    chmod 700 "$DIAG" || return 1
}

sample() {
    if ! prepare_directory; then
        printf 'paused: flash reserve or directory ownership check\n' > "$RUN/diagnostics.status"
        return 0
    fi
    proc_fields=$(awk '
        FILENAME ~ /meminfo$/ {
            if ($1 == "MemAvailable:") a=$2
            if ($1 == "SUnreclaim:") u=$2
            if ($1 == "Slab:") s=$2
        }
        FILENAME ~ /stat$/ && $1 == "cpu" {
            for (i=2;i<=9;i++) total+=$i
            idle=$5+$6
        }
        FILENAME ~ /uptime$/ { up=int($1) }
        FILENAME ~ /loadavg$/ { load=$1 }
        END {printf "up=%.0f avail=%.0f unrec=%.0f slab=%.0f cpu=%.0f idle=%.0f load=%s", up,a,u,s,total,idle,load}
    ' /proc/meminfo /proc/stat /proc/uptime /proc/loadavg)
    rss=0
    threads=0
    if [ -s "$RUN/larktund.pid" ]; then
        app_pid=$(cat "$RUN/larktund.pid")
        case "$app_pid" in ''|*[!0-9]*) app_pid=0;; esac
        if [ -r "/proc/$app_pid/comm" ]; then
            read -r app_name < "/proc/$app_pid/comm"
            if [ "$app_name" = larktund ]; then
                rss=$(awk '/^VmRSS:/ {print $2}' "/proc/$app_pid/status")
                threads=$(awk '/^Threads:/ {print $2}' "/proc/$app_pid/status")
            fi
        fi
    fi
    log_bytes=0
    [ ! -f "$RUN/daemon.log" ] || log_bytes=$(wc -c < "$RUN/daemon.log")
    log_bytes=$((log_bytes+0))
    var_kib=$(df -k "$RUN" | awk 'END {print $4}')
    ct=0
    [ ! -r /proc/sys/net/netfilter/nf_conntrack_count ] || ct=$(cat /proc/sys/net/netfilter/nf_conntrack_count)
    case "$ct" in ''|*[!0-9]*) ct=0;; esac
    printf 'v=1 t=%s %s rss=%s threads=%s log=%s varfree=%s flashfree=%s ct=%s\n' \
        "$(date +%s)" "$proc_fields" "${rss:-0}" "${threads:-0}" "$log_bytes" "$var_kib" "$flash_kib" "$ct" |
        "$BASE/log-writer.sh" "$DIAG/metrics.log" 65536 "$RUN/diagnostics-write.lock"
    printf 'recording: interval=300s data_limit=131072 bytes\n' > "$RUN/diagnostics.status"
}

case "$ACTION" in
    start)
        mkdir -p "$RUN"
        if owned_process; then exit 0; fi
        [ ! -e "$RUN/diagnostics.lock" ] || { echo 'Diagnostics lock exists' >&2; exit 1; }
        "$BASE/diagnostics.sh" run </dev/null >/dev/null 2>&1 &
        attempt=0
        until owned_process; do
            attempt=$((attempt+1))
            [ "$attempt" -lt 10 ] || { echo 'Diagnostics did not start' >&2; exit 1; }
            sleep 1
        done
        ;;
    run)
        mkdir "$RUN/diagnostics.lock" 2>/dev/null || exit 1
        diag_sleep=
        cleanup() {
            if [ -n "$diag_sleep" ] && [ -r "/proc/$diag_sleep/status" ] &&
                [ "$(awk '/^PPid:/ {print $2}' "/proc/$diag_sleep/status")" = "$$" ]; then
                kill "$diag_sleep" 2>/dev/null || :
            fi
            rm -f "$PIDFILE"
            rmdir "$RUN/diagnostics.lock"
        }
        trap cleanup EXIT
        trap 'exit 0' TERM INT
        trap '' HUP
        printf '%s\n' "$$" > "$PIDFILE"
        while :; do
            # Diagnostics failure must not stop the network service.
            sample || printf 'paused: sample write failed\n' > "$RUN/diagnostics.status"
            sleep 300 &
            diag_sleep=$!
            wait "$diag_sleep" || :
            diag_sleep=
        done
        ;;
    sample)
        mkdir -p "$RUN"
        sample
        ;;
    stop)
        if owned_process; then
            kill "$diag_pid"
            attempt=0
            while kill -0 "$diag_pid" 2>/dev/null; do
                attempt=$((attempt+1))
                [ "$attempt" -lt 10 ] || exit 1
                sleep 1
            done
        elif [ -f "$PIDFILE" ]; then
            echo 'Stale or unrelated diagnostics PID; inspect before cleanup' >&2
            exit 1
        fi
        ;;
    status)
        if owned_process; then echo 'diagnostics running'; else echo 'diagnostics stopped'; fi
        if [ -f "$RUN/diagnostics.status" ]; then cat "$RUN/diagnostics.status"; fi
        for diag_file in "$DIAG/metrics.log" "$DIAG/metrics.log.1"; do
            [ ! -f "$diag_file" ] || wc -c "$diag_file"
        done
        ;;
    *) echo 'Use start, stop, status or sample' >&2; exit 1;;
esac
