from __future__ import annotations

import io
import json
import re
from datetime import date
from pathlib import Path

import httpx
import pytest
import yaml

from sentinela.cli import climate_sea_level_monthly as cli
from sentinela.cli.run_operational import EXPECTED_SUPABASE_URL as RUNNER_URL
from sentinela.climate_sea_level.fetch import (
    MAX_BYTES_DEFAULT,
    SeaLevelFetcher,
    SeaLevelFetchError,
    check_url,
)
from sentinela.climate_sea_level.pipeline import key_of
from sentinela.climate_sea_level.regional import STATIC_ROWS
from sentinela.climate_sea_level.sources import (
    CU_DATA_PAGE,
    CU_MAP_PAGE,
    GNSS_CANDIDATES,
    NGL_MIDAS_URL,
    PSMSL_ZIP_URL,
    cu_map_url,
    cu_series_url,
    tenv3_url,
    uhslc_fd_url,
)
from sentinela.climate_sea_level.store import (
    CHUNK,
    EXPECTED_SUPABASE_URL,
    REGIONAL_TABLE,
    SERIES_TABLE,
    VLM_TABLE,
    SeaLevelStoreError,
    SupabaseSeaLevelStore,
)

from .conftest_helpers import FIX, RELEASE, FixtureFetcher

KEY = "sb_secret_SYNTHETIC_KEY_0000"
ENV = {"SUPABASE_URL": EXPECTED_SUPABASE_URL, "SUPABASE_SERVICE_ROLE_KEY": KEY}
TODAY = date(2026, 12, 14)
MIGRATION = Path("supabase/migrations/052_climate_sea_level.sql")
VERIFY = Path("docs/clima-nivel-mar/052_verificacao.sql")
WORKFLOW = Path(".github/workflows/climate-sea-level-monthly.yml")
GH = "$" + "{{"
CU_URL = cu_series_url(RELEASE)
TABLES = ("climate_sea_level_series", "climate_sea_level_vlm", "climate_sea_level_regional", "climate_sea_level_revisions")


class FakeStore:
    def __init__(self, existing=None):
        self.rows = {}
        self.tables = {VLM_TABLE: {}, REGIONAL_TABLE: {}}
        self.upserts = []
        self._existing = existing

    def existing(self):
        if self._existing is not None:
            return dict(self._existing)
        return {k: r["value_mm"] for k, r in self.rows.items()}

    def upsert(self, table, records):
        self.upserts.append(table)
        for r in records:
            if table == SERIES_TABLE:
                self.rows[key_of(r)] = r
            elif table == VLM_TABLE:
                self.tables[table][(r["gnss_site"], r["solution"])] = r
            else:
                self.tables[table][(r["product"], r["region_key"])] = r
        return len(records)


def run(argv, store=None, fetcher=None, env=None, today=TODAY):
    out = io.StringIO()
    code = cli.main(
        argv,
        env=ENV if env is None else env,
        fetcher=fetcher or FixtureFetcher(),
        store_factory=(lambda u, k: store) if store is not None else None,
        today=today,
        out=out,
    )
    return code, out.getvalue()


# ---------- CLI ----------

def test_dry_run_without_key_writes_nothing():
    code, log = run(["--dry-run"], env={})
    assert code == 0
    assert "dry_run registros series=3128 vlm=7 regional=12 (nada gravado)" in log and "upsert_ok" not in log


def test_dry_run_with_key_only_reads():
    store = FakeStore()
    code, log = run(["--dry-run"], store=store)
    assert code == 0 and store.upserts == [] and "nada gravado" in log


def test_log_reports_series_and_key_numbers():
    _, log = run(["--dry-run"], env={})
    for line in (
        "serie CU_GMSL/global/cu_gmsl/tenday n=1203 1992-12-17->2026-06-27 primeiro=-16.737 ultimo=98.849 mm",
        "serie PSMSL_RLR/salvador/psmsl_rlr_578/month n=233 1949-01-01->1968-12-01",
        "serie PSMSL_RLR/canavieiras/psmsl_rlr_699/month n=144",
        "serie PSMSL_RLR/cananeia/psmsl_rlr_726/month n=615",
        "serie PSMSL_RLR/ilha_fiscal/psmsl_rlr_1032/month n=674",
        "serie UHSLC_FD/salvador/uhslc_fd_d708/month n=259 2004-10-01->2026-10-01",
        "tendencia 3.36 +/- 0.11 mm/ano",
        "vlm estacoes=7 aprovadas=3 aplicadas=2",
        "regional linhas=12 (CU recalculadas=5)",
        "correcao do terreno com SSA1",
        "correcao do terreno com ONRJ",
        "Cananeia (SP): sem correcao do terreno",
        "aviso degrau UHSLC FD d708 Salvador (BA): -116 mm entre 2023-06-21 e 2023-07-01",
    ):
        assert line in log, line
    assert "aviso frescor" not in log and "aviso CU" not in log


