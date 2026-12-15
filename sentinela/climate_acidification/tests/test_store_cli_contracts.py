from __future__ import annotations

import io
from datetime import date
from pathlib import Path

import httpx
import pytest
import yaml

from sentinela.cli import climate_acidification_monthly as cli
from sentinela.climate_acidification.fetch import MAX_BYTES, AcidFetcher, AcidFetchError, check_url
from sentinela.climate_acidification.sources import ALLOWED_HOSTS, BATS_API_URL, HOT_URL, MLO_URL, bats_data_url, bats_info_url
from sentinela.climate_acidification.store import CHUNK, EXPECTED_SUPABASE_URL, PAGE, AcidStoreError, SupabaseAcidStore

from .conftest_helpers import FixtureFetcher, hot_with, text

ROOT = Path(__file__).resolve().parents[3]
KEY = "sb_secret_SYNTHETIC_KEY_0000"
ENV = {"SUPABASE_URL": EXPECTED_SUPABASE_URL, "SUPABASE_SERVICE_ROLE_KEY": KEY}
TODAY = date(2026, 12, 15)
WORKFLOW = ROOT / ".github/workflows/climate-acidification-monthly.yml"
GH = "$" + "{{"


class FakeStore:
    def __init__(self):
        self.series: dict = {}
        self.mlo: dict = {}
        self.writes = 0

    def existing(self):
        out = {}
        for (st, cid), r in self.series.items():
            out[(st, str(cid))] = {c: r[c] for c in ("ph_total_insitu", "pco2_insitu_uatm", "dic_umolkg", "ta_umolkg")} | {"date": r["sample_date"]}
        for (src, m), r in self.mlo.items():
            out[(src, m)] = {"co2_ppm": r["co2_ppm"], "date": m}
        return out

    def upsert_series(self, records):
        self.writes += 1
        for r in records:
            self.series[(r["station_key"], r["cruise_id"])] = r
        return len(records)

    def upsert_mlo(self, records):
        self.writes += 1
        for r in records:
            self.mlo[(r["source_key"], r["obs_month"])] = r
        return len(records)


def run(argv, store=None, fetcher=None, env=None):
    out = io.StringIO()
    code = cli.main(argv, env=ENV if env is None else env, fetcher=fetcher or FixtureFetcher(),
                    store_factory=(lambda u, k: store) if store is not None else None, today=TODAY, out=out)
    return code, out.getvalue()


# ---------- CLI ----------

def test_dry_run_without_key_writes_nothing():
    code, log = run(["--dry-run"], env={})
    assert code == 0
    assert "dry_run registros_estacoes=759 registros_mlo=824 (nada gravado)" in log and "upsert_ok" not in log
    assert "canario HOT PyCO2SYS 1.8.3.4 n=346" in log


def test_dry_run_with_key_only_reads():
    store = FakeStore()
    code, log = run(["--dry-run"], store=store)
    assert code == 0 and store.writes == 0 and "nada gravado" in log


def test_write_then_idempotent_rerun():
    store = FakeStore()
    code, log = run([], store=store)
    assert code == 0 and "upsert_ok estacoes=759 mlo=824" in log
    assert len(store.series) == 759 and len(store.mlo) == 824
    code, log = run([], store=store)
    assert code == 0 and "travas novas=0 revisadas_recentes=0 bloqueadas=-" in log


def test_hot_failure_blocks_bats_but_not_mauna_loa():
    store = FakeStore()
    fetcher = FixtureFetcher(fail={HOT_URL})
    code, log = run([], store=store, fetcher=fetcher)
    assert code == 1 and "sem canario o BATS tambem nao sera gravado" in log
    assert store.series == {} and len(store.mlo) == 824
    assert BATS_API_URL not in fetcher.calls and MLO_URL in fetcher.calls


def test_canary_failure_blocks_both_stations():
    store = FakeStore()
    fetcher = FixtureFetcher(override={HOT_URL: hot_with(50, 14, 0.003)})
    code, log = run([], store=store, fetcher=fetcher)
    assert code == 1 and "bloqueado canario HOT" in log and "HOT e BATS nao serao gravados" in log
    assert store.series == {} and len(store.mlo) == 824
    assert BATS_API_URL not in fetcher.calls


def test_bats_doi_mismatch_blocks_only_bats():
    store = FakeStore()
    info = text(bats_info_url(10)).replace("bco-dmo.3782.10", "bco-dmo.3782.9")
    code, log = run([], store=store, fetcher=FixtureFetcher(override={bats_info_url(10): info}))
    assert code == 1 and "erro_dados BATS" in log and "DOI" in log
    assert {k[0] for k in store.series} == {"HOT_ALOHA"} and len(store.mlo) == 824


def test_new_bats_version_unreachable_is_data_error():
    api = text(BATS_API_URL).replace('"10"', '"11"')
    store = FakeStore()
    code, log = run([], store=store, fetcher=FixtureFetcher(override={BATS_API_URL: api}))
    assert code == 1 and "bcodmo_dataset_3782_v11" in log and "HTTP 404" in log


