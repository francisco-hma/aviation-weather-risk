"""Thin access to the EUMETSAT Data Store for MSG CLM and CTH (phase 8, T3).

Credentials are read only by the eumdac library itself (``eumdac.cli_helpers.load_credentials``); this module never
opens, prints or copies them.  eumdac sets no timeout on its requests, so a default one is added here: without it a
connection that dies during sleep would hang a launchd job for good.
"""
from __future__ import annotations

import logging
import os
import socket
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import requests

import awr  # noqa: F401  (sets SSL_CERT_FILE)

COLLECTIONS = {"CLM": "EO:EUM:DAT:MSG:CLM", "CTH": "EO:EUM:DAT:MSG:CTH"}
TIMEOUT_S = 60
DOWNLOAD_SILENCE_S = 20  # of a product download, whatever the Store's timeout for the rest
DOWNLOAD_WALL_S, LISTING_WALL_S = 90, 300
HANG_GRACE_S, HUNG_EXIT = 30, 75  # beyond its limit, a call that Python cannot cancel ends the process (EX_TEMPFAIL)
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
_ON_THROTTLE: list[Callable[[float | None], None]] = []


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


class _Connections:
    """The connections opened by one operation, so that its deadline can shut them down."""

    def __init__(self) -> None:
        self.expired, self._sockets, self._lock = False, [], threading.Lock()

    def add(self, sock: socket.socket) -> None:
        with self._lock:
            self._sockets.append(sock.dup())  # still reaches the connection after TLS takes the original over
            if self.expired:
                self._shutdown()

    def expire(self) -> None:
        with self._lock:
            self.expired = True
            self._shutdown()

    def _shutdown(self) -> None:
        for sock in self._sockets:
            with suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)

    def close(self) -> None:
        with self._lock:
            for sock in self._sockets:
                sock.close()
            self._sockets.clear()


def _bounded_connect(original: Callable) -> Callable:
    """urllib3's ``create_connection`` with the limit checked after name resolution and before every address: no
    connection attempt starts after the limit, and each one ends by it (its timeout is what is left)."""
    from urllib3.util.connection import allowed_gai_family

    def create_connection(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None, socket_options=None):
        if getattr(_BUDGET, "connections", None) is None:
            return original(address, timeout, source_address, socket_options)
        host, port = address
        found = socket.getaddrinfo(host.strip("[]"), port, allowed_gai_family(), socket.SOCK_STREAM)  # not cancellable
        error: OSError = OSError("getaddrinfo returns an empty list")
        for *_, sockaddr in found:
            left = remaining()
            try:
                return original(sockaddr[:2], min(timeout, left) if isinstance(timeout, int | float) else left,
                                source_address, socket_options)
            except OSError as e:
                error = e
        raise error

    create_connection._awr_tracked = True
    return create_connection


def _track_connections() -> None:
    from urllib3.connection import HTTPConnection
    from urllib3.util import connection

    original = HTTPConnection._new_conn
    if getattr(original, "_awr_tracked", False):
        return
    connection.create_connection = _bounded_connect(connection.create_connection)

    def new_conn(self):
        sock = original(self)
        connections = getattr(_BUDGET, "connections", None)
        if connections is not None:
            connections.add(sock)
        return sock

    new_conn._awr_tracked = True
    HTTPConnection._new_conn = new_conn


def _hung() -> None:
    """A call has outlived its wall-clock limit by ``HANG_GRACE_S`` in a phase Python cannot cancel: the process ends,
    and launchd starts it again (the extraction resumes from its durable parts; every start closes custody again).
    The exit does not depend on the message: stderr is made non-blocking first, so a full pipe only loses the line
    (the exit code 75 says the same)."""
    try:
        with suppress(OSError):
            os.set_blocking(2, False)
            os.write(2, b"a network call outlived its wall-clock limit: exiting so that the job starts again\n")
    finally:
        os._exit(HUNG_EXIT)


@contextmanager
def wall_clock(seconds: float):
    """A wall-clock limit on the network work of this thread.  A socket timeout only measures silence, so a response
    that trickles can last for ever: at the deadline (or at that of the budget) its connections are shut down, and the
    blocked call returns here.  Nothing is left running, so the caller keeps its place until request and files are
    closed.  eumdac opens a new session, and so a new connection, for every request.

    A connection attempt starts only inside the limit and its timeout is what is left (``_bounded_connect``).  Name
    resolution (``getaddrinfo``) runs before a socket exists and cannot be cancelled from Python; it is checked against
    the limit as soon as it returns.  The bound for a resolver (or anything else) that does not return: if the block
    is still running ``HANG_GRACE_S`` after its limit, ``_hung`` ends the process.  Worst case, a call ends at most
    ``HANG_GRACE_S`` (30 s) after its limit, cooperatively or by exiting; no thread is left behind and no third stream
    is opened, since the stuck flow keeps its place until then."""
    seconds = min(seconds, remaining())
    _track_connections()
    connections, previous = _Connections(), getattr(_BUDGET, "connections", None)
    _BUDGET.connections = connections
    finished = threading.Event()

    def watch() -> None:
        if finished.wait(seconds):
            return
        connections.expire()
        if not finished.wait(HANG_GRACE_S):
            _hung()

    timer = threading.Thread(target=watch, name="awr-wall-clock", daemon=True)
    timer.start()
    try:
        with budget(seconds):
            yield
    except Exception as e:
        if connections.expired:
            raise DeadlineExceeded("wall-clock limit") from e
        raise
    else:
        if connections.expired:  # what arrived may be cut short without an error
            raise DeadlineExceeded("wall-clock limit")
    finally:
        finished.set()
        timer.join()
        connections.close()
        _BUDGET.connections = previous


@contextmanager
def silence(seconds: float):
    """The requests of this thread inside the block that name no timeout are cut after this long without an answer.  It
    measures silence between bytes, not the whole answer: one that keeps arriving is not cut."""
    previous = getattr(_BUDGET, "silence", None)
    _BUDGET.silence = seconds
    try:
        yield
    finally:
        _BUDGET.silence = previous


@contextmanager
def on_throttle(callback: Callable[[float | None], None]):
    """``callback(retry_after)`` on every 429, in the thread that received it."""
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
        timeout = kwargs.get("timeout") or getattr(_BUDGET, "silence", None) or seconds
        left = remaining()
        kwargs["timeout"] = min(timeout, max(left, 1.0)) if isinstance(timeout, int | float) else timeout
        response = original(self, method, url, **kwargs)
        if response.status_code == 429:
            retry_after = _retry_after(response)
            for callback in list(_ON_THROTTLE):
                callback(retry_after)
            raise Throttled(retry_after)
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
        with wall_clock(LISTING_WALL_S):
            return self._list_products(product, start, end)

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
        with wall_clock(DOWNLOAD_WALL_S), silence(DOWNLOAD_SILENCE_S):
            return self._download(product, product_id, dest)

    def _download(self, product: str, product_id: str, dest: Path) -> int:
        item = self.datastore.get_product(COLLECTIONS[product], product_id)
        with item.open() as source, open(dest, "wb") as target:
            while chunk := source.read(1 << 16):
                remaining()  # raises once the budget is spent, also for a download that only trickles
                target.write(chunk)
        return dest.stat().st_size