def test_real_run_writes_everything_and_is_idempotent():
    store = FakeStore()
    code, log = run([], store=store)
    assert code == 0 and "upsert_ok series=3128 vlm=7 regional=12" in log
    assert len(store.tables[VLM_TABLE]) == 7 and len(store.tables[REGIONAL_TABLE]) == 12
    snapshot = json.dumps({"|".join(k): v["value_mm"] for k, v in store.rows.items()}, sort_keys=True)
    code2, log2 = run([], store=store)
    assert code2 == 0 and "travas ok novas=0 revisadas_recentes=0 bloqueadas=0" in log2
    assert json.dumps({"|".join(k): v["value_mm"] for k, v in store.rows.items()}, sort_keys=True) == snapshot


def test_freshness_alert_after_200_days():
    code, log = run(["--dry-run"], env={}, today=date(2027, 1, 14))
    assert code == 0 and "aviso frescor: ultima amostra do CU em 2026-06-27 (201 dias > 200)" in log


def test_key_never_printed():
    _, log = run([], store=FakeStore())
    assert KEY not in log


def test_missing_key_in_real_mode_is_config_error():
    code, log = run([], env={"SUPABASE_URL": EXPECTED_SUPABASE_URL})
    assert code == cli.EXIT_CONFIG and "erro_config" in log


def test_cu_down_writes_nothing():
    store = FakeStore()
    code, log = run([], store=store, fetcher=FixtureFetcher(fail={CU_URL}))
    assert code == cli.EXIT_DATA and store.upserts == [] and "o CU (nivel medio global) e obrigatorio" in log


def test_cu_contract_error_writes_nothing():
    store = FakeStore()
    code, log = run([], store=store, fetcher=FixtureFetcher(override={CU_URL: "# Date x\n"}))
    assert code == cli.EXIT_DATA and store.upserts == [] and "cabecalho inesperado" in log


def test_cu_release_page_down_falls_back_to_known_release_with_warning():
    code, log = run(["--dry-run"], env={}, fetcher=FixtureFetcher(fail={CU_DATA_PAGE}))
    assert code == 0 and "aviso CU: resolucao da release falhou" in log and "usando 2026_rel2" in log
    assert "dry_run registros series=3128" in log


def test_new_cu_release_is_picked_from_data_page():
    page = (FIX / "cu_data.html").read_text(encoding="utf-8").replace('href="/data/2026rel2"', 'href="/data/2027rel1"')
    fetcher = FixtureFetcher(override={CU_DATA_PAGE: page}, fail={"https://sealevel.colorado.edu/data/2027rel1"})
    code, log = run(["--dry-run"], env={}, fetcher=fetcher)
    assert "aviso CU: resolucao da release falhou" in log and code == 0
    assert "https://sealevel.colorado.edu/data/2027rel1" in fetcher.calls


@pytest.mark.parametrize("url", [PSMSL_ZIP_URL, uhslc_fd_url(708), NGL_MIDAS_URL, tenv3_url("SSA1"), cu_map_url(RELEASE)])
def test_secondary_source_down_writes_rest_but_fails_visibly(url):
    store = FakeStore()
    code, log = run([], store=store, fetcher=FixtureFetcher(fail={url}))
    assert code == cli.EXIT_DATA and SERIES_TABLE in store.upserts and "erro_dados" in log
    assert any(k[0] == "CU_GMSL" for k in store.rows)


def test_map_down_keeps_static_regional_rows():
    store = FakeStore()
    run([], store=store, fetcher=FixtureFetcher(fail={cu_map_url(RELEASE)}))
    assert len(store.tables[REGIONAL_TABLE]) == len(STATIC_ROWS)


def test_map_not_listed_for_release_is_error():
    page = (FIX / "cu_tslc.html").read_text(encoding="utf-8").replace("2026_rel2.nc", "2026_rel1.nc")
    code, log = run(["--dry-run"], env={}, fetcher=FixtureFetcher(override={CU_MAP_PAGE: page}))
    assert code == cli.EXIT_DATA and "nao listado" in log


