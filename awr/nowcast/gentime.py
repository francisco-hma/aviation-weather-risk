"""``genTime`` of an RFC 3161 response, read from the signed ``TSTInfo`` only.

The text of a whole response also prints ``PKIStatusInfo.statusString``, which nobody signs: over plain HTTP it can be
made to carry a ``Time stamp:`` line ahead of the real one, and ``openssl ts -verify`` still accepts the response.
:func:`awr.receipts.timestamp_time` (phase 7, not touched) reads that text; phase 8 reads the token."""
from __future__ import annotations

import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

import pandas as pd

from awr.receipts import ProspectiveError


def timestamp_time(response: bytes, openssl: str = "openssl") -> pd.Timestamp:
    """The ``genTime`` of the token inside ``response``.  It says nothing about the signature: verify that apart."""
    with tempfile.TemporaryDirectory() as folder:
        reply, token = Path(folder) / "reply.tsr", Path(folder) / "token.tst"
        reply.write_bytes(response)
        for args in (["-in", str(reply), "-token_out", "-out", str(token)], ["-token_in", "-in", str(token), "-text"]):
            done = subprocess.run([openssl, "ts", "-reply", *args], capture_output=True, timeout=60)
            if done.returncode:
                raise ProspectiveError("not a time-stamp response with a token")
    lines = [line for line in done.stdout.decode(errors="replace").splitlines() if line.startswith("Time stamp:")]
    if len(lines) != 1:
        raise ProspectiveError(f"{len(lines)} time stamps in the token")
    raw = lines[0].split(":", 1)[1].strip().removesuffix(" GMT")
    found = re.fullmatch(r"(.*:\d\d)(?:\.(\d+))?( \d{4})", raw)  # a TSA may give fractions of a second
    if not found:
        raise ProspectiveError(f"unreadable time stamp {raw!r}")
    whole = pd.Timestamp(datetime.strptime(found[1] + found[3], "%b %d %H:%M:%S %Y")).tz_localize("UTC")
    digits = found[2] or ""
    # to the nanosecond, rounding up what is left: a stamp is never moved earlier
    extra = int(digits[:9].ljust(9, "0")) + bool(digits[9:].strip("0"))
    return whole + pd.Timedelta(extra, unit="ns")
