from __future__ import annotations

import io
import json
import re
from datetime import date
from pathlib import Path

import httpx
import pytest
import yaml

from sentinela.cli import climate_ohc_monthly as cli
from sentinela.cli.run_operational import EXPECTED_SUPABASE_URL as RUNNER_URL
from sentinela.climate_ohc.fetch import MAX_BYTES, OhcFetcher, OhcFetchError, check_url
from sentinela.climate_ohc.pipeline import key_of
from sentinela.climate_ohc.sources import BASINS, JMA_URL, LAYERS, ncei_files
from sentinela.climate_ohc.store import CHUNK, EXPECTED_SUPABASE_URL, OhcStoreError, SupabaseOhcStore

from .conftest_helpers import FIX, FixtureFetcher, fixture_name

KEY = "sb_secret_SYNTHETIC_KEY_0000"
ENV = {"SUPABASE_URL": EXPECTED_SUPABASE_URL, "SUPABASE_SERVICE_ROLE_KEY": KEY}
TODAY = date(2026, 12, 14)
MIGRATION = Path("supabase/migrations/051_climate_ohc.sql")
VERIFY = Path("docs/clima-ohc/051_verificacao.sql")
WORKFLOW = Path(".github/workflows/climate-ohc-monthly.yml")
GH = "$" + "{{"
W2000 = ncei_files("world", "0-2000")


class FakeStore:
    def __init__(self, existing=None):
        self.rows = {}
        self.upserts = 0
        self._existing = existing

    def existing(self):
        if self._existing is not None:
            return dict(self._existing)
        return {k: r["value_1e22j"] for k, r in self.rows.items()}

    def upsert(self, records):
        self.upserts += 1
        for r in records:
            self.rows[key_of(r)] = r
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


def frozen_changed() -> str:
    text = (FIX / fixture_name(W2000.frozen_url)).read_text(encoding="ascii")
    return text.replace("1956.500  -2.993", "1956.500  -2.983", 1).replace("  -2.258", "  -2.248", 1)


# ---------- CLI ----------

def test_dry_run_without_key_writes_nothing():
    code, log = run(["--dry-run"], env={})
    assert code == 0
    assert "dry_run registros=2198 (nada gravado)" in log and "upsert_ok" not in log


def test_dry_run_with_key_only_reads():
    store = FakeStore()
    code, log = run(["--dry-run"], store=store)
    assert code == 0 and store.upserts == 0 and "nada gravado" in log


def test_real_run_writes_everything_and_is_idempotent():
    store = FakeStore()
    code, log = run([], store=store)
    assert code == 0 and "upsert_ok registros=2198" in log
    assert {(k[0], k[1]) for k in store.rows} == {("NCEI_OHC", b) for b in BASINS} | {("JMA_OHC", "world")}
    snapshot = json.dumps({"|".join(k): v for k, v in store.rows.items()}, sort_keys=True)
    code2, log2 = run([], store=store)
    assert code2 == 0 and "travas ok novas=0 revisadas_recentes=0 jma=ok" in log2
    assert json.dumps({"|".join(k): v for k, v in store.rows.items()}, sort_keys=True) == snapshot


def test_log_reports_series_and_crosscheck():
    _, log = run(["--dry-run"], env={})
    assert "serie NCEI_OHC/world/0-2000/quarter n=86 2005Q1->2026Q2 ultimo=33.777 se=0.725" in log
    assert "serie JMA_OHC/world/0-2000/annual n=71 1955->2025 ultimo=50.970 ic95=2.49" in log
    assert "tendencia NCEI 10.83 JMA 11.63" in log
    assert "aviso frescor" not in log


def test_freshness_alert_after_200_days():
    code, log = run(["--dry-run"], env={}, today=date(2027, 1, 20))
    assert code == 0 and "aviso frescor: ultimo trimestre do NCEI terminou em 2026-06-30 (204 dias > 200)" in log


def test_key_never_printed():
    _, log = run([], store=FakeStore())
    assert KEY not in log


def test_missing_key_in_real_mode_is_config_error():
    code, log = run([], env={"SUPABASE_URL": EXPECTED_SUPABASE_URL})
    assert code == cli.EXIT_CONFIG and "erro_config" in log


