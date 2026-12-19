from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from sentinela.cli import run_operational
from sentinela.real_signals import RealSignalRun, RunResult

FAKE_SECRET_MESSAGE = (
    "sb_secret_FAKE_TOKEN_abc123 "
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payload.sig "
    "Bearer super-secret-token "
    "https://example.supabase.co/rest/v1/rpc?apikey=sb_secret_FAKE "
    "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payload.sig"
)
FAKE_SECRET_FRAGMENTS = (
    "sb_secret_FAKE_TOKEN_abc123",
    "sb_secret_FAKE",
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
    "Bearer super-secret-token",
    "https://example.supabase.co/rest/v1/rpc?apikey=sb_secret_FAKE",
    FAKE_SECRET_MESSAGE,
)


def _complete_run() -> RealSignalRun:
    now = datetime(2026, 10, 10, tzinfo=timezone.utc)

    return RealSignalRun(
        collections=(),
        events=(),
        signals=(),
        result=RunResult(
            run_id="8162c41d-cc89-4b4d-bc5e-fac79cb73aee",
            started_at=now,
            completed_at=now,
            requested_sources=run_operational.ACTIVATION_SOURCES,
            consulted_sources=run_operational.ACTIVATION_SOURCES,
            supporting_sources=(),
            successful_sources=run_operational.ACTIVATION_SOURCES,
            failed_sources=(),
            records_received=0,
            events_produced=0,
            signals_produced=0,
            signals_eligible=0,
            signals_persisted=0,
        ),
    )


def test_activation_source_set_is_exact_and_deferred_is_excluded():
    assert run_operational.ACTIVATION_SOURCES == (
        "cmr",
        "usgs",
        "openmeteo-weather",
        "openmeteo-marine",
        "nws-alerts",
        "donki",
        "noaa-coops",
        "noaa-ndbc",
        "usgs-volcano",
        "gvp",
        "gdelt",
        "firms",
    )

    assert set(run_operational.ACTIVATION_SOURCES).isdisjoint(
        run_operational.DEFERRED_SOURCES
    )

    assert set(run_operational.DEFERRED_SOURCES) == {
        "acled",
        "cams",
        "merra2",
    }


def test_run_once_uses_canonical_path_and_exact_sources(
    monkeypatch,
    tmp_path,
):
    calls = {}
    audit_store = object()
    canonical_store = object()
    settings = SimpleNamespace(timeout_seconds=30.0)

    monkeypatch.setattr(
        run_operational,
        "_load_environment",
        lambda path: {
            "SENTINELA_SUPABASE_URL": run_operational.EXPECTED_SUPABASE_URL,
            "SENTINELA_SUPABASE_SERVICE_KEY": "sb_secret_test",
            "SENTINELA_FIRMS_MAP_KEY": "firms-test",
        },
    )

    monkeypatch.setattr(
        run_operational.RealSignalSettings,
        "from_env",
        lambda: settings,
    )

    @contextmanager
    def guard(**kwargs):
        calls["guard"] = kwargs
        yield

    def audit_factory(**kwargs):
        calls["audit_factory"] = kwargs
        return audit_store

    def canonical_factory(**kwargs):
        calls["canonical_factory"] = kwargs
        return canonical_store

    def fake_run(**kwargs):
        calls["run"] = kwargs
        return _complete_run()

    run = run_operational.run_once(
        env_file=tmp_path / ".env",
        lock_file=tmp_path / "runner.lock",
        guard=guard,
        run_fn=fake_run,
        audit_store_factory=audit_factory,
        canonical_store_factory=canonical_factory,
    )

    assert run.result.status == "complete"

    assert calls["guard"]["url"] == run_operational.EXPECTED_SUPABASE_URL

    assert calls["run"]["sources"] == run_operational.ACTIVATION_SOURCES

    assert calls["run"]["event_store"] is None
    assert calls["run"]["store"] is None
    assert calls["run"]["audit_store"] is audit_store
    assert calls["run"]["canonical_store"] is canonical_store
    assert calls["run"]["audit_mode"] == "persist"

    assert calls["run"]["audit_initiated_by"] == run_operational.INITIATED_BY


