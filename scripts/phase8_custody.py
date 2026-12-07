#!/usr/bin/env python3
"""Prepare the phase 8 METAR development copies, custody manifests and daily source digests."""
from awr.nowcast.custody import pin_daily_sources, prepare_metar, prepare_training_metar

if __name__ == "__main__":
    prepare_metar()
    prepare_training_metar()
    pin_daily_sources()