@pytest.mark.parametrize("url", [W2000.frozen_url, W2000.quarter_urls[4], ncei_files("indian", "0-700").annual_url])
def test_any_ncei_file_down_writes_nothing(url):
    store = FakeStore()
    code, log = run([], store=store, fetcher=FixtureFetcher(fail={url}))
    assert code == cli.EXIT_DATA and store.upserts == 0 and "NOAA NCEI e obrigatorio" in log


def test_ncei_contract_error_writes_nothing():
    store = FakeStore()
    bad = FixtureFetcher(override={W2000.annual_url: "YEAR WO\n"})
    code, log = run([], store=store, fetcher=bad)
    assert code == cli.EXIT_DATA and store.upserts == 0 and "cabecalho inesperado" in log


def test_jma_down_still_writes_ncei_but_fails_visibly():
    store = FakeStore()
    code, log = run([], store=store, fetcher=FixtureFetcher(fail={JMA_URL}))
    assert code == cli.EXIT_DATA and store.upserts == 1
    assert {k[0] for k in store.rows} == {"NCEI_OHC"} and "erro_dados JMA" in log


def test_frozen_change_blocks_unless_rebase():
    store = FakeStore()
    fetcher = FixtureFetcher(override={W2000.frozen_url: frozen_changed()})
    code, log = run([], store=store, fetcher=fetcher)
    assert code == cli.EXIT_DATA and store.upserts == 0 and "arquivo congelado 1955-2010 mudou" in log
    code2, _ = run(["--accept-rebase"], store=store, fetcher=fetcher)
    assert code2 == 0 and store.upserts == 1


def test_old_change_blocks_ncei_and_writes_nothing():
    store = FakeStore()
    run([], store=store)
    ex = {k: r["value_1e22j"] for k, r in store.rows.items()}
    ex[("NCEI_OHC", "pacific", "0-2000", "annual", "1983-01-01")] += 0.9
    blocked = FakeStore(existing=ex)
    code, log = run([], store=blocked)
    assert code == cli.EXIT_DATA and blocked.upserts == 0 and "possivel troca de base" in log
    code2, _ = run(["--accept-rebase"], store=blocked)
    assert code2 == 0 and blocked.upserts == 1


def test_jma_block_skips_only_jma():
    store = FakeStore()
    run([], store=store)
    ex = {k: r["value_1e22j"] for k, r in store.rows.items()}
    ex[("JMA_OHC", "world", "0-2000", "annual", "1980-01-01")] += 2.0
    partial = FakeStore(existing=ex)
    code, log = run([], store=partial)
    assert code == cli.EXIT_DATA and partial.upserts == 1 and "jma=bloqueada" in log
    assert not any(k[0] == "JMA_OHC" and k[2] == "0-2000" for k in partial.rows)


# ---------- fetch ----------

def test_fetch_allowlist():
    check_url(W2000.annual_url)
    check_url(JMA_URL)
    for bad in ("http://www.ncei.noaa.gov/x", "https://evil.example/x", "https://www.ncei.noaa.gov:8443/x",
                "https://user@www.ncei.noaa.gov/x"):
        with pytest.raises(OhcFetchError):
            check_url(bad)


def _fetcher(handler):
    return OhcFetcher(client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_fetch_ok_hash_and_last_modified():
    f = _fetcher(lambda req: httpx.Response(200, content=b"abc", headers={"last-modified": "x"})).fetch(JMA_URL)
    assert f.text == "abc" and len(f.sha256) == 64 and f.last_modified == "x"


def test_fetch_follows_one_redirect_inside_allowlist_only():
    def handler(req):
        if req.url.path.startswith("/gmd/"):
            return httpx.Response(301, headers={"location": "/kaiyou/data/english/ohc/ohc_global_1955.txt"})
        return httpx.Response(200, content=b"ok")

    assert _fetcher(handler).fetch("https://www.data.jma.go.jp/gmd/kaiyou/data/english/ohc/ohc_global_1955.txt").text == "ok"
    evil = _fetcher(lambda req: httpx.Response(302, headers={"location": "https://evil.example/x"}))
    with pytest.raises(OhcFetchError, match="allowlist"):
        evil.fetch(JMA_URL)
    loop = _fetcher(lambda req: httpx.Response(301, headers={"location": JMA_URL}))
    with pytest.raises(OhcFetchError, match="HTTP 301"):
        loop.fetch(JMA_URL)


def test_fetch_http_error_size_cap_and_binary():
    with pytest.raises(OhcFetchError, match="HTTP 404"):
        _fetcher(lambda req: httpx.Response(404)).fetch(JMA_URL)
    with pytest.raises(OhcFetchError, match="maior"):
        _fetcher(lambda req: httpx.Response(200, content=b"a" * (MAX_BYTES + 1))).fetch(JMA_URL)
    with pytest.raises(OhcFetchError, match="ASCII"):
        _fetcher(lambda req: httpx.Response(200, content="\u00e9".encode())).fetch(JMA_URL)


def test_fetch_retries_once_on_network_error():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, content=b"ok")

    assert _fetcher(handler).fetch(JMA_URL).text == "ok" and len(calls) == 2


