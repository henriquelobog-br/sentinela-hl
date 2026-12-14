from __future__ import annotations

from datetime import date

import pytest

from sentinela.climate_ohc.parse import (
    OhcContractError,
    baseline_mean,
    check_quarters,
    parse_jma,
    parse_ncei,
    stitch_annual_2000,
)
from sentinela.climate_ohc.pipeline import (
    build_jma,
    build_ncei,
    crosscheck,
    freshness,
    guard,
    key_of,
    ols_slope_per_decade,
    quarter_end,
)
from sentinela.climate_ohc.sources import (
    ALLOWED_HOSTS,
    BASINS,
    FROZEN_SHA256,
    JMA_URL,
    LAYERS,
    all_ncei_files,
    all_urls,
    ncei_files,
)

from .conftest_helpers import FIX, fetched, fixture_name

W2000 = ncei_files("world", "0-2000")
W700 = ncei_files("world", "0-700")


def text(url: str) -> str:
    return (FIX / fixture_name(url)).read_text(encoding="ascii")


def ncei_map(override=None):
    override = override or {}
    return {u: fetched(u, override.get(u)) for u in all_urls() if u != JMA_URL}


@pytest.fixture(scope="module")
def built():
    return build_ncei(ncei_map())


@pytest.fixture(scope="module")
def jma_records():
    return build_jma(fetched(JMA_URL))


# ---------- catalogo ----------

def test_catalog_is_https_allowlisted_and_complete():
    urls = all_urls()
    assert len(urls) == 45 and len(set(urls)) == 45
    assert all(u.startswith("https://") for u in urls)
    assert {u.split("/")[2] for u in urls} == set(ALLOWED_HOSTS)
    assert len(all_ncei_files()) == 8
    assert {f.frozen_url is not None for f in all_ncei_files() if f.layer == "0-700"} == {False}
    assert set(FROZEN_SHA256) == set(BASINS)


def test_every_fixture_is_used():
    names = {fixture_name(u) for u in all_urls()}
    assert names == {p.name for p in FIX.iterdir()}


# ---------- parse ----------

def test_world_files_real_values():
    yearly = parse_ncei(text(W2000.annual_url), label="w")
    assert (yearly[0].year, yearly[-1].year, len(yearly)) == (2005, 2025, 21)
    assert yearly[-1].wo == 32.533 and yearly[-1].wo_se == 0.267
    frozen = parse_ncei(text(W2000.frozen_url), label="w")
    assert (frozen[0].year, frozen[-1].year, frozen[0].wo) == (1955, 2010, -3.553)
    q2 = parse_ncei(text(W2000.quarter_urls[2]), label="w", quarter=2)
    assert q2[-1].center == 2026.375 and q2[-1].wo == 33.777 and q2[-1].wo_se == 0.725
    y700 = parse_ncei(text(W700.annual_url), label="w")
    assert (y700[0].year, y700[-1].year, y700[-1].wo) == (1955, 2025, 22.845)


@pytest.mark.parametrize("basin", list(BASINS))
def test_basin_headers_are_basin_specific(basin):
    spec = ncei_files(basin, "0-2000")
    rows = parse_ncei(text(spec.annual_url), label=basin, basin=basin)
    assert len(rows) == 21
    with pytest.raises(OhcContractError, match="cabecalho"):
        parse_ncei(text(spec.annual_url), label=basin, basin="world" if basin != "world" else "pacific")


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda t: t.replace("2006.500", "2007.500", 1), "sequencia"),
        (lambda t: t.replace("2006.500", "2006.375", 1), "fora do padrao"),
        (lambda t: t.replace("  12.638", " 912.638", 1), "fora da faixa"),
        (lambda t: t.replace("   6.548", "   9.548", 1), "NH\\+SH"),
        (lambda t: t.replace("   0.327", "  -0.327", 1), "erro-padrao"),
        (lambda t: t.replace("   0.327", "     abc", 1), "numero invalido"),
        (lambda t: t + "2026.500  1.0\n", "colunas"),
        (lambda t: t.replace("WOse", "WOerr"), "cabecalho"),
        (lambda t: t.splitlines()[0] + "\n", "sem dados"),
    ],
)
def test_ncei_contract_violations(mutate, message):
    with pytest.raises(OhcContractError, match=message):
        parse_ncei(mutate(text(W2000.annual_url)), label="w")


