from __future__ import annotations

import math
from datetime import date
from pathlib import Path

import pytest

from sentinela.climate_enso.fetch import Fetched
from sentinela.climate_enso.parse import (
    EnsoContractError,
    parse_cpc_oisst,
    parse_cpc_seasonal,
    parse_psl_monthly,
    running_mean_3,
)
from sentinela.climate_enso.pipeline import crosscheck, guard, parse_source, records
from sentinela.climate_enso.sources import ONI, OISST, PSL, RONI, SOURCES

FIX = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 14)
FILES = {
    "RONI": "cpc_RONI.ascii.txt",
    "ONI": "cpc_oni.ascii.txt",
    "PSL_NINO34": "psl_nina34.anom.data",
    "OISST_NINO34": "cpc_sstoi.indices",
}


def text(key: str) -> str:
    return (FIX / FILES[key]).read_text(encoding="ascii")


def fetched(key: str, body: str | None = None) -> Fetched:
    src = next(s for s in SOURCES if s.series_key == key)
    return Fetched(src.url, body if body is not None else text(key), "a" * 64, "Thu, 03 Dec 2026 19:31:56 GMT")


def all_results():
    return {s.series_key: parse_source(s, fetched(s.series_key), today=TODAY) for s in SOURCES}


# ---------- parsers com os arquivos reais (baixados em 14/12/2026) ----------

def test_oni_real_file():
    v = parse_cpc_seasonal(text("ONI"), with_total=True)
    assert len(v) == 922
    assert (v[0].season_code, v[0].year, v[0].center_month, v[0].anomaly, v[0].sst_total) == ("DJF", 1950, "1950-01-01", -1.32, 25.01)
    assert (v[-1].season_code, v[-1].year, v[-1].center_month, v[-1].anomaly) == ("SON", 2026, "2026-10-01", 2.73)


def test_roni_real_file():
    v = parse_cpc_seasonal(text("RONI"), with_total=False)
    assert len(v) == 922 and v[0].anomaly == -1.19 and v[-1].anomaly == 2.15 and v[-1].sst_total is None


def test_psl_real_file_and_running_mean_alignment():
    monthly = parse_psl_monthly(text("PSL_NINO34"))
    assert monthly[(1948, 1)] == -0.39 and monthly[(2026, 11)] == 2.89 and (2026, 12) not in monthly
    rm = running_mean_3(monthly)
    oct26 = next(s for s in rm if s.center_month == "2026-10-01")
    assert oct26.anomaly == pytest.approx((2.54 + 2.72 + 2.89) / 3, abs=1e-3)
    assert oct26.monthly_anomaly == 2.72 and oct26.season_code == "SON"


def test_oisst_real_file():
    monthly = parse_cpc_oisst(text("OISST_NINO34"))
    assert min(monthly) == (1982, 1) and monthly[(2026, 11)] == 3.20


def _corr(a, b):
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    sab = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    return sab / math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))


def test_season_alignment_against_independent_product():
    """Prova do mapeamento estacao -> mes central: ONI x media movel do PSL (mesmo ERSSTv6) desde 1982."""
    res = all_results()
    oni = {v.center_month: v.anomaly for v in res["ONI"].values}
    psl = {v.center_month: v.anomaly for v in res["PSL_NINO34"].values}
    common = sorted(k for k in oni if k in psl and k >= "1982-01-01")
    assert len(common) > 500
    assert _corr([oni[k] for k in common], [psl[k] for k in common]) > 0.99
    assert max(abs(oni[k] - psl[k]) for k in common) < 0.25


# ---------- contrato (falha fechada) ----------

@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda t: t.replace("SEAS  YR   TOTAL   ANOM", "SEAS YR ANOM TOTAL", 1), "cabecalho"),
        (lambda t: t.replace("  JFM 1950  25.36  -1.20\n", "", 1), "sequencia"),
        (lambda t: t.replace("-1.32", "-9.32", 1), "fora de"),
        (lambda t: t.replace("-1.32", "abc", 1), "nao numerico"),
        (lambda t: t.replace("  DJF 1950  25.01  -1.32\n", "", 1), "DJF 1950"),
        (lambda t: "", "vazio"),
    ],
)
def test_cpc_contract_violations(mutate, message):
    with pytest.raises(EnsoContractError, match=message):
        parse_cpc_seasonal(mutate(text("ONI")), with_total=True)


def test_psl_footer_contract_detects_base_change():
    with pytest.raises(EnsoContractError, match="1981-2010"):
        parse_psl_monthly(text("PSL_NINO34").replace("Anomaly from 1981-2010", "Anomaly from 1991-2020"))
    with pytest.raises(EnsoContractError, match="ERSST V6"):
        parse_psl_monthly(text("PSL_NINO34").replace("ERSST V6", "ERSST V5"))


def test_psl_value_after_missing_is_rejected():
    t = text("PSL_NINO34").replace(" 2026    -0.64", " 2026   -99.99", 1)
    with pytest.raises(EnsoContractError, match="depois de faltante"):
        parse_psl_monthly(t)


