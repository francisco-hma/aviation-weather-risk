#!/bin/zsh
# Phase-2 confirmatory run on Kaggle (private script kernels; no secrets; network only for pip).
#   scripts/phase2_kaggle.sh code RUN_DIR      # (re)upload dataset awr-phase2-code (+ RUN_DIR/freeze.json), gitleaks first
#   scripts/phase2_kaggle.sh data              # (re)upload dataset awr-phase2-data (METAR + ensembles, LEMD/LEMG)
#   scripts/phase2_kaggle.sh fit NAME CONFIG   # fit-only kernel for one configuration
#   scripts/phase2_kaggle.sh merge NAME FIT1 [FIT2 ...]   # scoring kernel reusing the fit kernels' cached fits
#   scripts/phase2_kaggle.sh smoke NAME        # development smoke test of the whole path (--quick)
#   GPU=1 scripts/phase2_kaggle.sh fit ...    # GPU machine (other quota), still CPU only (CUDA hidden)
#   scripts/phase2_kaggle.sh status NAME ...
#   scripts/phase2_kaggle.sh pull NAME RUN_DIR # kernel output -> RUN_DIR
# Credentials: ~/.kaggle/kaggle.json, read by the CLI only; never copied into the staging folders.
set -eu
REPO="${0:A:h:h}"
KG="${KAGGLE:-$HOME/.local/bin/kaggle}"
USER_="${KAGGLE_USER:-franciscoheras}"
DATA="${AWR_DATA_DIR:-$HOME/data/aviation-weather-risk}"
STAGE="${STAGE:-${TMPDIR:-/tmp}/awr_phase2_kaggle}"
HOURS="${HOURS:-10.5}"
GPU_=false; [[ -n "${GPU:-}" ]] && GPU_=true
cmd="${1:?code|data|fit|merge|status|pull}"; shift
upload() {  # dir slug message
  if "$KG" datasets status "$USER_/$2" >/dev/null 2>&1; then
    "$KG" datasets version -p "$1" -m "$3" --dir-mode zip
  else "$KG" datasets create -p "$1" --dir-mode zip; fi
}
kernel() {  # name args merge sources [smoke]
  d="$STAGE/k_$1"; rm -rf "$d"; mkdir -p "$d"
  sed -e "s|__ARGS__|$2|" -e "s|__TIMEOUT_H__|$HOURS|" -e "s|__MERGE__|$3|" -e "s|__SMOKE__|${5:-0}|" \
    "$REPO/scripts/phase2_kaggle_kernel.py" > "$d/$1.py"
  cat > "$d/kernel-metadata.json" <<J
{"id":"$USER_/$1","title":"$1","code_file":"$1.py","language":"python","kernel_type":"script",
 "is_private":"true","enable_gpu":"$GPU_","enable_internet":"true",
 "dataset_sources":["$USER_/awr-phase2-code","$USER_/awr-phase2-data"],
 "competition_sources":[],"kernel_sources":[$4]}
J
  "$KG" kernels push -p "$d"
}
case "$cmd" in
  code)
    run="$1"; s="$STAGE/code"; rm -rf "$s"; mkdir -p "$s/scripts" "$s/docs"
    rsync -a --exclude __pycache__ "$REPO/awr" "$s/"
    cp "$REPO"/scripts/phase2_postprocess.py "$REPO"/scripts/phase2_figures.py "$REPO"/scripts/phase2_tables.py "$s/scripts/"
    cp "$REPO/docs/phase2_protocol.md" "$s/docs/"
    cp "$run/freeze.json" "$s/freeze.json"
    if find "$s" \( -name ".env*" -o -name "kaggle.json" -o -name "*.pem" \) | grep -q .; then
      echo "secret-like file staged" >&2; exit 1; fi
    gitleaks dir "$s" --no-banner
    echo "{\"title\":\"awr-phase2-code\",\"id\":\"$USER_/awr-phase2-code\",\"licenses\":[{\"name\":\"MIT\"}]}" > "$s/dataset-metadata.json"
    upload "$s" awr-phase2-code "phase2 code $(date +%FT%H%M)" ;;
  data)
    s="$STAGE/data"; rm -rf "$s"; mkdir -p "$s/metar"
    cp "$DATA"/metar/LEMD.parquet "$DATA"/metar/LEMG.parquet "$s/metar/"
    for m in gefs ifs aifs; do for st in LEMD LEMG; do
      mkdir -p "$s/ens/$m/$st"; cp "$DATA/ens/$m/$st"/*.parquet "$s/ens/$m/$st/"
    done; done
    echo "{\"title\":\"awr-phase2-data\",\"id\":\"$USER_/awr-phase2-data\",\"licenses\":[{\"name\":\"other\"}]}" > "$s/dataset-metadata.json"
    upload "$s" awr-phase2-data "phase2 inputs $(date +%FT%H%M)" ;;
  fit) kernel "$1" "--configs $2 --fit-only --no-figures" 0 "" ;;
  smoke) kernel "$1" "" 0 "" 1 ;;   # development check of the whole path (--quick); not confirmatory
  merge)
    name="$1"; shift; srcs=""
    for k in "$@"; do srcs="${srcs:+$srcs,}\"$USER_/$k\""; done
    kernel "$name" "" 1 "$srcs" ;;
  status) for n in "$@"; do "$KG" kernels status "$USER_/$n"; done ;;
  pull)
    name="$1"; run="$2"; out="$STAGE/out_$name"; rm -rf "$out"; mkdir -p "$out"
    "$KG" kernels output "$USER_/$name" -p "$out"
    for f in "$out"/*.zip(N); do unzip -q -o "$f" -d "$out" && rm "$f"; done
    mkdir -p "$run/logs"; cp "$out"/*.log "$run/logs/kaggle_$name.log" 2>/dev/null || true
    [[ -d "$out/run" ]] && rsync -a "$out/run/" "$run/"
    rm -rf "$out"; echo "pulled $name -> $run" ;;
  *) echo "unknown command $cmd" >&2; exit 2 ;;
esac
