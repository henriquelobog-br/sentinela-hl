from __future__ import annotations

import hashlib
import io
import json
import re
from datetime import date
from pathlib import Path

import httpx
import pytest
import yaml

from sentinela.cli import climate_enso_monthly as cli
from sentinela.cli.run_operational import EXPECTED_SUPABASE_URL as RUNNER_URL
from sentinela.climate_enso.fetch import EnsoFetcher, EnsoFetchError, Fetched, check_url
from sentinela.climate_enso.sources import SOURCES
from sentinela.climate_enso.store import CHUNK, EXPECTED_SUPABASE_URL, EnsoStoreError, SupabaseEnsoStore

FIX = Path(__file__).parent / "fixtures"
FILES = {
    "https://www.cpc.ncep.noaa.gov/data/indices/RONI.ascii.txt": "cpc_RONI.ascii.txt",
    "https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt": "cpc_oni.ascii.txt",
    "https://psl.noaa.gov/data/correlation/nina34.anom.data": "psl_nina34.anom.data",
    "https://www.cpc.ncep.noaa.gov/data/indices/sstoi.indices": "cpc_sstoi.indices",
}
KEY = "sb_secret_SYNTHETIC_KEY_0000"
ENV = {"SUPABASE_URL": EXPECTED_SUPABASE_URL, "SUPABASE_SERVICE_ROLE_KEY": KEY}
TODAY = date(2026, 12, 14)
MIGRATION = Path("supabase/migrations/050_climate_enso_seasonal.sql")
WORKFLOW = Path(".github/workflows/climate-enso-monthly.yml")
GH = "$" + "{{"


class FixtureFetcher:
    def __init__(self, fail=None):
        self.fail = fail or set()

    def fetch(self, url):
        if url in self.fail:
            raise EnsoFetchError(f"{url}: HTTP 503")
        body = (FIX / FILES[url]).read_bytes()
        return Fetched(url, body.decode("ascii"), hashlib.sha256(body).hexdigest(), "Thu, 03 Dec 2026 19:31:56 GMT")


class FakeStore:
    def __init__(self, existing=None):
        self.rows = {}
        self.upserts = 0
        self._existing = existing

    def existing(self, key):
        if self._existing is not None:
            return dict(self._existing.get(key, {}))
        return {cm: r["anomaly"] for (k, cm), r in self.rows.items() if k == key}

    def upsert(self, records):
        self.upserts += 1
        for r in records:
            self.rows[(r["series_key"], r["center_month"])] = r
        return len(records)


def run(argv, store=None, fetcher=None, env=None):
    out = io.StringIO()
    code = cli.main(
        argv,
        env=ENV if env is None else env,
        fetcher=fetcher or FixtureFetcher(),
        store_factory=(lambda u, k: store) if store is not None else None,
        today=TODAY,
        out=out,
    )
    return code, out.getvalue()


# ---------- CLI ----------

def test_dry_run_without_key_writes_nothing():
    code, log = run(["--dry-run"], env={})
    assert code == 0
    assert "dry_run registros=" in log and "upsert_ok" not in log


def test_dry_run_with_key_only_reads():
    store = FakeStore()
    code, log = run(["--dry-run"], store=store)
    assert code == 0 and store.upserts == 0 and "nada gravado" in log


def test_real_run_writes_all_series_and_is_idempotent():
    store = FakeStore()
    code, log = run([], store=store)
    assert code == 0 and "upsert_ok" in log
    assert {k for k, _ in store.rows} == {"RONI", "ONI", "PSL_NINO34", "OISST_NINO34"}
    assert sum(1 for k, _ in store.rows if k == "RONI") == 922
    snapshot = json.dumps({f"{k}|{c}": v for (k, c), v in store.rows.items()}, sort_keys=True)
    code2, log2 = run([], store=store)
    assert code2 == 0 and "serie RONI novas=0 revisadas_recentes=0" in log2
    assert json.dumps({f"{k}|{c}": v for (k, c), v in store.rows.items()}, sort_keys=True) == snapshot


def test_key_never_printed():
    _, log = run([], store=FakeStore())
    assert KEY not in log


def test_missing_key_in_real_mode_is_config_error():
    code, log = run([], env={"SUPABASE_URL": EXPECTED_SUPABASE_URL})
    assert code == cli.EXIT_CONFIG and "erro_config" in log


