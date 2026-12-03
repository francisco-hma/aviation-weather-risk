#!/usr/bin/env python3
"""Prepare the phase 8 METAR development copies and custody manifests."""
from awr.nowcast.custody import prepare_metar

if __name__ == "__main__":
    prepare_metar()
