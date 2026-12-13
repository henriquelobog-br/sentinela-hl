"""Media ponderada por area com cos(lat) (radianos) e mascara de celulas invalidas."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from .catalog import Region


@dataclass(frozen=True)
class AggregateResult:
    value: Optional[float]
    valid_cells: int
    total_cells: int

    @property
    def coverage(self) -> float:
        return self.valid_cells / self.total_cells if self.total_cells else 0.0


def normalize_lon(lon: np.ndarray) -> np.ndarray:
    lon = np.asarray(lon, dtype=np.float64)
    out = ((lon + 180.0) % 360.0) - 180.0
    return out


def region_mask(lat: np.ndarray, lon: np.ndarray, region: Region) -> np.ndarray:
    lat = np.asarray(lat, dtype=np.float64)
    lat_sel = (lat >= region.lat_min) & (lat <= region.lat_max)
    if region.lon_min <= -180.0 and region.lon_max >= 180.0:
        lon_sel = np.ones(np.shape(lon), dtype=bool)
    else:
        lonn = normalize_lon(lon)
        if region.lon_min <= region.lon_max:
            lon_sel = (lonn >= region.lon_min) & (lonn <= region.lon_max)
        else:
            lon_sel = (lonn >= region.lon_min) | (lonn <= region.lon_max)
    return np.outer(lat_sel, lon_sel)


def area_weighted_mean(field: np.ndarray, lat: np.ndarray, lon: np.ndarray, region: Region) -> AggregateResult:
    data = np.asarray(field, dtype=np.float64)
    if data.shape != (np.size(lat), np.size(lon)):
        raise ValueError("forma do campo nao corresponde a grade lat/lon")
    box = region_mask(lat, lon, region)
    valid = box & np.isfinite(data)
    total = int(box.sum())
    n_valid = int(valid.sum())
    if n_valid == 0:
        return AggregateResult(None, 0, total)
    weights = np.cos(np.deg2rad(np.asarray(lat, dtype=np.float64)))
    weights = np.clip(weights, 0.0, None)[:, None] * np.ones((1, np.size(lon)))
    w = np.where(valid, weights, 0.0)
    sum_w = float(w.sum())
    if sum_w <= 0.0:
        return AggregateResult(None, n_valid, total)
    value = float(np.sum(np.where(valid, data, 0.0) * w) / sum_w)
    return AggregateResult(value, n_valid, total)