def test_old_cu_change_blocks_and_writes_nothing():
    store = FakeStore()
    run([], store=store)
    ex = {k: r["value_mm"] for k, r in store.rows.items()}
    k = next(k for k in ex if k[0] == "CU_GMSL" and k[4].startswith("2000-01"))
    ex[k] += 6.0
    blocked = FakeStore(existing=ex)
    code, log = run([], store=blocked)
    assert code == cli.EXIT_DATA and blocked.upserts == [] and "nao_gravado: trava acionada no CU" in log
    code2, _ = run(["--accept-rebase"], store=blocked)
    assert code2 == 0 and SERIES_TABLE in blocked.upserts


def test_gauge_block_skips_only_that_series():
    store = FakeStore()
    run([], store=store)
    ex = {k: r["value_mm"] for k, r in store.rows.items()}
    k = next(k for k in ex if k[1] == "cananeia" and k[4] == "1980-01-01")
    ex[k] += 50.0
    partial = FakeStore(existing=ex)
    code, log = run([], store=partial)
    assert code == cli.EXIT_DATA and "bloqueadas=1" in log
    assert not any(k[1] == "cananeia" for k in partial.rows) and any(k[1] == "salvador" for k in partial.rows)


# ---------- fetch ----------

def test_fetch_allowlist():
    for ok in (CU_URL, PSMSL_ZIP_URL, uhslc_fd_url(708), NGL_MIDAS_URL, tenv3_url("SSA1"), cu_map_url(RELEASE)):
        check_url(ok)
    for bad in ("http://sealevel.colorado.edu/x", "https://evil.example/x", "https://psmsl.org:8443/x",
                "https://user@geodesy.unr.edu/x", "https://archive.podaac.earthdata.nasa.gov/x"):
        with pytest.raises(SeaLevelFetchError):
            check_url(bad)


def _fetcher(handler):
    return SeaLevelFetcher(client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_fetch_ok_hash_and_last_modified():
    f = _fetcher(lambda req: httpx.Response(200, content=b"abc", headers={"last-modified": "x"})).fetch(CU_URL)
    assert f.ascii() == "abc" and len(f.sha256) == 64 and f.last_modified == "x"


def test_fetch_follows_one_redirect_inside_allowlist_only():
    def handler(req):
        if req.url.path == "/old":
            return httpx.Response(301, headers={"location": "/data"})
        return httpx.Response(200, content=b"ok")

    assert _fetcher(handler).fetch("https://sealevel.colorado.edu/old").body == b"ok"
    evil = _fetcher(lambda req: httpx.Response(302, headers={"location": "https://evil.example/x"}))
    with pytest.raises(SeaLevelFetchError, match="allowlist"):
        evil.fetch(CU_URL)
    loop = _fetcher(lambda req: httpx.Response(301, headers={"location": CU_URL}))
    with pytest.raises(SeaLevelFetchError, match="HTTP 301"):
        loop.fetch(CU_URL)


def test_fetch_http_error_size_cap_and_binary():
    with pytest.raises(SeaLevelFetchError, match="HTTP 404"):
        _fetcher(lambda req: httpx.Response(404)).fetch(CU_URL)
    with pytest.raises(SeaLevelFetchError, match="maior"):
        _fetcher(lambda req: httpx.Response(200, content=b"a" * (MAX_BYTES_DEFAULT + 1))).fetch(CU_URL)
    with pytest.raises(SeaLevelFetchError, match="ASCII"):
        _fetcher(lambda req: httpx.Response(200, content="\u00e9".encode())).fetch(CU_URL).ascii()


def test_fetch_retries_once_on_network_error():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, content=b"ok")

    assert _fetcher(handler).fetch(CU_URL).body == b"ok" and len(calls) == 2


# ---------- store ----------

def test_store_url_matches_operational_runner():
    assert EXPECTED_SUPABASE_URL == RUNNER_URL


def test_store_rejects_wrong_target_key_or_table():
    with pytest.raises(SeaLevelStoreError):
        SupabaseSeaLevelStore(url="https://other.supabase.co", service_key=KEY)
    with pytest.raises(SeaLevelStoreError):
        SupabaseSeaLevelStore(url=EXPECTED_SUPABASE_URL, service_key="anon-key")
    store = SupabaseSeaLevelStore(url=EXPECTED_SUPABASE_URL, service_key=KEY,
                                  client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(201))))
    with pytest.raises(SeaLevelStoreError, match="fora do contrato"):
        store.upsert("climate_sea_level_revisions", [{"a": 1}])


