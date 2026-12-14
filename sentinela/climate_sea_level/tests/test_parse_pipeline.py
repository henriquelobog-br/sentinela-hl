from __future__ import annotations

from datetime import date

import pytest

from sentinela.climate_sea_level.parse import (
    SeaLevelContractError,
    cu_releases,
    decimal_year_to_date,
    monthly_means,
    parse_cu_map,
    parse_cu_series,
    parse_midas,
    parse_psmsl,
    parse_tenv3,
    parse_uhslc_daily,
)
from sentinela.climate_sea_level.pipeline import (
    REBASE_TOLERANCE_MM,
    annual_steps,
    build_cu,
    build_gnss,
    build_psmsl,
    build_regional,
    build_uhslc,
    daily_steps,
    freshness,
    guard,
    key_of,
    ols_ar1,
)
from sentinela.climate_sea_level.regional import STATIC_ROWS
from sentinela.climate_sea_level.sources import (
    GNSS_CANDIDATES,
    NGL_MIDAS_URL,
    PSMSL_ZIP_URL,
    cu_map_url,
    cu_series_url,
    tenv3_url,
    uhslc_fd_url,
)

from .conftest_helpers import FIX, RELEASE, fetched

CU_URL = cu_series_url(RELEASE)


def cu_text() -> str:
    return (FIX / "cu_gmsl_2026rel2_seasons_rmvd.txt").read_text(encoding="ascii")


# ---------- CU ----------

def test_cu_release_discovery_from_data_page():
    releases = cu_releases((FIX / "cu_data.html").read_text(encoding="utf-8"))
    assert releases[0] == "2026_rel2" and "2011_rel2" in releases
    assert cu_releases("<html>nada</html>") == []


def test_cu_series_real_file():
    pts = parse_cu_series(cu_text(), release=RELEASE)
    assert len(pts) == 1203
    assert pts[0].t == pytest.approx(1992.9594981674402) and pts[0].value == -16.737
    assert pts[-1].value == 98.849 and pts[-1].day == date(2026, 6, 27)
    assert pts[0].day == date(1992, 12, 17)


def test_cu_series_rejects_wrong_release_order_and_range():
    text = cu_text()
    with pytest.raises(SeaLevelContractError, match="cabecalho diz"):
        parse_cu_series(text, release="2026_rel3")
    lines = text.splitlines()
    swapped = "\n".join([lines[0], lines[2], lines[1], *lines[3:]])
    with pytest.raises(SeaLevelContractError, match="fora de ordem"):
        parse_cu_series(swapped, release=RELEASE)
    with pytest.raises(SeaLevelContractError, match="faixa"):
        parse_cu_series(text.replace("      98.849", "      398.849"), release=RELEASE)
    with pytest.raises(SeaLevelContractError, match="cabecalho"):
        parse_cu_series(text.replace("GIA removed", "GIA kept"), release=RELEASE)
    with pytest.raises(SeaLevelContractError, match="linhas"):
        parse_cu_series("\n".join(lines[:500]), release=RELEASE)


def test_decimal_year_to_date():
    assert decimal_year_to_date(2026.4856367704842) == date(2026, 6, 27)
    assert decimal_year_to_date(2000.0) == date(2000, 1, 1)


def test_build_cu_records_and_trend():
    built = build_cu(fetched(CU_URL), RELEASE)
    assert len(built.records) == 1203
    r = built.records[-1]
    assert r["source_key"] == "CU_GMSL" and r["station_key"] == "global" and r["segment"] == "cu_gmsl"
    assert r["period_type"] == "tenday" and r["seasonal"] == "removed" and r["gia_applied"] is True
    assert r["release_label"] == RELEASE and r["period_center"] == 2026.4856
    assert "tendencia 3.36 +/- 0.11 mm/ano" in built.info[0] and "aceleracao 0.074" in built.info[0]
    assert built.warnings == []


def test_cu_jump_blocks():
    text = cu_text().replace("      98.849", "      120.000")
    with pytest.raises(SeaLevelContractError, match="salto"):
        build_cu(fetched(CU_URL, text.encode("ascii")), RELEASE)


def test_cu_windows_match_plan():
    pts = parse_cu_series(cu_text(), release=RELEASE)
    import numpy as np

    t = np.array([p.t for p in pts])
    v = np.array([p.value for p in pts])
    for a, b, rate in [(1993, 2010, 2.73), (2010, 2027, 4.14), (2006, 2019, 3.88), (2002.04, 2021.45, 3.58)]:  # 2006-2018 inclusive (IPCC)
        m = (t >= a) & (t < b)
        assert round(ols_ar1(t[m], v[m])[0], 2) == rate


# ---------- mapa CU / regional ----------

