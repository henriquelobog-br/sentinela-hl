"""Registros, trava, escolha da fonte (FAO ao vivo x versionado), CLI, store, fetch e workflow."""

from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx
import pytest

from sentinela.cli import climate_fisheries_annual as cli
from sentinela.climate_fisheries.fetch import FaoFetcher, Fetched, FisheriesFetchError, check_url
from sentinela.climate_fisheries.parse import Aggregate, AreaRow, FisheriesContractError, aggregate_zip
from sentinela.climate_fisheries.pipeline import (
    AREA_KEY,
    build_annual,
    build_area,
    build_top,
    expected_last_year,
    freshness,
    guard,
)
from sentinela.climate_fisheries.sources import FAO_INDEX_URL, OCEAN_AREAS, WORLD, release_url
from sentinela.climate_fisheries.store import FisheriesStoreError, SupabaseFisheriesStore
from sentinela.climate_fisheries.tests.synthetic import build_zip
from sentinela.climate_fisheries.vendored import load_vendored

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github/workflows/climate-fisheries-annual.yml"
TODAY = date(2026, 12, 15)
KEY = "sb_secret_" + "y" * 30
ENV = {"SUPABASE_URL": "https://bugnxcgvnnxxfwnzskbm.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": KEY}


class FakeFetcher:
    def __init__(self, bodies: dict[str, bytes | Exception]) -> None:
        self.bodies = bodies
        self.urls: list[str] = []

    def fetch(self, url: str) -> Fetched:
        self.urls.append(url)
        check_url(url)
        body = self.bodies[url]
        if isinstance(body, Exception):
            raise body
        return Fetched(url, body, hashlib.sha256(body).hexdigest())


class FakeStore:
    def __init__(self, existing=None, fail: bool = False, existing_area=None) -> None:
        self.existing = existing or {}
        self.existing_area_rows = existing_area or {}
        self.written: dict[str, list[dict]] = {}
        self.fail = fail

    def existing_annual(self):
        return dict(self.existing)

    def existing_area(self):
        return dict(self.existing_area_rows)

    def upsert(self, table, records):
        if self.fail:
            raise FisheriesStoreError("upsert: HTTP 500 [REDACTED]")
        self.written[table] = list(records)
        return len(records)


@dataclass(frozen=True)
class FakeVendored:
    aggregate: Aggregate
    release: str
    zip_sha256: str
    zip_size: int


def _index(*releases: str) -> bytes:
    return "".join(f'<a href="Capture_{r}.zip">Capture_{r}.zip</a>\n' for r in releases).encode()


def _run(argv, **kw):
    buf = io.StringIO()
    code = cli.main(argv, today=TODAY, out=buf, **kw)
    return code, buf.getvalue()


# --- registros ------------------------------------------------------------------------------------

def test_annual_world_is_sum_of_oceans_and_contiguous():
    v = load_vendored()
    annual = build_annual(v.aggregate, v.release, v.zip_sha256)
    world = {r["obs_year"]: r["catch_t"] for r in annual if r["series_key"] == WORLD}
    assert sorted(world) == list(range(1950, 2025))
    for year, total in world.items():
        parts = sum(r["catch_t"] for r in annual if r["obs_year"] == year and r["series_key"] != WORLD)
        assert abs(parts - total) < 0.01
    assert {r["series_key"] for r in annual} == {WORLD, *OCEAN_AREAS}
    assert all(r["source_license"] == "CC-BY-4.0" and r["source_url"] == release_url("2026.1.0") for r in annual)
    peak = max((r for r in annual if r["series_key"] == WORLD), key=lambda r: r["catch_t"])
    assert peak["obs_year"] == 1996
    last = world[2024]
    imputed = next(r["imputed_t"] for r in annual if r["series_key"] == WORLD and r["obs_year"] == 2024)
    assert round(imputed / last, 3) == 0.122