def test_store_upsert_chunks_headers_and_conflicts():
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(201)

    store = SupabaseSeaLevelStore(url=EXPECTED_SUPABASE_URL, service_key=KEY, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert store.upsert(SERIES_TABLE, [{"i": i} for i in range(CHUNK + 1)]) == CHUNK + 1 and len(seen) == 2
    req = seen[0]
    assert req.url.path == "/rest/v1/climate_sea_level_series"
    assert req.url.params["on_conflict"] == "source_key,station_key,segment,period_type,period_start"
    assert "merge-duplicates" in req.headers["prefer"] and "authorization" not in req.headers
    store.upsert(VLM_TABLE, [{"a": 1}])
    store.upsert(REGIONAL_TABLE, [{"a": 1}])
    assert seen[-2].url.params["on_conflict"] == "gnss_site,solution"
    assert seen[-1].url.params["on_conflict"] == "product,region_key"


def test_store_error_redacts_key():
    store = SupabaseSeaLevelStore(
        url=EXPECTED_SUPABASE_URL,
        service_key=KEY,
        client=httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(401, text="bad " + KEY))),
    )
    with pytest.raises(SeaLevelStoreError) as exc:
        store.upsert(SERIES_TABLE, [{"a": 1}])
    assert KEY not in str(exc.value) and "[REDACTED]" in str(exc.value)


def test_store_existing_paginates_and_normalizes_dates():
    pages = []

    def handler(req):
        offset = int(req.url.params["offset"])
        pages.append(offset)
        assert req.url.params["select"] == "source_key,station_key,segment,period_type,period_start,value_mm"
        n = 1000 if offset == 0 else 2
        return httpx.Response(200, json=[
            {"source_key": "CU_GMSL", "station_key": "global", "segment": "cu_gmsl", "period_type": "tenday",
             "period_start": f"{1000 + offset + i}-01-01T00:00:00", "value_mm": 1.5}
            for i in range(n)
        ])

    store = SupabaseSeaLevelStore(url=EXPECTED_SUPABASE_URL, service_key=KEY, client=httpx.Client(transport=httpx.MockTransport(handler)))
    got = store.existing()
    assert len(got) == 1002 and pages == [0, 1000]
    assert ("CU_GMSL", "global", "cu_gmsl", "tenday", "1000-01-01") in got


# ---------- migracao 052 ----------

def sql() -> str:
    return " ".join(MIGRATION.read_text(encoding="utf-8").lower().split())


def _table_columns(table: str) -> set[str]:
    raw = MIGRATION.read_text(encoding="utf-8")
    body = raw.split(f"create table if not exists public.{table} (")[1].split("\n);")[0]
    return set(re.findall(r"^\s{4}([a-z0-9_]+)\s+(?:text|date|numeric|double|boolean|timestamptz|integer|bigint)", body, re.M))


def test_052_follows_051_and_is_last():
    names = [p.name for p in sorted(Path("supabase/migrations").glob("*.sql"))]
    assert names.index(MIGRATION.name) == names.index("051_climate_ohc.sql") + 1
    assert names[-1] >= MIGRATION.name


def test_052_rls_closed_no_policies_no_browser_roles():
    s = sql()
    for t in TABLES:
        assert f"alter table public.{t} enable row level security" in s
        assert f"revoke all on public.{t} from public, anon, authenticated" in s
    assert "revoke all on function public.climate_sea_level_series_on_update() from public, anon, authenticated" in s
    for t in TABLES[:3]:
        assert f"grant select, insert, update on public.{t} to service_role" in s
    assert "grant select, insert on public.climate_sea_level_revisions to service_role" in s
    assert "create policy" not in s and "create view" not in s and "security definer" not in s
    assert "grant delete" not in s and "grant all" not in s
    assert not re.search(r"\bto\s+(public|anon|authenticated)\b", s)
    grants = re.findall(r"grant [^;]*;", s)
    assert len(grants) == 4 and all(g.rstrip(";").endswith("to service_role") for g in grants)
    assert s.startswith("-- 052_climate_sea_level.sql") and "begin;" in s and s.rstrip().endswith("commit;")


