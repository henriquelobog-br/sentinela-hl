from __future__ import annotations

import numpy as np
import pytest

from sentinela.climate_reanalysis.aggregate import area_weighted_mean
from sentinela.climate_reanalysis.catalog import REGIONS, VARIABLES
from sentinela.climate_reanalysis.netcdf_reader import Merra2ContractError, read_variable_field
from sentinela.climate_reanalysis.tests.helpers import LAT, LON, write_merra2, uniform


def test_hdf5_signature_and_t2m_kelvin_to_celsius(tmp_path):
    path = write_merra2(tmp_path / "slv.nc4", {"T2M": (uniform(300.0), "K")}, short="M2TMNXSLV")
    assert path.read_bytes()[:8] == b"\x89HDF\r\n\x1a\n"
    f = read_variable_field(path, VARIABLES["T2M"], collection="M2TMNXSLV", year_month="2026-10")
    assert f.output_unit == "degC"
    assert np.nanmax(np.abs(f.values - 26.85)) < 1e-4
    assert f.values.shape == (361, 576)


def test_precip_flux_to_mm_day_and_fill_masking(tmp_path):
    data = uniform(1.0e-5)
    data[180, :10] = 1.0e15  # _FillValue explicito
    data[0, 0] = np.nan
    path = write_merra2(tmp_path / "flx.nc4", {"PRECTOTCORR": (data, "kg m-2 s-1")})
    f = read_variable_field(path, VARIABLES["PRECTOTCORR"], collection="M2TMNXFLX", year_month="2026-10")
    assert f.masked_cells == 11
    assert np.isnan(f.values[180, :10]).all()
    assert np.nanmean(f.values) == pytest.approx(0.864, abs=1e-6)


def test_aod_dimensionless_and_regional_cutouts_match_numpy(tmp_path):
    lat2d = np.repeat(LAT[:, None], 576, axis=1)
    data = (0.1 + 0.002 * np.abs(lat2d)).astype(np.float32)
    path = write_merra2(tmp_path / "aer.nc4", {"DUEXTTAU": (data, "1"), "TOTEXTTAU": (data * 2, "1")})
    f = read_variable_field(path, VARIABLES["DUEXTTAU"], collection="M2TMNXAER", year_month="2026-10")
    for region in REGIONS:
        res = area_weighted_mean(f.values, f.lat, f.lon, region)
        lat_sel = (LAT >= region.lat_min) & (LAT <= region.lat_max)
        lon_sel = (LON >= region.lon_min) & (LON <= region.lon_max)
        sub = f.values[np.ix_(lat_sel, lon_sel)]
        w = np.cos(np.deg2rad(LAT[lat_sel]))[:, None] * np.ones((1, lon_sel.sum()))
        assert res.total_cells == sub.size
        assert res.value == pytest.approx(float((sub * w).sum() / w.sum()), rel=1e-12)
    glob = area_weighted_mean(f.values, f.lat, f.lon, REGIONS[0])
    assert glob.total_cells == 361 * 576
    # ponderado < simples porque o campo cresce para os polos
    assert glob.value < float(np.mean(f.values))


def test_wrong_units_rejected(tmp_path):
    path = write_merra2(tmp_path / "x.nc4", {"T2M": (uniform(26.0), "C")})
    with pytest.raises(Merra2ContractError, match="unidade"):
        read_variable_field(path, VARIABLES["T2M"], collection="M2TMNXSLV", year_month="2026-10")


def test_out_of_physical_range_rejected(tmp_path):
    data = uniform(300.0)
    data[10, 10] = 500.0
    path = write_merra2(tmp_path / "x.nc4", {"T2M": (data, "K")})
    with pytest.raises(Merra2ContractError, match="faixa"):
        read_variable_field(path, VARIABLES["T2M"], collection="M2TMNXSLV", year_month="2026-10")


def test_non_native_grid_rejected(tmp_path):
    lat = np.linspace(-90, 90, 181)
    path = write_merra2(tmp_path / "x.nc4", {"T2M": (np.full((181, 576), 300.0), "K")}, lat=lat)
    with pytest.raises(Merra2ContractError, match="grade nativa"):
        read_variable_field(path, VARIABLES["T2M"], collection="M2TMNXSLV", year_month="2026-10")


