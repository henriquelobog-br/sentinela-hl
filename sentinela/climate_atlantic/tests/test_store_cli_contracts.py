from __future__ import annotations

import io
from pathlib import Path

import httpx
import numpy as np
import pytest
import yaml

from sentinela.cli import climate_atlantic_monthly as cli
from sentinela.climate_atlantic.fetch import MAX_BYTES_NETCDF, MAX_BYTES_TEXT, AtlanticFetcher, AtlanticFetchError, check_url, max_bytes
from sentinela.climate_atlantic.sources import ALLOWED_HOSTS, RAPID_DOWNLOAD_PAGE, TNA_URL, TSA_URL, rapid_layers_url, rapid_transports_url
from sentinela.climate_atlantic.store import CHUNK, EXPECTED_SUPABASE_URL, PAGE, AtlanticStoreError, SupabaseAtlanticStore

from .conftest_helpers import TODAY, FixtureFetcher, download_page, rapid_pair, text

ROOT = Path(__file__).resolve().parents[3]
KEY = "sb_secret_SYNTHETIC_KEY_0000"
ENV = {"SUPABASE_URL": EXPECTED_SUPABASE_URL, "SUPABASE_SERVICE_ROLE_KEY": KEY}
WORKFLOW = ROOT / ".github/workflows/climate-atlantic-monthly.yml"
GH = "$" + "{{"
VALS = ("amoc_sv", "florida_straits_sv", "ekman_sv", "umo_sv")


class FakeStore:
    def __init__(self):
        self.amoc: dict = {}
        self.sst: dict = {}
        self.writes = 0

    def existing_amoc(self):
        return {m: {c: r[c] for c in VALS} | {"source_version": r["source_version"]} for m, r in self.amoc.items()}

    def existing_sst(self):
        return {k: r["anomaly_c"] for k, r in self.sst.items()}

    def upsert_amoc(self, records):
        self.writes += 1
        for r in records:
            self.amoc[r["obs_month"]] = r
        return len(records)

    def upsert_sst(self, records):
        self.writes += 1
        for r in records:
            self.sst[(r["index_key"], r["obs_month"])] = r
        return len(records)


def run(argv, store=None, fetcher=None, env=None):
    out = io.StringIO()
    code = cli.main(argv, env=ENV if env is None else env, fetcher=fetcher or FixtureFetcher(),
                    store_factory=(lambda u, k: store) if store is not None else None, today=TODAY, out=out)
    return code, out.getvalue()


def new_version_fetcher(edit=None):
    page = download_page("RAPID_transports_v2024-2.nc", "RAPID_layers_v2024-2.nc",
                         "RAPID_transports_v2025-1.nc", "RAPID_layers_v2025-1.nc")
    return FixtureFetcher(override={RAPID_DOWNLOAD_PAGE: page} | rapid_pair("v2025-1", edit=edit or {}))


# ---------- CLI ----------

def test_dry_run_without_key_writes_nothing():
    code, log = run(["--dry-run"], env={})
    assert code == 0, log
    assert "dry_run registros_sst=1892 registros_amoc=248 (nada gravado)" in log and "upsert_ok" not in log
    assert "serie PSL_TNA n=946 1948-01->2026-10 ultimo=+0.69 degC provisorios=3" in log
    assert "serie RAPID_26N versao=v2024-2 n=248 2004-04->2024-11 media=17.10 Sv" in log
    assert "aviso" not in log


def test_dry_run_with_key_only_reads():
    store = FakeStore()
    code, log = run(["--dry-run"], store=store)
    assert code == 0 and store.writes == 0 and "nada gravado" in log


def test_write_then_idempotent_rerun():
    store = FakeStore()
    code, log = run([], store=store)
    assert code == 0 and "upsert_ok sst=1892 amoc=248" in log
    assert len(store.sst) == 1892 and len(store.amoc) == 248
    code, log = run([], store=store)
    assert code == 0 and "bloqueadas=-" in log and "RAPID_26N:novos=0,revisados=0" in log


def test_tna_canary_failure_blocks_tsa_but_not_rapid():
    store = FakeStore()
    fetcher = FixtureFetcher(override={TNA_URL: text(TNA_URL).replace("Climo 1991-2020", "Climo 1951-2000")})
    code, log = run([], store=store, fetcher=fetcher)
    assert code == 1 and "bloqueado canario PSL_TNA" in log and "PSL_TSA bloqueado" in log
    assert store.sst == {} and len(store.amoc) == 248
    assert TSA_URL not in fetcher.calls


def test_tna_fetch_failure_blocks_tsa():
    store = FakeStore()
    code, log = run([], store=store, fetcher=FixtureFetcher(fail={TNA_URL}))
    assert code == 1 and "erro_dados PSL_TNA" in log and store.sst == {} and len(store.amoc) == 248