def test_052_schema_contract_matches_records():
    s = sql()
    assert "primary key (source_key, station_key, segment, period_type, period_start)" in s
    assert "source_key in ('cu_gmsl', 'psmsl_rlr', 'uhslc_fd')" in s
    assert "security invoker" in s and "set search_path = ''" in s
    assert "insert into public.climate_sea_level_revisions" in s and "before update on public.climate_sea_level_series" in s
    assert not {"quality", "quality_note", "is_provisional"} & _table_columns(SERIES_TABLE)  # D3: sem marca de qualidade
    store = FakeStore()
    run([], store=store)
    for table, rows in ((SERIES_TABLE, list(store.rows.values())), (VLM_TABLE, list(store.tables[VLM_TABLE].values())),
                        (REGIONAL_TABLE, list(store.tables[REGIONAL_TABLE].values()))):
        cols = _table_columns(table)
        record_cols = set().union(*(r.keys() for r in rows))
        assert record_cols <= cols, (table, record_cols - cols)
        assert cols - record_cols == {"ingested_at", "updated_at"}, table


def test_052_provenance_accepts_catalog_urls():
    s = sql()
    for seg in ("psmsl_rlr_578", "psmsl_rlr_699", "psmsl_rlr_726", "psmsl_rlr_1032", "uhslc_fd_d708", "cu_gmsl"):
        assert f"'{seg}'" in s
    assert f"source_url = '{PSMSL_ZIP_URL}'" in s and f"source_url = '{uhslc_fd_url(708)}'" in s
    assert f"midas_url = '{NGL_MIDAS_URL.lower()}'" in s
    raw = MIGRATION.read_text(encoding="utf-8")
    vs = re.findall(r"source_url ~ '([^']+)'", raw)
    assert len(vs) == 1
    for r in STATIC_ROWS:
        if r["product"] == "CCI_VS":
            assert re.match(vs[0], r["source_url"]), r["source_url"]
    cu = "https://sealevel.colorado.edu/files/" + RELEASE + "/gmsl_" + RELEASE.replace("_", "") + "_seasons_rmvd.txt"
    assert cu == CU_URL
    assert ("https://sealevel.colorado.edu/files/Total%20Sea%20Level%20Change/cu_total_sea_level_change_" + RELEASE + ".nc"
            == cu_map_url(RELEASE))
    assert all(tenv3_url(s) == "https://geodesy.unr.edu/gps_timeseries/IGS20/tenv3/IGS20/" + s + ".tenv3" for s in GNSS_CANDIDATES)


def test_verification_sql_is_read_only():
    text = VERIFY.read_text(encoding="utf-8").lower()
    body = "\n".join(line for line in text.splitlines() if not line.strip().startswith("--"))
    for verb in ("insert ", "update ", "delete ", "drop ", "alter ", "grant ", "revoke ", "truncate ", "create "):
        assert verb not in body, verb
    assert "bugnxcgvnnxxfwnzskbm" in text and "3128" in text


# ---------- workflow ----------

def test_workflow_contract():
    text = WORKFLOW.read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    on = wf.get("on") or wf.get(True)
    crons = [c["cron"] for c in on["schedule"]]
    assert crons == ["47 14 12 * *"]
    inputs = on["workflow_dispatch"]["inputs"]
    assert inputs["dry_run"]["type"] == "boolean" and inputs["dry_run"]["default"] is True
    assert inputs["accept_rebase"]["default"] is False
    assert wf["permissions"] == {"contents": "read"}
    job = wf["jobs"]["sea-level-monthly"]
    assert job["env"]["SUPABASE_SERVICE_ROLE_KEY"] == GH + " secrets.SENTINELA_SUPABASE_SERVICE_KEY }}"
    assert job["env"]["SUPABASE_URL"] == "https://bugnxcgvnnxxfwnzskbm.supabase.co"
    assert "EARTHDATA" not in text and "VITE_" not in text
    for step in job["steps"]:
        run_ = step.get("run", "")
        assert GH not in run_ and "SERVICE_ROLE_KEY" not in run_ and "set -x" not in run_


def test_workflow_rebase_and_dry_run_only_on_manual_dispatch():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    step = next(s for s in wf["jobs"]["sea-level-monthly"]["steps"] if "sentinela.cli.climate_sea_level_monthly" in s.get("run", ""))
    run_ = step["run"]
    assert 'if [ "$' + '{EVENT_NAME:-}" = "workflow_dispatch" ]; then' in run_
    assert run_.index("workflow_dispatch") < run_.index("--dry-run") < run_.index("--accept-rebase")
    assert run_.count("--accept-rebase") == 1


def test_no_earthdata_anywhere_in_package():
    for p in Path("sentinela/climate_sea_level").glob("*.py"):
        assert "EARTHDATA" not in p.read_text(encoding="utf-8").upper(), p
    assert "EARTHDATA" not in Path("sentinela/cli/climate_sea_level_monthly.py").read_text(encoding="utf-8").upper().replace(
        "NADA AQUI USA CREDENCIAIS DO EARTHDATA", ""
    )
