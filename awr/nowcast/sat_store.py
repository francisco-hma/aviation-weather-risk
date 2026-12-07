"""Thin access to the EUMETSAT Data Store for MSG CLM and CTH (phase 8, T3).

Credentials are read only by the eumdac library itself (``eumdac.cli_helpers.load_credentials``); this module never
opens, prints or copies them.  eumdac sets no timeout on its requests, so a default one is added here: without it a
connection that dies during sleep would hang a launchd job for good.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import requests

import awr  # noqa: F401  (sets SSL_CERT_FILE)

COLLECTIONS = {"CLM": "EO:EUM:DAT:MSG:CLM", "CTH": "EO:EUM:DAT:MSG:CTH"}
TIMEOUT_S = 60
DOWNLOAD_WALL_S, LISTING_WALL_S = 90, 300
# The query keys of both collections.  eumdac only uses their names, to validate a query, but fetches them from an
# endpoint of their own on every new collection object, and that endpoint often takes more than the timeout.
_SEARCH_KEYS = ("bbox", "dtend", "dtstart", "geo", "publication", "sat", "set", "sort", "title", "type")


@dataclass(frozen=True)
class Item:
    id: str
    nominal: datetime
    published: datetime | None


class Throttled(Exception):
    """The service answered 429.  Raised on the first one, so that eumdac does not wait inside for as long as it likes."""

    def __init__(self, retry_after: float | None = None) -> None:
        super().__init__("429")
        self.retry_after = retry_after


class DeadlineExceeded(Exception):
    """The time budget of a slot or of a listing ran out."""


_BUDGET = threading.local()
_ON_THROTTLE: list[Callable[[], None]] = []


@contextmanager
def budget(seconds: float):
    """Every request and download chunk of this thread inside the block has to start before ``seconds`` have passed."""
    previous = getattr(_BUDGET, "deadline", None)
    _BUDGET.deadline = time.monotonic() + seconds
    try:
        yield
    finally:
        _BUDGET.deadline = previous


def remaining() -> float:
    deadline = getattr(_BUDGET, "deadline", None)
    if deadline is None:
        return float("inf")
    left = deadline - time.monotonic()
    if left <= 0:
        raise DeadlineExceeded("time budget spent")
    return left


def bounded(function: Callable, seconds: float):
    """``function()`` with a wall-clock limit.  A socket timeout only measures silence, so a response that trickles can
    last for ever: the work runs in a daemon thread that is abandoned when the time (or the budget) is up."""
    seconds = min(seconds, remaining())
    done: list = []
    failed: list = []

    def target():
        try:
            with budget(seconds):
                done.append(function())
        except BaseException as e:  # noqa: BLE001 - handed to the caller
            failed.append(e)

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        raise DeadlineExceeded("wall-clock limit")
    if failed:
        raise failed[0]
    return done[0]


@contextmanager
def on_throttle(callback: Callable[[], None]):
    _ON_THROTTLE.append(callback)
    try:
        yield
    finally:
        _ON_THROTTLE.remove(callback)


def _retry_after(response) -> float | None:
    try:
        return max(0.0, float(response.json()["message"]["retryAfter"]) / 1000 - time.time())
    except Exception:  # noqa: BLE001 - only a hint
        value = response.headers.get("Retry-After", "")
        return float(value) if value.isdigit() else None


def _guard_transport(seconds: float) -> None:
    original = requests.Session.request
    if getattr(original, "_awr_guard", False):
        return

    def request(self, method, url, **kwargs):
        timeout = kwargs.get("timeout") or seconds
        left = remaining()
        kwargs["timeout"] = min(timeout, max(left, 1.0)) if isinstance(timeout, int | float) else timeout
        response = original(self, method, url, **kwargs)
        if response.status_code == 429:
            for callback in list(_ON_THROTTLE):
                callback()
            raise Throttled(_retry_after(response))
        return response

    request._awr_guard = True
    requests.Session.request = request


def _adapter(max_retries: int, backoff_factor: float):
    """eumdac's adapter without its logging and without urllib3 sleeping on Retry-After by itself."""
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    return HTTPAdapter(max_retries=Retry(
        total=max_retries, backoff_factor=backoff_factor, status_forcelist=[500, 502, 503, 504],
        allowed_methods=["HEAD", "GET", "OPTIONS", "POST"], raise_on_status=False, respect_retry_after_header=False))


def _quiet_library() -> None:
    """Library messages quote URLs, responses and, on a failed renewal, the token: none of them reaches a log."""
    import eumdac.request

    eumdac.request._get_adapter = _adapter
    for name in ("eumdac", "urllib3"):
        logger = logging.getLogger(name)
        logger.addHandler(logging.NullHandler())
        logger.propagate = False
        logger.setLevel(logging.CRITICAL + 1)


class Store:
    def __init__(self, timeout: float = TIMEOUT_S, credentials: tuple[str, str] | None = None) -> None:
        import eumdac
        from eumdac.cli_helpers import load_credentials

        _guard_transport(timeout)
        _quiet_library()
        self.datastore = eumdac.DataStore(eumdac.AccessToken(credentials or load_credentials()))
        self._collections: dict = {}

    def _collection(self, product: str):
        if product not in self._collections:
            collection = self.datastore.get_collection(COLLECTIONS[product])
            collection._search_options = {key: {} for key in _SEARCH_KEYS}
            self._collections[product] = collection
        return self._collections[product]

    def _results(self, product: str, start: datetime, end: datetime):
        def naive(t):
            return t.astimezone(UTC).replace(tzinfo=None)

        return self._collection(product).search(
            dtstart=naive(start - timedelta(minutes=1)), dtend=naive(end + timedelta(minutes=1)))

    def list_products(self, product: str, start: datetime, end: datetime) -> dict[str, dict]:
        """``{id: {"ingested", "sensing"}}`` from the search pages themselves.  Reading a date from a product object of
        eumdac costs one request per product, to an endpoint that often takes more than the timeout."""
        return bounded(lambda: self._list_products(product, start, end), LISTING_WALL_S)

    def _list_products(self, product: str, start: datetime, end: datetime) -> dict[str, dict]:
        results = self._results(product, start, end)
        times: dict[str, dict] = {}
        pages = results._yield_products

        def keeping(page):
            for feature in page["features"]:
                properties = feature.get("properties", {})
                times[feature["id"]] = {"ingested": properties.get("updated"), "sensing": properties.get("date")}
            return pages(page)

        results._yield_products = keeping
        return {str(p): times[str(p)] for p in results}

    def search(self, product: str, start: datetime, end: datetime) -> list[Item]:
        """Every product with nominal time in [start, end]; eumdac follows the pages."""
        out = []
        for p in self._results(product, start, end):
            nominal = p.sensing_start.replace(tzinfo=UTC)
            if start <= nominal <= end:
                out.append(Item(str(p), nominal, p.ingested.replace(tzinfo=UTC) if p.ingested else None))
        return out

    def download(self, product: str, product_id: str, dest: Path) -> int:
        return bounded(lambda: self._download(product, product_id, dest), DOWNLOAD_WALL_S)

    def _download(self, product: str, product_id: str, dest: Path) -> int:
        item = self.datastore.get_product(COLLECTIONS[product], product_id)
        with item.open() as source, open(dest, "wb") as target:
            while chunk := source.read(1 << 16):
                remaining()  # raises once the budget is spent, also for a download that only trickles
                target.write(chunk)
        return dest.stat().st_size
