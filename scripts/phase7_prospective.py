"""Phase 7, block M6: command line of the prospective pipeline (plan v4, section 9).

    phase7_prospective.py arms                          # inference hashes of the A0 artifacts (results/phase7/a0)
    phase7_prospective.py dates --freeze-surface T --freeze-upper T   # day 0 and earliest opening per risk
    phase7_prospective.py missed register|check ...     # registry of lost passes (in the receipts repository)
    phase7_prospective.py keys --repo R --risk r --out D            # keys/{risk}.parquet, no probabilities
    phase7_prospective.py verify --repo R --risk r      # K7: re-request every receipt of the risk (needs the API)
    phase7_prospective.py recoverable --repo R          # 7-day safeguard; flags RFC 3161 when needed
    phase7_prospective.py delays FILE.csv --kind metar|pirep|sounding   # obs_time, first_seen -> coverage 3/7/30 d
    phase7_prospective.py blind ...                     # the blind counter (once, at the opening)
    phase7_prospective.py open --risk r --order O       # the evaluator's opening (G4 order -> prospective_opened.json)

Nothing here creates a repository, pushes to GitHub or contacts a time-stamping authority on its own: the
destination is ``results/phase7/receipts_config.json`` (written by the coordinator with Francisco), ``verify`` and
``recoverable`` call the activity API only when run, and the RFC 3161 request is made by ``awr.receipts`` only
with a configured ``tsa_url``.  The blind counter and the evaluator refuse to run before the opening date.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr import prospective as pr  # noqa: E402
from awr import prospective_common as pc  # noqa: E402
from awr import receipts as rc  # noqa: E402


def cmd_arms(a) -> int:
    for p in sorted((pc.RESULTS / "a0").glob("*.json")):
        art = json.loads(p.read_text())
        if "arm" in art and isinstance(art.get("inference_sha256"), str):  # artifacts, not reproduction records
            ok = art["inference_sha256"] == pc.inference_hash(art)
            print(f"{art.get('name', p.stem)}\tarm={art.get('arm')}\t{art['inference_sha256']}\t{'ok' if ok else 'MISMATCH'}")
    return 0


def cmd_dates(a) -> int:
    groups = {"wind": a.freeze_surface, "fog": a.freeze_surface, "icing": a.freeze_upper, "turbulence": a.freeze_upper,
              "contrails": a.freeze_upper}
    for risk, freeze in groups.items():
        d0 = pc.day0_after(freeze)
        print(f"{risk}\tday0={d0.date()}\topening not before {pc.earliest_opening(risk, d0).date()}")
    return 0


def cmd_missed(a) -> int:
    if a.what == "register":
        print(json.dumps(pr.register_missed(a.repo, a.risk, a.date, a.cause, a.detail), indent=1))
        return 0
    d0 = pc.day0_of(a.risk, pc.load_windows())
    lost = pr.unaccounted_passes(a.repo, a.risk, d0, a.until or pd.Timestamp.now(tz="UTC").normalize() - pd.Timedelta(days=1))
    print("\n".join(lost) if lost else "every expected pass has a manifest or a registered cause")
    return 1 if lost else 0


def cmd_keys(a) -> int:
    path, sha = pr.write_keys(a.repo, a.risk, a.out)
    print(f"{path}\t{sha}")
    return 0


def _lookup(a):
    cfg = rc.ReceiptsConfig.load(a.config) if a.config else rc.ReceiptsConfig.load()
    return rc.activity_lookup(cfg)


def cmd_verify(a) -> int:
    res = rc.verify_all(a.repo, a.risk, _lookup(a))
    for rel, r in res.items():
        print(f"{rel}\t{'ok ' + r.timestamp.isoformat() if r.ok else 'RECONSTRUCTED: ' + r.reason}")
    return 0 if all(r.ok for r in res.values()) else 1


def cmd_recoverable(a) -> int:
    state = rc.check_recoverable(a.repo, _lookup(a), pd.Timestamp.now(tz="UTC"))
    print(state)
    return 1 if state == "rfc3161_required" else 0


def cmd_delays(a) -> int:
    df = pd.read_csv(a.file, usecols=["obs_time", "first_seen"])
    print(json.dumps(pr.measure_delays(df, a.kind), indent=1, sort_keys=True))
    return 0


def cmd_blind(a) -> int:
    from awr import prospective_blind as pb

    labels = pd.read_parquet(a.labels)
    tables = json.loads(Path(a.tables).read_text())
    times = {k: pd.Timestamp(v) for k, v in json.loads(Path(a.receipt_times).read_text()).items()}
    rep = pb.run_blind_counter(a.risk, a.keys, labels, times, tables, labels_through=a.labels_through)
    print(json.dumps({n: t["status"] for n, t in rep["tables"].items()}, indent=1))
    return 0


def cmd_open(a) -> int:
    from awr import prospective_eval as pe

    tok = pe.authorize_opening(a.risk, a.order, labels_through=a.labels_through)
    print(f"{tok.risk} opened; recorded in {tok.opened_path}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("arms")
    d = sub.add_parser("dates")
    d.add_argument("--freeze-surface", required=True)
    d.add_argument("--freeze-upper", required=True)
    m = sub.add_parser("missed")
    m.add_argument("what", choices=["register", "check"])
    m.add_argument("--repo", type=Path, required=True)
    m.add_argument("--risk", choices=pc.RISKS, required=True)
    m.add_argument("--date")
    m.add_argument("--cause", choices=pr.MISSED_CAUSES)
    m.add_argument("--detail", default="")
    m.add_argument("--until")
    k = sub.add_parser("keys")
    k.add_argument("--repo", type=Path, required=True)
    k.add_argument("--risk", choices=pc.RISKS, required=True)
    k.add_argument("--out", type=Path, required=True)
    for name in ("verify", "recoverable"):
        v = sub.add_parser(name)
        v.add_argument("--repo", type=Path, required=True)
        v.add_argument("--config", type=Path)
        if name == "verify":
            v.add_argument("--risk", choices=pc.RISKS, required=True)
    de = sub.add_parser("delays")
    de.add_argument("file", type=Path)
    de.add_argument("--kind", choices=list(pc.MATURATION_DAYS), required=True)
    b = sub.add_parser("blind")
    b.add_argument("--risk", choices=pc.RISKS, required=True)
    b.add_argument("--keys", type=Path, required=True)
    b.add_argument("--labels", type=Path, required=True, help="parquet: site, level, init_time, lead_h, event")
    b.add_argument("--tables", type=Path, required=True, help="JSON {name: {filter, min_class_rows}}")
    b.add_argument("--receipt-times", type=Path, required=True, help="JSON {manifest_sha256: server time}")
    b.add_argument("--labels-through")
    o = sub.add_parser("open")
    o.add_argument("--risk", choices=pc.RISKS, required=True)
    o.add_argument("--order", type=Path, required=True)
    o.add_argument("--labels-through")
    a = p.parse_args(argv)
    try:
        return {"arms": cmd_arms, "dates": cmd_dates, "missed": cmd_missed, "keys": cmd_keys, "verify": cmd_verify,
                "recoverable": cmd_recoverable, "delays": cmd_delays, "blind": cmd_blind, "open": cmd_open}[a.cmd](a)
    except pc.ProspectiveError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
