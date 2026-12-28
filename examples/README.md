# Quickstart example

`quickstart.py` is a **teaching sample, not a published result**: the whole chain of the project on a small dataset,
in about 100 lines you can read top to bottom.

```bash
pip install -e .                # or numpy pandas matplotlib scikit-learn, and run from the repo root
python examples/quickstart.py   # offline, a few seconds; prints three scores, writes examples/quickstart.png
```

Question: at Madrid-Barajas, will the wind go beyond the criterion for keeping the preferential runway configuration
(event E3, the headline event of the project; 07-23 local time)? It takes the 51 members of the ECMWF IFS ensemble (00 UTC
runs, leads up to 48 h), computes E3 per member with the repository's own functions, and uses the share of members as the
raw probability. A simple logistic correction is fitted on 1 Oct - 31 Dec 2023 and everything is scored once on
1 Jan - 31 Mar 2024 with the Brier score (lower is better): usual frequency 0.176, raw forecast 0.100, corrected 0.078.
The periods were fixed before looking at any score. One airport, one winter and no confidence intervals: the real
evaluation (years of data, intervals, sealed tests) is in the [README](../README.md). `data/` (under 1 MB) is built by
`scripts/build_example_data.py` from ECMWF open data (CC BY 4.0) and IEM METAR wind (public domain, decoded wind only).