def test_cu_map_and_regional_rows():
    f = fetched(cu_map_url(RELEASE))
    cmap = parse_cu_map(f.body, release=RELEASE)
    assert (cmap.t0, cmap.t1) == (1992.96, 2026.49)
    with pytest.raises(SeaLevelContractError, match="release"):
        parse_cu_map(f.body, release="2026_rel3")
    with pytest.raises(SeaLevelContractError, match="netCDF"):
        parse_cu_map(b"not a netcdf", release=RELEASE)
    built = build_regional(cmap, f, build_cu(fetched(CU_URL), RELEASE).records)
    rows = {(r["product"], r["region_key"]): r for r in built.records}
    assert len(built.records) == 12 and len(rows) == 12
    ab = rows[("CU_MAP", "abrolhos")]
    assert (ab["change_cm"], ab["rate_mm_yr"], ab["global_rate_mm_yr"], ab["diff_mm_yr"], ab["n_pixels"]) == (9.57, 2.85, 3.36, -0.5, 41)
    assert ab["is_static"] is False and ab["rate_ci95_mm_yr"] is None and ab["release_label"] == RELEASE
    assert rows[("CU_MAP", "salvador")]["rate_mm_yr"] == 3.15
    assert rows[("CCI_VS", "caravelas_abrolhos")]["rate_mm_yr"] == 1.26
    assert all(r["is_static"] for r in built.records if r["product"] != "CU_MAP")
    assert "media global do mapa 112.5 mm x tendencia*duracao 112.8 mm" in built.info[0]
    assert built.warnings == []


def test_regional_without_map_keeps_static_rows():
    built = build_regional(None, None, [])
    assert len(built.records) == len(STATIC_ROWS) == 7
    assert {r["product"] for r in built.records} == {"CCI_L4", "CCI_VS"}


# ---------- maregrafos ----------

def test_psmsl_counts_and_values():
    built = build_psmsl(fetched(PSMSL_ZIP_URL))
    by = {}
    for r in built.records:
        by.setdefault(r["station_key"], []).append(r)
    assert {k: len(v) for k, v in by.items()} == {"salvador": 233, "canavieiras": 144, "cananeia": 615, "ilha_fiscal": 674}
    s0 = by["salvador"][0]
    assert (s0["period_start"], s0["value_mm"], s0["segment"]) == ("1949-01-01", 6884.0, "psmsl_rlr_578")
    assert by["ilha_fiscal"][-1]["period_start"] == "2022-12-01"
    assert any("+2.58 +/- 1.31" in i for i in built.info) and any("+4.18 +/- 0.63" in i for i in built.info)


def test_psmsl_flag_and_format():
    months, flagged = parse_psmsl("  1949.0417;  6884; 0;001\n  1949.1250;  6921; 0;000\n", label="x")
    assert flagged == 1 and len(months) == 1
    with pytest.raises(SeaLevelContractError):
        parse_psmsl("1949.0417,6884\n", label="x")
    with pytest.raises(SeaLevelContractError, match="ordem"):
        parse_psmsl("  1949.1250;  6921; 0;000\n  1949.0417;  6884; 0;000\n", label="x")


def test_uhslc_salvador_all_data_kept_including_after_2023_step():
    built = build_uhslc(fetched(uhslc_fd_url(708)), "salvador")
    assert len(built.records) == 259
    assert built.records[0]["period_start"] == "2004-10-01" and built.records[-1]["period_start"] == "2026-10-01"
    assert all(set(r) >= {"value_mm", "n_obs"} for r in built.records)
    assert not any("quality" in r or "is_provisional" in r for r in built.records)  # D3: sem marca de qualidade
    jul = next(r for r in built.records if r["period_start"] == "2023-07-01")
    days = [v for d, v in parse_uhslc_daily((FIX / "uhslc_d708.csv").read_text(encoding="ascii"), label="d708")
            if d.year == 2023 and d.month == 7]
    assert jul["value_mm"] == round(sum(days) / len(days), 2) and jul["n_obs"] == len(days)
    assert "-3.10 +/- 3.21" in built.info[0] and "descartados=6" in built.info[0]
    steps = [w for w in built.warnings if w.startswith("degrau")]
    assert steps == [
        "degrau UHSLC FD d708 Salvador (BA): -116 mm entre 2023-06-21 e 2023-07-01 (lacuna de 9 dias; medias de 20 dias); dado mantido sem alteracao"
    ]


def test_monthly_means_requires_20_days():
    days = [(date(2020, 1, d), 100.0) for d in range(1, 20)] + [(date(2020, 2, d), 200.0) for d in range(1, 21)]
    kept, dropped = monthly_means(days)
    assert dropped == 1 and [(m.month, m.value_mm, m.n_obs) for m in kept] == [(2, 200.0, 20)]


def test_uhslc_format_errors():
    with pytest.raises(SeaLevelContractError):
        parse_uhslc_daily("2004;10;3;2221\n", label="x")
    with pytest.raises(SeaLevelContractError, match="ordem"):
        parse_uhslc_daily("2004,10,4,2221\n2004,10,3,2221\n", label="x")


def test_step_detector_logs_ilha_fiscal_2009_not_cananeia():
    built = build_psmsl(fetched(PSMSL_ZIP_URL))
    steps = [w for w in built.warnings if w.startswith("degrau")]
    assert "degrau PSMSL 1032 Ilha Fiscal (RJ): media anual 2008->2009 +117 mm; dado mantido sem alteracao" in steps
    assert not any("Cananeia" in w for w in steps)
    assert daily_steps([(date(2020, 1, d), 100.0) for d in range(1, 31)], label="x") == []


