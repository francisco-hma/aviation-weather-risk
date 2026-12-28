"""Shared pytest configuration.

Tests marked ``data`` read the project's local data folder (``AWR_DATA_DIR``, default
``~/data/aviation-weather-risk``). A stranger who clones the repository has no such folder, so those tests are skipped
with a clear reason instead of failing. Tests marked ``slow`` are deselected by default in ``pyproject.toml``.
"""

from __future__ import annotations

import pytest

from awr import config


def _data_dir_has_data() -> bool:
    d = config.DATA_DIR
    return d.is_dir() and any(d.iterdir())


def pytest_collection_modifyitems(config, items):
    if _data_dir_has_data():
        return
    skip = pytest.mark.skip(
        reason="needs the local data folder: AWR_DATA_DIR is unset, missing or empty (see README, 'Data')"
    )
    for item in items:
        if "data" in item.keywords:
            item.add_marker(skip)