def test_mlo_failure_still_writes_stations():
    store = FakeStore()
    code, log = run([], store=store, fetcher=FixtureFetcher(fail={MLO_URL}))
    assert code == 1 and "erro_dados MLO" in log and len(store.series) == 759 and store.mlo == {}


def test_rebase_guard_blocks_series_until_manual_accept():
    store = FakeStore()
    assert run([], store=store)[0] == 0
    store.series[("HOT_ALOHA", 1)] = store.series[("HOT_ALOHA", 1)] | {"ph_total_insitu": 8.2}
    code, log = run([], store=store)
    assert code == 1 and "bloqueado HOT_ALOHA: 1 registros antigos mudaram" in log
    assert store.series[("HOT_ALOHA", 1)]["ph_total_insitu"] == 8.2  # HOT nao regravado
    code, log = run(["--accept-rebase"], store=store)
    assert code == 0 and store.series[("HOT_ALOHA", 1)]["ph_total_insitu"] != 8.2


def test_config_errors_and_key_never_printed():
    code, log = run([], env={"SUPABASE_URL": "https://evil.example.co", "SUPABASE_SERVICE_ROLE_KEY": KEY})
    assert code == 2 and "erro_config" in log and KEY not in log
    code, log = run([], env={"SUPABASE_URL": EXPECTED_SUPABASE_URL, "SUPABASE_SERVICE_ROLE_KEY": "anon-key"})
    assert code == 2
    code, log = run(["--dry-run"], env={"SUPABASE_URL": "https://evil.example.co", "SUPABASE_SERVICE_ROLE_KEY": KEY})
    assert code == 0 and "dry_run sem leitura do banco" in log and KEY not in log


def test_store_error_message_is_redacted():
    class Leaky(FakeStore):
        def existing(self):
            raise AcidStoreError(f"HTTP 500 {KEY}")

    code, log = run([], store=Leaky())
    assert code == 1 and KEY not in log and "[REDACTED]" in log


# ---------- fetch ----------

def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def test_fetch_allowlist_and_https_only():
    assert ALLOWED_HOSTS == {"hahana.soest.hawaii.edu", "www.bco-dmo.org", "erddap.bco-dmo.org", "gml.noaa.gov"}
    for bad in ("http://gml.noaa.gov/x", "https://evil.example/x", "https://gml.noaa.gov:8443/x", "https://u@gml.noaa.gov/x"):
        with pytest.raises(AcidFetchError):
            check_url(bad)


def test_fetch_redirect_size_and_ascii():
    def redirect_out(request):
        return httpx.Response(302, headers={"location": "https://evil.example/x"})

    with pytest.raises(AcidFetchError, match="allowlist"):
        AcidFetcher(_client(redirect_out)).fetch(MLO_URL)

    hops = []

    def redirect_in(request):
        hops.append(str(request.url))
        if len(hops) == 1:
            return httpx.Response(301, headers={"location": "https://gml.noaa.gov/other.csv"})
        return httpx.Response(200, content=b"ok", headers={"last-modified": "x"})

    f = AcidFetcher(_client(redirect_in)).fetch(MLO_URL)
    assert f.text == "ok" and f.url == MLO_URL and len(hops) == 2
    with pytest.raises(AcidFetchError, match="maior"):
        AcidFetcher(_client(lambda r: httpx.Response(200, content=b"x" * (MAX_BYTES + 1)))).fetch(MLO_URL)
    with pytest.raises(AcidFetchError, match="ASCII"):
        AcidFetcher(_client(lambda r: httpx.Response(200, content="\u00b0C".encode("latin-1")))).fetch(MLO_URL)
    with pytest.raises(AcidFetchError, match="HTTP 500"):
        AcidFetcher(_client(lambda r: httpx.Response(500))).fetch(MLO_URL)


def test_real_payloads_fit_byte_limit():
    for url in (HOT_URL, BATS_API_URL, bats_info_url(10), bats_data_url(10), MLO_URL):
        assert len(text(url).encode("ascii")) < MAX_BYTES / 2, url


# ---------- store ----------

def test_store_rejects_wrong_target_and_key_format():
    with pytest.raises(AcidStoreError):
        SupabaseAcidStore(url="https://other.supabase.co", service_key=KEY)
    with pytest.raises(AcidStoreError):
        SupabaseAcidStore(url=EXPECTED_SUPABASE_URL, service_key="sb_publishable_x")


def test_store_upsert_chunks_headers_and_conflict():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(201)

    store = SupabaseAcidStore(url=EXPECTED_SUPABASE_URL, service_key=KEY, client=_client(handler))
    assert store.upsert_series([{"a": i} for i in range(CHUNK + 1)]) == CHUNK + 1
    assert store.upsert_mlo([{"a": 1}]) == 1
    assert len(seen) == 3
    assert seen[0].url.params["on_conflict"] == "station_key,cruise_id"
    assert seen[2].url.params["on_conflict"] == "source_key,obs_month"
    assert seen[0].url.path == "/rest/v1/climate_acidification_series" and seen[2].url.path == "/rest/v1/climate_atm_co2_monthly"
    for req in seen:
        assert req.headers["apikey"] == KEY and "authorization" not in req.headers
        assert req.headers["prefer"] == "resolution=merge-duplicates,return=minimal"
        assert req.method == "POST"


