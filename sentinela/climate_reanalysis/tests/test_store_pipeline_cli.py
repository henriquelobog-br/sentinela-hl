from __future__ import annotations

import io
from datetime import date, datetime, timezone
from pathlib import Path

import httpx
import numpy as np
import pytest

from sentinela.cli import climate_merra2_monthly as cli
from sentinela.cli.run_operational import EXPECTED_SUPABASE_URL as RUNNER_URL
from sentinela.climate_reanalysis.catalog import COLLECTIONS, REGIONS
from sentinela.climate_reanalysis.cmr import CmrError, Granule
from sentinela.climate_reanalysis.earthdata import EarthdataError
from sentinela.climate_reanalysis.pipeline import attach_baselines, compute_rows
from sentinela.climate_reanalysis.store import EXPECTED_SUPABASE_URL, ClimateStoreError, SupabaseClimateStore
from sentinela.climate_reanalysis.tests.helpers import LAT, uniform, write_merra2

TOKEN = "EDL-SYNTHETIC-TOKEN-ffff"
KEY = "sb_secret_SYNTHETIC_KEY_0000"
TAG = {"M2TMNXSLV": "slv", "M2TMNXFLX": "flx", "M2TMNXAER": "aer"}


def granules(ym="2026-10"):
    out = {}
    for short, c in COLLECTIONS.items():
        name = f"MERRA2_400.tavgM_2d_{TAG[short]}_Nx.{ym.replace('-', '')}.nc4"
        out[short] = Granule(short, c.concept_id, name, ym,
                             f"https://data.gesdisc.earthdata.nasa.gov/data/MERRA2_MONTHLY/{short}.5.12.4/{ym[:4]}/{name}",
                             datetime(2026, 11, 25, 3, 47, tzinfo=timezone.utc))
    return out


def synthetic_files(tmp: Path, ym="2026-10"):
    begin = f"{ym}-01"
    return {
        "M2TMNXSLV": write_merra2(tmp / "slv.nc4", {"T2M": (uniform(300.0), "K")}, begin=begin),
        "M2TMNXFLX": write_merra2(tmp / "flx.nc4", {"PRECTOTCORR": (uniform(2.0e-5), "kg m-2 s-1")}, begin=begin),
        "M2TMNXAER": write_merra2(tmp / "aer.nc4", {"DUEXTTAU": (uniform(0.1), "1"), "TOTEXTTAU": (uniform(0.25), "1")}, begin=begin),
    }


def test_store_url_matches_operational_runner():
    assert EXPECTED_SUPABASE_URL == RUNNER_URL


def test_compute_rows_all_regions_variables(tmp_path):
    res = compute_rows("2026-10", granules(), synthetic_files(tmp_path))
    assert len(res.rows) == len(REGIONS) * 4 and res.rejected == []
    by = {(r.region_key, r.variable): r for r in res.rows}
    assert by[("amazon", "T2M")].value == pytest.approx(26.85, abs=1e-4)
    assert by[("global", "PRECTOTCORR")].value == pytest.approx(1.728, abs=1e-6)
    assert by[("sahara_dust_corridor", "DUEXTTAU")].unit == "1"
    r = by[("global", "T2M")]
    assert r.total_cells == 361 * 576 and r.area_weighted is True
    assert r.collection == "M2TMNXSLV" and r.collection_version == "5.12.4" and r.doi == "10.5067/AP1B0BA5PD2K"
    assert r.baseline_mean is None and r.anomaly is None and r.baseline_period is None


def test_low_coverage_region_is_rejected_not_invented(tmp_path):
    files = synthetic_files(tmp_path)
    data = uniform(300.0)
    amazon = (LAT >= -15) & (LAT <= 5)
    data[amazon, :] = np.nan
    files["M2TMNXSLV"] = write_merra2(tmp_path / "slv2.nc4", {"T2M": (data, "K")})
    res = compute_rows("2026-10", granules(), files)
    assert ("amazon", "T2M") not in {(r.region_key, r.variable) for r in res.rows}
    assert any(x.startswith("amazon/T2M") for x in res.rejected)


class Baseline:
    def __init__(self, n):
        self.n = n

    def baseline_values(self, region_key, variable, month):
        assert month == 10
        return [20.0 + i * 0.1 for i in range(self.n)]


def test_baseline_null_until_25_years_then_anomaly(tmp_path):
    res = compute_rows("2026-10", granules(), synthetic_files(tmp_path))
    attach_baselines(res, Baseline(24))
    assert all(r.anomaly is None and r.baseline_period is None for r in res.rows)
    attach_baselines(res, Baseline(30))
    r = res.rows[0]
    assert r.baseline_period == "1991-2020"
    assert r.baseline_mean == pytest.approx(21.45)
    assert r.anomaly == pytest.approx(r.value - 21.45)


