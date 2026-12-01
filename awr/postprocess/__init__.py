"""Phase 2: statistical post-processing of the ensemble wind forecasts.

* ``features``: case table (per-model ensemble statistics, targets, references).
* ``emos``: L1, truncated-normal EMOS (minimum CRPS, rolling window, daily refit).
* ``logistic``: L1b, logistic regression for the configuration events E3/E3b.
* ``drn``: L2, distributional regression network (torch, CPU).
* ``walkforward``: yearly walk-forward protocol running the levels.
* ``predict`` (``api``): calibrated forecasts from the saved models.
"""
from awr.postprocess.api import predict

__all__ = ["predict"]
