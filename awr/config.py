"""Project configuration: data directory and airport reference points."""
from __future__ import annotations

import os
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path) -> None:
    """Minimal .env parser: KEY=VALUE lines, '#' comments, optional quotes.

    Values already present in the environment win (setdefault).
    """
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip("'\"")
        if key.strip() and value:
            os.environ.setdefault(key.strip(), value)


load_dotenv(_REPO_ROOT / ".env")

# Large data (ensembles, METAR archive, logs) lives outside the repository.
DATA_DIR = Path(os.environ.get("AWR_DATA_DIR", "~/data/aviation-weather-risk")).expanduser()

# Airport reference points (ARP): (latitude, longitude) in degrees, east positive.
SITES: dict[str, tuple[float, float]] = {
    "LEMD": (40.4719, -3.5626),  # Madrid-Barajas
    "LEMG": (36.6749, -4.4991),  # Malaga-Costa del Sol
}
