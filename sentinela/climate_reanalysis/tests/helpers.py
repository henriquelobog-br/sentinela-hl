from __future__ import annotations

from pathlib import Path

import numpy as np

NLAT, NLON = 361, 576
LAT = np.linspace(-90.0, 90.0, NLAT)
LON = -180.0 + 0.625 * np.arange(NLON)
FILL = np.float32(1.0e15)


def write_merra2(path: Path, variables: dict[str, tuple[np.ndarray, str]], *, short: str | None = None,
                 version: str = "5.12.4", begin: str = "2026-10-01", lat=LAT, lon=LON) -> Path:
    import netCDF4

    with netCDF4.Dataset(str(path), "w", format="NETCDF4") as ds:
        if short:
            ds.ShortName = short
        ds.VersionID = version
        ds.RangeBeginningDate = begin
        ds.createDimension("time", 1)
        ds.createDimension("lat", len(lat))
        ds.createDimension("lon", len(lon))
        v = ds.createVariable("lat", "f8", ("lat",)); v.units = "degrees_north"; v[:] = lat
        v = ds.createVariable("lon", "f8", ("lon",)); v.units = "degrees_east"; v[:] = lon
        for name, (data, units) in variables.items():
            var = ds.createVariable(name, "f4", ("time", "lat", "lon"), fill_value=FILL)
            var.missing_value = FILL
            var.units = units
            arr = np.asarray(data, dtype=np.float32)
            var[0, :, :] = np.ma.masked_invalid(arr) if np.isnan(arr).any() else arr
    return path


def uniform(value: float) -> np.ndarray:
    return np.full((NLAT, NLON), value, dtype=np.float32)
