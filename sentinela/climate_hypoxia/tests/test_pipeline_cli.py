"""Trava, CLI (dry-run/gravacao/redacao), allowlist do fetch e contrato do workflow."""

from __future__ import annotations

import hashlib
import io
from datetime import date
from pathlib import Path

import httpx
import pytest

from sentinela.cli import climate_hypoxia_annual as cli
from sentinela.climate_hypoxia.fetch import Fetched, HypoxiaFetcher, HypoxiaFetchError, check_url
from sentinela.climate_hypoxia.pipeline import freshness, guard
from sentinela.climate_hypoxia.sources import GRIIDC_FILE_LIST_URL, griidc_download_url
from sentinela.climate_hypoxia.store import HypoxiaStoreError, SupabaseHypoxiaStore

FIX = Path(__file__).resolve().parent / "fixtures"
ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github/workflows/climate-hypoxia-annual.yml"
TODAY = date(2026, 12, 15)
KEY = "sb_secret_" + "x" * 30
ENV = {"SUPABASE_URL": "https://bugnxcgvnnxxfwnzskbm.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": KEY}


class FakeFetcher:
    """GRIIDC ao vivo simulado. Um valor Exception em overrides e levantado no lugar da resposta."""

    def __init__(self, overrides: dict[str, bytes | Exception] | None = None) -> None:
        self.bodies: dict[str, bytes | Exception] = {
            GRIIDC_FILE_LIST_URL: (FIX / "griidc_file_list_18944.json").read_bytes(),
            griidc_download_url(908311): (FIX / "griidc_O2_area_R4.x264.000-0032.xlsx").read_bytes(),
        } | (overrides or {})
        self.urls: list[str] = []

    def fetch(self, url: str) -> Fetched:
        self.urls.append(url)
        check_url(url)
        body = self.bodies[url]
        if isinstance(body, Exception):
            raise body
        return Fetched(url, body, hashlib.sha256(body).hexdigest(), None)


class FakeStore:
    def __init__(self, existing: dict[int, float] | None = None, fail: bool = False) -> None:
        self.existing = existing or {}
        self.written: list[dict] = []
        self.fail = fail

    def existing_annual(self) -> dict[int, float]:
        return dict(self.existing)

    def upsert_annual(self, records):
        if self.fail:
            raise HypoxiaStoreError(f"upsert: HTTP 500 {KEY}".replace(KEY, "[REDACTED]"))
        self.written.extend(records)
        return len(records)


def _run(argv, store=None, fetcher=None, env=ENV, **kw):
    out = io.StringIO()
    code = cli.main(argv, env=env, fetcher=fetcher or FakeFetcher(), store_factory=(lambda u, k: store) if store is not None else None,
                    today=TODAY, out=out, **kw)
    return code, out.getvalue()


def test_dry_run_reads_but_never_writes():
    store = FakeStore()
    code, log = _run(["--dry-run"], store)
    assert code == 0 and store.written == []
    assert "n=40 1985->2026" in log and "nada gravado" in log and KEY not in log


def test_dry_run_without_key_does_not_touch_db():
    code, log = _run(["--dry-run"], env={})
    assert code == 0 and "nada gravado" in log


def test_real_run_writes_40_rows_with_provenance():
    store = FakeStore()
    code, log = _run([], store)
    assert code == 0 and len(store.written) == 40 and "upsert_ok anual=40" in log
    years = [r["obs_year"] for r in store.written]
    assert years == sorted(years) and 1989 not in years and 2016 not in years
    for r in store.written:
        if r["source_kind"] == "GRIIDC_CC0":
            assert r["source_license"] == "CC0-1.0" and r["source_doi"] == "10.7266/N7GF0RKZ" and r["obs_year"] <= 2014
        else:
            assert r["source_kind"] == "NOAA_RELEASE" and r["source_license"] == "US-Gov-PD" and r["obs_year"] >= 2015
        assert len(r["source_sha256"]) == 64 and r["is_provisional"] is False


def test_real_run_without_key_is_config_error():
    code, log = _run([], env={"SUPABASE_URL": ENV["SUPABASE_URL"]})
    assert code == 2 and "erro_config" in log


def test_revision_blocks_without_accept_rebase_and_passes_with_it():
    store = FakeStore({1985: 9000.0})
    code, log = _run([], store)
    assert code == 1 and store.written == [] and "bloqueado" in log and "accept-rebase" in log
    store2 = FakeStore({1985: 9000.0})
    code2, _ = _run(["--accept-rebase"], store2)
    assert code2 == 0 and len(store2.written) == 40


def test_vanished_year_always_blocks():
    rep = guard([{"obs_year": 1985, "area_km2": 9774.0}], {1985: 9774.0, 1986: 9432.0}, accept_rebase=True)
    assert rep.errors and "sumiu" in rep.errors[0]


