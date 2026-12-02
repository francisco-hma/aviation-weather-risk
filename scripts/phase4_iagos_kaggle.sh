#!/bin/zsh
# Phase-4 IAGOS addendum, development stage on Kaggle (private script kernels; no secrets; network only for pip).
#   scripts/phase4_iagos_kaggle.sh code          # (re)upload dataset awr-p4iagos-code: the code files pinned by the
#                                                # freeze, hash-checked, + files.sha256; gitleaks first
#   scripts/phase4_iagos_kaggle.sh data          # (re)upload dataset awr-p4iagos-dev: the files of dev_manifest.json
#                                                # (development flights only, hash-checked; never published)
#   scripts/phase4_iagos_kaggle.sh push NAME [REPS]   # selection + learning curve (REPS repetitions, default: plan)
#   scripts/phase4_iagos_kaggle.sh status NAME
#   scripts/phase4_iagos_kaggle.sh pull NAME     # -> results/phase4/iagos/development (+ log)
# Credentials: ~/.kaggle/kaggle.json, read by the CLI only; never copied into the staging folders.
set -eu
REPO="${0:A:h:h}"
KG="${KAGGLE:-$HOME/.local/bin/kaggle}"
USER_="${KAGGLE_USER:-franciscoheras}"
DATA="${AWR_DATA_DIR:-$HOME/data/aviation-weather-risk}"
STAGE="${STAGE:-${TMPDIR:-/tmp}/awr_p4iagos_kaggle}"
PY="${PY:-$HOME/.venvs/awr/bin/python}"
cmd="${1:?code|data|push|status|pull}"; shift
upload() {  # dir slug message
  if "$KG" datasets status "$USER_/$2" >/dev/null 2>&1; then
    "$KG" datasets version -p "$1" -m "$3" --dir-mode zip
  else "$KG" datasets create -p "$1" --dir-mode zip; fi
}
case "$cmd" in
  code)  # exactly the code files pinned by the protocol freeze, each checked against its SHA-256
    s="$STAGE/code"; rm -rf "$s"; mkdir -p "$s"
    "$PY" - "$REPO" "$s" <<'P'
import hashlib, json, shutil, sys
from pathlib import Path
repo, out = Path(sys.argv[1]), Path(sys.argv[2])
pins = json.loads((repo / "results/phase4/iagos/frozen_iagos_protocol.json").read_text())["pins"]["code"]
for rel, h in pins.items():
    src = repo / rel
    if hashlib.sha256(src.read_bytes()).hexdigest() != h:
        sys.exit(f"{rel} differs from the frozen pin: not uploaded")
    (out / rel).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, out / rel)
(out / "files.sha256").write_text("".join(f"{h}  {rel}\n" for rel, h in pins.items()))  # sha256sum format
print(len(pins), "pinned code files staged")
P
    if find "$s" \( -name ".env*" -o -name "kaggle.json" -o -name ".cdsapirc" -o -name "*.pem" \) | grep -q .; then
      echo "secret-like file staged" >&2; exit 1; fi
    gitleaks dir "$s" --no-banner
    echo "{\"title\":\"awr-p4iagos-code\",\"id\":\"$USER_/awr-p4iagos-code\",\"licenses\":[{\"name\":\"MIT\"}]}" > "$s/dataset-metadata.json"
    upload "$s" awr-p4iagos-code "code $(date +%FT%H%M)" ;;
  data)  # exactly the files of dev_manifest.json (development flights only), each checked against its SHA-256
    s="$STAGE/data"; rm -rf "$s"; mkdir -p "$s/dev"
    "$PY" - "$DATA/phase4_iagos/dev" "$s/dev" "$REPO/results/phase4/iagos/frozen_iagos_protocol.json" <<'P'
import hashlib, json, sys
from pathlib import Path
src, out, frozen = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
FILES = {"dev_frame.parquet", "dev_hist.parquet", "dev_info.json"}  # exactly these (scripts/phase4_iagos.py DEV_FILES)
man = json.loads((src / "dev_manifest.json").read_bytes())
if set(man["files"]) != FILES:
    sys.exit("dev_manifest.json does not list exactly the development files: not uploaded")
fb = frozen.read_bytes()
if hashlib.sha256(fb).hexdigest() != man["frozen_protocol_sha256"]:
    sys.exit("development frame was prepared under another freeze: not uploaded")
for n, h in man["files"].items():
    b = (src / n).read_bytes()
    if hashlib.sha256(b).hexdigest() != h:
        sys.exit(f"{n} differs from dev_manifest.json: not uploaded")
    (out / n).write_bytes(b)
(out / "dev_manifest.json").write_bytes((src / "dev_manifest.json").read_bytes())
(out / frozen.name).write_bytes(fb)
print(len(FILES), "development files + manifest + frozen protocol staged")
P
    echo "{\"title\":\"awr-p4iagos-dev\",\"id\":\"$USER_/awr-p4iagos-dev\",\"licenses\":[{\"name\":\"other\"}]}" > "$s/dataset-metadata.json"
    upload "$s" awr-p4iagos-dev "development frame $(date +%FT%H%M)" ;;
  push)
    name="$1"; reps="${2:-}"; d="$STAGE/k_$name"; rm -rf "$d"; mkdir -p "$d"
    sed -e "s|__REPS__|$reps|" "$REPO/scripts/phase4_iagos_kaggle_kernel.py" > "$d/$name.py"
    cat > "$d/kernel-metadata.json" <<J
{"id":"$USER_/$name","title":"$name","code_file":"$name.py","language":"python","kernel_type":"script",
 "is_private":"true","enable_gpu":"false","enable_internet":"true",
 "dataset_sources":["$USER_/awr-p4iagos-code","$USER_/awr-p4iagos-dev"],
 "competition_sources":[],"kernel_sources":[]}
J
    "$KG" kernels push -p "$d" ;;
  status) for n in "$@"; do "$KG" kernels status "$USER_/$n"; done ;;
  pull)
    name="$1"; out="$STAGE/out_$name"; rm -rf "$out"; mkdir -p "$out"
    "$KG" kernels output "$USER_/$name" -p "$out"
    for f in "$out"/*.zip(N); do unzip -q -o "$f" -d "$out" && rm "$f"; done
    mkdir -p "$DATA/logs" "$REPO/results/phase4/iagos/development"
    cp "$out"/*.log "$DATA/logs/kaggle_$name.log" 2>/dev/null || true
    [[ -d "$out/run" ]] && rsync -a "$out/run/" "$REPO/results/phase4/iagos/development/"
    rm -rf "$out"; echo "pulled $name -> results/phase4/iagos/development" ;;
  *) echo "unknown command $cmd" >&2; exit 2 ;;
esac
