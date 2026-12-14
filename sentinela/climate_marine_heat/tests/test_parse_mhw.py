"""Parse, Hobday e regressao dos numeros do plano (14/12/2026)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from sentinela.climate_marine_heat import mhw
from sentinela.climate_marine_heat.parse import (
    MarineHeatContractError,
    oisst_box_means,
    parse_baa_counts,
    parse_dhw_map,
    parse_reef_mask,
    parse_vs,
)
from sentinela.climate_marine_heat.pipeline import (
    build_mhw,
    build_vs,
    global_annual,
    pct_alert,
    vs_annual,
    years_to_fetch,
)
from sentinela.climate_marine_heat.sources import STATIONS, oisst_url, vs_url
from sentinela.climate_marine_heat.tests.conftest_helpers import (
    box_means,
    crw_grid_nc,
    fetched,
    gz,
    reef_mask_nc,
    vs_text,
)

ABROLHOS = STATIONS["abrolhos"]


@pytest.fixture(scope="module")
def abrolhos():
    return parse_vs(vs_text("abrolhos"), ABROLHOS)


@pytest.fixture(scope="module")
def series():
    return box_means()


def test_vs_header_and_rows(abrolhos):
    assert abrolhos.name == "Abrolhos Reefs, Brazil"
    assert abrolhos.mmm == pytest.approx(26.9552)
    assert len(abrolhos.monthly) == 12
    assert abrolhos.first_dhw == date(1985, 3, 25) and abrolhos.first_baa == date(1985, 3, 31)
    assert len(abrolhos.rows) == 15321 and abrolhos.missing_days == 0
    assert abrolhos.rows[-1].day == date(2026, 12, 12)
    assert abrolhos.rows[0].dhw is None and abrolhos.rows[0].baa is None


def test_regression_abrolhos_2019_max_dhw_19_65(abrolhos):
    annual = {r["year"]: r for r in vs_annual("abrolhos", abrolhos)}
    assert round(annual[2019]["max_dhw"], 2) == 19.65  # 19,6457 no arquivo; Duarte et al. 2020 citam 19,65
    assert annual[2019]["max_dhw_date"] == "2019-05-10"
    assert round(annual[2024]["max_dhw"], 2) == 16.55
    assert annual[2024]["max_dhw_date"] == "2024-05-22"
    assert round(annual[2025]["max_dhw"], 2) == 17.21
    assert annual[2019]["max_baa"] >= 6 and annual[2019]["days_alert1_plus"] > 0


def test_vs_truncated_station_counts_gap():
    vs = parse_vs(vs_text("todos_os_santos"), STATIONS["todos_os_santos"])
    assert vs.missing_days > 0 and vs.rows[-1].day == date(2026, 12, 12)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda t: t.replace("Abrolhos Reefs, Brazil", "Outra Estacao"),
        lambda t: t.replace("BAA_7day_max", "BAA_max"),
        lambda t: t.replace("2026 12 12 26.4000", "2026 12 11 26.4000"),
        lambda t: t.replace("0.5100    0.0000            1\n", "0.5100   99.0000            1\n"),
        lambda t: t.replace("1985 01 01 26.4400", "1985 01 02 26.4400", 1).replace("1985 01 02 26.3300", "1985 01 03 26.3300", 1),
    ],
)
def test_vs_contract_rejections(mutate):
    with pytest.raises(MarineHeatContractError):
        parse_vs(mutate(vs_text("abrolhos")), ABROLHOS)


def test_build_vs_incremental_window():
    f = fetched(vs_url(ABROLHOS), vs_text("abrolhos").encode())
    built, _ = build_vs(f, "abrolhos", date(2026, 12, 1), date(2026, 12, 14))
    assert built.daily[0]["obs_date"] == "2026-11-18"
    assert len(built.stations) == 1 and built.stations[0]["source_sha256"] == f.sha256
    full, _ = build_vs(f, "abrolhos", None, date(2026, 12, 14))
    assert len(full.daily) == 15321 and not full.warnings
    stale, _ = build_vs(f, "abrolhos", None, date(2027, 1, 30))
    assert stale.warnings
    with pytest.raises(ValueError):
        build_vs(fetched("https://coralreefwatch.noaa.gov/product/vs/data/x.txt", f.body), "abrolhos", None, date(2026, 12, 14))


@pytest.mark.parametrize(
    ("box", "n_events", "days_2024", "start", "end", "duration", "category"),
    [
        ("abrolhos", 134, 293, date(2024, 3, 3), date(2024, 11, 10), 253, 3),
        ("costa_sul_ba", 123, 276, date(2024, 3, 5), date(2024, 11, 10), 251, 2),
    ],
)
def test_regression_hobday_1983_2012(series, box, n_events, days_2024, start, end, duration, category):
    days = sorted(series[box])
    sst = np.array([series[box][d] for d in days])
    clim, p90 = mhw.climatology(days, sst, (1983, 2012))
    rows, events = mhw.detect(days, sst, clim, p90)
    assert len(events) == n_events
    assert sum(1 for r in rows if r.in_event and r.day.year == 2024) == days_2024
    longest = max(events, key=lambda e: e.duration)
    assert (longest.start, longest.end, longest.duration, longest.category) == (start, end, duration, category)
    assert all(r.category == 0 or r.in_event for r in rows)


def test_climatology_needs_complete_baseline(series):
    days = sorted(series["abrolhos"])[400:]
    sst = np.array([series["abrolhos"][d] for d in days])
    with pytest.raises(ValueError):
        mhw.climatology(days, sst, (1983, 2012))


def test_doy366_leap_alignment():
    assert mhw.doy366(date(2023, 3, 1)) == mhw.doy366(date(2024, 3, 1)) == 61
    assert mhw.doy366(date(2024, 2, 29)) == 60


def test_oisst_box_means_matches_series(series):
    means = oisst_box_means(gz("oisst_2024.nc.gz"), 2024)
    assert len(means["abrolhos"]) == 366
    for box, values in means.items():
        for d, v in values[::30]:
            assert v == pytest.approx(series[box][d], abs=1e-5)
    with pytest.raises(MarineHeatContractError):
        oisst_box_means(gz("oisst_2024.nc.gz"), 2023)
    with pytest.raises(MarineHeatContractError):
        oisst_box_means(b"nao e netcdf", 2024)


def _existing_from(series, last: date):
    pts = {b: {d: (round(v, 4), oisst_url(d.year), "a" * 64) for d, v in s.items() if d <= last} for b, s in series.items()}
    return pts


def test_build_mhw_idempotent_and_stale_events(series):
    pts = _existing_from(series, date(2026, 12, 12))
    first = build_mhw(pts, {}, {})
    assert len(first.daily) == 2 * 16417
    existing = {b: {} for b in pts}
    for r in first.daily:
        existing[r["box_key"]][date.fromisoformat(r["obs_date"])] = r
    starts = {b: {e["start_date"] for e in first.events if e["box_key"] == b} | {"1990-01-02"} for b in pts}
    again = build_mhw(pts, existing, starts)
    assert again.daily == []
    assert again.stale_events == {"abrolhos": ["1990-01-02"], "costa_sul_ba": ["1990-01-02"]}
    gap = {b: dict(v) for b, v in pts.items()}
    del gap["abrolhos"][date(2000, 1, 1)]
    with pytest.raises(ValueError):
        build_mhw(gap, {}, {})


def test_years_to_fetch():
    today = date(2026, 12, 14)
    assert years_to_fetch({"abrolhos": {}, "costa_sul_ba": {}}, today)[0] == 1982
    full = {d: {} for d in (date(1982, 1, 1), date(1982, 1, 2))}
    assert years_to_fetch({"abrolhos": full, "costa_sul_ba": full}, today) == list(range(1982, 2027))
    import datetime as dt

    cont = {date(1982, 1, 1) + dt.timedelta(days=i): {} for i in range((date(2026, 11, 30) - date(1982, 1, 1)).days + 1)}
    assert years_to_fetch({"abrolhos": cont, "costa_sul_ba": cont}, today) == [2026]


@pytest.fixture(scope="module")
def mask():
    return parse_reef_mask(reef_mask_nc())


def test_reef_mask_and_regression_baa_2024_04_15(mask):
    assert mask.n_reef == 57504
    counts = parse_baa_counts(gz("ct5km_baa5_v3.1_20240415.nc.gz"), mask, date(2024, 4, 15))
    assert counts.n_valid == 54765
    assert counts.counts == (24539, 22340, 3924, 1775, 1586, 479, 115, 7)
    with pytest.raises(MarineHeatContractError):
        parse_baa_counts(gz("ct5km_baa5_v3.1_20240415.nc.gz"), mask, date(2024, 4, 16))


def test_reef_mask_count_is_pinned():
    with pytest.raises(MarineHeatContractError):
        parse_reef_mask(reef_mask_nc(drop=3))


def test_old_five_level_baa_rejected(mask):
    with pytest.raises(MarineHeatContractError):
        parse_baa_counts(crw_grid_nc(date(2024, 4, 15), "bleaching_alert_area", valid_max=4), mask, date(2024, 4, 15))


def test_global_annual():
    def row(day, alert, warn, valid=100):
        r = {"obs_date": day, "n_valid": valid}
        r |= {f"n_level{k}": 0 for k in range(8)}
        r["n_level3"], r["n_level2"], r["n_level0"] = alert, warn, valid - alert - warn
        return r

    rows = [row("2024-01-01", 10, 5), row("2024-01-02", 30, 0), row("2025-01-01", 0, 1)]
    assert pct_alert(rows[1]) == 30.0
    a = {r["year"]: r for r in global_annual(rows)}
    assert a[2024]["max_pct_alert"] == 30.0 and a[2024]["max_pct_alert_date"] == "2024-01-02"
    assert a[2024]["mean_pct_alert"] == 20.0 and a[2024]["max_pct_warning_plus"] == 30.0
    assert a[2025]["max_pct_alert"] == 0.0 and a[2025]["n_days"] == 1


def test_dhw_map_blocks():
    cells = parse_dhw_map(crw_grid_nc(date(2026, 12, 13), "degree_heating_week", fill_window=4.5), date(2026, 12, 13))
    assert len(cells) == 104 * 88
    assert {c.n_px for c in cells} == {25} and {c.dhw_max for c in cells} == {4.5}
    assert cells[0].lat == -0.125 and cells[0].lon == -49.875
    assert cells[-1].lat == -25.875 and cells[-1].lon == -28.125
    with pytest.raises(MarineHeatContractError):
        parse_dhw_map(crw_grid_nc(date(2026, 12, 13), "degree_heating_week"), date(2026, 12, 13))
