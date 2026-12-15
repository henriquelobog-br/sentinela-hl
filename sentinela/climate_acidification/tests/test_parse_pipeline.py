from __future__ import annotations

import json
from datetime import date, datetime, timezone

import pytest

from sentinela.climate_acidification import pipeline as pl
from sentinela.climate_acidification.carbonate import CarbonateInput, compute
from sentinela.climate_acidification.parse import (
    AcidContractError,
    BatsBottle,
    parse_bats_api,
    parse_bats_csv,
    parse_hot,
    parse_mlo,
)
from sentinela.climate_acidification.sources import (
    BATS_API_URL,
    BATS_KEY,
    HOT_KEY,
    HOT_URL,
    MLO_KEY,
    MLO_URL,
    bats_data_url,
    bats_erddap_id,
    bats_info_url,
)

from .conftest_helpers import fetched, hot_with, text

HOT_NO_CHEMISTRY = {21, 48, 192, 207, 218, 228, 276, 299, 308}


@pytest.fixture(scope="module")
def hot():
    return pl.build_hot(fetched(HOT_URL))


@pytest.fixture(scope="module")
def bats():
    return pl.build_bats(fetched(bats_data_url(10)), version=10, issued="2026-07-24")


# ---------- HOT ----------

def test_parse_hot_real_file():
    p = parse_hot(text(HOT_URL))
    assert p.last_updated == "1 January 2026"
    assert len(p.rows) == 355
    assert p.rows[0].cruise == 1 and p.rows[0].sample_date == date(1988, 10, 31)
    assert p.rows[-1].sample_date == date(2024, 12, 20)


@pytest.mark.parametrize(
    "mutate, msg",
    [
        (lambda t: t.replace("pHcalc_insitu", "pH_insitu", 1), "colunas"),
        (lambda t: t.replace("Dore", "Doe"), "Dore"),
        (lambda t: hot_with(1, 14, 1.0), "fora de"),
        (lambda t: hot_with(1, 1, 30, "{:.0f}"), "nao confere"),
    ],
)
def test_parse_hot_rejects_contract_breaks(mutate, msg):
    with pytest.raises(AcidContractError, match=msg):
        parse_hot(mutate(text(HOT_URL)))


def test_parse_hot_rejects_out_of_order_and_accepts_missing_trailing_tab():
    lines = text(HOT_URL).splitlines()
    i = next(k for k, ln in enumerate(lines) if ln.startswith("cruise"))
    swapped = lines[: i + 1] + [lines[i + 2], lines[i + 1]] + lines[i + 3 :]
    with pytest.raises(AcidContractError, match="fora de ordem"):
        parse_hot("\n".join(swapped))
    trimmed = [ln[:-1] if ln.endswith("\t") else ln for ln in lines]
    assert len(parse_hot("\n".join(trimmed)).rows) == 355


def test_build_hot_keeps_published_values_without_filling_gaps(hot):
    assert len(hot) == 346
    assert HOT_NO_CHEMISTRY.isdisjoint({r["cruise_id"] for r in hot})
    first = hot[0]
    assert first["station_key"] == HOT_KEY and first["ph_origin"] == "published_calc_dic_ta"
    assert first["depth_layer"] == "0-30dbar" and first["n_samples"] is None
    assert first["source_version"] == "HOT surface CO2, last updated 1 January 2026"
    assert all(tuple(r) == pl.SERIES_COLUMNS for r in hot)
    assert sum(r["is_provisional"] for r in hot) == 8  # ultimos 365 dias do HOT


def test_hot_canary_reproduces_published_values(hot):
    errors, info = pl.hot_canary(hot)
    assert errors == []
    assert "max|dpH_insitu|=0.0001" in info and "max|dpH_25C|=0.0001" in info


def test_hot_canary_blocks_on_divergence(hot):
    bad = [dict(r) for r in hot]
    bad[10]["ph_total_insitu"] += 0.002
    bad[20]["pco2_insitu_uatm"] += 1.0
    errors, _ = pl.hot_canary(bad)
    assert any("dpH" in e for e in errors) and any("dpCO2" in e for e in errors)


def test_carbonate_rejects_unlocked_version(monkeypatch):
    import PyCO2SYS

    monkeypatch.setattr(PyCO2SYS, "__version__", "2.0.0")
    with pytest.raises(Exception, match="versao travada"):
        compute([CarbonateInput(2000, 2300, 35, 25, 0, 0.07, 1.04)])


# ---------- BATS ----------