def test_metadata_mismatch_rejected(tmp_path):
    path = write_merra2(tmp_path / "x.nc4", {"T2M": (uniform(300.0), "K")}, version="5.12.3")
    with pytest.raises(Merra2ContractError, match="VersionID"):
        read_variable_field(path, VARIABLES["T2M"], collection="M2TMNXSLV", year_month="2026-10")
    path = write_merra2(tmp_path / "y.nc4", {"T2M": (uniform(300.0), "K")}, begin="2026-09-01")
    with pytest.raises(Merra2ContractError, match="RangeBeginningDate"):
        read_variable_field(path, VARIABLES["T2M"], collection="M2TMNXSLV", year_month="2026-10")


def test_missing_variable_rejected(tmp_path):
    path = write_merra2(tmp_path / "x.nc4", {"T2M": (uniform(300.0), "K")})
    with pytest.raises(Merra2ContractError, match="ausente"):
        read_variable_field(path, VARIABLES["DUEXTTAU"], collection="M2TMNXAER", year_month="2026-10")


def test_aerosol_few_isolated_outlier_cells_are_masked_and_counted(tmp_path):
    # Caso 1992-09: 2 celulas de TOTEXTTAU fora de [0, 10] nao devem derrubar o mes inteiro.
    data = uniform(0.2)
    data[100, 100] = 55.0
    data[200, 300] = 12.5
    path = write_merra2(tmp_path / "aer.nc4", {"TOTEXTTAU": (data, "1")})
    f = read_variable_field(path, VARIABLES["TOTEXTTAU"], collection="M2TMNXAER", year_month="2026-10")
    assert f.outlier_cells == 2
    assert (f.outlier_min, f.outlier_max) == (12.5, 55.0)
    assert np.isnan(f.values[100, 100]) and np.isnan(f.values[200, 300])
    assert np.nanmax(f.values) == pytest.approx(0.2, abs=1e-6)  # outliers nao contaminam a media
    glob = area_weighted_mean(f.values, f.lat, f.lon, REGIONS[0])
    assert glob.valid_cells == 361 * 576 - 2 and glob.value == pytest.approx(0.2, abs=1e-6)


def test_aerosol_negative_outlier_also_masked_within_tolerance(tmp_path):
    data = uniform(0.2)
    data[5, 5] = -0.5
    path = write_merra2(tmp_path / "aer.nc4", {"TOTEXTTAU": (data, "1")})
    f = read_variable_field(path, VARIABLES["TOTEXTTAU"], collection="M2TMNXAER", year_month="2026-10")
    assert f.outlier_cells == 1 and f.outlier_min == pytest.approx(-0.5)


def test_aerosol_many_outlier_cells_still_reject_month(tmp_path):
    data = uniform(0.2)
    data[:, :5] = 50.0  # 1805 celulas >> 0,01%
    path = write_merra2(tmp_path / "aer.nc4", {"TOTEXTTAU": (data, "1")})
    with pytest.raises(Merra2ContractError, match=r"faixa fisica.*maximo 50"):
        read_variable_field(path, VARIABLES["TOTEXTTAU"], collection="M2TMNXAER", year_month="2026-10")


def test_non_aerosol_variables_stay_strict_for_a_single_outlier_cell(tmp_path):
    assert VARIABLES["T2M"].max_outlier_fraction == 0.0 and VARIABLES["PRECTOTCORR"].max_outlier_fraction == 0.0
    data = uniform(1.0e-5)
    data[10, 10] = 0.5  # fluxo absurdo
    path = write_merra2(tmp_path / "flx.nc4", {"PRECTOTCORR": (data, "kg m-2 s-1")})
    with pytest.raises(Merra2ContractError, match="faixa"):
        read_variable_field(path, VARIABLES["PRECTOTCORR"], collection="M2TMNXFLX", year_month="2026-10")
