"""Utilitarios de teste: fixtures reais baixadas em 14/12/2026 (CU, PSMSL, UHSLC, NGL).

- Mapa do CU e series tenv3 do NGL ficam gzipados (o conteudo do mapa e byte a byte o arquivo original; nos
  tenv3 foram mantidas so as 13 primeiras colunas, que sao as lidas pelo pipeline).
- O zip do PSMSL (19 MB) nao entra no repositorio: o teste monta um zip com os 4 arquivos reais das estacoes.
- midas.SA.txt: 120 primeiras linhas + as 7 estacoes avaliadas.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import zipfile
from pathlib import Path

from sentinela.climate_sea_level.fetch import Fetched, SeaLevelFetchError
from sentinela.climate_sea_level.sources import (
    CU_DATA_PAGE,
    CU_MAP_PAGE,
    CU_RELEASE_PAGE,
    GAUGES,
    GNSS_CANDIDATES,
    NGL_MIDAS_URL,
    PSMSL_ZIP_URL,
    cu_map_url,
    cu_series_url,
    psmsl_member,
    tenv3_url,
    uhslc_fd_url,
)

FIX = Path(__file__).parent / "fixtures"
LAST_MODIFIED = "Fri, 21 Aug 2026 19:57:38 GMT"
RELEASE = "2026_rel2"


def psmsl_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for g in GAUGES.values():
            zf.writestr(psmsl_member(g.psmsl_id), (FIX / f"psmsl_{g.psmsl_id}.rlrdata").read_bytes())
    return buf.getvalue()


def fixture_body(url: str) -> bytes:
    table = {
        CU_DATA_PAGE: "cu_data.html",
        CU_RELEASE_PAGE.format(slug="2026rel2"): "cu_rel_2026rel2.html",
        CU_RELEASE_PAGE.format(slug="2026rel2-0"): "cu_rel_2026rel2-0.html",
        CU_MAP_PAGE: "cu_tslc.html",
        cu_series_url(RELEASE): "cu_gmsl_2026rel2_seasons_rmvd.txt",
        uhslc_fd_url(708): "uhslc_d708.csv",
        NGL_MIDAS_URL: "ngl_midas_SA_subset.txt",
    }
    if url == PSMSL_ZIP_URL:
        return psmsl_zip()
    if url == cu_map_url(RELEASE):
        return gzip.decompress((FIX / "cu_total_sea_level_change_2026_rel2.nc.gz").read_bytes())
    for site in GNSS_CANDIDATES:
        if url == tenv3_url(site):
            return gzip.decompress((FIX / f"ngl_{site}.tenv3.gz").read_bytes())
    if url not in table:
        raise SeaLevelFetchError(f"{url}: HTTP 404")
    return (FIX / table[url]).read_bytes()


def fetched(url: str, body: bytes | None = None) -> Fetched:
    data = fixture_body(url) if body is None else body
    return Fetched(url, data, hashlib.sha256(data).hexdigest(), LAST_MODIFIED)


class FixtureFetcher:
    def __init__(self, fail=None, override=None):
        self.fail = set(fail or ())
        self.override = dict(override or {})
        self.calls: list[str] = []

    def fetch(self, url):
        self.calls.append(url)
        if url in self.fail:
            raise SeaLevelFetchError(f"{url}: HTTP 503")
        body = self.override.get(url)
        if isinstance(body, str):
            body = body.encode("utf-8")
        return fetched(url, body)
