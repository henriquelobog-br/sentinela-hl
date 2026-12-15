from __future__ import annotations

import dataclasses
from datetime import date

import numpy as np
import pytest

from sentinela.climate_atlantic.parse import AtlanticContractError, discover_version, parse_psl, parse_rapid, psl_canary
from sentinela.climate_atlantic.pipeline import (
    REBASE_AGE_MONTHS,
    build_rapid,
    build_sst,
    freshness,
    guard_rapid,
    guard_sst,
)
from sentinela.climate_atlantic.sources import (
    RAPID_DOWNLOAD_PAGE,
    TNA_URL,
    TSA_URL,
    check_version,
    rapid_layers_url,
    rapid_transports_url,
    version_sort_key,
)

from .conftest_helpers import TODAY, download_page, fetched, raw, rewrite_nc, text

T_NAME, L_NAME = "RAPID_transports_v2024-2_min.nc", "RAPID_layers_v2024-2.nc"


def tna(today=TODAY, body=None):
    return parse_psl(body if body is not None else text(TNA_URL), "PSL_TNA", today)


def release(transports=None, layers=None, version="v2024-2", today=TODAY):
    return parse_rapid(transports if transports is not None else raw(rapid_transports_url("v2024-2")),
                       layers if layers is not None else raw(rapid_layers_url("v2024-2")), version, today)


def amoc_records(version="v2024-2", **kw):
    t = rewrite_nc(T_NAME, version=version, **kw)
    lay = rewrite_nc(L_NAME, version=version, drop_last=kw.get("drop_last", 0))
    rel = release(t, lay, version)
    return build_rapid(rel, fetched(rapid_transports_url("v2024-2"), t), fetched(rapid_layers_url("v2024-2"), lay))


def as_existing(records):
    return {r["obs_month"]: {c: r[c] for c in ("amoc_sv", "florida_straits_sv", "ekman_sv", "umo_sv", "source_version")} for r in records}


# ---------- PSL ----------

def test_psl_real_files_parse_and_pass_canary():
    for url, key, last in ((TNA_URL, "PSL_TNA", 0.69), (TSA_URL, "PSL_TSA", 0.72)):
        s = parse_psl(text(url), key, TODAY)
        months = sorted(s.values)
        assert len(months) == 946 and months[0] == "1948-01-01" and months[-1] == "2026-10-01"
        assert s.values["2026-10-01"] == last and s.missing == -99.99
        assert psl_canary(s) == []
        rows = build_sst(s, fetched(url))
        assert [r["is_provisional"] for r in rows[-4:]] == [False, True, True, True]
        assert {r["base_period"] for r in rows} == {"1991-2020"} and {r["sst_product"] for r in rows} == {"HadISST1.1"}
        assert rows[-1]["source_last_modified"] == "2026-12-15T09:26:25+00:00"


def test_psl_current_month_is_rejected():
    with pytest.raises(AtlanticContractError, match="nao fechado"):
        tna(today=date(2026, 10, 20))


@pytest.mark.parametrize("old,new,msg", [
    (" 1990    -0.33", " 1990     5.33", "fora de"),
    (" 1990    -0.33", " 1990   -99.99", "lacuna interna"),
    ("  1948         2026", "  1948         2027", "fora do contrato"),
    (" 1990    -0.33   -0.28   -0.20   -0.10   -0.07   -0.27   -0.22   -0.04    0.02   -0.01    0.02   -0.12\n", "", "faltam linhas|invalida|faltante"),
    (" 1949    -0.48", " 1949    -0.48   1.00", "invalida"),
])
def test_psl_contract_violations(old, new, msg):
    body = text(TNA_URL)
    assert old in body
    with pytest.raises(AtlanticContractError, match=msg):
        tna(body=body.replace(old, new, 1))


def test_psl_missing_flag_line_is_required():
    body = text(TNA_URL).replace("-99.99  -99.99\n  -99.99\n", "-99.99  -99.99\n", 1)
    with pytest.raises(AtlanticContractError, match="faltante"):
        tna(body=body)


def test_canary_detects_base_period_change_in_footer_and_values():
    s = tna(body=text(TNA_URL).replace("Climo 1991-2020", "Climo 1951-2000"))
    assert any("Climo 1991-2020" in e for e in psl_canary(s))
    shifted = dataclasses.replace(tna(), values={m: v + 0.2 for m, v in tna().values.items()})
    assert any("media 1991-2020" in e for e in psl_canary(shifted))
    tsa = parse_psl(text(TSA_URL).replace("TSAa", "TSA?"), "PSL_TSA", TODAY)
    assert any("rotulo TSAa" in e for e in psl_canary(tsa))
    no_base = dataclasses.replace(tna(), values={m: v for m, v in tna().values.items() if m != "2000-06-01"})
    assert any("faltam meses" in e for e in psl_canary(no_base))