def test_primary_source_down_writes_nothing():
    store = FakeStore()
    fetcher = FixtureFetcher(fail={"https://www.cpc.ncep.noaa.gov/data/indices/RONI.ascii.txt"})
    code, log = run([], store=store, fetcher=fetcher)
    assert code == cli.EXIT_DATA and store.upserts == 0 and "RONI e ONI sao obrigatorios" in log


def test_crosscheck_source_down_still_writes_primary_but_fails_visibly():
    store = FakeStore()
    fetcher = FixtureFetcher(fail={"https://psl.noaa.gov/data/correlation/nina34.anom.data"})
    code, _ = run([], store=store, fetcher=fetcher)
    assert code == cli.EXIT_DATA and store.upserts == 1
    assert {k for k, _ in store.rows} == {"RONI", "ONI", "OISST_NINO34"}


def test_old_change_blocks_primary_and_writes_nothing():
    store = FakeStore()
    run([], store=store)
    existing = {}
    for (k, cm), r in store.rows.items():
        existing.setdefault(k, {})[cm] = r["anomaly"]
    existing["ONI"]["1983-01-01"] += 0.5
    blocked = FakeStore(existing=existing)
    code, log = run([], store=blocked)
    assert code == cli.EXIT_DATA and blocked.upserts == 0 and "possivel troca de base" in log
    code2, _ = run(["--accept-rebase"], store=blocked)
    assert code2 == 0 and blocked.upserts == 1


# ---------- fetch ----------

def test_fetch_allowlist():
    for url in ("http://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt", "https://evil.example/oni", "https://psl.noaa.gov:8443/x"):
        with pytest.raises(EnsoFetchError):
            check_url(url)


def _fetcher(handler):
    return EnsoFetcher(client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False))


def test_fetch_ok_hash_and_last_modified():
    got = _fetcher(lambda req: httpx.Response(200, content=b"SEAS YR ANOM\n", headers={"last-modified": "X"})).fetch(SOURCES[0].url)
    assert got.text.startswith("SEAS") and len(got.sha256) == 64 and got.last_modified == "X"


def test_fetch_redirect_and_http_errors_fail_closed():
    with pytest.raises(EnsoFetchError, match="HTTP 302"):
        _fetcher(lambda req: httpx.Response(302, headers={"location": "https://evil.example/"})).fetch(SOURCES[0].url)
    with pytest.raises(EnsoFetchError, match="HTTP 503"):
        _fetcher(lambda req: httpx.Response(503)).fetch(SOURCES[0].url)


def test_fetch_size_cap_and_binary():
    with pytest.raises(EnsoFetchError, match="maior que"):
        _fetcher(lambda req: httpx.Response(200, content=b"a" * 1_000_001)).fetch(SOURCES[0].url)
    with pytest.raises(EnsoFetchError, match="ASCII"):
        _fetcher(lambda req: httpx.Response(200, content=b"\xff\xfe")).fetch(SOURCES[0].url)


def test_fetch_retries_once_on_network_error():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, content=b"ok")

    assert _fetcher(handler).fetch(SOURCES[0].url).text == "ok" and calls["n"] == 2


# ---------- store ----------

def test_store_url_matches_operational_runner():
    assert EXPECTED_SUPABASE_URL == RUNNER_URL


def test_store_rejects_wrong_target_or_key():
    with pytest.raises(EnsoStoreError):
        SupabaseEnsoStore(url="https://other.supabase.co", service_key=KEY)
    with pytest.raises(EnsoStoreError):
        SupabaseEnsoStore(url=EXPECTED_SUPABASE_URL, service_key="anon-key")


def test_store_upsert_chunks_and_headers():
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(201)

    store = SupabaseEnsoStore(url=EXPECTED_SUPABASE_URL, service_key=KEY, client=httpx.Client(transport=httpx.MockTransport(handler)))
    n = store.upsert([{"series_key": "RONI", "center_month": f"x{i}"} for i in range(CHUNK + 1)])
    assert n == CHUNK + 1 and len(seen) == 2
    req = seen[0]
    assert req.url.path == "/rest/v1/climate_enso_seasonal"
    assert req.url.params["on_conflict"] == "series_key,center_month"
    assert "merge-duplicates" in req.headers["prefer"] and "authorization" not in req.headers


def test_store_error_redacts_key():
    store = SupabaseEnsoStore(
        url=EXPECTED_SUPABASE_URL,
        service_key=KEY,
        client=httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(401, text="bad " + KEY))),
    )
    with pytest.raises(EnsoStoreError) as exc:
        store.upsert([{"a": 1}])
    assert KEY not in str(exc.value) and "[REDACTED]" in str(exc.value)


