"""Catalogo fixo de colecoes, variaveis e regioes (nunca vem do usuario)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

COLLECTION_VERSION = "5.12.4"
BASELINE_PERIOD = "1991-2020"
BASELINE_FIRST_YEAR = 1991
BASELINE_LAST_YEAR = 2020
BASELINE_MIN_YEARS = 25
MIN_REGION_COVERAGE = 0.9
# Reanalise de aerossol pode ter pouquissimas celulas isoladas fora da faixa (ex.: 1992-09 apos o Pinatubo,
# 2 de 207.936). Ate 0,01% das celulas validas e mascarado e contado; acima disso o mes e rejeitado.
AEROSOL_MAX_OUTLIER_FRACTION = 1e-4


@dataclass(frozen=True)
class Collection:
    short_name: str
    concept_id: str
    doi: str
    file_tag: str
    variables: tuple[str, ...]


COLLECTIONS: dict[str, Collection] = {
    "M2TMNXSLV": Collection("M2TMNXSLV", "C1276812859-GES_DISC", "10.5067/AP1B0BA5PD2K", "slv", ("T2M",)),
    "M2TMNXFLX": Collection("M2TMNXFLX", "C1276812868-GES_DISC", "10.5067/0JRLVL8YV2Y4", "flx", ("PRECTOTCORR",)),
    "M2TMNXAER": Collection("M2TMNXAER", "C1276812866-GES_DISC", "10.5067/FH9A0MLJPC7N", "aer", ("DUEXTTAU", "TOTEXTTAU")),
}


@dataclass(frozen=True)
class VariableSpec:
    name: str
    collection: str
    source_units: frozenset[str]
    output_unit: str
    raw_min: float
    raw_max: float
    convert: Callable[[float], float]
    out_min: float
    out_max: float
    # Fracao maxima de celulas validas fora de [raw_min, raw_max] que e mascarada (NaN) em vez de
    # rejeitar o mes inteiro. 0.0 = rigido (qualquer celula fora da faixa rejeita o mes).
    max_outlier_fraction: float = 0.0


def _kelvin_to_celsius(value: float) -> float:
    return value - 273.15


def _flux_to_mm_per_day(value: float) -> float:
    return value * 86400.0


def _identity(value: float) -> float:
    return value


VARIABLES: dict[str, VariableSpec] = {
    "T2M": VariableSpec("T2M", "M2TMNXSLV", frozenset({"K"}), "degC", 150.0, 350.0, _kelvin_to_celsius, -90.0, 60.0),
    "PRECTOTCORR": VariableSpec(
        "PRECTOTCORR", "M2TMNXFLX", frozenset({"kg m-2 s-1"}), "mm/day", -1e-9, 0.01, _flux_to_mm_per_day, 0.0, 150.0
    ),
    "DUEXTTAU": VariableSpec(
        "DUEXTTAU", "M2TMNXAER", frozenset({"1", "dimensionless"}), "1", 0.0, 10.0, _identity, 0.0, 10.0, AEROSOL_MAX_OUTLIER_FRACTION
    ),
    "TOTEXTTAU": VariableSpec(
        "TOTEXTTAU", "M2TMNXAER", frozenset({"1", "dimensionless"}), "1", 0.0, 10.0, _identity, 0.0, 10.0, AEROSOL_MAX_OUTLIER_FRACTION
    ),
}


@dataclass(frozen=True)
class Region:
    key: str
    label: str
    lat_min: float
    lat_max: float
    lon_min: float
    lon_max: float


# Caixas por centro de celula (inclusivas). lon em [-180, 180); lon_min > lon_max = cruza o antimeridiano.
REGIONS: tuple[Region, ...] = (
    Region("global", "Global", -90.0, 90.0, -180.0, 180.0),
    Region("south_america", "America do Sul", -56.0, 13.0, -82.0, -34.0),
    Region("amazon", "Amazonia", -15.0, 5.0, -75.0, -45.0),
    Region("brazil_central", "Brasil Central", -20.0, -10.0, -55.0, -45.0),
    Region("northeast_brazil", "Nordeste do Brasil", -18.0, -2.0, -48.0, -34.0),
    Region("tropical_atlantic", "Atlantico Tropical", -10.0, 10.0, -35.0, -10.0),
    Region("south_atlantic", "Atlantico Sul", -40.0, -15.0, -35.0, 10.0),
    Region("sahara_dust_corridor", "Corredor de poeira do Saara", 10.0, 25.0, -60.0, -15.0),
)
