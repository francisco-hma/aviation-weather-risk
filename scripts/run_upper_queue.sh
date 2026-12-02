#!/bin/zsh
# Upper-air extraction queue (phase4-plan.md section 16): J6 contrails every J6_EVERY days, then U1 icing +
# CAT, then J6 densified to every J6_DENSE days (same anchor 2020-10-01, so the first pass is a subset).
#
#   nohup caffeinate -i nice -n 10 scripts/run_upper_queue.sh > "$AWR_DATA_DIR/logs/upper_queue.out" 2>&1 &
#
# Both steps are resumable (rerun the script) and stop with exit code 3 when less than 1.5 GB is free.
# U1 needs the PIREP positions: it waits (up to WAIT_PIREP_H hours) until the monthly PIREP files reach
# PIREP_LAST_MONTH, so that no init is extracted with an incomplete set of report positions.
# Tunables (environment): J6_EVERY (days between contrail inits), U1_EVERY, WORKERS, MAX_GAP.
set -u
REPO="${0:A:h:h}"
PY="${AWR_PYTHON:-$HOME/.venvs/awr/bin/python}"
DATA="${AWR_DATA_DIR:-$HOME/data/aviation-weather-risk}"
J6_EVERY="${J6_EVERY:-3}"
J6_DENSE="${J6_DENSE:-3}"  # daily densification (1) is ~128 h on the Mac: opt-in
U1_EVERY="${U1_EVERY:-13}"
WORKERS="${WORKERS:-6}"
MAX_GAP="${MAX_GAP:-0}"
PIREP_LAST_MONTH="${PIREP_LAST_MONTH:-2026-11}"
WAIT_PIREP_H="${WAIT_PIREP_H:-24}"
export SSL_CERT_FILE="$("$PY" -m certifi)"
cd "$REPO" || exit 1

echo "$(date -u +%FT%TZ) queue start: J6 every ${J6_EVERY} d, U1 every ${U1_EVERY} d, ${WORKERS} workers, max_gap ${MAX_GAP}"
"$PY" -m awr.upper extract --job contrails --start 2020-10-01 --end 2026-11-30 --every-days "$J6_EVERY" \
  --workers "$WORKERS" --max-gap "$MAX_GAP"
rc=$?
echo "$(date -u +%FT%TZ) contrails exit $rc"
[[ $rc -eq 3 ]] && exit 3

waited=0
while [[ ! -f "$DATA/pirep/${PIREP_LAST_MONTH}.parquet" ]]; do
  if (( waited >= WAIT_PIREP_H * 60 )); then
    echo "$(date -u +%FT%TZ) PIREP files not complete after ${WAIT_PIREP_H} h; icing_cat not started"
    exit 4
  fi
  sleep 1800
  (( waited += 30 ))
done

"$PY" -m awr.upper extract --job icing_cat --pirep-dir "$DATA/pirep" --start 2023-01-01 --end 2026-11-30 \
  --every-days "$U1_EVERY" --radius 1 --tol-h 2 --workers "$WORKERS" --max-gap "$MAX_GAP"
rc=$?
echo "$(date -u +%FT%TZ) icing_cat exit $rc"
[[ $rc -eq 3 ]] && exit 3

if [[ "$J6_DENSE" != "$J6_EVERY" ]]; then
  "$PY" -m awr.upper extract --job contrails --start 2020-10-01 --end 2026-11-30 --every-days "$J6_DENSE" \
    --workers "$WORKERS" --max-gap "$MAX_GAP"
  rc=$?
  echo "$(date -u +%FT%TZ) contrails dense exit $rc"
fi
exit $rc