def test_main_without_execute_is_non_mutating(
    monkeypatch,
    capsys,
):
    monkeypatch.setattr(
        run_operational,
        "run_once",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("must not run")),
    )

    assert run_operational.main([]) == 2

    output = capsys.readouterr().out

    assert "O4C_OPERATIONAL_EXECUTION_GATE=HOLD" in output
    assert "O4C_OPERATIONAL_RUN_EXECUTED=NO" in output


def test_scheduler_source_parser_contract():
    import argparse

    import pytest

    from sentinela.cli import run_operational as operational

    assert operational._parse_sources(
        "gdelt,usgs"
    ) == ("gdelt", "usgs")

    with pytest.raises(argparse.ArgumentTypeError):
        operational._parse_sources("")

    with pytest.raises(argparse.ArgumentTypeError):
        operational._parse_sources("gdelt,not-a-source")

    with pytest.raises(argparse.ArgumentTypeError):
        operational._parse_sources("gdelt,gdelt")


def test_scheduler_cli_contract():
    from sentinela.cli import run_operational as operational

    args = operational._parser().parse_args(
        [
            "--execute",
            "--sources",
            "gdelt,usgs",
            "--job-timeout-seconds",
            "17",
        ]
    )

    assert args.execute is True
    assert args.sources == ("gdelt", "usgs")
    assert args.job_timeout_seconds == 17

    defaults = operational._parser().parse_args([])

    assert defaults.sources == operational.ACTIVATION_SOURCES
    assert (
        defaults.job_timeout_seconds
        == operational.DEFAULT_JOB_TIMEOUT_SECONDS
        == 900
    )


def test_job_timeout_is_operational_error():
    import time

    import pytest

    from sentinela.cli import run_operational as operational

    assert issubclass(
        operational.OperationalJobTimeout,
        operational.OperationalRunnerError,
    )

    with pytest.raises(operational.OperationalJobTimeout):
        with operational._job_timeout(1):
            time.sleep(2)


def _cli_args(tmp_path, *, sources: str = "usgs") -> list[str]:
    return [
        "--execute",
        "--env-file",
        str(tmp_path / ".env"),
        "--lock-file",
        str(tmp_path / "runner.lock"),
        "--sources",
        sources,
        "--job-timeout-seconds",
        "30",
    ]


def _patch_run_once_dependencies(
    monkeypatch,
    *,
    run_fn,
    guard=None,
    seismic_events=(),
    generate_and_persist=None,
):
    monkeypatch.setattr(
        run_operational,
        "_load_environment",
        lambda path: {
            "SENTINELA_SUPABASE_URL": run_operational.EXPECTED_SUPABASE_URL,
            "SENTINELA_SUPABASE_SERVICE_KEY": "sb_secret_test",
            "SENTINELA_FIRMS_MAP_KEY": "firms-test",
        },
    )
    monkeypatch.setattr(
        run_operational.RealSignalSettings,
        "from_env",
        lambda: SimpleNamespace(timeout_seconds=30.0),
    )

    @contextmanager
    def default_guard(**kwargs):
        yield

    real_run_once = run_operational.run_once

    def wrapped_run_once(**kwargs):
        return real_run_once(
            **kwargs,
            guard=guard or default_guard,
            run_fn=run_fn,
            audit_store_factory=lambda **factory_kwargs: object(),
            canonical_store_factory=lambda **factory_kwargs: object(),
            seismic_editorial_store_factory=lambda **factory_kwargs: object(),
        )

    monkeypatch.setattr(run_operational, "run_once", wrapped_run_once)
    monkeypatch.setattr(
        run_operational,
        "select_hourly_usgs_events",
        lambda run: tuple(seismic_events),
    )
    if generate_and_persist is not None:
        monkeypatch.setattr(
            run_operational,
            "generate_and_persist",
            generate_and_persist,
        )


def _assert_hold_output(output: str, *, error_type: str, error_stage: str) -> None:
    assert "O4C_OPERATIONAL_RUN=HOLD" in output
    assert "O4C_OPERATIONAL_RUN_EXECUTED=UNKNOWN_OR_NO" in output
    assert "O4C_AUTOMATIC_RETRY=NO" in output
    assert f"O4C_HOLD_ERROR_TYPE={error_type}" in output
    assert f"O4C_HOLD_ERROR_STAGE={error_stage}" in output


