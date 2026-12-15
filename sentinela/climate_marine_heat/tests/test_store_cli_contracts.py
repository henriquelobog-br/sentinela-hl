"""Contratos: CLI diaria e de backfill, store (PostgREST), fetch (allowlist), migration 053, SQL de verificacao, workflows."""

from __future__ import annotations

import io
import re
from datetime import date
from pathlib import Path

import httpx
import pytest
import yaml

from sentinela.cli import climate_marine_heat_backfill as backfill
from sentinela.cli import climate_marine_heat_daily as daily
from sentinela.climate_marine_heat import pipeline
from sentinela.climate_marine_heat.fetch import (
    MarineHeatFetcher,
    MarineHeatFetchError,
    check_url,
)
from sentinela.climate_marine_heat.sources import (
    BOXES,
    REEF_MASK_URL,
    crw_daily_url,
    oisst_url,
)
from sentinela.climate_marine_heat.store import (
    CONFLICTS,
    MarineHeatStoreError,
    SupabaseMarineHeatStore,
)
from sentinela.climate_marine_heat.tests.conftest_helpers import (
    FakeStore,
    box_means,
    crw_grid_nc,
    gz,
    oisst_table,
    reef_mask_nc,
    vs_table,
)

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "supabase/migrations/053_climate_marine_heat.sql"
KEY = "sb_secret_TESTE_NAO_REAL_0123456789"
ENV = {"SUPABASE_URL": "https://bugnxcgvnnxxfwnzskbm.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": KEY}
TODAY = date(2026, 12, 14)
MASK = reef_mask_nc()


@pytest.fixture(autouse=True)
def _mask_sha(monkeypatch):
    import hashlib

    monkeypatch.setattr(pipeline, "REEF_MASK_SHA256", hashlib.sha256(MASK).hexdigest())


def _global_table(days: list[date]) -> dict[str, bytes]:
    table = {REEF_MASK_URL: MASK}
    for d in days:
        table[crw_daily_url("baa5", d)] = crw_grid_nc(d, "bleaching_alert_area")
    return table


def run(argv, *, table=None, store=None, env=ENV, today=TODAY):
    from sentinela.climate_marine_heat.tests.conftest_helpers import FixtureFetcher

    out = io.StringIO()
    fetcher = FixtureFetcher(table or {})
    code = daily.main(argv, env=env, fetcher=fetcher, store_factory=(lambda u, k: store) if store else None,
                      today=today, out=out)
    return code, out.getvalue(), fetcher


def test_cli_vs_dry_run_without_db_writes_nothing():
    code, log, _ = run(["--dry-run", "--parts", "vs"], table=vs_table(), env={})
    assert code == 0
    assert "climate_marine_heat_stations=7" in log and "(nada gravado)" in log
    assert KEY not in log


def test_cli_vs_real_run_incremental_and_key_never_printed():
    store = FakeStore(vs_last={"abrolhos": date(2026, 12, 1)})
    code, log, _ = run(["--parts", "vs"], table=vs_table(), store=store)
    assert code == 0 and KEY not in log and "upsert_ok" in log
    tables = [t for t, _ in store.upserts]
    assert tables == ["climate_marine_heat_stations", "climate_marine_heat_vs_daily", "climate_marine_heat_vs_annual"]
    abrolhos = [r for r in store.rows["climate_marine_heat_vs_daily"] if r["station_key"] == "abrolhos"]
    assert abrolhos[0]["obs_date"] == "2026-11-18"


def test_cli_partial_station_failure_writes_others_and_exits_1():
    table = vs_table()
    table.pop(next(u for u in table if "buzios" in u))
    store = FakeStore()
    code, log, _ = run(["--parts", "vs"], table=table, store=store)
    assert code == 1 and "erro_dados estacao buzios" in log
    assert len(store.rows["climate_marine_heat_stations"]) == 6


def _existing_until(last: date):
    s = box_means()
    return {b: {d: {"sst_c": round(v, 4), "clim_c": 0, "p90_c": 0, "in_event": False, "category": 0,
                    "source_url": oisst_url(d.year), "source_sha256": "a" * 64}
                for d, v in s[b].items() if d <= last} for b in BOXES}


def test_cli_mhw_daily_only_fetches_current_year_and_removes_absorbed_events():
    store = FakeStore(mhw=_existing_until(date(2024, 6, 30)), events={b: {"1900-01-01"} for b in BOXES})
    code, log, fetcher = run(["--parts", "mhw"], table=oisst_table(2024), store=store, today=date(2024, 12, 31))
    assert code == 0, log
    assert fetcher.calls == [oisst_url(2024)]
    assert ("abrolhos", ["1900-01-01"]) in store.deleted
    assert "eventos=" in log and store.rows["climate_marine_heat_mhw_events"]