def test_tsa_failure_still_writes_tna_and_rapid():
    store = FakeStore()
    code, log = run([], store=store, fetcher=FixtureFetcher(fail={TSA_URL}))
    assert code == 1 and {k[0] for k in store.sst} == {"PSL_TNA"} and len(store.amoc) == 248


def test_rapid_failure_still_writes_psl():
    store = FakeStore()
    code, log = run([], store=store, fetcher=FixtureFetcher(fail={rapid_layers_url("v2024-2")}))
    assert code == 1 and "erro_dados RAPID_26N" in log and store.amoc == {} and len(store.sst) == 1892


def test_discovery_failure_falls_back_to_known_version():
    code, log = run(["--dry-run"], env={}, fetcher=FixtureFetcher(fail={RAPID_DOWNLOAD_PAGE}))
    assert code == 0 and "aviso descoberta da versao do RAPID falhou" in log and "versao=v2024-2" in log
    old = download_page("RAPID_transports_v2023-1.nc", "RAPID_layers_v2023-1.nc")
    code, log = run(["--dry-run"], env={}, fetcher=FixtureFetcher(override={RAPID_DOWNLOAD_PAGE: old}))
    assert code == 0 and "mais antiga que v2024-2" in log


def test_new_rapid_version_unreachable_is_data_error():
    page = download_page("RAPID_transports_v2025-1.nc", "RAPID_layers_v2025-1.nc")
    store = FakeStore()
    code, log = run([], store=store, fetcher=FixtureFetcher(override={RAPID_DOWNLOAD_PAGE: page}))
    assert code == 1 and "RAPID_transports_v2025-1.nc" in log and "HTTP 404" in log and store.amoc == {}


def test_new_rapid_version_small_change_is_written():
    store = FakeStore()
    assert run([], store=store)[0] == 0
    fetcher = new_version_fetcher({"amoc_depth_1m": lambda a: np.where(np.arange(a.size) < 3, a + 0.3, a)})
    code, log = run([], store=store, fetcher=fetcher)
    assert code == 0, log
    assert {r["source_version"] for r in store.amoc.values()} == {"v2025-1"}
    assert store.amoc["2004-04-01"]["source_url"] == rapid_transports_url("v2025-1")
    assert "RAPID_26N:novos=0,revisados=3" in log


def test_rapid_rebase_guard_blocks_until_manual_accept():
    store = FakeStore()
    assert run([], store=store)[0] == 0
    code, log = run([], store=store, fetcher=new_version_fetcher({"amoc_depth_1m": lambda a: a + 0.8}))
    assert code == 1 and "bloqueado RAPID_26N: versao nova v2025-1" in log
    assert {r["source_version"] for r in store.amoc.values()} == {"v2024-2"} and len(store.sst) == 1892
    code, log = run(["--accept-rebase"], store=store, fetcher=new_version_fetcher({"amoc_depth_1m": lambda a: a + 0.8}))
    assert code == 0 and {r["source_version"] for r in store.amoc.values()} == {"v2025-1"}


def test_sst_rebase_guard():
    store = FakeStore()
    assert run([], store=store)[0] == 0
    store.sst[("PSL_TNA", "2000-01-01")] = store.sst[("PSL_TNA", "2000-01-01")] | {"anomaly_c": 1.0}
    code, log = run([], store=store)
    assert code == 1 and "bloqueado PSL_TNA: 1 meses antigos mudaram" in log
    assert store.sst[("PSL_TNA", "2000-01-01")]["anomaly_c"] == 1.0
    code, log = run(["--accept-rebase"], store=store)
    assert code == 0 and store.sst[("PSL_TNA", "2000-01-01")]["anomaly_c"] != 1.0


def test_config_errors_and_key_never_printed():
    code, log = run([], env={"SUPABASE_URL": "https://evil.example.co", "SUPABASE_SERVICE_ROLE_KEY": KEY})
    assert code == 2 and "erro_config" in log and KEY not in log
    code, log = run([], env={"SUPABASE_URL": EXPECTED_SUPABASE_URL, "SUPABASE_SERVICE_ROLE_KEY": "anon-key"})
    assert code == 2
    code, log = run([], env={})
    assert code == 2
    code, log = run(["--dry-run"], env={"SUPABASE_URL": "https://evil.example.co", "SUPABASE_SERVICE_ROLE_KEY": KEY})
    assert code == 0 and "dry_run sem leitura do banco" in log and KEY not in log


def test_store_error_message_is_redacted():
    class Leaky(FakeStore):
        def existing_sst(self):
            raise AtlanticStoreError(f"HTTP 500 {KEY}")

    code, log = run([], store=Leaky())
    assert code == 1 and KEY not in log and "[REDACTED]" in log


# ---------- fetch ----------

