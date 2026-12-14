"""Utilitarios de teste: fixtures reais baixadas em 14/12/2026 (NOAA NCEI e JMA)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from sentinela.climate_ohc.fetch import Fetched, OhcFetchError

FIX = Path(__file__).parent / "fixtures"
LAST_MODIFIED = "Tue, 06 Oct 2026 03:04:22 GMT"


def fixture_name(url: str) -> str:
    if url.endswith("ohc_global_1955.txt"):
        return "jma_ohc_global_1955.txt"
    parts = url.split("/")
    return f"ncei_{parts[-2]}_{parts[-1]}"


def fetched(url: str, text: str | None = None) -> Fetched:
    body = (FIX / fixture_name(url)).read_bytes() if text is None else text.encode("ascii")
    return Fetched(url, body.decode("ascii"), hashlib.sha256(body).hexdigest(), LAST_MODIFIED)


class FixtureFetcher:
    def __init__(self, fail=None, override=None):
        self.fail = set(fail or ())
        self.override = dict(override or {})
        self.calls: list[str] = []

    def fetch(self, url):
        self.calls.append(url)
        if url in self.fail:
            raise OhcFetchError(f"{url}: HTTP 503")
        return fetched(url, self.override.get(url))