def test_jma_real_file():
    rows = parse_jma(text(JMA_URL))
    assert (rows[0].year, rows[-1].year, len(rows)) == (1955, 2025, 71)
    assert (rows[-1].a700, rows[-1].a2000, rows[-1].e2000) == (33.38, 50.97, 2.49)


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda t: t.replace("Deviation from 1955 [0-2000m]", "Deviation from 1991-2020 [0-2000m]"), "cabecalho"),
        (lambda t: t.replace("OHC[10**22 J]", "OHC[ZJ]"), "cabecalho"),
        (lambda t: t.replace(" 1956 ", " 1957 ", 1), "esperado"),
        (lambda t: t.replace(" 1955        0.00", " 1955        0.10", 1), "0-700 \\+ 700-2000|1955"),
        (lambda t: t.replace(" Year ", " Ano  ", 1), "colunas"),
    ],
)
def test_jma_contract_violations(mutate, message):
    with pytest.raises(OhcContractError, match=message):
        parse_jma(mutate(text(JMA_URL)))


# ---------- costura e consistencia ----------

def test_baseline_1955_2006_is_near_zero():
    assert baseline_mean(parse_ncei(text(W2000.frozen_url), label="w")) == pytest.approx(-0.19, abs=0.01)
    assert baseline_mean(parse_ncei(text(W700.annual_url), label="w")) == pytest.approx(0.12, abs=0.01)


def test_stitch_world_2000():
    frozen = parse_ncei(text(W2000.frozen_url), label="w")
    yearly = parse_ncei(text(W2000.annual_url), label="w")
    rows, diff_2010 = stitch_annual_2000(frozen, yearly, label="w")
    years = [r.year for r, _ in rows]
    assert years == list(range(1955, 2026))
    assert [from_frozen for r, from_frozen in rows if r.year in (2004, 2005)] == [True, False]
    assert diff_2010 == pytest.approx(0.539, abs=1e-6)


@pytest.mark.parametrize("basin", list(BASINS))
def test_stitch_all_basins_overlap_within_tolerance(basin):
    spec = ncei_files(basin, "0-2000")
    frozen = parse_ncei(text(spec.frozen_url), label=basin, basin=basin)
    yearly = parse_ncei(text(spec.annual_url), label=basin, basin=basin)
    rows, _ = stitch_annual_2000(frozen, yearly, label=basin)
    assert len(rows) == 71


def test_stitch_overlap_divergence_blocks():
    frozen = parse_ncei(text(W2000.frozen_url), label="w")
    bad = text(W2000.annual_url).replace("2007.500  12.394", "2007.500  12.494", 1).replace("   6.787", "   6.887", 1)
    yearly = parse_ncei(bad, label="w")
    with pytest.raises(OhcContractError, match="sobreposicao 2007"):
        stitch_annual_2000(frozen, yearly, label="w")


def test_quarters_mean_matches_annual_and_detects_drift():
    yearly = parse_ncei(text(W2000.annual_url), label="w")
    quarters = {q: parse_ncei(text(u), label="w", quarter=q) for q, u in W2000.quarter_urls.items()}
    check_quarters(quarters, yearly, label="w")
    shifted = [r.__class__(r.center, r.year, r.wo + (0.2 if r.year == 2015 else 0.0), r.wo_se, r.nh, r.nh_se, r.sh, r.sh_se)
               for r in yearly]
    with pytest.raises(OhcContractError, match="media dos trimestres de 2015"):
        check_quarters(quarters, shifted, label="w")


# ---------- registros ----------