def test_store_upsert_and_baseline_requests():
    seen = []

    def handler(req):
        seen.append(req)
        if req.method == "GET":
            return httpx.Response(200, json=[{"year_month": "1991-10-01", "value": 1.0}, {"year_month": "1992-10-01", "value": 3.0}])
        return httpx.Response(201)

    store = SupabaseClimateStore(url=EXPECTED_SUPABASE_URL, service_key=KEY, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert store.upsert([{"a": 1}]) == 1
    post = seen[0]
    assert post.url.path == "/rest/v1/climate_merra2_monthly"
    assert post.url.params["on_conflict"] == "year_month,region_key,variable"
    assert "merge-duplicates" in post.headers["prefer"]
    assert post.headers["apikey"] == KEY and "authorization" not in post.headers
    assert sorted(store.baseline_values("global", "T2M", 10)) == [1.0, 3.0]
    q = seen[1].url.params["year_month"]
    assert q.startswith("in.(1991-10-01,") and q.endswith("2020-10-01)") and q.count(",") == 29


def test_store_rejects_wrong_target_and_redacts_key():
    with pytest.raises(ClimateStoreError):
        SupabaseClimateStore(url="https://evil.supabase.co", service_key=KEY)
    with pytest.raises(ClimateStoreError):
        SupabaseClimateStore(url=EXPECTED_SUPABASE_URL, service_key="anon-key")
    store = SupabaseClimateStore(url=EXPECTED_SUPABASE_URL, service_key=KEY,
                                 client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(400, text=f"bad {KEY}"))))
    with pytest.raises(ClimateStoreError) as exc:
        store.upsert([{"a": 1}])
    assert KEY not in str(exc.value)


class FakeCmr:
    def latest(self, c):
        return granules()[c.short_name]

    def for_month(self, c, ym):
        return granules(ym)[c.short_name]


class FakeDownloader:
    def __init__(self, tmp):
        self.tmp = tmp

    def download(self, url, dest):
        short = url.split("/MERRA2_MONTHLY/")[1].split(".")[0]
        yyyymm = url.rsplit(".", 2)[1]
        src = synthetic_files(self.tmp, f"{yyyymm[:4]}-{yyyymm[4:]}")[short]
        dest.write_bytes(src.read_bytes())
        return type("R", (), {"bytes": dest.stat().st_size})()


class FakeStore:
    def __init__(self):
        self.records = []

    def baseline_values(self, *a):
        return []

    def upsert(self, recs):
        self.records.extend(recs)
        return len(recs)


def run(argv, tmp_path, env=None, store=None):
    out = io.StringIO()
    env = {"SENTINELA_EARTHDATA_TOKEN": TOKEN, "SUPABASE_URL": EXPECTED_SUPABASE_URL, "SUPABASE_SERVICE_ROLE_KEY": KEY} if env is None else env
    code = cli.main(argv, env=env, cmr=FakeCmr(), downloader_factory=lambda t: FakeDownloader(tmp_path),
                    store_factory=(lambda u, k: store) if store else None, today=date(2026, 12, 13), out=out)
    return code, out.getvalue()


def test_cli_persist_end_to_end(tmp_path):
    store = FakeStore()
    code, out = run(["--year-month", "2026-10"], tmp_path, store=store)
    assert code == 0, out
    assert len(store.records) == 32
    assert all(r["year_month"] == "2026-10-01" and r["anomaly"] is None for r in store.records)
    assert TOKEN not in out and KEY not in out


def test_cli_dry_run_writes_nothing(tmp_path):
    code, out = run(["--dry-run"], tmp_path, env={"SENTINELA_EARTHDATA_TOKEN": TOKEN})
    assert code == 0 and "dry_run year_month=2026-10 rows=32" in out
    assert TOKEN not in out


def test_cli_missing_token_and_bad_args(tmp_path):
    code, out = run(["--dry-run"], tmp_path, env={})
    assert code == cli.EXIT_AUTH and "ausente" in out
    assert run(["--year-month", "2026-13", "--dry-run"], tmp_path)[0] == cli.EXIT_CONFIG
    assert run(["--year-month", "1991-01", "--through-year-month", "1994-12", "--dry-run"], tmp_path)[0] == cli.EXIT_CONFIG
    code, out = run(["--year-month", "2026-10"], tmp_path, env={"SENTINELA_EARTHDATA_TOKEN": TOKEN, "SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": KEY})
    assert code == cli.EXIT_CONFIG and KEY not in out