def test_cli_global_incremental_days_and_annual():
    days = [date(2026, 12, 12), date(2026, 12, 13)]
    prior = [{"obs_date": "2026-12-11", "n_valid": 10, **{f"n_level{k}": (10 if k == 3 else 0) for k in range(8)}}]
    store = FakeStore(global_rows=prior)
    code, log, _ = run(["--parts", "global"], table=_global_table(days), store=store)
    assert code == 0, log
    assert [r["obs_date"] for r in store.rows["climate_marine_heat_global_daily"]] == ["2026-12-12", "2026-12-13"]
    annual = store.rows["climate_marine_heat_global_annual"][0]
    assert annual["year"] == 2026 and annual["n_days"] == 3 and annual["max_pct_alert"] == 100.0


def test_cli_global_mask_changed_stops_only_that_part(monkeypatch):
    monkeypatch.setattr(pipeline, "REEF_MASK_SHA256", "0" * 64)
    store = FakeStore()
    table = _global_table([date(2026, 12, 13)]) | vs_table()
    code, log, _ = run(["--parts", "global,vs"], table=table, store=store)
    assert code == 1 and "mascara de recifes do CRW mudou" in log
    assert "climate_marine_heat_global_daily" not in store.rows and store.rows["climate_marine_heat_stations"]


def test_cli_map_and_store_error_redacted():
    d = date(2026, 12, 13)
    table = {crw_daily_url("dhw", d): crw_grid_nc(d, "degree_heating_week", fill_window=2.0)}
    store = FakeStore(fail_on="climate_marine_heat_map")
    code, log, _ = run(["--parts", "map"], table=table, store=store)
    assert code == 1 and "HTTP 500" in log and KEY not in log


def test_cli_config_errors():
    assert run(["--parts", "vs"], env={"SUPABASE_URL": "https://evil.example", "SUPABASE_SERVICE_ROLE_KEY": KEY})[0] == 2
    assert run(["--dry-run", "--global-max-days", "0"])[0] == 2
    with pytest.raises(SystemExit):
        run(["--parts", "tudo"])


def test_backfill_resumable_flush_and_limits():
    days = [date(1985, 3, 25), date(1985, 3, 26), date(1985, 3, 27), date(1985, 3, 28)]
    from sentinela.climate_marine_heat.tests.conftest_helpers import FixtureFetcher

    prior = [{"obs_date": "1985-03-26", "n_valid": 10, **{f"n_level{k}": (10 if k == 0 else 0) for k in range(8)}}]
    store = FakeStore(global_rows=prior)
    out = io.StringIO()
    fetcher = FixtureFetcher(_global_table(days))
    code = backfill.main(["--year-start", "1985", "--year-end", "1985", "--flush-every", "2"], env=ENV, fetcher=fetcher,
                         store_factory=lambda u, k: store, today=date(1985, 3, 30), out=out)
    log = out.getvalue()
    assert code == 0, log
    assert crw_daily_url("baa5", date(1985, 3, 26)) not in fetcher.calls  # ja gravado: nao baixa de novo
    assert [n for t, n in store.upserts if t == "climate_marine_heat_global_daily"] == [2, 1]
    assert "1985-03-29" in log  # sem arquivo publicado: listado como aviso
    out2 = io.StringIO()
    code = backfill.main(["--year-start", "1985", "--year-end", "1985", "--dry-run", "--max-days", "1"], env={},
                         fetcher=FixtureFetcher(_global_table(days)), today=date(1985, 3, 30), out=out2)
    assert code == 0 and "parada" in out2.getvalue() and "dry_run" in out2.getvalue()
    ticks = iter(range(0, 10_000, 1000))
    out3 = io.StringIO()
    code = backfill.main(["--year-start", "1985", "--year-end", "1985", "--dry-run", "--deadline-minutes", "20"], env={},
                         fetcher=FixtureFetcher(_global_table(days)), today=date(1985, 3, 30), out=out3,
                         clock=lambda: next(ticks))
    assert code == 0 and "parada" in out3.getvalue()
    assert backfill.main(["--year-start", "1984", "--year-end", "1985", "--dry-run"], env={}, out=io.StringIO()) == 2


class _Transport:
    def __init__(self, handler):
        self.requests: list[httpx.Request] = []
        self.handler = handler

    def __call__(self, request):
        self.requests.append(request)
        return self.handler(request)


def _store(handler):
    t = _Transport(handler)
    client = httpx.Client(transport=httpx.MockTransport(t))
    return SupabaseMarineHeatStore(url=ENV["SUPABASE_URL"], service_key=KEY, client=client), t