def test_top10_latest_year():
    v = load_vendored()
    annual = build_annual(v.aggregate, v.release, v.zip_sha256)
    top = build_top(v.aggregate, annual, v.release, v.zip_sha256)
    assert [r["rank"] for r in top] == list(range(1, 11))
    assert [r["country_iso3"] for r in top[:3]] == ["CHN", "IDN", "PER"]
    assert all(r["obs_year"] == 2024 for r in top)
    assert round(top[0]["catch_t"] / top[0]["world_marine_t"], 3) == 0.148
    assert round(top[0]["imputed_t"] / top[0]["catch_t"], 3) == 0.255


def _records(value: float) -> list[dict]:
    return [{"series_key": WORLD, "obs_year": 2020, "catch_t": value}]


def test_guard_rules():
    rep = guard(_records(1_000_000.0), {}, accept_rebase=False)
    assert rep.new_rows == 1 and not rep.errors
    rep = guard(_records(1_015_000.0), {(WORLD, 2020): 1_000_000.0}, accept_rebase=False)  # 1,5%: passa
    assert rep.revised == 1 and rep.large == 0 and not rep.errors
    rep = guard(_records(1_030_000.0), {(WORLD, 2020): 1_000_000.0}, accept_rebase=False)  # 3%: bloqueia
    assert rep.large == 1 and rep.errors
    assert not guard(_records(1_030_000.0), {(WORLD, 2020): 1_000_000.0}, accept_rebase=True).errors
    rep = guard(_records(100.0), {(WORLD, 2020): 50.0}, accept_rebase=False)  # 100%, mas < 10 mil t
    assert rep.revised == 1 and not rep.errors
    rep = guard(_records(1.0), {(WORLD, 2019): 1.0}, accept_rebase=True)
    assert any("sumiu" in e for e in rep.errors)


def test_freshness():
    v = load_vendored()
    assert expected_last_year(date(2026, 12, 15)) == 2024
    assert freshness(v.aggregate, date(2026, 12, 15)) == []
    assert freshness(v.aggregate, date(2027, 9, 30)) == []
    assert freshness(v.aggregate, date(2027, 10, 5))


# --- escolha da fonte -----------------------------------------------------------------------------

def _vendored_synthetic(release="2026.1.0"):
    body = build_zip()
    return FakeVendored(aggregate_zip(body), release, hashlib.sha256(body).hexdigest(), len(body)), body


def test_source_live_equal():
    vend, body = _vendored_synthetic()
    f = FakeFetcher({FAO_INDEX_URL: _index("2025.1.0", "2026.1.0"), release_url("2026.1.0"): body})
    logs: list[str] = []
    agg, rel, sha = cli.choose_source(f, vend, logs.append)
    assert (agg, rel, sha) == (vend.aggregate, "2026.1.0", vend.zip_sha256)
    assert logs[-1].startswith("fao_ao_vivo: igual")


def test_source_same_release_different_sha_uses_vendored():
    vend, _ = _vendored_synthetic()
    other = build_zip(species_extra=[{"3A_Code": "QQQ", "Yearbook_Group_En": "Algae (Aquatic plants)"}])
    f = FakeFetcher({FAO_INDEX_URL: _index("2026.1.0"), release_url("2026.1.0"): other})
    logs: list[str] = []
    assert cli.choose_source(f, vend, logs.append)[1:] == ("2026.1.0", vend.zip_sha256)
    assert logs[-1].startswith("fao_ao_vivo: diferente")


def test_source_newer_release_is_used():
    vend, body = _vendored_synthetic()
    f = FakeFetcher({FAO_INDEX_URL: _index("2026.1.0", "2027.1.0"), release_url("2027.1.0"): body})
    logs: list[str] = []
    agg, rel, sha = cli.choose_source(f, vend, logs.append)
    assert rel == "2027.1.0" and sha == hashlib.sha256(body).hexdigest()
    assert "edicao nova 2027.1.0" in logs[-1]