def test_store_existing_paginates_and_redacts():
    calls = []

    def handler(request):
        calls.append(request)
        table = request.url.path.rsplit("/", 1)[-1]
        offset = int(request.url.params["offset"])
        if table == "climate_acidification_series":
            n = PAGE if offset == 0 else 3
            rows = [{"station_key": "BATS", "cruise_id": 10000 + offset + i, "sample_date": "2020-01-01", "ph_total_insitu": 8.05,
                     "pco2_insitu_uatm": 400, "dic_umolkg": 2050, "ta_umolkg": 2390} for i in range(n)]
        else:
            rows = [{"source_key": "NOAA_GML_MLO", "obs_month": "2026-10-01", "co2_ppm": 426.69}]
        return httpx.Response(200, json=rows)

    store = SupabaseAcidStore(url=EXPECTED_SUPABASE_URL, service_key=KEY, client=_client(handler))
    ex = store.existing()
    assert len(ex) == PAGE + 3 + 1 and ex[("NOAA_GML_MLO", "2026-10-01")]["co2_ppm"] == 426.69
    assert [c.url.params["offset"] for c in calls] == ["0", str(PAGE), "0"]
    assert all(c.method == "GET" for c in calls)

    bad = SupabaseAcidStore(url=EXPECTED_SUPABASE_URL, service_key=KEY, client=_client(lambda r: httpx.Response(401, text=f"bad {KEY}")))
    with pytest.raises(AcidStoreError) as exc:
        bad.existing()
    assert KEY not in str(exc.value) and "[REDACTED]" in str(exc.value)
    incomplete = SupabaseAcidStore(url=EXPECTED_SUPABASE_URL, service_key=KEY,
                                   client=_client(lambda r: httpx.Response(200, json=[{"station_key": "BATS", "cruise_id": 1}])))
    with pytest.raises(AcidStoreError, match="incompleta"):
        incomplete.existing()


def test_store_source_never_deletes_or_reads_revisions():
    src = (ROOT / "sentinela/climate_acidification/store.py").read_text(encoding="utf-8")
    assert ".delete(" not in src and ".patch(" not in src and "revisions" not in src


# ---------- workflow ----------

def test_workflow_contract():
    raw = WORKFLOW.read_text(encoding="utf-8")
    wf = yaml.safe_load(raw)
    on = wf.get("on") or wf.get(True)
    crons = [c["cron"] for c in on["schedule"]]
    assert crons == ["11 14 16 * *"]
    inputs = on["workflow_dispatch"]["inputs"]
    assert inputs["dry_run"]["type"] == "boolean" and inputs["dry_run"]["default"] is True
    assert inputs["accept_rebase"]["default"] is False
    assert wf["permissions"] == {"contents": "read"}
    assert wf["concurrency"] == {"group": "sentinela-climate-acidification-monthly", "cancel-in-progress": False}
    job = wf["jobs"]["acidification-monthly"]
    assert job["env"]["SUPABASE_SERVICE_ROLE_KEY"] == GH + " secrets.SENTINELA_SUPABASE_SERVICE_KEY }}"
    assert job["env"]["SUPABASE_URL"] == "https://bugnxcgvnnxxfwnzskbm.supabase.co"
    assert "VITE_" not in raw and "EARTHDATA" not in raw
    for step in job["steps"]:
        run_ = step.get("run", "")
        assert GH not in run_ and "SERVICE_ROLE_KEY" not in run_ and "set -x" not in run_
    install = next(s for s in job["steps"] if "uv sync" in s.get("run", ""))
    assert "uv==0.11.26" in install["run"] and "uv sync --frozen --no-dev" in install["run"]


def test_workflow_rebase_and_dry_run_only_on_manual_dispatch():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    step = next(s for s in wf["jobs"]["acidification-monthly"]["steps"] if "climate_acidification_monthly" in s.get("run", ""))
    run_ = step["run"]
    assert 'if [ "${EVENT_NAME:-}" = "workflow_dispatch" ]; then' in run_
    assert run_.index("workflow_dispatch") < run_.index("--dry-run") < run_.index("--accept-rebase")
    assert run_.count("--accept-rebase") == 1


def test_crons_do_not_collide_with_other_monthly_workflows():
    mine = "11 14 16 * *"
    for wf_path in (ROOT / ".github/workflows").glob("*.yml"):
        if wf_path == WORKFLOW:
            continue
        wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        on = wf.get("on") or wf.get(True) or {}
        for c in (on.get("schedule") or []) if isinstance(on, dict) else []:
            assert c["cron"] != mine, wf_path.name


def test_pyco2sys_is_locked_pipeline_only_dependency():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"pyco2sys==1.8.3.4"' in pyproject
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    assert 'name = "pyco2sys"\nversion = "1.8.3.4"' in lock
    import PyCO2SYS

    assert PyCO2SYS.__version__ == "1.8.3.4"
