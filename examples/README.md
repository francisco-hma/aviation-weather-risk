# Quickstart example

`quickstart.py` is a **teaching sample, not a published result**: it shows the whole chain of the project on a tiny
dataset, in about 100 lines you can read top to bottom.

```bash
pip install -e .            # or: pip install numpy pandas matplotlib scikit-learn, and run from the repo root
python examples/quickstart.py   # offline, a few seconds; writes examples/quickstart.png
```

It takes the 51 members of the ECMWF IFS ensemble for Madrid-Barajas (December 2023 and January 2024), computes the
runway crosswind of every member with the repository's own functions, turns the share of members above 5 kt into a
probability, fits a simple recalibration on December and scores it on January with the Brier score, against the raw
ensemble and climatology.

With two months and 36 events in the scoring month, the differences between the raw and the recalibrated forecast are
within noise; the real evaluation (years of data, confidence intervals, sealed tests) is in the [README](../README.md).
`data/` holds the sample, built by `scripts/build_example_data.py` from ECMWF open data (CC BY 4.0) and IEM METAR wind
(public domain; decoded wind only). The 5 kt threshold is chosen to have events to count, not an operating limit.