def _assert_secret_free(captured) -> None:
    combined = f"{captured.out}\n{captured.err}"
    for fragment in FAKE_SECRET_FRAGMENTS:
        assert fragment not in combined
    assert "operational env file is missing" not in combined
    assert "scientific persistence failed" not in combined


def test_main_hold_reports_env_loading_stage_without_exception_message(
    tmp_path,
    capsys,
):
    exit_code = run_operational.main(_cli_args(tmp_path))
    captured = capsys.readouterr()

    assert exit_code == 1
    _assert_hold_output(
        captured.out,
        error_type="OperationalRunnerError",
        error_stage="env_loading",
    )
    _assert_secret_free(captured)


def test_main_hold_reports_concurrency_guard_stage(
    monkeypatch,
    tmp_path,
    capsys,
):
    @contextmanager
    def failing_guard(**kwargs):
        raise RuntimeError(FAKE_SECRET_MESSAGE)
        yield

    _patch_run_once_dependencies(
        monkeypatch,
        run_fn=lambda **kwargs: _complete_run(),
        guard=failing_guard,
    )

    exit_code = run_operational.main(_cli_args(tmp_path))
    captured = capsys.readouterr()

    assert exit_code == 1
    _assert_hold_output(
        captured.out,
        error_type="RuntimeError",
        error_stage="concurrency_guard",
    )
    _assert_secret_free(captured)


def test_main_hold_propagates_orchestrator_stage_and_http_error_type(
    monkeypatch,
    tmp_path,
    capsys,
):
    def failing_run(**kwargs):
        error = httpx.HTTPError(FAKE_SECRET_MESSAGE)
        error.error_stage = "collection"
        raise error

    _patch_run_once_dependencies(monkeypatch, run_fn=failing_run)

    exit_code = run_operational.main(_cli_args(tmp_path, sources="gdelt"))
    captured = capsys.readouterr()

    assert exit_code == 1
    _assert_hold_output(
        captured.out,
        error_type="HTTPError",
        error_stage="collection",
    )
    _assert_secret_free(captured)


def test_main_hold_reports_seismic_editorial_stage(
    monkeypatch,
    tmp_path,
    capsys,
):
    def exploding_persist(*args, **kwargs):
        raise RuntimeError(FAKE_SECRET_MESSAGE)

    _patch_run_once_dependencies(
        monkeypatch,
        run_fn=lambda **kwargs: _complete_run(),
        seismic_events=(object(),),
        generate_and_persist=exploding_persist,
    )

    exit_code = run_operational.main(_cli_args(tmp_path, sources="usgs"))
    captured = capsys.readouterr()

    assert exit_code == 1
    _assert_hold_output(
        captured.out,
        error_type="RuntimeError",
        error_stage="seismic_editorial",
    )
    _assert_secret_free(captured)


def test_main_hold_rejects_unallowlisted_stage_and_secret_type_name(
    monkeypatch,
    tmp_path,
    capsys,
):
    def failing_run(**kwargs):
        error = RuntimeError(FAKE_SECRET_MESSAGE)
        error.error_stage = FAKE_SECRET_MESSAGE
        raise error

    _patch_run_once_dependencies(monkeypatch, run_fn=failing_run)

    exit_code = run_operational.main(_cli_args(tmp_path, sources="gdelt"))
    captured = capsys.readouterr()

    assert exit_code == 1
    _assert_hold_output(
        captured.out,
        error_type="RuntimeError",
        error_stage="orchestrator",
    )
    _assert_secret_free(captured)


def test_main_lease_held_path_is_unchanged(
    monkeypatch,
    tmp_path,
    capsys,
):
    def leased_run_once(**kwargs):
        raise run_operational.OperationalLeaseHeld(FAKE_SECRET_MESSAGE)

    monkeypatch.setattr(run_operational, "run_once", leased_run_once)

    exit_code = run_operational.main(_cli_args(tmp_path))
    captured = capsys.readouterr()

    assert exit_code == 3
    assert "O4C_REMOTE_CONCURRENCY_GUARD=HELD" in captured.out
    assert "O4C_OPERATIONAL_RUN_EXECUTED=NO" in captured.out
    assert "O4C_OPERATIONAL_RUN=HOLD" not in captured.out
    _assert_secret_free(captured)
