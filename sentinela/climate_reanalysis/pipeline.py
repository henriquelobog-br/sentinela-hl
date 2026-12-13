"""Orquestracao: CMR -> download -> leitura -> agregacao -> baseline -> upsert."""

from __future__ import annotations

import math
import tempfile
from dataclasses import asdict, dataclass
from dataclasses import field as dc_field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional, Protocol

from .aggregate import area_weighted_mean
from .catalog import (
    BASELINE_MIN_YEARS,
    BASELINE_PERIOD,
    COLLECTION_VERSION,
    COLLECTIONS,
    MIN_REGION_COVERAGE,
    REGIONS,
    VARIABLES,
    Region,
)
from .cmr import Granule
from .netcdf_reader import Merra2ContractError, read_variable_field


class Downloader(Protocol):
    def download(self, url: str, dest: Path): ...


class BaselineSource(Protocol):
    def baseline_values(self, region_key: str, variable: str, month: int) -> list[float]: ...


@dataclass
class MonthlyRow:
    year_month: str  # YYYY-MM-01
    region_key: str
    region_label: str
    variable: str
    collection: str
    collection_version: str
    doi: str
    value: float
    unit: str
    baseline_period: Optional[str]
    baseline_mean: Optional[float]
    anomaly: Optional[float]
    valid_cells: int
    total_cells: int
    area_weighted: bool
    granule_name: str
    granule_url: str
    source_updated_at: Optional[str]
    ingested_at: str

    def record(self) -> dict:
        return asdict(self)


@dataclass
class MonthResult:
    year_month: str
    rows: list[MonthlyRow]
    rejected: list[str]
    warnings: list[str] = dc_field(default_factory=list)


def compute_rows(
    year_month: str,
    granules: dict[str, Granule],
    files: dict[str, Path],
    *,
    regions: tuple[Region, ...] = REGIONS,
    now: Optional[datetime] = None,
) -> MonthResult:
    ingested = (now or datetime.now(timezone.utc)).isoformat()
    rows: list[MonthlyRow] = []
    rejected: list[str] = []
    warnings: list[str] = []
    for spec in VARIABLES.values():
        collection = COLLECTIONS[spec.collection]
        granule = granules[spec.collection]
        field = read_variable_field(files[spec.collection], spec, collection=collection.short_name, year_month=year_month)
        if field.outlier_cells:
            warnings.append(
                f"{spec.name}: {field.outlier_cells} celula(s) fora da faixa fisica mascarada(s) "
                f"(minimo {field.outlier_min:g}, maximo {field.outlier_max:g}); excluida(s) da media"
            )
        for region in regions:
            agg = area_weighted_mean(field.values, field.lat, field.lon, region)
            if agg.value is None or agg.coverage < MIN_REGION_COVERAGE:
                rejected.append(f"{region.key}/{spec.name}: cobertura {agg.valid_cells}/{agg.total_cells} insuficiente")
                continue
            if not (spec.out_min <= agg.value <= spec.out_max) or not math.isfinite(agg.value):
                raise Merra2ContractError(f"{region.key}/{spec.name}: media {agg.value} fora da faixa fisica")
            rows.append(
                MonthlyRow(
                    year_month=f"{year_month}-01",
                    region_key=region.key,
                    region_label=region.label,
                    variable=spec.name,
                    collection=collection.short_name,
                    collection_version=COLLECTION_VERSION,
                    doi=collection.doi,
                    value=agg.value,
                    unit=spec.output_unit,
                    baseline_period=None,
                    baseline_mean=None,
                    anomaly=None,
                    valid_cells=agg.valid_cells,
                    total_cells=agg.total_cells,
                    area_weighted=True,
                    granule_name=granule.granule_name,
                    granule_url=granule.url,
                    source_updated_at=granule.updated.isoformat() if granule.updated else None,
                    ingested_at=ingested,
                )
            )
    return MonthResult(year_month, rows, rejected, warnings)


def attach_baselines(result: MonthResult, source: BaselineSource) -> None:
    """Anomalia vs. 1991-2020 do proprio MERRA-2; NULL honesto se < 25 anos carregados."""
    month = int(result.year_month[5:7])
    for row in result.rows:
        values = source.baseline_values(row.region_key, row.variable, month)
        if len(values) >= BASELINE_MIN_YEARS:
            mean = sum(values) / len(values)
            row.baseline_period = BASELINE_PERIOD
            row.baseline_mean = mean
            row.anomaly = row.value - mean
        else:
            row.baseline_period = None
            row.baseline_mean = None
            row.anomaly = None


def process_month(
    year_month: str,
    granules: dict[str, Granule],
    downloader: Downloader,
    *,
    work_dir: Optional[Path] = None,
    log: Callable[[str], None] = print,
) -> MonthResult:
    with tempfile.TemporaryDirectory(dir=work_dir) as tmp:
        files: dict[str, Path] = {}
        for short, granule in granules.items():
            dest = Path(tmp) / granule.granule_name
            result = downloader.download(granule.url, dest)
            log(f"download_ok collection={short} granule={granule.granule_name} bytes={getattr(result, 'bytes', '?')}")
            files[short] = dest
        return compute_rows(year_month, granules, files)