def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def test_fetch_allowlist_and_https_only():
    assert ALLOWED_HOSTS == {"rapid.ac.uk", "psl.noaa.gov"}
    for bad in ("http://psl.noaa.gov/x", "https://evil.example/x", "https://psl.noaa.gov:8443/x", "https://u@psl.noaa.gov/x",
                "https://www.rapid.ac.uk/x"):
        with pytest.raises(AtlanticFetchError):
            check_url(bad)


def test_fetch_redirect_size_and_encodings():
    with pytest.raises(AtlanticFetchError, match="allowlist"):
        AtlanticFetcher(_client(lambda r: httpx.Response(302, headers={"location": "https://evil.example/x"}))).fetch(TNA_URL)
    hops = []

    def redirect_in(request):
        hops.append(str(request.url))
        if len(hops) == 1:
            return httpx.Response(301, headers={"location": "/data/correlation/other.data"})
        return httpx.Response(200, content=b"ok", headers={"last-modified": "x"})

    f = AtlanticFetcher(_client(redirect_in)).fetch(TNA_URL)
    assert f.text == "ok" and f.url == TNA_URL and hops[1] == "https://psl.noaa.gov/data/correlation/other.data"
    with pytest.raises(AtlanticFetchError, match="HTTP 302"):
        AtlanticFetcher(_client(lambda r: httpx.Response(302, headers={"location": TSA_URL}))).fetch(TNA_URL)
    with pytest.raises(AtlanticFetchError, match="maior"):
        AtlanticFetcher(_client(lambda r: httpx.Response(200, content=b"x" * (MAX_BYTES_TEXT + 1)))).fetch(TNA_URL)
    with pytest.raises(AtlanticFetchError, match="ASCII"):
        _ = AtlanticFetcher(_client(lambda r: httpx.Response(200, content="\u00b0C".encode("latin-1")))).fetch(TNA_URL).text
    page = AtlanticFetcher(_client(lambda r: httpx.Response(200, content="S\u00f8k".encode()))).fetch(RAPID_DOWNLOAD_PAGE)
    assert page.html == "S\u00f8k"
    with pytest.raises(AtlanticFetchError, match="HTTP 500"):
        AtlanticFetcher(_client(lambda r: httpx.Response(500))).fetch(TNA_URL)
    calls = []

    def flaky(request):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectTimeout("t")
        return httpx.Response(200, content=b"ok")

    assert AtlanticFetcher(_client(flaky)).fetch(TNA_URL).text == "ok" and len(calls) == 2


def test_byte_limits_fit_real_payloads():
    assert max_bytes(rapid_transports_url("v2024-2")) == MAX_BYTES_NETCDF > 7_050_022 * 2
    assert max_bytes(RAPID_DOWNLOAD_PAGE) == MAX_BYTES_TEXT == max_bytes(TNA_URL)
    assert len(text(TNA_URL)) < MAX_BYTES_TEXT / 50 and len(text(TSA_URL)) < MAX_BYTES_TEXT / 50


# ---------- store ----------

def test_store_rejects_wrong_target_and_key_format():
    with pytest.raises(AtlanticStoreError):
        SupabaseAtlanticStore(url="https://other.supabase.co", service_key=KEY)
    with pytest.raises(AtlanticStoreError):
        SupabaseAtlanticStore(url=EXPECTED_SUPABASE_URL, service_key="sb_publishable_x")


def test_store_upsert_chunks_headers_and_conflict():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(201)

    store = SupabaseAtlanticStore(url=EXPECTED_SUPABASE_URL, service_key=KEY, client=_client(handler))
    assert store.upsert_sst([{"a": i} for i in range(CHUNK + 1)]) == CHUNK + 1
    assert store.upsert_amoc([{"a": 1}]) == 1
    assert len(seen) == 3
    assert seen[0].url.params["on_conflict"] == "index_key,obs_month"
    assert seen[2].url.params["on_conflict"] == "series_key,obs_month"
    assert seen[0].url.path == "/rest/v1/climate_atlantic_sst_monthly" and seen[2].url.path == "/rest/v1/climate_amoc_monthly"
    for req in seen:
        assert req.headers["apikey"] == KEY and "authorization" not in req.headers
        assert req.headers["prefer"] == "resolution=merge-duplicates,return=minimal"
        assert req.method == "POST"