def test_live_bad_file_is_only_a_warning_and_vendored_data_is_written():
    fetcher = FakeFetcher({griidc_download_url(908311): b"not a zip"})
    store = FakeStore()
    code, log = _run([], store, fetcher)
    assert code == 0 and len(store.written) == 40
    assert "griidc_ao_vivo: diferente" in log and "aviso" in log


def test_store_error_is_redacted():
    code, log = _run([], FakeStore(fail=True))
    assert code == 1 and KEY not in log


def test_freshness_expects_current_year_after_september():
    recs = [{"obs_year": 2025}]
    assert freshness(recs, date(2026, 8, 15)) == []
    assert freshness(recs, date(2026, 9, 16))


def test_fetch_allowlist_and_redirects():
    for bad in ("http://data.griidc.org/x", "https://evil.example/x", "https://data.griidc.org:444/x", "https://u@data.griidc.org/x"):
        with pytest.raises(HypoxiaFetchError):
            check_url(bad)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/r":
            return httpx.Response(302, headers={"location": "https://evil.example/x"})
        return httpx.Response(200, content=b"ok")

    f = HypoxiaFetcher(client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False))
    assert f.fetch("https://data.griidc.org/ok").body == b"ok"
    with pytest.raises(HypoxiaFetchError, match="allowlist"):
        f.fetch("https://data.griidc.org/r")


def test_store_rejects_wrong_target_and_bad_key():
    with pytest.raises(HypoxiaStoreError):
        SupabaseHypoxiaStore(url="https://other.supabase.co", service_key=KEY)
    with pytest.raises(HypoxiaStoreError):
        SupabaseHypoxiaStore(url=ENV["SUPABASE_URL"], service_key="anon-key")


