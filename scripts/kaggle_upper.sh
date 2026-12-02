#!/bin/zsh
# Run part of the GEFS upper-air extraction on Kaggle (private script kernels; public NOAA data, no secrets).
#   scripts/kaggle_upper.sh push   NAME "EXTRACT ARGS" [WORKERS] [TIMEOUT_H] [pirep]
#   scripts/kaggle_upper.sh fogpush NAME JOB START|- END [WORKERS] [TIMEOUT_H]   # phase-3 fog job J1..J7
#   scripts/kaggle_upper.sh fogpull NAME            # -> merged into $AWR_DATA_DIR/ens_fog (scripts/kaggle_fog_merge.py)
#   scripts/kaggle_upper.sh status [NAME ...]
#   scripts/kaggle_upper.sh pull   NAME            # -> $AWR_DATA_DIR (merged by month, no overwrite)
#   scripts/kaggle_upper.sh code                    # (re)upload dataset awr-code
#   scripts/kaggle_upper.sh iagos                   # (re)upload dataset awr-iagos-points (inputs of the IAGOS runs;
#                                                   made by scripts/build_iagos_extraction_inputs.py); push flag "iagos"
#                                                   mounts it and args may use {in:FILE} for files of that dataset
#   scripts/kaggle_upper.sh pirep                   # (re)upload dataset awr-pirep
#   scripts/kaggle_upper.sh g0code                  # (re)upload dataset awr-g0-pilot: awr/ + PIREP positions 2023-2024
#   scripts/kaggle_upper.sh g0push NAME HOURS "MODULE ARGS"   # kernel of dataset awr-g0-pilot running python -m MODULE ARGS
#                                                   (tokens {pts} {in:FILE} {out}); HOURS (time limit) is explicit
#   scripts/kaggle_upper.sh g0pull NAME OUTDIR      # kernel output (passes.jsonl, meta.json, log) -> OUTDIR
# Example: kaggle_upper.sh push awr-up-c1 "--job contrails --start 2023-11-03 --end 2024-12-31 --every-days 3" 16 11
# Credentials: ~/.kaggle/kaggle.json (never copied into the staging folders).  Splits must keep the same
# anchor (--start of the full range, every-days) and end on month boundaries so months are never shared.
set -eu
REPO="${0:A:h:h}"
KG="${KAGGLE:-$HOME/.local/bin/kaggle}"
USER_="${KAGGLE_USER:-franciscoheras}"
DATA="${AWR_DATA_DIR:-$HOME/data/aviation-weather-risk}"
STAGE="${STAGE:-${TMPDIR:-/tmp}/awr_kaggle}"
cmd="${1:?push|status|pull|code|pirep}"; shift
case "$cmd" in
  code)
    rm -rf "$STAGE/code"; mkdir -p "$STAGE/code"
    rsync -a --exclude __pycache__ "$REPO/awr" "$REPO/requirements.txt" "$STAGE/code/"
    gitleaks dir "$STAGE/code" --no-banner
    echo "{\"title\":\"awr-code\",\"id\":\"$USER_/awr-code\",\"licenses\":[{\"name\":\"MIT\"}]}" > "$STAGE/code/dataset-metadata.json"
    "$KG" datasets version -p "$STAGE/code" -m "code $(date +%F)" --dir-mode zip ;;
  pirep)
    rm -rf "$STAGE/pirep"; mkdir -p "$STAGE/pirep/pirep"
    cp "$DATA"/pirep/*.parquet "$STAGE/pirep/pirep/"
    echo "{\"title\":\"awr-pirep\",\"id\":\"$USER_/awr-pirep\",\"licenses\":[{\"name\":\"CC0-1.0\"}]}" > "$STAGE/pirep/dataset-metadata.json"
    if "$KG" datasets status "$USER_/awr-pirep" >/dev/null 2>&1; then
      "$KG" datasets version -p "$STAGE/pirep" -m "pirep $(date +%F)" --dir-mode zip
    else "$KG" datasets create -p "$STAGE/pirep" --dir-mode zip; fi ;;
  iagos)
    src="${IAGOS_INPUTS:-$DATA/iagos/extraction_inputs}"
    rm -rf "$STAGE/iagos"; mkdir -p "$STAGE/iagos"; cp "$src"/* "$STAGE/iagos/"
    echo "{\"title\":\"awr-iagos-points\",\"id\":\"$USER_/awr-iagos-points\",\"licenses\":[{\"name\":\"CC0-1.0\"}]}" > "$STAGE/iagos/dataset-metadata.json"
    if "$KG" datasets status "$USER_/awr-iagos-points" >/dev/null 2>&1; then
      "$KG" datasets version -p "$STAGE/iagos" -m "iagos $(date +%F)" --dir-mode zip
    else "$KG" datasets create -p "$STAGE/iagos" --dir-mode zip; fi ;;
  push)
    name="$1"; args="$2"; workers="${3:-12}"; hours="${4:-11}"; pir="${5:-}"
    d="$STAGE/k_$name"; rm -rf "$d"; mkdir -p "$d"
    flag=0; srcs="\"$USER_/awr-code\""
    [[ "$pir" == *pirep* ]] && { flag=1; srcs="$srcs,\"$USER_/awr-pirep\""; }
    [[ "$pir" == *iagos* ]] && srcs="$srcs,\"$USER_/awr-iagos-points\""
    sed -e "s|__ARGS__|$args|" -e "s|__WORKERS__|$workers|" -e "s|__TIMEOUT_H__|$hours|" -e "s|__PIREP__|$flag|" \
      "$REPO/scripts/kaggle_kernel_template.py" > "$d/$name.py"
    cat > "$d/kernel-metadata.json" <<J
{"id":"$USER_/$name","title":"$name","code_file":"$name.py","language":"python","kernel_type":"script",
 "is_private":"true","enable_gpu":"false","enable_internet":"true","dataset_sources":[$srcs],
 "competition_sources":[],"kernel_sources":[]}
J
    "$KG" kernels push -p "$d" ;;
  fogpush)
    name="$1"; job="$2"; fstart="$3"; fend="$4"; workers="${5:-8}"; hours="${6:-10}"
    d="$STAGE/k_$name"; rm -rf "$d"; mkdir -p "$d"
    sed -e "s|__JOB__|$job|" -e "s|__START__|$fstart|" -e "s|__END__|$fend|" -e "s|__WORKERS__|$workers|" -e "s|__TIMEOUT_H__|$hours|" \
      "$REPO/scripts/kaggle_fog_kernel_template.py" > "$d/$name.py"
    cat > "$d/kernel-metadata.json" <<J
{"id":"$USER_/$name","title":"$name","code_file":"$name.py","language":"python","kernel_type":"script",
 "is_private":"true","enable_gpu":"false","enable_internet":"true","dataset_sources":["$USER_/awr-code"],
 "competition_sources":[],"kernel_sources":[]}
J
    "$KG" kernels push -p "$d" ;;
  fogpull)
    name="$1"; out="$STAGE/out_$name"; rm -rf "$out"; mkdir -p "$out"
    "$KG" kernels output "$USER_/$name" -p "$out"
    for f in "$out"/*.zip(N); do unzip -q -o "$f" -d "$out" && rm "$f"; done
    mkdir -p "$DATA/logs"; cp "$out"/*.log "$DATA/logs/kaggle_$name.log" 2>/dev/null || true
    python3 "$REPO/scripts/kaggle_fog_merge.py" "$out/data/ens_fog" "$DATA/ens_fog"
    rm -rf "$out" ;;
  status) for n in "$@"; do "$KG" kernels status "$USER_/$n"; done ;;
  pull)
    name="$1"; out="$STAGE/out_$name"; rm -rf "$out"; mkdir -p "$out"
    "$KG" kernels output "$USER_/$name" -p "$out"
    for f in "$out"/*.zip(N); do unzip -q -o "$f" -d "$out" && rm "$f"; done
    # month files, manifests and points; months are disjoint between kernels and the Mac
    for job in "$out"/data/upper/*(N/); do
      j="${job:t}"
      for sub in "$job"/*(N/); do
        s="${sub:t}"; [[ "$s" == _parts ]] && continue
        mkdir -p "$DATA/upper/$j/$s"
        rsync -a --ignore-existing "$sub"/ "$DATA/upper/$j/$s/"
      done
    done
    mkdir -p "$DATA/logs"; cp "$out"/*.log "$DATA/logs/kaggle_$name.log" 2>/dev/null || true
    rm -rf "$out"
    echo "pulled $name -> $DATA/upper (check: python -m awr.upper status --job ...)" ;;
  g0code)
    py="${PY:-$HOME/.venvs/awr/bin/python}"
    rm -rf "$STAGE/g0"; mkdir -p "$STAGE/g0"
    rsync -a --exclude __pycache__ "$REPO/awr" "$STAGE/g0/"
    (cd "$REPO" && "$py" -m awr.g0_pilot points --pirep-dir "$DATA/pirep" --out "$STAGE/g0/g0_points.parquet" >/dev/null)
    cp "$REPO"/scripts/g0_inits/*.txt "$STAGE/g0/" 2>/dev/null || true
    gitleaks dir "$STAGE/g0" --no-banner
    echo "{\"title\":\"awr-g0-pilot\",\"id\":\"$USER_/awr-g0-pilot\",\"licenses\":[{\"name\":\"MIT\"}]}" > "$STAGE/g0/dataset-metadata.json"
    if "$KG" datasets status "$USER_/awr-g0-pilot" >/dev/null 2>&1; then
      "$KG" datasets version -p "$STAGE/g0" -m "g0 $(date +%F-%H%M)" --dir-mode zip
    else "$KG" datasets create -p "$STAGE/g0" --dir-mode zip; fi ;;
  g0push)
    name="$1"; hours="${2:?HOURS (explicit time limit, e.g. 9)}"; args="${3:?MODULE ARGS}"
    d="$STAGE/k_$name"; rm -rf "$d"; mkdir -p "$d"
    sed -e "s|__ARGS__|$args|" -e "s|__TIMEOUT_H__|$hours|" \
      "$REPO/scripts/kaggle_g0_kernel.py" > "$d/$name.py"
    cat > "$d/kernel-metadata.json" <<J
{"id":"$USER_/$name","title":"$name","code_file":"$name.py","language":"python","kernel_type":"script",
 "is_private":"true","enable_gpu":"false","enable_internet":"true","dataset_sources":["$USER_/awr-g0-pilot"],
 "competition_sources":[],"kernel_sources":[]}
J
    "$KG" kernels push -p "$d" ;;
  g0pull)
    name="$1"; out="${2:?OUTDIR}"; mkdir -p "$out"
    "$KG" kernels output "$USER_/$name" -p "$out"
    for f in "$out"/*.zip(N); do unzip -q -o "$f" -d "$out" && rm "$f"; done ;;
  *) echo "unknown command $cmd" >&2; exit 2 ;;
esac