def test_store_existing_paginates_explicit_columns_and_redacts():
    calls = []

    def handler(request):
        calls.append(request)
        table = request.url.path.rsplit("/", 1)[-1]
        offset = int(request.url.params["offset"])
        if table == "climate_atlantic_sst_monthly":
            n = PAGE if offset == 0 else 2
            rows = [{"index_key": "PSL_TNA", "obs_month": f"{1900 + (offset + i) // 12}-{(offset + i) % 12 + 1:02d}-01", "anomaly_c": 0.1}
                    for i in range(n)]
        else:
            rows = [{"series_key": "RAPID_26N", "obs_month": "2024-11-01", "amoc_sv": 15.0, "florida_straits_sv": 31.0,
                     "ekman_sv": 3.0, "umo_sv": -19.0, "source_version": "v2024-2"}]
        return httpx.Response(200, json=rows)

    store = SupabaseAtlanticStore(url=EXPECTED_SUPABASE_URL, service_key=KEY, client=_client(handler))
    assert len(store.existing_sst()) == PAGE + 2
    assert store.existing_amoc()["2024-11-01"]["source_version"] == "v2024-2"
    assert [c.url.params["offset"] for c in calls] == ["0", str(PAGE), "0"]
    assert calls[0].url.params["select"] == "index_key,obs_month,anomaly_c"
    assert calls[2].url.params["select"] == "series_key,obs_month,amoc_sv,florida_straits_sv,ekman_sv,umo_sv,source_version"
    assert all(c.method == "GET" and "*" not in c.url.params["select"] for c in calls)

    bad = SupabaseAtlanticStore(url=EXPECTED_SUPABASE_URL, service_key=KEY, client=_client(lambda r: httpx.Response(401, text=f"bad {KEY}")))
    with pytest.raises(AtlanticStoreError) as exc:
        bad.existing_sst()
    assert KEY not in str(exc.value) and "[REDACTED]" in str(exc.value)
    row = [{"series_key": "RAPID_26N", "obs_month": "2024-11-01"}]
    incomplete = SupabaseAtlanticStore(url=EXPECTED_SUPABASE_URL, service_key=KEY, client=_client(lambda r: httpx.Response(200, json=row)))
    with pytest.raises(AtlanticStoreError, match="incompleta"):
        incomplete.existing_amoc()


def test_store_source_never_deletes_or_touches_revisions_table():
    src = (ROOT / "sentinela/climate_atlantic/store.py").read_text(encoding="utf-8")
    assert ".delete(" not in src and ".patch(" not in src and "climate_atlantic_revisions" not in src


# ---------- workflow ----------

def test_workflow_contract():
    raw = WORKFLOW.read_text(encoding="utf-8")
    wf = yaml.safe_load(raw)
    on = wf.get("on") or wf.get(True)
    assert [c["cron"] for c in on["schedule"]] == ["29 14 18 * *"]
    inputs = on["workflow_dispatch"]["inputs"]
    assert inputs["dry_run"]["type"] == "boolean" and inputs["dry_run"]["default"] is True
    assert inputs["accept_rebase"]["default"] is False
    assert wf["permissions"] == {"contents": "read"}
    assert wf["concurrency"] == {"group": "sentinela-climate-atlantic-monthly", "cancel-in-progress": False}
    job = wf["jobs"]["atlantic-monthly"]
    assert job["env"]["SUPABASE_SERVICE_ROLE_KEY"] == GH + " secrets.SENTINELA_SUPABASE_SERVICE_KEY }}"
    assert job["env"]["SUPABASE_URL"] == "https://bugnxcgvnnxxfwnzskbm.supabase.co"
    assert "VITE_" not in raw and "EARTHDATA" not in raw and "apt-get" not in raw
    for step in job["steps"]:
        run_ = step.get("run", "")
        assert GH not in run_ and "SERVICE_ROLE_KEY" not in run_ and "set -x" not in run_
    install = next(s for s in job["steps"] if "uv sync" in s.get("run", ""))
    assert "uv==0.11.26" in install["run"] and "uv sync --frozen --no-dev" in install["run"]


def test_workflow_rebase_and_dry_run_only_on_manual_dispatch():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    step = next(s for s in wf["jobs"]["atlantic-monthly"]["steps"] if "climate_atlantic_monthly" in s.get("run", ""))
    run_ = step["run"]
    assert 'if [ "${EVENT_NAME:-}" = "workflow_dispatch" ]; then' in run_
    assert run_.index("workflow_dispatch") < run_.index("--dry-run") < run_.index("--accept-rebase")
    assert run_.count("--accept-rebase") == 1


def test_crons_do_not_collide_with_other_workflows():
    mine = "29 14 18 * *"
    for wf_path in (ROOT / ".github/workflows").glob("*.yml"):
        if wf_path == WORKFLOW:
            continue
        wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        on = wf.get("on") or wf.get(True) or {}
        for c in (on.get("schedule") or []) if isinstance(on, dict) else []:
            assert c["cron"] != mine, wf_path.name


def test_netcdf4_is_locked_and_reads_from_memory():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"netcdf4>=1.7"' in pyproject
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    assert 'name = "netcdf4"\nversion = "1.7.4"' in lock
    assert "netcdf4-1.7.4-cp311-abi3-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl" in lock
    import netCDF4

    assert netCDF4.__version__ == "1.7.4"
