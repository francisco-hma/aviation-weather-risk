#!/bin/bash
# Phase-3 fog extraction queue (jobs J1..J7 of awr.sources.dynamical_fog).
#
# Waits until the running wind extraction (`python -m awr.sources.dynamical extract ...`)
# has finished, then runs two lanes in parallel:
#   lane GEFS: J1 -> J3 -> J5 -> J7        lane IFS: J2 -> J4 [-> J6 with --with-j6]
# Each job is wrapped in `caffeinate -i nice -n 10`; jobs are resumable per month, so the
# script can simply be launched again after an interruption.
#
# Usage: nohup bash scripts/run_fog_queue.sh [--with-j6] [--workers N] [--no-wait] [--only GEFS|IFS] > /dev/null 2>&1 &
# Log: $AWR_DATA_DIR/logs/fog_queue.log (per-job logs: extract_fog_J*.log)
#
# The wait pattern "awr.sources.dynamical extract" does not match the fog module
# ("awr.sources.dynamical_fog extract"), nor this script.
set -u
cd "$(dirname "$0")/.." || exit 1
PY="${AWR_PYTHON:-$HOME/.venvs/awr/bin/python}"
DATA_DIR="${AWR_DATA_DIR:-$HOME/data/aviation-weather-risk}"
LOG="$DATA_DIR/logs/fog_queue.log"
WORKERS=10
WITH_J6=0
WAIT=1
ONLY=""
MIN_FREE_KB=$((1500 * 1024))  # skip a job when less than 1.5 GB is free

while [ $# -gt 0 ]; do
  case "$1" in
    --with-j6) WITH_J6=1 ;;
    --no-wait) WAIT=0 ;;
    --only) ONLY="$2"; shift ;;
    --workers) WORKERS="$2"; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done
[ "$WORKERS" -gt 12 ] && WORKERS=12
mkdir -p "$DATA_DIR/logs"

say() { echo "$(date '+%F %T') $*" >> "$LOG"; }

run_job() {
  local job="$1" free
  free=$(df -k "$DATA_DIR" | awk 'NR==2{print $4}')
  if [ "$free" -lt "$MIN_FREE_KB" ]; then
    say "$job SKIPPED: only $((free / 1024)) MB free"
    return 1
  fi
  say "$job start (workers=$WORKERS)"
  caffeinate -i nice -n 10 "$PY" -m awr.sources.dynamical_fog extract --job "$job" --workers "$WORKERS" \
    >> "$DATA_DIR/logs/fog_stdout_$job.txt" 2>&1
  say "$job exit=$?"
}

lane() {  # lane NAME JOB...
  local name="$1"; shift
  for j in "$@"; do run_job "$j"; done
  say "lane $name finished"
}

say "queue started pid=$$ with_j6=$WITH_J6 workers=$WORKERS wait=$WAIT only=${ONLY:-all}"
if [ "$WAIT" -eq 1 ]; then
  while pgrep -f "awr.sources.dynamical extract" > /dev/null; do
    say "waiting for the wind extraction to finish"
    sleep 300
  done
fi
say "wind extraction not running; starting lanes"

if [ "$ONLY" != "IFS" ]; then lane GEFS J1 J3 J5 J7 & fi
if [ "$ONLY" != "GEFS" ]; then
  if [ "$WITH_J6" -eq 1 ]; then lane IFS J2 J4 J6 & else lane IFS J2 J4 & fi
fi
wait
say "queue finished"