@pytest.mark.parametrize("bodies,why", [
    ({FAO_INDEX_URL: FisheriesFetchError(f"{FAO_INDEX_URL}: HTTP 403")}, "HTTP 403"),
    ({FAO_INDEX_URL: FisheriesFetchError("x: falha de rede (ConnectError)")}, "falha de rede"),
    ({FAO_INDEX_URL: b"<html>challenge</html>"}, "resposta fora do contrato"),
    ({FAO_INDEX_URL: _index("2027.1.0"), release_url("2027.1.0"): b"not a zip"}, "resposta fora do contrato"),
    ({FAO_INDEX_URL: _index("2027.1.0"), release_url("2027.1.0"): RuntimeError("boom")}, "RuntimeError"),
])
def test_source_failures_fall_back(bodies, why):
    vend, _ = _vendored_synthetic()
    logs: list[str] = []
    agg, rel, sha = cli.choose_source(FakeFetcher(bodies), vend, logs.append)
    assert (agg, rel, sha) == (vend.aggregate, vend.release, vend.zip_sha256)
    assert logs[-1] == f"fao_ao_vivo: indisponivel ({why}); seguindo com a copia versionada"


def test_source_index_older_than_pinned():
    vend, _ = _vendored_synthetic()
    logs: list[str] = []
    cli.choose_source(FakeFetcher({FAO_INDEX_URL: _index("2025.1.0")}), vend, logs.append)
    assert "indice sem a edicao" in logs[-1]


# --- CLI --------------------------------------------------------------------------------------------

def test_cli_dry_run_offline_without_key():
    code, out = _run(["--dry-run", "--offline"], env={})
    assert code == 0
    assert "fao_ao_vivo: desligado" in out
    assert "serie WORLD n=75 1950->2024 primeiro=16.80 Mt pico=1996:86.36 Mt ultimo=79.62 Mt" in out
    assert "top 1.CHN 11.78 Mt (14.8%)" in out
    assert "dry_run anual=434 areas=1363 top=10 estoques=6 (nada gravado)" in out
    assert "areas n=19 linhas=1363" in out
    assert "area 18 n=69 1956->2024" in out
    assert "area 61 n=75 1950->2024 ultimo=18.70 Mt" in out
    assert "trava_areas novos=1363 revisados=0 grandes=0" in out


def test_cli_live_403_falls_back_and_writes():
    store = FakeStore()
    f = FakeFetcher({FAO_INDEX_URL: FisheriesFetchError(f"{FAO_INDEX_URL}: HTTP 403")})
    code, out = _run([], env=ENV, fetcher=f, store_factory=lambda u, k: store)
    assert code == 0, out
    assert "fao_ao_vivo: indisponivel (HTTP 403)" in out
    assert "upsert_ok anual=434 areas=1363 top=10 estoques=6" in out
    assert set(store.written) == {"climate_fisheries_capture_annual", "climate_fisheries_capture_area_annual",
                                  "climate_fisheries_top_countries", "climate_fisheries_stock_status"}
    assert KEY not in out


def test_cli_dry_run_with_key_reads_but_never_writes():
    store = FakeStore()
    code, out = _run(["--dry-run", "--offline"], env=ENV, store_factory=lambda u, k: store)
    assert code == 0 and store.written == {} and "nada gravado" in out


def test_cli_blocks_large_revision_without_accept_rebase():
    v = load_vendored()
    annual = build_annual(v.aggregate, v.release, v.zip_sha256)
    existing = {(r["series_key"], r["obs_year"]): r["catch_t"] for r in annual}
    existing[(WORLD, 2022)] *= 1.05
    store = FakeStore(existing)
    code, out = _run(["--offline"], env=ENV, store_factory=lambda u, k: store)
    assert code == 1 and store.written == {} and "bloqueado" in out
    code, out = _run(["--offline", "--accept-rebase"], env=ENV, store_factory=lambda u, k: store)
    assert code == 0 and "upsert_ok" in out


def test_cli_write_without_key_is_config_error():
    code, out = _run(["--offline"], env={"SUPABASE_URL": ENV["SUPABASE_URL"]})
    assert code == 2 and "erro_config" in out