def test_build_counts_and_shape(built, jma_records):
    recs = built.records + jma_records
    assert len(recs) == 2198 and len({key_of(r) for r in recs}) == 2198
    counts = {}
    for r in recs:
        counts[key_of(r)[:4]] = counts.get(key_of(r)[:4], 0) + 1
    for basin in BASINS:
        for layer in LAYERS:
            assert counts[("NCEI_OHC", basin, layer, "annual")] == 71
        assert counts[("NCEI_OHC", basin, "0-2000", "quarter")] == 86
        assert counts[("NCEI_OHC", basin, "0-700", "quarter")] == 286
    assert counts[("JMA_OHC", "world", "0-700", "annual")] == 71
    assert counts[("JMA_OHC", "world", "0-2000", "annual")] == 71
    assert not any(r["source_key"] == "JMA_OHC" and r["basin"] != "world" for r in recs)
    assert built.rebase_errors == [] and built.warnings == []


def test_records_provenance_and_segments(built):
    by = {key_of(r): r for r in built.records}
    r2004 = by[("NCEI_OHC", "world", "0-2000", "annual", "2004-01-01")]
    r2005 = by[("NCEI_OHC", "world", "0-2000", "annual", "2005-01-01")]
    assert r2004["segment"] == "ncei_frozen_1955_2004" and r2004["source_url"] == W2000.frozen_url
    assert r2005["segment"] == "ncei_yearly" and r2005["source_url"] == W2000.annual_url
    q = by[("NCEI_OHC", "world", "0-2000", "quarter", "2026-04-01")]
    assert q["period_label"] == "2026Q2" and q["period_center"] == 2026.375 and q["value_1e22j"] == 33.777
    assert q["source_url"] == W2000.quarter_urls[2] and q["is_provisional"] is True
    assert r2005["reference_period"] == "1955-2006" and r2005["ci95_1e22j"] is None
    assert r2005["source_last_modified"] == "2026-10-06T03:04:22+00:00"
    p700 = by[("NCEI_OHC", "pacific", "0-700", "annual", "1955-01-01")]
    assert p700["segment"] == "ncei_yearly" and "/yearly/h22-p0-700m.dat" in p700["source_url"]


def test_provisional_flags(built, jma_records):
    for series in {key_of(r)[:4] for r in built.records + jma_records}:
        rows = sorted((r for r in built.records + jma_records if key_of(r)[:4] == series), key=lambda r: r["period_start"])
        flags = [r["is_provisional"] for r in rows]
        expected = 4 if series[3] == "quarter" else 1
        assert sum(flags) == expected and all(flags[-expected:])


def test_jma_records(jma_records):
    by = {key_of(r): r for r in jma_records}
    r = by[("JMA_OHC", "world", "0-2000", "annual", "2025-01-01")]
    assert r["value_1e22j"] == 50.97 and r["ci95_1e22j"] == 2.49 and r["stderr_1e22j"] is None
    assert r["reference_period"] == "1955" and r["segment"] == "jma_annual"
    r7 = by[("JMA_OHC", "world", "0-700", "annual", "2025-01-01")]
    assert r7["value_1e22j"] == 33.38 and r7["ci95_1e22j"] is None


def test_frozen_file_change_requires_rebase():
    t = text(W2000.frozen_url).replace("1956.500  -2.993", "1956.500  -2.983", 1).replace("  -2.258", "  -2.248", 1)
    out = build_ncei(ncei_map({W2000.frozen_url: t}))
    assert len(out.rebase_errors) == 1 and "world 0-2000" in out.rebase_errors[0]


def test_baseline_shift_is_a_hard_error():
    lines = text(W700.annual_url).splitlines()
    shifted = [lines[0]]
    for line in lines[1:]:
        p = line.split()
        vals = [float(x) for x in p]
        shifted.append(f"{vals[0]:8.3f}{vals[1] + 3:8.3f}{vals[2]:8.3f}{vals[3] + 1.5:8.3f}{vals[4]:8.3f}{vals[5] + 1.5:8.3f}{vals[6]:8.3f}")
    with pytest.raises(OhcContractError, match="media 1955-2006"):
        build_ncei(ncei_map({W700.annual_url: "\n".join(shifted) + "\n"}))


def test_records_are_deterministic(built):
    again = build_ncei(ncei_map())
    assert again.records == built.records