def test_bats_api_version_and_license():
    v = parse_bats_api(text(BATS_API_URL))
    assert (v.version, v.issued) == (10, "2026-07-24")
    doc = json.loads(text(BATS_API_URL))
    node = doc["@graph"][0]["http://lod.bco-dmo.org/id/dataset/3782"]
    node["http://purl.org/dc/terms/rights"] = [{"@id": "https://example.org/proprietary"}]
    with pytest.raises(AcidContractError, match="licenca"):
        parse_bats_api(json.dumps(doc))
    node["http://ocean-data.org/schema/versionLabel"] = [{"@value": "9"}, {"@value": "10"}]
    with pytest.raises(AcidContractError, match="ambiguo"):
        parse_bats_api(json.dumps(doc))


def test_bats_urls_are_versioned_and_filtered():
    url = bats_data_url(10)
    assert "/tabledap/bcodmo_dataset_3782_v10.csv?" in url
    assert url.endswith("&depth%3C=10&CO2!=NaN")
    assert bats_info_url(10).endswith("/info/bcodmo_dataset_3782_v10/index.csv")
    for bad in (0, -1, True, "10", 1000):
        with pytest.raises(ValueError):
            bats_erddap_id(bad)  # type: ignore[arg-type]


def test_bats_info_doi_must_match_version():
    assert pl.check_bats_info(text(bats_info_url(10)), 10) == "2025-12-14T08:32:00Z"
    with pytest.raises(AcidContractError, match="DOI"):
        pl.check_bats_info(text(bats_info_url(10)), 11)


def _bottle(**over):
    flags = {"QF_bottle": "2", "QF_Depth": "2", "QF_Temp": "2", "QF_Salinity": "2", "QF_CTD_Sal": "2", "QF_DIC": "2",
             "QF_Alk": "2", "QF_PO4": "2", "QF_Silicate": "2"}
    values = {"depth": 3.0, "Temperature": 22.0, "Salinity": 36.6, "CTD_Salinity": 36.5, "CO2": 2050.0,
              "Alkalinity": 2390.0, "PO4": 0.01, "Silicate": 0.8}
    for k, v in over.items():
        (flags if k.startswith("QF_") else values)[k] = v
    return BatsBottle(datetime(2020, 1, 1, tzinfo=timezone.utc), 10400, "BATS Core", values, flags)


def test_bats_conservative_flag_rule():
    assert pl.accept_bottle(_bottle())["sal"] == 36.6
    for flag, bad in (("QF_bottle", "-3"), ("QF_bottle", "1"), ("QF_DIC", "3"), ("QF_Alk", "1"), ("QF_Temp", "9"), ("QF_Depth", "4")):
        assert pl.accept_bottle(_bottle(**{flag: bad})) is None, flag
    assert pl.accept_bottle(_bottle(QF_Salinity="4"))["sal"] == 36.5  # cai para o CTD flag 2
    assert pl.accept_bottle(_bottle(QF_Salinity="9", QF_CTD_Sal="3")) is None
    nut = pl.accept_bottle(_bottle(QF_PO4="3", QF_Silicate="9"))
    assert nut["po4"] is None and nut["si"] is None
    assert pl.accept_bottle(_bottle(depth=10.5)) is None


def test_build_bats_real_v10(bats):
    rows, info = bats
    assert info == "BATS v10 garrafas=712 aceitas=604 rejeitadas_por_flag=108 cruzeiros=413"
    assert len(rows) == 413
    dates = sorted(r["sample_date"] for r in rows)
    assert (dates[0], dates[-1]) == ("1991-10-07", "2025-12-13")
    assert {r["station_key"] for r in rows} == {BATS_KEY}
    assert {r["ph_origin"] for r in rows} == {"derived_pyco2sys"}
    assert {r["source_version"] for r in rows} == {"BCO-DMO 3782 v10 (2026-07-24)"}
    kinds = [r["cruise_kind"] for r in rows]
    assert (kinds.count("bats_core"), kinds.count("bats_bloom_a"), kinds.count("bats_bloom_b")) == (365, 46, 2)
    assert all(r["ph_measured_insitu"] is None and r["n_samples"] >= 1 for r in rows)
    assert all(tuple(r) == pl.SERIES_COLUMNS for r in rows)


def test_bats_trend_agrees_with_published_order_of_magnitude(hot, bats):
    # Bates et al. 2014 (tab. 2): BATS -0,0017 +/- 0,0001 /ano; HOT -0,0016 +/- 0,0001; Dore 2009: -0,0019.
    for station, rows in ((BATS_KEY, bats[0]), (HOT_KEY, hot)):
        slope = pl.ph_trend_per_year(rows, station)
        assert slope is not None and -0.0025 < slope < -0.0012, station