# ---------- store ----------

def test_store_url_matches_operational_runner():
    assert EXPECTED_SUPABASE_URL == RUNNER_URL


def test_store_rejects_wrong_target_or_key():
    with pytest.raises(OhcStoreError):
        SupabaseOhcStore(url="https://other.supabase.co", service_key=KEY)
    with pytest.raises(OhcStoreError):
        SupabaseOhcStore(url=EXPECTED_SUPABASE_URL, service_key="anon-key")


def test_store_upsert_chunks_and_headers():
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(201)

    store = SupabaseOhcStore(url=EXPECTED_SUPABASE_URL, service_key=KEY, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert store.upsert([{"i": i} for i in range(CHUNK + 1)]) == CHUNK + 1 and len(seen) == 2
    req = seen[0]
    assert req.url.path == "/rest/v1/climate_ohc_series"
    assert req.url.params["on_conflict"] == "source_key,basin,layer,period_type,period_start"
    assert "merge-duplicates" in req.headers["prefer"] and "authorization" not in req.headers


def test_store_error_redacts_key():
    store = SupabaseOhcStore(
        url=EXPECTED_SUPABASE_URL,
        service_key=KEY,
        client=httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(401, text="bad " + KEY))),
    )
    with pytest.raises(OhcStoreError) as exc:
        store.upsert([{"a": 1}])
    assert KEY not in str(exc.value) and "[REDACTED]" in str(exc.value)


def test_store_existing_paginates_and_normalizes_dates():
    pages = []

    def handler(req):
        offset = int(req.url.params["offset"])
        pages.append(offset)
        assert req.url.params["select"] == "source_key,basin,layer,period_type,period_start,value_1e22j"
        n = 1000 if offset == 0 else 2
        return httpx.Response(200, json=[
            {"source_key": "NCEI_OHC", "basin": "world", "layer": "0-700", "period_type": "quarter",
             "period_start": f"{1000 + offset + i}-01-01T00:00:00", "value_1e22j": 1.5}
            for i in range(n)
        ])

    store = SupabaseOhcStore(url=EXPECTED_SUPABASE_URL, service_key=KEY, client=httpx.Client(transport=httpx.MockTransport(handler)))
    got = store.existing()
    assert len(got) == 1002 and pages == [0, 1000]
    assert ("NCEI_OHC", "world", "0-700", "quarter", "1000-01-01") in got


# ---------- migracao 051 ----------

def sql() -> str:
    return " ".join(MIGRATION.read_text(encoding="utf-8").lower().split())


def test_051_follows_050_and_is_last():
    names = [p.name for p in sorted(Path("supabase/migrations").glob("*.sql"))]
    assert names.index(MIGRATION.name) == names.index("050_climate_enso_seasonal.sql") + 1
    assert names[-1] >= MIGRATION.name


def test_051_rls_closed_no_policies_no_browser_roles():
    s = sql()
    for t in ("climate_ohc_series", "climate_ohc_revisions"):
        assert f"alter table public.{t} enable row level security" in s
        assert f"revoke all on public.{t} from public, anon, authenticated" in s
    assert "revoke all on function public.climate_ohc_series_on_update() from public, anon, authenticated" in s
    assert "grant select, insert, update on public.climate_ohc_series to service_role" in s
    assert "grant select, insert on public.climate_ohc_revisions to service_role" in s
    assert "create policy" not in s and "create view" not in s and "security definer" not in s
    assert "grant delete" not in s and "grant all" not in s
    assert not re.search(r"\bto\s+(public|anon|authenticated)\b", s)
    grants = re.findall(r"grant [^;]*;", s)
    assert len(grants) == 2 and all(g.rstrip(";").endswith("to service_role") for g in grants)
    assert s.startswith("-- 051_climate_ohc.sql") and "begin;" in s and s.rstrip().endswith("commit;")


