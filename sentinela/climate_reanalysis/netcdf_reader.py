"""Leitura estrita de grade MERRA-2 mensal (NetCDF4/HDF5) com mascara de fill e unidades."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .catalog import COLLECTION_VERSION, VariableSpec

NATIVE_NLAT = 361
NATIVE_NLON = 576
NATIVE_DLAT = 0.5
NATIVE_DLON = 0.625


class Merra2ContractError(RuntimeError):
    """Arquivo fora do contrato esperado (variavel, unidade, grade, faixa fisica)."""


@dataclass(frozen=True)
class GridField:
    variable: str
    lat: np.ndarray
    lon: np.ndarray
    values: np.ndarray  # convertido para a unidade de saida; NaN = mascarado
    output_unit: str
    masked_cells: int
    outlier_cells: int = 0  # celulas fora da faixa fisica mascaradas (tolerancia limitada, ver VariableSpec)
    outlier_min: float | None = None  # menor/maior valor bruto entre as celulas descartadas (diagnostico)
    outlier_max: float | None = None


def _norm_units(text: object) -> str:
    return " ".join(str(text).split())


def _check_axis(ds, name: str, units_prefix: str, size: int, step: float) -> np.ndarray:
    if name not in ds.variables:
        raise Merra2ContractError(f"eixo {name} ausente")
    var = ds.variables[name]
    units = _norm_units(getattr(var, "units", ""))
    if not units.startswith(units_prefix):
        raise Merra2ContractError(f"unidade inesperada no eixo {name}: {units!r}")
    values = np.asarray(var[:], dtype=np.float64)
    if values.ndim != 1 or values.size != size:
        raise Merra2ContractError(f"eixo {name} fora da grade nativa ({values.size} != {size})")
    if not np.allclose(np.diff(values), step, atol=1e-4):
        raise Merra2ContractError(f"espacamento do eixo {name} diferente de {step} graus")
    return values


def read_variable_field(path: Path, spec: VariableSpec, *, collection: str, year_month: str) -> GridField:
    import netCDF4  # dependencia ja presente no repo (netcdf4>=1.7)

    with netCDF4.Dataset(str(path), "r") as ds:
        ds.set_auto_maskandscale(False)
        version = getattr(ds, "VersionID", None)
        if version is not None and str(version) != COLLECTION_VERSION:
            raise Merra2ContractError(f"VersionID inesperado: {version!r}")
        short = getattr(ds, "ShortName", None)
        if short is not None and str(short) != collection:
            raise Merra2ContractError(f"ShortName inesperado: {short!r}")
        begin = getattr(ds, "RangeBeginningDate", None)
        if begin is not None and not str(begin).startswith(year_month):
            raise Merra2ContractError(f"RangeBeginningDate {begin!r} nao corresponde a {year_month}")

        lat = _check_axis(ds, "lat", "degrees_north", NATIVE_NLAT, NATIVE_DLAT)
        lon = _check_axis(ds, "lon", "degrees_east", NATIVE_NLON, NATIVE_DLON)
        if abs(lat[0] + 90.0) > 1e-4 or abs(lat[-1] - 90.0) > 1e-4:
            raise Merra2ContractError("eixo lat nao cobre -90..90")

        if spec.name not in ds.variables:
            raise Merra2ContractError(f"variavel {spec.name} ausente em {collection}")
        var = ds.variables[spec.name]
        units = _norm_units(getattr(var, "units", ""))
        if units not in spec.source_units:
            raise Merra2ContractError(f"unidade inesperada para {spec.name}: {units!r}")
        dims = tuple(var.dimensions)
        raw = np.asarray(var[...])
        if dims == ("time", "lat", "lon"):
            if raw.shape[0] != 1:
                raise Merra2ContractError(f"{spec.name}: arquivo mensal deve ter 1 passo de tempo")
            raw = raw[0]
        elif dims != ("lat", "lon"):
            raise Merra2ContractError(f"{spec.name}: dimensoes inesperadas {dims}")
        if raw.shape != (NATIVE_NLAT, NATIVE_NLON):
            raise Merra2ContractError(f"{spec.name}: forma {raw.shape} fora da grade nativa")

        fills = []
        for attr in ("_FillValue", "missing_value"):
            if attr in var.ncattrs():
                fills.extend(np.atleast_1d(np.asarray(var.getncattr(attr), dtype=raw.dtype)).tolist())
        data = raw.astype(np.float64)
        mask = ~np.isfinite(data)
        for fv in fills:
            mask |= data == float(np.asarray(fv, dtype=raw.dtype))
        scale = float(var.getncattr("scale_factor")) if "scale_factor" in var.ncattrs() else 1.0
        offset = float(var.getncattr("add_offset")) if "add_offset" in var.ncattrs() else 0.0
        data = data * scale + offset
        data[mask] = np.nan

    finite = np.isfinite(data)
    n_valid = int(finite.sum())
    if n_valid == 0:
        raise Merra2ContractError(f"{spec.name}: nenhuma celula valida")
    out_of_range = finite & ((data < spec.raw_min) | (data > spec.raw_max))
    bad = int(out_of_range.sum())
    outlier_min = outlier_max = None
    if bad:
        bad_values = data[out_of_range]
        outlier_min, outlier_max = float(bad_values.min()), float(bad_values.max())
        allowed = int(np.floor(spec.max_outlier_fraction * n_valid))
        if bad > allowed:
            raise Merra2ContractError(
                f"{spec.name}: {bad} celulas fora da faixa fisica [{spec.raw_min}, {spec.raw_max}] "
                f"{sorted(spec.source_units)[0]} (minimo {outlier_min:g}, maximo {outlier_max:g}; tolerado ate {allowed})"
            )
        data = np.where(out_of_range, np.nan, data)  # mascarado e contado; nunca entra na media
    converted = np.where(np.isfinite(data), spec.convert(data), np.nan)
    return GridField(spec.name, lat, lon, converted, spec.output_unit, int(mask.sum()), bad, outlier_min, outlier_max)
