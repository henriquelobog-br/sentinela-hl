"""Utilitarios de teste: fixtures reais baixadas em 15/12/2026 (HOT, BCO-DMO/ERDDAP v10 e NOAA GML).

A fixture da API do BCO-DMO foi reduzida ao no do dataset 3782 (titulo, identificadores, licenca, versao e data).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from sentinela.climate_acidification.fetch import AcidFetchError, Fetched
from sentinela.climate_acidification.sources import BATS_API_URL, HOT_URL, MLO_URL, bats_data_url, bats_info_url

FIX = Path(__file__).parent / "fixtures"
LAST_MODIFIED = "Tue, 06 Jan 2026 20:30:28 GMT"
NAMES = {
    HOT_URL: "hot_surface_co2.txt",
    BATS_API_URL: "bco_dmo_api_3782.json",
    bats_info_url(10): "bats_v10_info.csv",
    bats_data_url(10): "bats_v10_surface.csv",
    MLO_URL: "co2_mm_mlo.csv",
}


def text(url: str) -> str:
    return (FIX / NAMES[url]).read_text(encoding="ascii")


def fetched(url: str, body_text: str | None = None) -> Fetched:
    body = (FIX / NAMES[url]).read_bytes() if body_text is None else body_text.encode("ascii")
    return Fetched(url, body.decode("ascii"), hashlib.sha256(body).hexdigest(), LAST_MODIFIED)


def hot_with(cruise: int, column: int, delta: float, fmt: str = "{:.4f}") -> str:
    """Copia do HOT com a coluna (indice 0-based) de um cruzeiro alterada em delta."""
    out = []
    for line in text(HOT_URL).splitlines(keepends=True):
        parts = line.split("\t")
        if parts and parts[0].strip() == str(cruise):
            parts[column] = fmt.format(float(parts[column]) + delta)
            line = "\t".join(parts)
        out.append(line)
    return "".join(out)


class FixtureFetcher:
    def __init__(self, fail=None, override=None):
        self.fail = set(fail or ())
        self.override = dict(override or {})
        self.calls: list[str] = []

    def fetch(self, url):
        self.calls.append(url)
        if url in self.fail:
            raise AcidFetchError(f"{url}: HTTP 503")
        if url not in NAMES and url not in self.override:
            raise AcidFetchError(f"{url}: HTTP 404")
        return fetched(url, self.override.get(url))