def test_store_upsert_and_read_use_service_role_server_side():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=[{"system_key": "GULF_LATEX_SHELF", "obs_year": 1985, "area_km2": 9774}])
        return httpx.Response(201)

    s = SupabaseHypoxiaStore(url=ENV["SUPABASE_URL"], service_key=KEY,
                             client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert s.existing_annual() == {1985: 9774.0}
    assert s.upsert_annual([{"obs_year": 1985}]) == 1
    assert "select=system_key%2Cobs_year%2Carea_km2" in str(seen[0].url)
    assert seen[1].url.params["on_conflict"] == "system_key,obs_year"
    assert seen[1].headers["prefer"].startswith("resolution=merge-duplicates")


def test_workflow_contract():
    wf = WORKFLOW.read_text(encoding="utf-8")
    assert "permissions:\n  contents: read" in wf
    assert "secrets.SENTINELA_SUPABASE_SERVICE_KEY" in wf
    assert "default: true\n        type: boolean" in wf  # dry_run padrao true
    assert 'cron: "41 14 15 9 *"' in wf  # anual: 15/09, 11:41 BRT
    assert "python -m sentinela.cli.climate_hypoxia_annual" in wf
    assert "VITE_" not in wf and "echo $SUPABASE" not in wf and "set -x" not in wf
    # Agendado nunca usa accept_rebase.
    assert 'if [ "${EVENT_NAME:-}" = "workflow_dispatch" ]; then' in wf
    others = [p.read_text(encoding="utf-8") for p in WORKFLOW.parent.glob("*.yml") if p != WORKFLOW]
    assert not any('"41 14 15 9 *"' in o for o in others)


# --- Copia versionada do GRIIDC + checagem opcional ao vivo -------------------------------------------

from sentinela.climate_hypoxia import vendored as vendored_mod  # noqa: E402
from sentinela.climate_hypoxia.sources import GRIIDC_VENDORED_SHA256  # noqa: E402

VENDORED_SHA = hashlib.sha256(vendored_mod.VENDORED_XLSX.read_bytes()).hexdigest()
FIXTURE_SHA = hashlib.sha256((FIX / "griidc_O2_area_R4.x264.000-0032.xlsx").read_bytes()).hexdigest()


def test_vendored_file_matches_pin_provenance_and_fixture():
    v = vendored_mod.load_vendored()
    assert v.sha256 == GRIIDC_VENDORED_SHA256 == VENDORED_SHA == FIXTURE_SHA
    assert v.size == 13465
    assert vendored_mod.VENDORED_XLSX.name == "R4.x264.000-0032_O2 area.xlsx"


def _copy_vendored(tmp_path, body: bytes | None = None, provenance: str | None = None):
    x = tmp_path / vendored_mod.VENDORED_XLSX.name
    x.write_bytes(vendored_mod.VENDORED_XLSX.read_bytes() if body is None else body)
    p = tmp_path / "PROVENIENCIA.json"
    p.write_text(vendored_mod.VENDORED_PROVENANCE.read_text(encoding="utf-8") if provenance is None else provenance,
                 encoding="utf-8")
    return {"vendored_xlsx": x, "vendored_provenance": p}


def test_vendored_hash_mismatch_fails_and_writes_nothing(tmp_path):
    tampered = bytearray(vendored_mod.VENDORED_XLSX.read_bytes())
    tampered[-1] ^= 0x01
    store = FakeStore()
    code, log = _run([], store, **_copy_vendored(tmp_path, bytes(tampered)))
    assert code == 1 and store.written == []
    assert "erro_dados" in log and "diferente do esperado" in log


def test_vendored_missing_file_fails(tmp_path):
    kw = _copy_vendored(tmp_path)
    kw["vendored_xlsx"].unlink()
    store = FakeStore()
    code, log = _run([], store, **kw)
    assert code == 1 and store.written == [] and "erro_dados" in log


def test_vendored_provenance_mismatch_fails(tmp_path):
    import json
    meta = json.loads(vendored_mod.VENDORED_PROVENANCE.read_text(encoding="utf-8"))
    meta["sha256"] = "0" * 64
    store = FakeStore()
    code, log = _run([], store, **_copy_vendored(tmp_path, provenance=json.dumps(meta)))
    assert code == 1 and store.written == [] and "proveniencia" in log


def test_live_403_continues_with_vendored_file():
    err = HypoxiaFetchError(f"{GRIIDC_FILE_LIST_URL}: HTTP 403")
    fetcher = FakeFetcher({GRIIDC_FILE_LIST_URL: err})
    store = FakeStore()
    code, log = _run([], store, fetcher)
    assert code == 0 and len(store.written) == 40
    assert "griidc_ao_vivo: indisponivel (HTTP 403)" in log and "erro_dados" not in log
    assert {r["source_sha256"] for r in store.written if r["source_kind"] == "GRIIDC_CC0"} == {VENDORED_SHA}


def test_live_download_403_or_network_error_continues():
    for err, why in ((HypoxiaFetchError(f"{griidc_download_url(908311)}: HTTP 403"), "HTTP 403"),
                     (HypoxiaFetchError(f"{GRIIDC_FILE_LIST_URL}: falha de rede (ConnectError)"), "falha de rede")):
        fetcher = FakeFetcher({griidc_download_url(908311) if "download" in str(err) else GRIIDC_FILE_LIST_URL: err})
        code, log = _run(["--dry-run"], None, fetcher, env={})
        assert code == 0 and f"griidc_ao_vivo: indisponivel ({why})" in log and "nada gravado" in log


def test_live_listing_out_of_contract_continues():
    fetcher = FakeFetcher({GRIIDC_FILE_LIST_URL: b"<html>challenge</html>"})
    code, log = _run(["--dry-run"], None, fetcher, env={})
    assert code == 0 and "griidc_ao_vivo: indisponivel (resposta fora do contrato)" in log


def _changed_xlsx() -> bytes:
    import zipfile
    src = zipfile.ZipFile(io.BytesIO(vendored_mod.VENDORED_XLSX.read_bytes()))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                data = data.replace(b"<v>9774</v>", b"<v>9775</v>")
            dst.writestr(item, data)
    return buf.getvalue()


def test_live_different_hash_warns_without_changing_data():
    changed = _changed_xlsx()
    assert hashlib.sha256(changed).hexdigest() != VENDORED_SHA
    fetcher = FakeFetcher({griidc_download_url(908311): changed})
    store = FakeStore()
    code, log = _run([], store, fetcher)
    assert code == 0 and "griidc_ao_vivo: diferente" in log and "revisar" in log
    by = {r["obs_year"]: r for r in store.written}
    assert by[1985]["area_km2"] == 9774.0  # valor da copia versionada, nao o do arquivo ao vivo
    assert by[1985]["source_sha256"] == VENDORED_SHA


def test_live_equal_reports_igual_and_sha_is_parsed_file_hash():
    store = FakeStore()
    code, log = _run([], store)
    assert code == 0 and "griidc_ao_vivo: igual" in log
    griidc = [r for r in store.written if r["source_kind"] == "GRIIDC_CC0"]
    assert len(griidc) == 29 and {r["source_sha256"] for r in griidc} == {FIXTURE_SHA}
    assert {r["source_url"] for r in griidc} == {"https://data.griidc.org/data/R4.x264.000:0032"}


def test_offline_skips_live_check_entirely():
    class Boom:
        def fetch(self, url):
            raise AssertionError("nao deveria consultar a rede")

    code, log = _run(["--dry-run", "--offline"], None, Boom(), env={})
    assert code == 0 and "griidc_ao_vivo: desligado" in log and "nada gravado" in log


def test_real_fetcher_403_response_continues():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, content=b"blocked")

    f = HypoxiaFetcher(client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False))
    store = FakeStore()
    code, log = _run([], store, f)
    assert code == 0 and len(store.written) == 40 and "griidc_ao_vivo: indisponivel (HTTP 403)" in log