# ---------- travas ----------

def existing_from(records):
    return {key_of(r): r["value_1e22j"] for r in records}


def test_guard_first_load_all_new(built):
    reports = guard(built.records, {}, accept_rebase=False)
    assert sum(r.new_rows for r in reports.values()) == len(built.records)
    assert not any(r.errors for r in reports.values())


def test_guard_identical_is_noop(built):
    reports = guard(built.records, existing_from(built.records), accept_rebase=False)
    assert all(r.new_rows == 0 and r.revised_recent == 0 and not r.errors for r in reports.values())


def test_guard_recent_revision_allowed(built):
    ex = existing_from(built.records)
    ex[("NCEI_OHC", "world", "0-2000", "quarter", "2026-01-01")] += 0.3
    rep = guard(built.records, ex, accept_rebase=False)[("NCEI_OHC", "world", "0-2000", "quarter")]
    assert not rep.errors and rep.revised_recent == 1


def test_guard_old_change_blocks_unless_rebase(built):
    ex = existing_from(built.records)
    ex[("NCEI_OHC", "atlantic", "0-700", "annual", "1990-01-01")] += 0.6
    rep = guard(built.records, ex, accept_rebase=False)[("NCEI_OHC", "atlantic", "0-700", "annual")]
    assert rep.errors and "possivel troca de base" in rep.errors[0]
    rep2 = guard(built.records, ex, accept_rebase=True)[("NCEI_OHC", "atlantic", "0-700", "annual")]
    assert not rep2.errors


def test_guard_small_old_change_within_tolerance(built):
    ex = existing_from(built.records)
    ex[("NCEI_OHC", "world", "0-2000", "annual", "1990-01-01")] += 0.4
    assert not guard(built.records, ex, accept_rebase=False)[("NCEI_OHC", "world", "0-2000", "annual")].errors


def test_guard_regression_and_missing(built):
    ex = existing_from(built.records)
    ex[("NCEI_OHC", "world", "0-2000", "quarter", "2026-07-01")] = 34.0
    rep = guard(built.records, ex, accept_rebase=True)[("NCEI_OHC", "world", "0-2000", "quarter")]
    assert any("retrocedeu" in e for e in rep.errors)
    ex2 = existing_from(built.records)
    ex2[("NCEI_OHC", "world", "0-700", "annual", "1954-01-01")] = 0.0
    rep2 = guard(built.records, ex2, accept_rebase=False)[("NCEI_OHC", "world", "0-700", "annual")]
    assert any("sumiram" in e for e in rep2.errors)


# ---------- verificacao cruzada e frescor ----------

def test_crosscheck_reproduces_plan_numbers(built, jma_records):
    info, warnings = crosscheck(built.records + jma_records)
    joined = "\n".join(info)
    assert "0-2000 ref 1991-2020 2005-2025: RMSD 0.99 max|dif| 1.98 (2022); tendencia NCEI 10.83 JMA 11.63" in joined
    assert "2025: NCEI +20.86 JMA +22.70" in joined
    assert "0-700 ref 1991-2020 2005-2025: RMSD 0.61" in joined
    assert warnings == []


def test_crosscheck_warns_on_divergence(built, jma_records):
    bent = [dict(r) for r in jma_records]
    for r in bent:
        if r["layer"] == "0-2000" and r["period_label"] == "2024":
            r["value_1e22j"] += 5
    _, warnings = crosscheck(built.records + bent)
    assert any("|JMA-NCEI|" in w for w in warnings)


def test_ols_slope():
    assert ols_slope_per_decade({2000: 0.0, 2001: 1.0, 2002: 2.0}) == pytest.approx(10.0)


def test_quarter_end_and_freshness(built):
    assert quarter_end("2026-04-01") == date(2026, 6, 30)
    assert quarter_end("2025-10-01") == date(2025, 12, 31)
    assert freshness(built.records, date(2026, 12, 14)) is None  # 167 dias
    msg = freshness(built.records, date(2027, 1, 20))
    assert msg and "204 dias > 200" in msg
