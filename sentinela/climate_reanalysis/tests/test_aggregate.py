from __future__ import annotations

import numpy as np
import pytest

from sentinela.climate_reanalysis.aggregate import area_weighted_mean, region_mask
from sentinela.climate_reanalysis.catalog import REGIONS, Region

GLOBAL = Region("g", "g", -90, 90, -180, 180)


def test_cos_lat_weighting_exact_vs_unweighted():
    lat = np.array([-60.0, 0.0, 60.0])
    lon = np.array([0.0, 10.0])
    field = np.array([[0.0, 0.0], [4.0, 4.0], [0.0, 0.0]])
    res = area_weighted_mean(field, lat, lon, GLOBAL)
    # pesos cos(lat) = 0.5, 1, 0.5 -> (4*1)/(0.5+1+0.5) = 2.0 ; media simples = 1.333...
    assert res.value == pytest.approx(2.0, abs=1e-12)
    assert float(field.mean()) == pytest.approx(4.0 / 3.0)
    assert res.value - float(field.mean()) == pytest.approx(2.0 - 4.0 / 3.0, abs=1e-12)
    assert (res.valid_cells, res.total_cells) == (6, 6)


def test_poles_get_zero_weight_and_equator_dominates():
    lat = np.array([-90.0, 0.0, 90.0])
    lon = np.array([0.0])
    field = np.array([[100.0], [20.0], [100.0]])
    res = area_weighted_mean(field, lat, lon, GLOBAL)
    assert res.value == pytest.approx(20.0, abs=1e-9)
    assert np.mean(field) == pytest.approx(73.333, abs=1e-3)


def test_nan_cells_are_masked_and_counted():
    lat = np.array([-60.0, 0.0, 60.0])
    lon = np.array([0.0, 10.0])
    field = np.array([[np.nan, 2.0], [4.0, np.inf], [2.0, 2.0]])
    res = area_weighted_mean(field, lat, lon, GLOBAL)
    expected = (2 * 0.5 + 4 * 1.0 + 2 * 0.5 + 2 * 0.5) / (0.5 + 1.0 + 0.5 + 0.5)
    assert res.value == pytest.approx(expected, abs=1e-12)
    assert (res.valid_cells, res.total_cells) == (4, 6)


def test_all_masked_returns_none():
    res = area_weighted_mean(np.full((2, 2), np.nan), np.array([0.0, 1.0]), np.array([0.0, 1.0]), GLOBAL)
    assert res.value is None and res.valid_cells == 0 and res.total_cells == 4


def test_region_mask_and_antimeridian_wrap():
    lat = np.array([-10.0, 0.0, 10.0])
    lon = np.array([170.0, 179.375, -180.0, -170.0, 0.0])
    wrap = Region("w", "w", -5, 5, 175, -175)
    m = region_mask(lat, lon, wrap)
    assert m.sum() == 2 and m[1, 1] and m[1, 2]
    box = Region("b", "b", -10, 0, -175, 5)
    assert region_mask(lat, lon, box).sum() == 4


def test_0_360_longitudes_are_normalized():
    lat = np.array([0.0])
    lon = np.array([300.0, 330.0, 10.0])
    reg = Region("r", "r", -1, 1, -65, -25)
    assert region_mask(lat, lon, reg).tolist() == [[True, True, False]]


def test_region_catalog_is_complete():
    assert [r.key for r in REGIONS] == [
        "global", "south_america", "amazon", "brazil_central", "northeast_brazil",
        "tropical_atlantic", "south_atlantic", "sahara_dust_corridor",
    ]
    for r in REGIONS:
        assert r.lat_min < r.lat_max