def test_annual_steps_needs_10_months():
    from sentinela.climate_sea_level.parse import MonthValue

    months = [MonthValue(2000, m, 0.0, None) for m in range(1, 13)] + [MonthValue(2001, m, 500.0, None) for m in range(1, 5)]
    assert annual_steps(months, label="x") == []


# ---------- GNSS ----------

def _gnss():
    midas = fetched(NGL_MIDAS_URL)
    rows = parse_midas(midas.ascii())
    tenv = {s: fetched(tenv3_url(s)) for s in GNSS_CANDIDATES}
    return build_gnss(midas, rows, tenv)


def test_gnss_qc_results():
    built = _gnss()
    by = {r["gnss_site"]: r for r in built.records}
    assert set(by) == set(GNSS_CANDIDATES)
    assert by["SSA1"]["usable"] and by["SSA1"]["applied"] and by["SSA1"]["up_mm_yr"] == 0.01
    assert by["SSA1"]["up_sigma_mm_yr"] == 0.48 and by["SSA1"]["resid_sd_mm"] == 6.1
    assert by["SAVO"]["usable"] and not by["SAVO"]["applied"]  # aprovada, mas SSA1 e mais proxima
    assert not by["NEIA"]["usable"] and "residuo 18.8 mm" in by["NEIA"]["reason"]
    assert by["ONRJ"]["usable"] and by["ONRJ"]["applied"] and by["ONRJ"]["distance_km"] == 5.91
    assert by["ONRJ"]["up_mm_yr"] == 0.08 and by["ONRJ"]["resid_sd_mm"] == 9.6
    assert not by["RJNI"]["usable"] and "7.4 anos" in by["RJNI"]["reason"]
    assert not by["RIOD"]["usable"] and "16.8 km" in by["RIOD"]["reason"]
    batf = by["BATF"]
    assert not batf["usable"] and batf["gauge_station_key"] is None and batf["distance_km"] is None
    for part in ("incerteza MIDAS 1.05", "residuo 12.9 mm", "6.0 mm/ano entre tercos"):
        assert part in batf["reason"]
    assert any("Cananeia (SP): sem correcao do terreno" in i for i in built.info)
    assert any("Canavieiras (BA): sem correcao do terreno" in i for i in built.info)
    assert sum(r["applied"] for r in built.records) == 2


def test_gnss_missing_site_in_midas_is_contract_error():
    midas = fetched(NGL_MIDAS_URL)
    rows = parse_midas(midas.ascii())
    rows.pop("SSA1")
    with pytest.raises(SeaLevelContractError, match="SSA1"):
        build_gnss(midas, rows, {"SSA1": fetched(tenv3_url("SSA1"))})


def test_tenv3_and_midas_format():
    with pytest.raises(SeaLevelContractError, match="cabecalho"):
        parse_tenv3("x\n", site="SSA1")
    with pytest.raises(SeaLevelContractError):
        parse_midas("SSA1 MIDAS4 1 2 3\n")


# ---------- travas / frescor ----------

def _cu_records():
    return build_cu(fetched(CU_URL), RELEASE).records


def test_guard_new_load_and_idempotent():
    recs = _cu_records()
    rep = guard(recs, {}, accept_rebase=False)
    assert list(rep.values())[0].new_rows == 1203
    existing = {key_of(r): r["value_mm"] for r in recs}
    rep2 = list(guard(recs, existing, accept_rebase=False).values())[0]
    assert rep2.errors == [] and rep2.new_rows == 0 and rep2.revised_recent == 0


def test_guard_blocks_old_change_regression_and_missing():
    recs = _cu_records()
    existing = {key_of(r): r["value_mm"] for r in recs}
    k_old = key_of(recs[10])
    changed = dict(existing)
    changed[k_old] += REBASE_TOLERANCE_MM + 0.1
    rep = list(guard(recs, changed, accept_rebase=False).values())[0]
    assert any("antigos mudaram" in e for e in rep.errors)
    assert list(guard(recs, changed, accept_rebase=True).values())[0].errors == []
    small = dict(existing)
    small[key_of(recs[-1])] += 1.0
    rep_small = list(guard(recs, small, accept_rebase=False).values())[0]
    assert rep_small.errors == [] and rep_small.revised_recent == 1
    rep_back = list(guard(recs[:-1], existing, accept_rebase=False).values())[0]
    assert any("retrocedeu" in e for e in rep_back.errors)
    rep_missing = list(guard([r for i, r in enumerate(recs) if i != 5], existing, accept_rebase=False).values())[0]
    assert any("sumiram" in e for e in rep_missing.errors)
    gone = guard([], existing, accept_rebase=False)
    assert any("sumiu" in e for rep in gone.values() for e in rep.errors)


def test_freshness_200_days():
    recs = _cu_records()
    assert freshness(recs, date(2026, 12, 14)) is None
    assert freshness(recs, date(2027, 1, 14)) == "frescor: ultima amostra do CU em 2026-06-27 (201 dias > 200)"
    assert freshness([], date(2026, 12, 14)) == "frescor: nenhuma amostra do CU"
