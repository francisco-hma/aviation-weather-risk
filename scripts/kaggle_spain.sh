#!/bin/zsh
# Phase-7 airports: run `scripts/fetch_spain_airports.py ens` on Kaggle (private script kernels; public data, no secrets).
#   scripts/kaggle_spain.sh code                                  # (re)stage + upload dataset awr-spain-code
#   scripts/kaggle_spain.sh push NAME MODEL START|- END [WORKERS] [TIMEOUT_H]
#   scripts/kaggle_spain.sh status NAME...
#   [MODELS="ifs aifs"] scripts/kaggle_spain.sh pull NAME        # -> $AWR_DATA_DIR/{ens,ens_fog} (new files only), then scripts/phase7_custody.py run
# Credentials: ~/.kaggle/kaggle.json is read by the CLI only (never copied or printed).
set -eu
REPO="${0:A:h:h}"
KG="${KAGGLE:-$HOME/.local/bin/kaggle}"
USER_="${KAGGLE_USER:-franciscoheras}"
DATA="${AWR_DATA_DIR:-$HOME/data/aviation-weather-risk}"
STAGE="${STAGE:-${TMPDIR:-/tmp}/awr_kaggle_spain}"
cmd="${1:?code|push|status|pull}"; shift
case "$cmd" in
  code)
    rm -rf "$STAGE/code"; mkdir -p "$STAGE/code/awr/sources" "$STAGE/code/scripts"
    for f in __init__ config; do cp "$REPO/awr/$f.py" "$STAGE/code/awr/"; done
    for f in __init__ dynamical dynamical_fog metar; do cp "$REPO/awr/sources/$f.py" "$STAGE/code/awr/sources/"; done
    cp "$REPO/scripts/fetch_spain_airports.py" "$STAGE/code/scripts/"
    gitleaks dir "$STAGE/code" --no-banner 2>/dev/null || echo "(gitleaks not run)"
    echo "{\"title\":\"awr-spain-code\",\"id\":\"$USER_/awr-spain-code\",\"licenses\":[{\"name\":\"MIT\"}]}" > "$STAGE/code/dataset-metadata.json"
    if "$KG" datasets status "$USER_/awr-spain-code" >/dev/null 2>&1; then
      "$KG" datasets version -p "$STAGE/code" -m "code $(date +%F)" --dir-mode zip
    else "$KG" datasets create -p "$STAGE/code" --dir-mode zip; fi ;;
  push)
    name="$1"; model="$2"; fstart="$3"; fend="$4"; workers="${5:-8}"; hours="${6:-9}"
    d="$STAGE/k_$name"; rm -rf "$d"; mkdir -p "$d"
    sed -e "s|__MODEL__|$model|" -e "s|__START__|$fstart|" -e "s|__END__|$fend|" -e "s|__WORKERS__|$workers|" -e "s|__TIMEOUT_H__|$hours|" \
      "$REPO/scripts/kaggle_spain_kernel.py" > "$d/$name.py"
    cat > "$d/kernel-metadata.json" <<J
{"id":"$USER_/$name","title":"$name","code_file":"$name.py","language":"python","kernel_type":"script",
 "is_private":"true","enable_gpu":"false","enable_internet":"true","dataset_sources":["$USER_/awr-spain-code"],
 "competition_sources":[],"kernel_sources":[]}
J
    "$KG" kernels push -p "$d" ;;
  status) for n in "$@"; do "$KG" kernels status "$USER_/$n"; done ;;
  pull)
    name="$1"; out="$STAGE/out_$name"; mkdir -p "$out/.done"   # resumable: a finished folder leaves a marker
    # The CLI lists at most one page of files per call (and rate-limits with HTTP 429), so fetch one
    # (root, model, site) folder per call, with retries.
    for root in ens ens_fog; do for model in ${=MODELS:-ifs gefs aifs}; do for site in LEBL LEPA LEAL GCLP GCTS GCXO LEVC LEZL LEBB LEIB; do
      mark="$out/.done/${root}_${model}_${site}"; [[ -f "$mark" ]] && continue
      for try in 1 2 3 4 5 6; do
        res=$("$KG" kernels output "$USER_/$name" -p "$out" --page-size 200 --file-pattern "$root/$model/$site/" -q 2>&1 | grep -v outdated || true)
        if [[ "$res" == *"429"* ]]; then sleep $((20 * try)); else touch "$mark"; break; fi
      done
      [[ -f "$mark" ]] || { echo "FAILED $root/$model/$site (rate limit); rerun pull to resume" >&2; exit 1; }
      sleep 1
    done; done; done
    for f in "$out"/*.zip(N); do unzip -q -o "$f" -d "$out" && rm "$f"; done
    mkdir -p "$DATA/logs"; cp "$out"/*.log "$DATA/logs/kaggle_$name.log" 2>/dev/null || true
    for root in ens ens_fog; do
      [[ -d "$out/data/$root" ]] || continue
      # new files only: rsync --ignore-existing never overwrites what is already on the Mac
      rsync -a --ignore-existing "$out/data/$root/" "$DATA/$root/"
    done
    rm -rf "$out"; echo "pulled $name"
    # closed 2025+ test (plan v4 M1): move the pulled months >= 2025-01 into the custody, never read for values
    "${AWR_PYTHON:-$HOME/.venvs/awr/bin/python}" "$REPO/scripts/phase7_custody.py" run ;;
  *) echo "unknown command $cmd" >&2; exit 2 ;;
esac