def test_oisst_header_contract():
    with pytest.raises(EnsoContractError, match="cabecalho"):
        parse_cpc_oisst(text("OISST_NINO34").replace("NINO3.4", "NINO34", 1))


def test_future_season_rejected():
    with pytest.raises(EnsoContractError, match="futuro"):
        parse_source(ONI, fetched("ONI"), today=date(2026, 9, 30))


def test_min_rows():
    short = "\n".join(text("RONI").splitlines()[:100])
    with pytest.raises(EnsoContractError, match="< 900"):
        parse_source(RONI, fetched("RONI", short), today=TODAY)


# ---------- registros ----------

def test_records_shape_and_provisional_flags():
    res = all_results()
    for key, r in res.items():
        rows = records(r)
        assert len({tuple(sorted(x)) for x in rows}) == 1  # mesmas chaves em todo lote (PostgREST)
        assert [x["is_provisional"] for x in rows[-4:]] == [False, True, True, True]
        assert all(x["series_key"] == key and x["source_sha256"] == "a" * 64 for x in rows)
        assert rows[0]["source_last_modified"].startswith("2026-12-03T19:31:56")
    oni = records(res["ONI"])[-1]
    assert oni["sst_total"] == 29.44 and oni["monthly_anomaly"] is None and oni["base_period"] == "centered-30y-updated-5y"
    psl = records(res["PSL_NINO34"])[-1]
    assert psl["sst_total"] is None and psl["monthly_anomaly"] is not None and psl["derivation"] == "sentinela_3m_running_mean"


def test_records_are_deterministic():
    a = [records(r) for r in all_results().values()]
    b = [records(r) for r in all_results().values()]
    assert a == b


# ---------- travas contra o banco ----------

def test_guard_first_load_all_new():
    r = all_results()["RONI"]
    rep = guard(r, {}, accept_rebase=False)
    assert rep.errors == [] and rep.new_rows == 922


def test_guard_identical_is_noop():
    r = all_results()["ONI"]
    existing = {v.center_month: v.anomaly for v in r.values}
    rep = guard(r, existing, accept_rebase=False)
    assert rep.errors == [] and rep.new_rows == 0 and rep.revised_recent == 0


def test_guard_recent_revision_allowed_and_counted():
    r = all_results()["ONI"]
    existing = {v.center_month: v.anomaly for v in r.values}
    existing["2026-09-01"] += 0.3
    rep = guard(r, existing, accept_rebase=False)
    assert rep.errors == [] and rep.revised_recent == 1


def test_guard_old_change_blocks_unless_accept_rebase():
    r = all_results()["ONI"]
    existing = {v.center_month: v.anomaly for v in r.values}
    existing["1997-12-01"] -= 0.2
    assert any("possivel troca de base" in e for e in guard(r, existing, accept_rebase=False).errors)
    assert guard(r, existing, accept_rebase=True).errors == []


def test_guard_small_old_change_within_tolerance():
    r = all_results()["ONI"]
    existing = {v.center_month: v.anomaly for v in r.values}
    existing["1997-12-01"] -= 0.1
    assert guard(r, existing, accept_rebase=False).errors == []


def test_guard_source_regression_blocks_even_with_rebase():
    r = all_results()["RONI"]
    existing = {v.center_month: v.anomaly for v in r.values}
    existing["2026-11-01"] = 2.0
    errs = guard(r, existing, accept_rebase=True).errors
    assert any("retrocedeu" in e for e in errs)


def test_guard_missing_rows_block():
    r = all_results()["RONI"]
    existing = {v.center_month: v.anomaly for v in r.values}
    existing["1949-12-01"] = 0.0
    assert any("sumiram" in e for e in guard(r, existing, accept_rebase=False).errors)


# ---------- verificacao cruzada ----------

def test_crosscheck_real_data_flags_only_what_exceeds_limits():
    warnings = crosscheck(all_results())
    # Com os arquivos de 14/12/2026: PSL dentro de 0,25; OISST e RONI dentro dos limites declarados.
    assert not any(w.startswith("crosscheck PSL_NINO34") for w in warnings)
    for w in warnings:
        assert "vs ONI" in w


def test_crosscheck_warns_on_divergence():
    res = all_results()
    bad = res["PSL_NINO34"]
    bad.values[-1] = type(bad.values[-1])(bad.values[-1].year, bad.values[-1].month, bad.values[-1].anomaly + 1.0, monthly_anomaly=0.0)
    assert any(w.startswith("crosscheck PSL_NINO34 vs ONI") for w in crosscheck(res))


def test_catalog_is_https_allowlisted():
    for s in SOURCES:
        assert s.url.startswith(("https://www.cpc.ncep.noaa.gov/data/indices/", "https://psl.noaa.gov/data/correlation/"))
    assert {s.series_key for s in SOURCES} == {"RONI", "ONI", "PSL_NINO34", "OISST_NINO34"}
    assert PSL.base_period == "1981-2010" and OISST.base_period == "1991-2020" and RONI.base_period == "1991-2020"