def test_cli_redacts_secrets_from_unexpected_errors(tmp_path):
    class Boom:
        def download(self, url, dest):
            raise RuntimeError(f"leak {TOKEN} {KEY}")

    out = io.StringIO()
    code = cli.main(["--year-month", "2026-10"], env={"SENTINELA_EARTHDATA_TOKEN": TOKEN, "SUPABASE_URL": EXPECTED_SUPABASE_URL, "SUPABASE_SERVICE_ROLE_KEY": KEY},
                    cmr=FakeCmr(), downloader_factory=lambda t: Boom(), store_factory=lambda u, k: FakeStore(),
                    today=date(2026, 12, 13), out=out)
    assert code == cli.EXIT_DATA
    assert TOKEN not in out.getvalue() and KEY not in out.getvalue() and "[REDACTED]" in out.getvalue()


def test_cli_range_months():
    assert cli._months("2025-11", "2026-02") == ["2025-11", "2025-12", "2026-01", "2026-02"]


def test_compute_rows_warns_and_counts_masked_aerosol_outliers(tmp_path):
    files = synthetic_files(tmp_path)
    tot = uniform(0.25)
    tot[50, 50] = 99.0
    tot[300, 400] = 11.0
    files["M2TMNXAER"] = write_merra2(tmp_path / "aer2.nc4", {"DUEXTTAU": (uniform(0.1), "1"), "TOTEXTTAU": (tot, "1")})
    res = compute_rows("2026-10", granules(), files)
    assert len(res.rows) == len(REGIONS) * 4 and res.rejected == []
    assert len(res.warnings) == 1 and res.warnings[0].startswith("TOTEXTTAU: 2 celula(s)")
    by = {(r.region_key, r.variable): r for r in res.rows}
    g = by[("global", "TOTEXTTAU")]
    assert g.valid_cells == 361 * 576 - 2 and g.total_cells == 361 * 576
    assert g.value == pytest.approx(0.25, abs=1e-6)
    assert by[("global", "DUEXTTAU")].valid_cells == 361 * 576


def test_cli_logs_warning_and_persists_month_with_masked_aerosol_outliers(tmp_path):
    class OutlierDownloader(FakeDownloader):
        def download(self, url, dest):
            if "/M2TMNXAER." not in url:
                return super().download(url, dest)
            tot = uniform(0.25)
            tot[10, 10] = 77.0
            tot[20, 20] = 15.0
            src = write_merra2(self.tmp / "aer_outlier.nc4", {"DUEXTTAU": (uniform(0.1), "1"), "TOTEXTTAU": (tot, "1")})
            dest.write_bytes(src.read_bytes())
            return type("R", (), {"bytes": dest.stat().st_size})()

    store, out = FakeStore(), io.StringIO()
    env = {"SENTINELA_EARTHDATA_TOKEN": TOKEN, "SUPABASE_URL": EXPECTED_SUPABASE_URL, "SUPABASE_SERVICE_ROLE_KEY": KEY}
    code = cli.main(["--year-month", "2026-10"], env=env, cmr=FakeCmr(), downloader_factory=lambda t: OutlierDownloader(tmp_path),
                    store_factory=lambda u, k: store, today=date(2026, 12, 13), out=out)
    text = out.getvalue()
    assert code == 0, text
    assert "aviso 2026-10 TOTEXTTAU: 2 celula(s) fora da faixa fisica mascarada(s) (minimo 15, maximo 77)" in text
    assert len(store.records) == 32
    g = next(r for r in store.records if r["region_key"] == "global" and r["variable"] == "TOTEXTTAU")
    assert g["valid_cells"] == 361 * 576 - 2 and g["total_cells"] == 361 * 576
    assert TOKEN not in text and KEY not in text


# --- modo agendado (--scheduled) ---------------------------------------------------------------


class PublishingCmr(FakeCmr):
    """CMR sintetico: so conhece granulos ate latest (inclusive)."""

    def __init__(self, latest="2026-10"):
        self.latest_ym = latest

    def latest(self, c):
        return granules(self.latest_ym)[c.short_name]

    def for_month(self, c, ym):
        if ym > self.latest_ym:
            raise CmrError(f"{c.short_name} ainda sem granulo publicado para {ym}")
        return granules(ym)[c.short_name]


def run_scheduled(argv, tmp_path, *, today, cmr, store, downloader=None):
    out = io.StringIO()
    env = {"SENTINELA_EARTHDATA_TOKEN": TOKEN, "SUPABASE_URL": EXPECTED_SUPABASE_URL, "SUPABASE_SERVICE_ROLE_KEY": KEY}
    code = cli.main(argv, env=env, cmr=cmr, downloader_factory=lambda t: downloader or FakeDownloader(tmp_path),
                    store_factory=lambda u, k: store, today=today, out=out)
    return code, out.getvalue()


def test_previous_months_wraps_year():
    assert cli._previous_months(date(2026, 12, 22), 2) == ["2026-10", "2026-11"]
    assert cli._previous_months(date(2027, 1, 28), 2) == ["2026-11", "2026-12"]