def test_bats_csv_rejects_bad_header_and_out_of_range_good_values():
    t = text(bats_data_url(10))
    with pytest.raises(AcidContractError, match="cabecalho"):
        parse_bats_csv(t.replace("QF_DIC", "QF_TCO2", 1))
    lines = t.splitlines()
    parts = lines[2].split(",")
    parts[12] = "9999"  # CO2 com flag 2
    with pytest.raises(AcidContractError, match="fora de"):
        parse_bats_csv("\n".join(lines[:2] + [",".join(parts)] + lines[3:]))


# ---------- Mauna Loa ----------

def test_mlo_interpolated_only_in_noaa_era():
    rows = parse_mlo(text(MLO_URL))
    assert len(rows) == 824 and rows[0].month == date(1958, 3, 1) and rows[-1].month == date(2026, 10, 1)
    assert [r.month for r in rows if r.interpolated] == [date(1975, 12, 1)]
    assert rows[0].ndays is None and not rows[0].interpolated  # SIO: sem informacao, nao interpolado


def test_mlo_rejects_disorder_and_skips_missing():
    lines = text(MLO_URL).splitlines()
    data = [k for k, ln in enumerate(lines) if ln[:1].isdigit()]
    swapped = list(lines)
    swapped[data[5]], swapped[data[6]] = swapped[data[6]], swapped[data[5]]
    with pytest.raises(AcidContractError, match="fora de ordem"):
        parse_mlo("\n".join(swapped))
    missing = list(lines)
    p = missing[data[5]].split(",")
    p[3] = "-99.99"
    missing[data[5]] = ",".join(p)
    assert len(parse_mlo("\n".join(missing))) == 823


def test_build_mlo_records():
    rows = pl.build_mlo(fetched(MLO_URL))
    assert len(rows) == 824 and all(tuple(r) == pl.MLO_COLUMNS for r in rows)
    assert sum(r["is_provisional"] for r in rows) == 12


# ---------- travas ----------

def _existing(records):
    out = {}
    for r in records:
        if "obs_month" in r:
            out[(r["source_key"], r["obs_month"])] = {"co2_ppm": r["co2_ppm"], "date": r["obs_month"]}
        else:
            out[(r["station_key"], str(r["cruise_id"]))] = {
                c: r[c] for c in ("ph_total_insitu", "pco2_insitu_uatm", "dic_umolkg", "ta_umolkg")
            } | {"date": r["sample_date"]}
    return out


def test_guard_idempotent_and_rebase_rules(hot):
    mlo = pl.build_mlo(fetched(MLO_URL))
    records = hot + mlo
    rep = pl.guard(records, _existing(records), accept_rebase=False)
    assert all(not r.errors and r.new_rows == 0 and r.revised_recent == 0 for r in rep.values())

    old = _existing(records)
    old[(HOT_KEY, "1")]["ph_total_insitu"] += 0.003  # cruzeiro antigo mudaria > 0,002
    old[(HOT_KEY, str(hot[-1]["cruise_id"]))]["pco2_insitu_uatm"] += 5  # recente: so conta
    old[(MLO_KEY, "1960-01-01")]["co2_ppm"] += 0.3
    rep = pl.guard(records, old, accept_rebase=False)
    assert any("antigos mudaram" in e for e in rep[HOT_KEY].errors) and rep[HOT_KEY].revised_recent == 1
    assert any("antigos mudaram" in e for e in rep[MLO_KEY].errors)
    assert not pl.guard(records, old, accept_rebase=True)[HOT_KEY].errors


def test_guard_blocks_regression_and_missing(hot):
    old = _existing(hot)
    old[(HOT_KEY, "999")] = {"ph_total_insitu": 8.05, "pco2_insitu_uatm": 400.0, "dic_umolkg": 2000.0,
                            "ta_umolkg": 2300.0, "date": "2026-06-01"}
    errs = pl.guard(hot, old, accept_rebase=False)[HOT_KEY].errors
    assert any("retrocedeu" in e for e in errs) and any("sumiram" in e for e in errs)
    errs = pl.guard(hot, old, accept_rebase=True)[HOT_KEY].errors
    assert any("retrocedeu" in e for e in errs)  # regressao nunca e aceita
    rep = pl.guard(hot, {(BATS_KEY, "1"): {"date": "2020-01-01"}}, accept_rebase=False)
    assert rep[BATS_KEY].errors == ["BATS: serie gravada sumiu da fonte"]


def test_freshness(hot, bats):
    records = hot + bats[0]
    assert pl.freshness(records, date(2026, 12, 15)) == []
    warns = pl.freshness(records, date(2027, 3, 1))
    assert len(warns) == 2 and "HOT_ALOHA" in warns[0] and "BATS" in warns[1]