def test_cli_redacts_key_and_reports_store_failure():
    code, out = _run(["--offline"], env=ENV, store_factory=lambda u, k: FakeStore(fail=True))
    assert code == 1 and "erro_dados upsert" in out and KEY not in out


def test_cli_bad_stock_csv_writes_nothing(tmp_path):
    bad = tmp_path / "s.csv"
    bad.write_text("obs_year,x\n")
    store = FakeStore()
    code, out = _run(["--offline"], env=ENV, store_factory=lambda u, k: store, stock_csv=bad)
    assert code == 1 and store.written == {} and "erro_dados" in out


# --- store / fetch ---------------------------------------------------------------------------------

def test_store_pins_target_and_key_format():
    with pytest.raises(FisheriesStoreError):
        SupabaseFisheriesStore(url="https://evil.supabase.co", service_key=KEY)
    with pytest.raises(FisheriesStoreError):
        SupabaseFisheriesStore(url=ENV["SUPABASE_URL"], service_key="anon-key")
    s = SupabaseFisheriesStore(url=ENV["SUPABASE_URL"], service_key=KEY,
                               client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(204))))
    with pytest.raises(FisheriesStoreError, match="allowlist"):
        s.upsert("climate_hypoxia_annual", [])


def test_store_upsert_and_read_with_redaction():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=[{"series_key": "WORLD", "obs_year": 2024, "catch_t": 1.5}])
        return httpx.Response(500, text=f"boom {KEY}")

    s = SupabaseFisheriesStore(url=ENV["SUPABASE_URL"], service_key=KEY,
                               client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert s.existing_annual() == {("WORLD", 2024): 1.5}
    assert seen[0].url.params["select"] == "series_key,obs_year,catch_t"
    assert "authorization" not in seen[0].headers  # sb_secret_ vai so no apikey
    with pytest.raises(FisheriesStoreError) as exc:
        s.upsert("climate_fisheries_capture_annual", [{"a": 1}])
    assert KEY not in str(exc.value) and "[REDACTED]" in str(exc.value)
    assert seen[1].url.params["on_conflict"] == "series_key,obs_year"


def test_fetch_allowlist_and_redirect_guard():
    for bad in ("http://www.fao.org/x", "https://fao.org.evil.com/x", "https://www.fao.org:8443/x",
                "https://u@www.fao.org/x"):
        with pytest.raises(FisheriesFetchError):
            check_url(bad)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://evil.example/Capture_2026.1.0.zip"})

    f = FaoFetcher(client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(FisheriesFetchError, match="allowlist"):
        f.fetch(release_url("2026.1.0"))
    f403 = FaoFetcher(client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403))))
    with pytest.raises(FisheriesFetchError, match="HTTP 403"):
        f403.fetch(FAO_INDEX_URL)


# --- workflow ---------------------------------------------------------------------------------------

def test_workflow_contract():
    wf = WORKFLOW.read_text(encoding="utf-8")
    assert '- cron: "23 13 5 3-10 *"' in wf
    assert "permissions:\n  contents: read\n" in wf
    assert "group: sentinela-climate-fisheries-annual" in wf
    dry = wf[wf.index("      dry_run:"):wf.index("      accept_rebase:")]
    assert "default: true" in dry and "type: boolean" in dry
    rebase = wf[wf.index("      accept_rebase:"):wf.index("permissions:")]
    assert "default: false" in rebase
    # Agendado nunca usa accept_rebase nem dry_run: os inputs so valem em workflow_dispatch.
    assert 'if [ "$' + '{EVENT_NAME:-}" = "workflow_dispatch" ]; then' in wf
    assert set(re.findall(r"secrets\.(\w+)", wf)) == {"SENTINELA_SUPABASE_SERVICE_KEY"}
    assert "python -m sentinela.cli.climate_fisheries_annual" in wf
    for forbidden in ("pull_request_target", "write-all", "contents: write", "VITE_"):
        assert forbidden not in wf