def test_scheduled_targets_two_previous_months_and_is_idempotent(tmp_path):
    store = FakeStore()
    code, out = run_scheduled(["--scheduled"], tmp_path, today=date(2026, 12, 22), cmr=PublishingCmr("2026-11"), store=store)
    assert code == 0, out
    assert "agendado meses_alvo=2026-10,2026-11" in out
    assert sorted({r["year_month"] for r in store.records}) == ["2026-10-01", "2026-11-01"]
    assert len(store.records) == 64
    first = {(r["year_month"], r["region_key"], r["variable"]): r["value"] for r in store.records}
    store2 = FakeStore()
    code, out = run_scheduled(["--scheduled"], tmp_path, today=date(2026, 12, 28), cmr=PublishingCmr("2026-11"), store=store2)
    assert code == 0, out
    assert {(r["year_month"], r["region_key"], r["variable"]): r["value"] for r in store2.records} == first


def test_scheduled_unpublished_previous_month_succeeds_without_writing_it(tmp_path):
    store = FakeStore()
    code, out = run_scheduled(["--scheduled"], tmp_path, today=date(2026, 12, 22), cmr=PublishingCmr("2026-10"), store=store)
    assert code == 0, out
    assert "agendado_nao_publicado year_month=2026-11" in out
    assert {r["year_month"] for r in store.records} == {"2026-10-01"} and len(store.records) == 32
    assert "erro_dados" not in out


def test_scheduled_download_404_is_not_published_yet(tmp_path):
    class NotFound(FakeDownloader):
        def download(self, url, dest):
            if ".202611." in url:
                raise EarthdataError("HTTP 404 em data.gesdisc.earthdata.nasa.gov")
            return super().download(url, dest)

    store = FakeStore()
    code, out = run_scheduled(["--scheduled"], tmp_path, today=date(2026, 12, 28), cmr=PublishingCmr("2026-11"),
                              store=store, downloader=NotFound(tmp_path))
    assert code == 0, out
    assert "agendado_nao_publicado year_month=2026-11" in out
    assert {r["year_month"] for r in store.records} == {"2026-10-01"}


def test_scheduled_other_errors_still_fail(tmp_path):
    class Broken(FakeCmr):
        def for_month(self, c, ym):
            raise CmrError("CMR respondeu HTTP 503")

    store = FakeStore()
    code, out = run_scheduled(["--scheduled"], tmp_path, today=date(2026, 12, 22), cmr=Broken(), store=store)
    assert code == cli.EXIT_DATA and "erro_dados" in out and store.records == []

    class ServerError(FakeDownloader):
        def download(self, url, dest):
            raise EarthdataError("HTTP 500 em data.gesdisc.earthdata.nasa.gov")

    code, out = run_scheduled(["--scheduled"], tmp_path, today=date(2026, 12, 22), cmr=PublishingCmr("2026-11"),
                              store=store, downloader=ServerError(tmp_path))
    assert code == cli.EXIT_DATA and "agendado_nao_publicado" not in out and store.records == []


def test_manual_missing_month_still_fails(tmp_path):
    store = FakeStore()
    code, out = run_scheduled(["--year-month", "2026-11"], tmp_path, today=date(2026, 12, 22),
                              cmr=PublishingCmr("2026-10"), store=store)
    assert code == cli.EXIT_DATA and "erro_dados" in out and store.records == []


def test_scheduled_rejects_explicit_month(tmp_path):
    code, out = run_scheduled(["--scheduled", "--year-month", "2026-10"], tmp_path, today=date(2026, 12, 22),
                              cmr=PublishingCmr(), store=FakeStore())
    assert code == cli.EXIT_CONFIG and "erro_config" in out


def test_incomplete_month_is_never_written(tmp_path):
    class LowCoverage(FakeDownloader):
        def download(self, url, dest):
            if "/M2TMNXSLV." not in url:
                return super().download(url, dest)
            data = uniform(300.0)
            data[(LAT >= -15) & (LAT <= 5), :] = np.nan
            src = write_merra2(self.tmp / "slv_low.nc4", {"T2M": (data, "K")})
            dest.write_bytes(src.read_bytes())
            return type("R", (), {"bytes": dest.stat().st_size})()

    for argv in (["--year-month", "2026-10"], ["--scheduled"]):
        store = FakeStore()
        code, out = run_scheduled(argv, tmp_path, today=date(2026, 12, 22), cmr=PublishingCmr("2026-11"),
                                  store=store, downloader=LowCoverage(tmp_path))
        assert code == cli.EXIT_DATA, out
        assert "rejeitado amazon/T2M" in out and "nao_gravado" in out
        assert store.records == []