def test_051_schema_contract_matches_records():
    s = sql()
    assert "primary key (source_key, basin, layer, period_type, period_start)" in s
    assert "source_key in ('ncei_ohc', 'jma_ohc')" in s
    assert "basin in ('world', 'pacific', 'atlantic', 'indian')" in s
    assert "layer in ('0-700', '0-2000')" in s and "period_type in ('annual', 'quarter')" in s
    assert "security invoker" in s and "set search_path = ''" in s
    assert "insert into public.climate_ohc_revisions" in s and "before update on public.climate_ohc_series" in s
    table = MIGRATION.read_text(encoding="utf-8").split("create table if not exists public.climate_ohc_revisions")[0]
    columns = set(re.findall(r"^\s{4}([a-z0-9_]+)\s+(?:text|date|numeric|double|boolean|timestamptz)", table, re.M))
    store = FakeStore()
    run([], store=store)
    record_cols = set(next(iter(store.rows.values())).keys())
    assert record_cols <= columns
    assert columns - record_cols == {"ingested_at", "updated_at"}


def test_051_provenance_matches_catalog():
    s = sql()
    assert "reference_period = '1955-2006' and method_ref = 'levitus et al. 2012'" in s
    assert "reference_period = '1955' and method_ref = 'ishii et al. 2017'" in s
    assert f"source_url = '{JMA_URL.lower()}'" in s
    for seg in ("ncei_frozen_1955_2004", "ncei_yearly", "ncei_3month", "jma_annual"):
        assert f"segment = '{seg}'" in s


def test_051_url_patterns_accept_every_catalog_url():
    raw = MIGRATION.read_text(encoding="utf-8")
    patterns = re.findall(r"source_url ~ '([^']+)'", raw)
    assert len(patterns) == 3
    for basin in BASINS:
        for layer in LAYERS:
            spec = ncei_files(basin, layer)
            urls = [spec.annual_url, *spec.quarter_urls.values()] + ([spec.frozen_url] if spec.frozen_url else [])
            for url in urls:
                assert sum(bool(re.match(p, url)) for p in patterns) == 1, url


def test_verification_sql_is_read_only():
    text = VERIFY.read_text(encoding="utf-8").lower()
    body = "\n".join(line for line in text.splitlines() if not line.strip().startswith("--"))
    for verb in ("insert ", "update ", "delete ", "drop ", "alter ", "grant ", "revoke ", "truncate ", "create "):
        assert verb not in body, verb
    assert "bugnxcgvnnxxfwnzskbm" in text and "2198" in text


# ---------- workflow ----------

def test_workflow_contract():
    text = WORKFLOW.read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    on = wf.get("on") or wf.get(True)
    crons = [c["cron"].split() for c in on["schedule"]]
    assert len(crons) == 1 and crons[0][2:] == ["8", "*", "*"]
    inputs = on["workflow_dispatch"]["inputs"]
    assert inputs["dry_run"]["type"] == "boolean" and inputs["dry_run"]["default"] is True
    assert inputs["accept_rebase"]["default"] is False
    assert wf["permissions"] == {"contents": "read"}
    job = wf["jobs"]["ohc-monthly"]
    assert job["env"]["SUPABASE_SERVICE_ROLE_KEY"] == GH + " secrets.SENTINELA_SUPABASE_SERVICE_KEY }}"
    assert job["env"]["SUPABASE_URL"] == "https://bugnxcgvnnxxfwnzskbm.supabase.co"
    assert "EARTHDATA" not in text and "VITE_" not in text
    for step in job["steps"]:
        run_ = step.get("run", "")
        assert GH not in run_ and "SERVICE_ROLE_KEY" not in run_ and "set -x" not in run_


def test_workflow_rebase_and_dry_run_only_on_manual_dispatch():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    step = next(s for s in wf["jobs"]["ohc-monthly"]["steps"] if "sentinela.cli.climate_ohc_monthly" in s.get("run", ""))
    run_ = step["run"]
    assert 'if [ "${EVENT_NAME:-}" = "workflow_dispatch" ]; then' in run_
    assert run_.index("workflow_dispatch") < run_.index("--dry-run") < run_.index("--accept-rebase")
    assert run_.count("--accept-rebase") == 1
