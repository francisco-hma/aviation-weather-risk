"""OpenSky Trino historical state vectors (phase 6, step 3, ``v0.6.2``): HOOK ONLY, access pending.

Planned use (phase6-plan.md section 6): at most 40 valid hours at 12 UTC in the test years, chosen by a
rule on
the forecasts only (season x tercile of forecast ISSR area); one query per hour, in series, always filtering
the ``hour`` partition, Iberian box, cruise altitude, one point per aircraft and minute aggregated in SQL.
Output: km flown per level and P(ISSR) class, and the km avoidable by moving to the adjacent model level.
Every number and figure is labelled "modelled exposure, not observed contrails"; nothing is a verification.
``docs/phase6_opensky_addendum.md`` is frozen before the first query. No OpenSky data are redistributed.
"""

from __future__ import annotations


def query_hour(*_args, **_kwargs):
    raise NotImplementedError("OpenSky Trino access pending (phase-6 step 3)")