def test_store_chunking_conflicts_and_redaction():
    s, t = _store(lambda r: httpx.Response(201))
    assert s.upsert("climate_marine_heat_vs_daily", [{"a": i} for i in range(1201)]) == 1201
    assert len(t.requests) == 3
    assert t.requests[0].url.params["on_conflict"] == "station_key,obs_date"
    assert "authorization" not in t.requests[0].headers  # chave sb_secret_ so vai no apikey
    with pytest.raises(MarineHeatStoreError):
        s.upsert("researcher_signals", [{}])
    bad, _ = _store(lambda r: httpx.Response(500, text="falhou " + KEY))
    with pytest.raises(MarineHeatStoreError) as exc:
        bad.upsert("climate_marine_heat_map", [{}])
    assert KEY not in str(exc.value) and "[REDACTED]" in str(exc.value)
    assert set(CONFLICTS) == {
        "climate_marine_heat_stations", "climate_marine_heat_vs_daily", "climate_marine_heat_vs_annual",
        "climate_marine_heat_mhw_daily", "climate_marine_heat_mhw_events", "climate_marine_heat_global_daily",
        "climate_marine_heat_global_annual", "climate_marine_heat_map",
    }


def test_store_reads_and_delete_filter():
    s, t = _store(lambda r: httpx.Response(200, json=[{"obs_date": "2026-12-12"}]) if r.method == "GET" else httpx.Response(204))
    assert s.vs_last_date("abrolhos") == date(2026, 12, 12)
    assert t.requests[-1].url.params["limit"] == "1"
    assert s.global_last_date() == date(2026, 12, 12)
    assert s.delete_events("abrolhos", ["2024-03-03"]) == 1
    assert t.requests[-1].url.params["start_date"] == "in.(2024-03-03)"
    with pytest.raises(ValueError):
        s.delete_events("abrolhos", ["1;drop"])


def test_store_rejects_wrong_target_or_key():
    with pytest.raises(MarineHeatStoreError):
        SupabaseMarineHeatStore(url="https://outro.supabase.co", service_key=KEY)
    with pytest.raises(MarineHeatStoreError):
        SupabaseMarineHeatStore(url=ENV["SUPABASE_URL"], service_key="anon-key")


def test_fetch_allowlist_and_redirects():
    for url in ("http://coralreefwatch.noaa.gov/x", "https://evil.example/x", "https://psl.noaa.gov:8443/x",
                "https://user@psl.noaa.gov/x"):
        with pytest.raises(MarineHeatFetchError):
            check_url(url)

    def handler(r):
        if r.url.path == "/a":
            return httpx.Response(302, headers={"location": "https://evil.example/b"})
        return httpx.Response(200, content=b"x" * 10)

    f = MarineHeatFetcher(client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(MarineHeatFetchError):
        f.fetch("https://psl.noaa.gov/a")
    assert f.fetch("https://psl.noaa.gov/ok").sha256


def _sql(path: Path) -> str:
    return "\n".join(ln for ln in path.read_text().splitlines() if not ln.strip().startswith("--"))


def test_migration_053_security_contract():
    numbers = sorted(int(p.name[:3]) for p in (ROOT / "supabase/migrations").glob("[0-9][0-9][0-9]_*.sql"))
    # 054+ sao migracoes posteriores de correcao de grants; a 053 so precisa existir logo apos a 052.
    assert 53 in numbers and numbers.index(53) == numbers.index(52) + 1
    sql = _sql(MIGRATION).lower()
    tables = re.findall(r"create table if not exists public\.(\w+)", sql)
    assert len(tables) == 8 and set(tables) == set(CONFLICTS)
    for t in tables:
        assert f"alter table public.{t} enable row level security;" in sql
        assert f"revoke all on public.{t} from public, anon, authenticated;" in sql
    assert "revoke all on function public.climate_marine_heat_on_update() from public, anon, authenticated;" in sql
    grants = re.findall(r"grant ([a-z, ]+) on public\.(\w+) to (\w+);", sql)
    assert len(grants) == 8 and {g[2] for g in grants} == {"service_role"}
    assert sum(len(g[0].split(",")) for g in grants) == 25
    assert [g[1] for g in grants if "delete" in g[0]] == ["climate_marine_heat_mhw_events"]
    for forbidden in ("create policy", "create view", "security definer", "anon to", "authenticated to", "grant all"):
        assert forbidden not in sql
    assert "security invoker" in sql and "set search_path = ''" in sql


def test_migration_columns_match_records():
    sql = _sql(MIGRATION)
    cols: dict[str, set[str]] = {}
    for name, body in re.findall(r"create table if not exists public\.(\w+) \((.*?)\n\);", sql, flags=re.DOTALL):
        lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
        end = next(i for i, ln in enumerate(lines) if ln.startswith("constraint"))
        cols[name] = {ln.split()[0] for ln in lines[:end]}
    from sentinela.climate_marine_heat.sources import STATIONS, vs_url
    from sentinela.climate_marine_heat.tests.conftest_helpers import fetched, vs_text

    built, _ = pipeline.build_vs(fetched(vs_url(STATIONS["abrolhos"]), vs_text("abrolhos").encode()), "abrolhos", None, TODAY)
    auto = {"ingested_at", "updated_at"}
    assert set(built.stations[0]) == cols["climate_marine_heat_stations"] - auto
    assert set(built.daily[0]) == cols["climate_marine_heat_vs_daily"] - auto
    assert set(built.annual[0]) == cols["climate_marine_heat_vs_annual"] - auto
    pts = {b: {d: (v, oisst_url(d.year), "a" * 64) for d, v in m.items()} for b, m in box_means().items()}
    m = pipeline.build_mhw(pts, {}, {})
    assert set(m.daily[0]) == cols["climate_marine_heat_mhw_daily"] - auto
    assert set(m.events[0]) == cols["climate_marine_heat_mhw_events"] - auto
    row = {"obs_date": "2024-01-01", "n_reef": 1, "n_valid": 1, **{f"n_level{k}": 0 for k in range(8)},
           "source_url": "u", "source_sha256": "s", "mask_sha256": "m"}
    assert set(row) == cols["climate_marine_heat_global_daily"] - auto
    row["n_level0"] = 1
    assert set(pipeline.global_annual([row])[0]) == cols["climate_marine_heat_global_annual"] - auto
    from sentinela.climate_marine_heat.parse import MapCell

    f = fetched("https://x", b"x")
    assert set(pipeline.map_rows([MapCell(-1, -40, 1, 2, 25)], TODAY, f)[0]) == cols["climate_marine_heat_map"] - auto


def test_verification_sql_is_one_short_read_only_query():
    for name in ("053_verificacao.sql", "053_contagens.sql"):
        sql = _sql(ROOT / "docs/clima-ondas-calor" / name).strip()
        assert sql.count(";") == 1 and sql.endswith(";")
        assert "union all" in sql.lower()
        assert len(sql.splitlines()) <= 30
        for word in ("insert", "update", "delete", "drop", "alter", "create", "grant", "revoke", "truncate"):
            assert not re.search(rf"\b{word}\b", sql.lower()), word


def _wf(name: str) -> dict:
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text())


