"""Catalogo fixo das fontes ENSO (allowlist: nenhum parametro externo entra em URL)."""

from __future__ import annotations

from dataclasses import dataclass

SEASONS = ("DJF", "JFM", "FMA", "MAM", "AMJ", "MJJ", "JJA", "JAS", "ASO", "SON", "OND", "NDJ")


@dataclass(frozen=True)
class EnsoSource:
    series_key: str
    url: str
    kind: str  # "cpc_seasonal" | "psl_monthly" | "cpc_oisst_monthly"
    sst_product: str
    base_period: str
    derivation: str  # "cpc_official" | "sentinela_3m_running_mean"
    min_rows: int


RONI = EnsoSource(
    "RONI",
    "https://www.cpc.ncep.noaa.gov/data/indices/RONI.ascii.txt",
    "cpc_seasonal",
    "ERSST.v6",
    "1991-2020",
    "cpc_official",
    900,
)
ONI = EnsoSource(
    "ONI",
    "https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt",
    "cpc_seasonal",
    "ERSST.v6",
    "centered-30y-updated-5y",
    "cpc_official",
    900,
)
PSL = EnsoSource(
    "PSL_NINO34",
    "https://psl.noaa.gov/data/correlation/nina34.anom.data",
    "psl_monthly",
    "ERSST.v6",
    "1981-2010",
    "sentinela_3m_running_mean",
    900,
)
OISST = EnsoSource(
    "OISST_NINO34",
    "https://www.cpc.ncep.noaa.gov/data/indices/sstoi.indices",
    "cpc_oisst_monthly",
    "OISST.v2.1",
    "1991-2020",
    "sentinela_3m_running_mean",
    500,
)

SOURCES: tuple[EnsoSource, ...] = (RONI, ONI, PSL, OISST)
ALLOWED_HOSTS = frozenset({"www.cpc.ncep.noaa.gov", "psl.noaa.gov"})