def test_store_existing_paginates():
    pages = []

    def handler(req):
        offset = int(req.url.params["offset"])
        pages.append(offset)
        n = 1000 if offset == 0 else 3
        return httpx.Response(200, json=[{"center_month": f"{1000 + offset + i}-01-01", "anomaly": 0.1} for i in range(n)])

    store = SupabaseEnsoStore(url=EXPECTED_SUPABASE_URL, service_key=KEY, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert len(store.existing("ONI")) == 1003 and pages == [0, 1000]


# ---------- migracao 050 ----------

def sql() -> str:
    return " ".join(MIGRATION.read_text(encoding="utf-8").lower().split())


def test_050_follows_049_and_is_last():
    names = [p.name for p in sorted(Path("supabase/migrations").glob("*.sql"))]
    assert names.index(MIGRATION.name) == names.index("049_climate_merra2_monthly.sql") + 1
    # 051 (Fase OHC) veio depois; 050 nao e mais a ultima migracao.
    assert names[-1] >= MIGRATION.name


def test_050_rls_closed_no_policies_no_browser_roles():
    s = sql()
    for t in ("climate_enso_seasonal", "climate_enso_revisions"):
        assert f"alter table public.{t} enable row level security" in s
        assert f"revoke all on public.{t} from public, anon, authenticated" in s
    assert "grant select, insert, update on public.climate_enso_seasonal to service_role" in s
    assert "grant select, insert on public.climate_enso_revisions to service_role" in s
    assert "create policy" not in s and "create view" not in s and "security definer" not in s
    assert "grant delete" not in s
    assert not re.search(r"\bto\s+(public|anon|authenticated)\b", s)
    grants = re.findall(r"grant [^;]*;", s)
    assert grants and all(g.rstrip(";").endswith("to service_role") for g in grants)


def test_050_schema_contract():
    s = sql()
    assert "primary key (series_key, center_month)" in s
    assert "series_key in ('roni', 'oni', 'psl_nino34', 'oisst_nino34')" in s
    assert "security invoker" in s and "set search_path = ''" in s
    assert "insert into public.climate_enso_revisions" in s
    assert "before update on public.climate_enso_seasonal" in s
    for col in ("center_month date", "season_code text", "anomaly double precision not null", "sst_total double precision",
                "monthly_anomaly double precision", "base_period text", "derivation text", "source_sha256 text",
                "is_provisional boolean"):
        assert col in s, col


def test_050_provenance_matches_catalog():
    s = sql()
    for src in SOURCES:
        assert (
            f"series_key = '{src.series_key.lower()}' and sst_product = '{src.sst_product.lower()}' "
            f"and base_period = '{src.base_period.lower()}'"
        ) in s
        assert f"source_url = '{src.url.lower()}'" in s


# ---------- workflow ----------

def test_workflow_contract():
    text = WORKFLOW.read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    on = wf.get("on") or wf.get(True)
    assert {c["cron"].split()[2] for c in on["schedule"]} == {"6", "13"}
    inputs = on["workflow_dispatch"]["inputs"]
    assert inputs["dry_run"]["type"] == "boolean" and inputs["dry_run"]["default"] is True
    assert inputs["accept_rebase"]["default"] is False
    assert wf["permissions"] == {"contents": "read"}
    job = wf["jobs"]["enso-monthly"]
    assert job["env"]["SUPABASE_SERVICE_ROLE_KEY"] == GH + " secrets.SENTINELA_SUPABASE_SERVICE_KEY }}"
    assert job["env"]["SUPABASE_URL"] == "https://bugnxcgvnnxxfwnzskbm.supabase.co"
    assert "EARTHDATA" not in text and "VITE_" not in text
    for step in job["steps"]:
        run_ = step.get("run", "")
        assert GH not in run_ and "SERVICE_ROLE_KEY" not in run_ and "set -x" not in run_


def test_workflow_rebase_and_dry_run_only_on_manual_dispatch():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    step = next(s for s in wf["jobs"]["enso-monthly"]["steps"] if "sentinela.cli.climate_enso_monthly" in s.get("run", ""))
    run_ = step["run"]
    assert 'if [ "${EVENT_NAME:-}" = "workflow_dispatch" ]; then' in run_
    assert run_.index("workflow_dispatch") < run_.index("--dry-run") < run_.index("--accept-rebase")
    assert run_.count("--accept-rebase") == 1