# ---------- RAPID ----------

def test_rapid_real_release():
    rel = release()
    assert rel.version == "v2024-2" and rel.doi == "10.5285/5c39bf4e-5140-5546-e063-7086abc027bc"
    assert len(rel.months) == 248 and rel.months[0] == "2004-04-01" and rel.months[-1] == "2024-11-01"
    assert rel.mid_dates[0] == "2004-04-15"
    amoc = rel.columns["amoc_sv"]
    assert round(sum(amoc) / len(amoc), 2) == 17.10 and round(min(amoc), 2) == 6.72 and round(max(amoc), 2) == 24.86
    assert round(amoc[0], 3) == 16.933
    rows = build_rapid(rel, fetched(rapid_transports_url("v2024-2")), fetched(rapid_layers_url("v2024-2")))
    assert all(r["is_provisional"] is False for r in rows) and rows[0]["source_url"].endswith("RAPID_transports_v2024-2.nc")


@pytest.mark.parametrize("kwargs,which,msg", [
    ({"version": "v2025-1"}, "both", "difere da versao esperada"),
    ({"edit": {"amoc_depth_1m": lambda a: np.where(np.arange(a.size) == 10, np.nan, a)}}, "t", "NaN|mascarados"),
    ({"edit": {"amoc_depth_1m": lambda a: a + 30}}, "t", "fora de"),
    ({"edit": {"time_1m": lambda a: a + 1}}, "t", "tempos"),
    ({"attrs": {"DOI": "10.5285/xyz"}}, "both", "DOI"),
    ({"attrs": {"time_coverage_end": "2024-10-15"}}, "both", "time_coverage_end"),
    ({"attrs": {"DOI": "10.5285/5c39bf4e-5140-5546-e063-7086abc027bd"}}, "t", "diferem"),
    ({"drop_last": 10}, "both", "< 240"),
])
def test_rapid_contract_violations(kwargs, which, msg):
    t = rewrite_nc(T_NAME, **kwargs) if which in ("t", "both") else None
    lay = rewrite_nc(L_NAME, **{k: v for k, v in kwargs.items() if k != "edit"}) if which == "both" else None
    with pytest.raises(AtlanticContractError, match=msg):
        release(t, lay)


def test_rapid_units_future_month_and_garbage():
    with pytest.raises(AtlanticContractError, match="unidade Sv"):
        release(rewrite_nc(T_NAME, var_attrs={"amoc_depth_1m": {"Units": "m3/s"}}))
    with pytest.raises(AtlanticContractError, match="unidade Sv"):
        release(layers=rewrite_nc(L_NAME, var_attrs={"trans_ekm_1m": {"Units": "kg"}}))
    with pytest.raises(AtlanticContractError, match="time_1m"):
        both = {"var_attrs": {"time_1m": {"units": "days since 1970-01-01"}}}
        release(rewrite_nc(T_NAME, **both), rewrite_nc(L_NAME, **both))
    with pytest.raises(AtlanticContractError, match="futuro"):
        release(today=date(2024, 11, 10))
    with pytest.raises(AtlanticContractError, match="ilegivel"):
        release(b"not a netcdf")


def test_discover_version():
    assert discover_version(raw(RAPID_DOWNLOAD_PAGE).decode("utf-8")) == "v2024-2"
    page = download_page("RAPID_transports_v2024-2.nc", "RAPID_layers_v2024-2.nc", "RAPID_transports_v2025-1.nc",
                         "RAPID_layers_v2025-1.nc").decode()
    assert discover_version(page) == "v2025-1"
    half = download_page("RAPID_transports_v2024-2.nc", "RAPID_layers_v2024-2.nc", "RAPID_transports_v2025-1.nc").decode()
    assert discover_version(half) == "v2024-2"
    assert discover_version("<html>sem arquivos</html>") is None
    assert version_sort_key("v2025-1") > version_sort_key("v2024-2") > version_sort_key("v2023-1")
    for bad in ("v2024-2/../x", "2024-2", "v2024-2.nc", "v24-2"):
        with pytest.raises(ValueError):
            check_version(bad)


# ---------- travas ----------

