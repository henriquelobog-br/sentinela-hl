"""Utilitarios de teste: fixtures reais baixadas em 15/12/2026.

- psl_tna.data / psl_tsa.data: copias integrais dos arquivos do NOAA PSL.
- RAPID_layers_v2024-2.nc: copia integral (40 KB). RAPID_transports_v2024-2_min.nc: so time_1m e amoc_depth_1m do
  arquivo oficial de 7 MB, sem alteracao de valores (o parser so le essas duas variaveis).
- rapid_data_download.html: pagina https://rapid.ac.uk/data/data-download.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta, date
from pathlib import Path
from typing import Callable, Optional

import netCDF4
import numpy as np

from sentinela.climate_atlantic.fetch import AtlanticFetchError, Fetched
from sentinela.climate_atlantic.sources import (
    RAPID_DOWNLOAD_PAGE,
    TNA_URL,
    TSA_URL,
    rapid_layers_url,
    rapid_transports_url,
)

FIX = Path(__file__).parent / "fixtures"
LAST_MODIFIED = "Tue, 15 Dec 2026 09:26:25 GMT"
NAMES = {
    TNA_URL: "psl_tna.data",
    TSA_URL: "psl_tsa.data",
    RAPID_DOWNLOAD_PAGE: "rapid_data_download.html",
    rapid_transports_url("v2024-2"): "RAPID_transports_v2024-2_min.nc",
    rapid_layers_url("v2024-2"): "RAPID_layers_v2024-2.nc",
}
TODAY = date(2026, 12, 15)


def raw(url: str) -> bytes:
    return (FIX / NAMES[url]).read_bytes()


def text(url: str) -> str:
    return raw(url).decode("ascii")


def fetched(url: str, body: Optional[bytes] = None) -> Fetched:
    b = raw(url) if body is None else body
    return Fetched(url, b, hashlib.sha256(b).hexdigest(), LAST_MODIFIED)


def rewrite_nc(name: str, *, version: Optional[str] = None, drop_last: int = 0,
               edit: Optional[dict[str, Callable[[np.ndarray], np.ndarray]]] = None,
               attrs: Optional[dict[str, str]] = None, var_attrs: Optional[dict[str, dict[str, str]]] = None) -> bytes:
    """Copia em memoria de uma fixture netCDF com versao/valores/meses alterados (para testar travas)."""
    src = netCDF4.Dataset(str(FIX / name))
    n = len(src.dimensions["time_1m"]) - drop_last
    dst = netCDF4.Dataset("mem.nc", "w", memory=1 << 16)
    g = {k: src.getncattr(k) for k in src.ncattrs()}
    if version:
        g["Dataset_version"] = version
    if drop_last:
        last = date(1950, 1, 1) + timedelta(days=float(src.variables["time_1m"][n - 1]))
        g["time_coverage_end"] = last.isoformat()
    g.update(attrs or {})
    dst.setncatts(g)
    dst.createDimension("time_1m", n)
    for vname, v in src.variables.items():
        fill = v.getncattr("_FillValue") if "_FillValue" in v.ncattrs() else None
        o = dst.createVariable(vname, v.dtype, v.dimensions, fill_value=fill)
        o.setncatts({k: v.getncattr(k) for k in v.ncattrs() if k != "_FillValue"} | (var_attrs or {}).get(vname, {}))
        data = np.array(v[:n], dtype=float)
        if edit and vname in edit:
            data = edit[vname](data)
        o[:] = data
    src.close()
    return bytes(dst.close())


def rapid_pair(version: str = "v2024-2", **kw) -> dict[str, bytes]:
    """Overrides de URL -> bytes para transports e layers de uma 'versao' sintetica."""
    t_edit = {k: v for k, v in (kw.pop("edit", None) or {}).items()}
    return {
        rapid_transports_url(version): rewrite_nc("RAPID_transports_v2024-2_min.nc", version=version, edit=t_edit, **kw),
        rapid_layers_url(version): rewrite_nc("RAPID_layers_v2024-2.nc", version=version, **kw),
    }


def download_page(*names: str) -> bytes:
    links = "".join(f'<label><input type="checkbox"> {n}</label>' for n in names)
    return f"<html><body><form>{links}</form></body></html>".encode()


class FixtureFetcher:
    def __init__(self, fail=None, override=None):
        self.fail = set(fail or ())
        self.override = dict(override or {})
        self.calls: list[str] = []

    def fetch(self, url):
        self.calls.append(url)
        if url in self.fail:
            raise AtlanticFetchError(f"{url}: HTTP 503")
        if url in self.override:
            body = self.override[url]
            return fetched(url, body.encode("ascii") if isinstance(body, str) else body)
        if url not in NAMES:
            raise AtlanticFetchError(f"{url}: HTTP 404")
        return fetched(url)