def test_workflows_contract():
    d = _wf("climate-marine-heat-daily.yml")
    on = d[True] if True in d else d["on"]
    assert on["schedule"] == [{"cron": "23 12 * * *"}]
    assert on["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True
    assert d["permissions"] == {"contents": "read"}
    text = (ROOT / ".github/workflows/climate-marine-heat-daily.yml").read_text()
    assert "secrets.SENTINELA_SUPABASE_SERVICE_KEY" in text and "VITE_" not in text
    assert "sentinela.cli.climate_marine_heat_daily" in text and "--source crw-coral" in text
    b = _wf("climate-marine-heat-backfill.yml")
    on_b = b[True] if True in b else b["on"]
    assert set(on_b) == {"workflow_dispatch"}
    assert on_b["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True
    assert b["jobs"]["marine-heat-backfill"]["timeout-minutes"] <= 360
    btext = (ROOT / ".github/workflows/climate-marine-heat-backfill.yml").read_text()
    assert "--deadline-minutes 330" in btext and "VITE_" not in btext
    assert gz  # fixture helper importado (uso no modulo de parse)


def _flaky_fetcher(failures: list[Exception]):
    calls: list[str] = []
    waits: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if failures:
            raise failures.pop(0)
        return httpx.Response(200, content=b"ok")

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    return MarineHeatFetcher(client=client, sleep=waits.append), calls, waits


def test_fetch_retries_remote_protocol_error_then_succeeds():
    url = crw_daily_url("dhw", date(2026, 12, 13))
    fetcher, calls, waits = _flaky_fetcher(
        [httpx.RemoteProtocolError("server disconnected"), httpx.ConnectError("reset")]
    )
    assert fetcher.fetch(url).body == b"ok"
    assert len(calls) == 3 and waits == [5.0, 15.0]


def test_fetch_gives_up_after_three_transport_failures():
    url = crw_daily_url("dhw", date(2026, 12, 13))
    fetcher, calls, waits = _flaky_fetcher([httpx.RemoteProtocolError("x") for _ in range(3)])
    with pytest.raises(MarineHeatFetchError, match="RemoteProtocolError"):
        fetcher.fetch(url)
    assert len(calls) == 3 and waits == [5.0, 15.0]


def test_fetch_does_not_retry_http_errors():
    url = crw_daily_url("dhw", date(2026, 12, 13))
    hits: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(1)
        return httpx.Response(503)

    fetcher = MarineHeatFetcher(client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda s: None)
    with pytest.raises(MarineHeatFetchError, match="HTTP 503"):
        fetcher.fetch(url)
    assert len(hits) == 1
