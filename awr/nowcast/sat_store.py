"""Thin access to the EUMETSAT Data Store for MSG CLM and CTH (phase 8, T3).

Credentials are read only by the eumdac library itself (``eumdac.cli_helpers.load_credentials``); this module never
opens, prints or copies them.  eumdac sets no timeout on its requests, so a default one is added here: without it a
connection that dies during sleep would hang a launchd job for good.
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import requests

import awr  # noqa: F401  (sets SSL_CERT_FILE)

COLLECTIONS = {"CLM": "EO:EUM:DAT:MSG:CLM", "CTH": "EO:EUM:DAT:MSG:CTH"}
TIMEOUT_S = 60
# The query keys of both collections.  eumdac only uses their names, to validate a query, but fetches them from an
# endpoint of their own on every new collection object, and that endpoint often takes more than the timeout.
_SEARCH_KEYS = ("bbox", "dtend", "dtstart", "geo", "publication", "sat", "set", "sort", "title", "type")


@dataclass(frozen=True)
class Item:
    id: str
    nominal: datetime
    published: datetime | None


def _default_timeout(seconds: float) -> None:
    original = requests.Session.request
    if getattr(original, "_awr_timeout", False):
        return

    def request(self, method, url, **kwargs):
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = seconds
        return original(self, method, url, **kwargs)

    request._awr_timeout = True
    requests.Session.request = request


class Store:
    def __init__(self, timeout: float = TIMEOUT_S, credentials: tuple[str, str] | None = None) -> None:
        import eumdac
        from eumdac.cli_helpers import load_credentials

        _default_timeout(timeout)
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
        item = self.datastore.get_product(COLLECTIONS[product], product_id)
        with item.open() as source, open(dest, "wb") as target:
            shutil.copyfileobj(source, target)
        return dest.stat().st_size