def test_guard_rapid_first_load_and_same_version_noop():
    recs = amoc_records()
    rep = guard_rapid(recs, {}, accept_rebase=False)
    assert rep.errors == [] and rep.new_rows == 248
    rep = guard_rapid(recs, as_existing(recs), accept_rebase=False)
    assert rep.errors == [] and rep.new_rows == 0 and rep.revised == 0


def test_guard_rapid_same_version_change_blocks():
    old = as_existing(amoc_records())
    new = amoc_records(edit={"amoc_depth_1m": lambda a: np.where(np.arange(a.size) == 5, a + 0.01, a)})
    rep = guard_rapid(new, old, accept_rebase=False)
    assert rep.errors and "mesma versao v2024-2" in rep.errors[0]
    assert guard_rapid(new, old, accept_rebase=True).errors == []


def test_guard_rapid_new_version_small_revision_passes():
    old = as_existing(amoc_records())
    new = [r | {"source_version": "v2025-1"} for r in amoc_records(edit={"amoc_depth_1m": lambda a: np.where(np.arange(a.size) < 3, a + 0.3, a)})]
    rep = guard_rapid(new, old, accept_rebase=False)
    assert rep.errors == [] and rep.revised == 3 and abs(rep.max_change - 0.3) < 1e-6


@pytest.mark.parametrize("edit", [
    lambda a: np.where(np.arange(a.size) == 7, a + 0.6, a),  # um mes > 0,5 Sv
    lambda a: np.where(np.arange(a.size) < 30, a + 0.1, a),  # 30 de 248 meses (> 10 %)
])
def test_guard_rapid_new_version_large_revision_blocks_until_accept(edit):
    old = as_existing(amoc_records())
    new = [r | {"source_version": "v2025-1"} for r in amoc_records(edit={"amoc_depth_1m": edit})]
    rep = guard_rapid(new, old, accept_rebase=False)
    assert rep.errors and "versao nova v2025-1" in rep.errors[0] and "accept_rebase" in rep.errors[0]
    assert guard_rapid(new, old, accept_rebase=True).errors == []


def test_guard_rapid_missing_and_retroceding_months():
    old = as_existing(amoc_records())
    shorter = amoc_records(drop_last=2)
    rep = guard_rapid(shorter, old, accept_rebase=False)
    assert any("retrocedeu" in e for e in rep.errors) and any("sumiram" in e for e in rep.errors)
    assert any("retrocedeu" in e for e in guard_rapid(shorter, old, accept_rebase=True).errors)  # retrocesso sempre bloqueia


def test_guard_sst_recent_revision_ok_old_change_blocks():
    rows = build_sst(tna(), fetched(TNA_URL))
    existing = {("PSL_TNA", r["obs_month"]): r["anomaly_c"] for r in rows}
    assert guard_sst(rows, existing, accept_rebase=False)["PSL_TNA"].errors == []
    recent = dict(existing)
    recent[("PSL_TNA", "2026-08-01")] += 0.2
    rep = guard_sst(rows, recent, accept_rebase=False)["PSL_TNA"]
    assert rep.errors == [] and rep.revised == 1
    old = dict(existing)
    old[("PSL_TNA", "2000-01-01")] += 0.06
    rep = guard_sst(rows, old, accept_rebase=False)["PSL_TNA"]
    assert rep.errors and "periodo-base" in rep.errors[0]
    assert guard_sst(rows, old, accept_rebase=True)["PSL_TNA"].errors == []
    edge = dict(existing)
    edge[("PSL_TNA", "2024-10-01")] += 0.04  # exatamente 24 meses: tolerancia 0,05
    assert REBASE_AGE_MONTHS == 24 and guard_sst(rows, edge, accept_rebase=False)["PSL_TNA"].errors == []


def test_guard_sst_missing_months_and_series():
    rows = build_sst(tna(), fetched(TNA_URL))
    existing = {("PSL_TNA", r["obs_month"]): r["anomaly_c"] for r in rows}
    rep = guard_sst(rows[:-1], existing, accept_rebase=False)["PSL_TNA"]
    assert any("retrocedeu" in e or "sumiram" in e for e in rep.errors)
    existing[("PSL_TSA", "2026-10-01")] = 0.72
    assert guard_sst(rows, existing, accept_rebase=False)["PSL_TSA"].errors


def test_freshness():
    rows = build_sst(tna(), fetched(TNA_URL)) + amoc_records()
    assert freshness(rows, TODAY) == []
    warnings = freshness(rows, date(2027, 9, 1))
    assert any("PSL_TNA" in w for w in warnings) and any("RAPID_26N" in w for w in warnings)
