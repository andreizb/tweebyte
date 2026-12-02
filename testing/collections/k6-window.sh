#!/bin/sh
# Runs inside one dedicated k6 container. Counters include startup and result collection.
set -eu
export K6_NO_USAGE_REPORT=true
case "$WINDOW_LABEL" in warmup|measure) ;; *) exit 2 ;; esac
out="/out/$WINDOW_LABEL"
read_uptime() { cut -d' ' -f1 /proc/uptime; }
cat /sys/fs/cgroup/cpu.max > "$out-cpu.max"
cat /sys/fs/cgroup/cpuset.cpus.effective > "$out-cpuset.txt"
cat /sys/fs/cgroup/cpu.stat > "$out-cpu-before.stat"
read_uptime > "$out-uptime-before.txt"
status=0
k6 run --quiet "--summary-export=$out.json" /scripts/load.js || status=$?
read_uptime > "$out-uptime-after.txt"
cat /sys/fs/cgroup/cpu.stat > "$out-cpu-after.stat"
exit "$status"