# --- por area (060) ---------------------------------------------------------------------------------

def test_area_rows_sum_to_world_and_absent_before_first_year():
    v = load_vendored()
    annual = build_annual(v.aggregate, v.release, v.zip_sha256)
    area = build_area(v.aggregate, annual, v.release, v.zip_sha256)
    assert len(area) == 1363 and len({r["fao_area"] for r in area}) == 19
    first = {}
    for r in area:
        first.setdefault(r["fao_area"], r["obs_year"])
    assert (first["18"], first["48"], first["58"], first["88"]) == (1956, 1966, 1970, 1970)
    assert not any(r["fao_area"] == "48" and r["obs_year"] < 1966 for r in area)  # ausente, nunca zero
    v2024 = {r["fao_area"]: r["catch_t"] for r in area if r["obs_year"] == 2024}
    assert round(v2024["61"] / 1e6, 3) == 18.696 and round(v2024["71"] / 1e6, 3) == 14.067
    assert all(r["source_license"] == "CC-BY-4.0" and r["source_url"] == release_url("2026.1.0") for r in area)


def test_area_sum_mismatch_or_unknown_area_fails():
    v = load_vendored()
    annual = build_annual(v.aggregate, v.release, v.zip_sha256)
    bad = [dict(r) for r in annual]
    for r in bad:
        if r["series_key"] == WORLD and r["obs_year"] == 2000:
            r["catch_t"] += 5.0
    with pytest.raises(FisheriesContractError, match="areas x WORLD 2000"):
        build_area(v.aggregate, bad, v.release, v.zip_sha256)
    weird = Aggregate(v.aggregate.areas + (AreaRow(2000, "98", 1.0, 0.0, 0.0),), v.aggregate.countries)
    with pytest.raises(FisheriesContractError, match="fora das 19"):
        build_area(weird, annual, v.release, v.zip_sha256)


def test_guard_by_area_key():
    recs = [{"fao_area": "61", "obs_year": 2020, "catch_t": 1_030_000.0}]
    rep = guard(recs, {("61", 2020): 1_000_000.0}, accept_rebase=False, key=AREA_KEY)
    assert rep.large == 1 and rep.errors
    assert not guard(recs, {("61", 2020): 1_000_000.0}, accept_rebase=True, key=AREA_KEY).errors
    rep = guard(recs, {("61", 2019): 1.0}, accept_rebase=True, key=AREA_KEY)
    assert any("sumiu" in e for e in rep.errors)


def test_cli_blocks_large_area_revision_without_accept_rebase():
    v = load_vendored()
    annual = build_annual(v.aggregate, v.release, v.zip_sha256)
    area = build_area(v.aggregate, annual, v.release, v.zip_sha256)
    existing_area = {(r["fao_area"], r["obs_year"]): r["catch_t"] for r in area}
    existing_area[("61", 2022)] *= 1.05
    store = FakeStore({(r["series_key"], r["obs_year"]): r["catch_t"] for r in annual},
                      existing_area=existing_area)
    code, out = _run(["--offline"], env=ENV, store_factory=lambda u, k: store)
    assert code == 1 and store.written == {} and "bloqueado areas:" in out
    assert "trava_areas novos=0 revisados=1 grandes=1" in out
    code, out = _run(["--offline", "--accept-rebase"], env=ENV, store_factory=lambda u, k: store)
    assert code == 0 and "upsert_ok anual=434 areas=1363" in out


def test_store_existing_area_reads_explicit_columns():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[{"fao_area": "61", "obs_year": 2024, "catch_t": 2.5}])

    s = SupabaseFisheriesStore(url=ENV["SUPABASE_URL"], service_key=KEY,
                               client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert s.existing_area() == {("61", 2024): 2.5}
    assert seen[0].url.path == "/rest/v1/climate_fisheries_capture_area_annual"
    assert seen[0].url.params["select"] == "fao_area,obs_year,catch_t"
