"""Permanent degraded operational runner for canonical real-signal ingestion.

O4-C1 deliberately remains fail-closed until a server-side concurrency
lease/guard is installed in a later gate.
"""

from __future__ import annotations

import argparse
import fcntl
import os
import signal
import stat
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator
from uuid import uuid4

import httpx
from dotenv import dotenv_values

from sentinela.persistence import (
    SupabaseCanonicalProvenanceStore,
    SupabasePipelineRunAuditStore,
    safe_error_type,
)
from sentinela.real_signals import RealSignalRun, RealSignalSettings, run_real_signals
from sentinela.seismic_editorial.operational import (
    SupabaseSeismicEditorialStore,
    generate_and_persist,
    select_hourly_usgs_events,
)


ACTIVATION_SOURCES = (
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

DEFERRED_SOURCES = ("acled", "cams", "merra2")

EXPECTED_SUPABASE_URL = "https://bugnxcgvnnxxfwnzskbm.supabase.co"
INITIATED_BY = "o4c_continuous_degraded_v1"
LEASE_NAME = "real_signals_degraded_v1"
LEASE_HEARTBEAT_SECONDS = 300

DEFAULT_ENV_FILE = Path(".env")
DEFAULT_LOCK_FILE = Path("/tmp/sentinela-hl-o4c-operational.lock")


class OperationalRunnerError(RuntimeError):
    """Base error for fail-closed operational runner gates."""


class OperationalLeaseHeld(OperationalRunnerError):
    """Raised when the authoritative remote lease cannot be acquired."""


def _load_environment(path: Path) -> dict[str, str]:
    if not path.exists():
        raise OperationalRunnerError("operational env file is missing")
    if path.is_symlink():
        raise OperationalRunnerError("operational env file must not be a symlink")
    if stat.S_IMODE(path.stat().st_mode) != 0o600:
        raise OperationalRunnerError("operational env file mode must be 0600")

    parsed = dotenv_values(path, interpolate=False)
    values = {
        str(key): str(value)
        for key, value in parsed.items()
        if value is not None
    }

    if values.get("SENTINELA_SUPABASE_URL") != EXPECTED_SUPABASE_URL:
        raise OperationalRunnerError("unexpected Supabase production target")

    service_key = values.get("SENTINELA_SUPABASE_SERVICE_KEY", "")
    if not service_key or not service_key.startswith(("sb_secret_", "eyJ")):
        raise OperationalRunnerError("Supabase service credential gate failed")

    if not values.get("SENTINELA_FIRMS_MAP_KEY", ""):
        raise OperationalRunnerError("FIRMS credential gate failed")

    # Preserve the exact O4-B1 behavior: .env is authoritative for
    # the child process and overwrites existing process values.
    for key, value in values.items():
        os.environ[key] = value

    return values


def _headers(service_key: str) -> dict[str, str]:
    headers = {
        "apikey": service_key,
        "content-type": "application/json",
    }
    if not service_key.startswith("sb_secret_"):
        headers["authorization"] = f"Bearer {service_key}"
    return headers


def _rpc_bool(
    *,
    url: str,
    service_key: str,
    function: str,
    payload: dict[str, str],
    timeout: float,
) -> bool:
    response = httpx.post(
        f"{url.rstrip('/')}/rest/v1/rpc/{function}",
        headers=_headers(service_key),
        json=payload,
        timeout=timeout,
    )
    response.raise_for_status()

    value = response.json()
    if not isinstance(value, bool):
        raise OperationalRunnerError(
            "operational lease RPC returned a non-boolean response"
        )
    return value


@contextmanager
def _remote_concurrency_guard(
    *,
    url: str,
    service_key: str,
    timeout: float,
) -> Iterator[None]:
    token = str(uuid4())
    stop_heartbeat = threading.Event()
    heartbeat_errors: list[BaseException] = []

    acquired = _rpc_bool(
        url=url,
        service_key=service_key,
        function="acquire_operational_run_lease",
        payload={
            "p_lease_name": LEASE_NAME,
            "p_token": token,
            "p_holder": INITIATED_BY,
        },
        timeout=timeout,
    )

    if not acquired:
        raise OperationalLeaseHeld(
            "authoritative operational lease is already held "
            "or a pipeline run is marked running"
        )

    def heartbeat() -> None:
        while not stop_heartbeat.wait(LEASE_HEARTBEAT_SECONDS):
            try:
                renewed = _rpc_bool(
                    url=url,
                    service_key=service_key,
                    function="heartbeat_operational_run_lease",
                    payload={
                        "p_lease_name": LEASE_NAME,
                        "p_token": token,
                    },
                    timeout=timeout,
                )
                if not renewed:
                    raise OperationalRunnerError(
                        "authoritative operational lease heartbeat was refused"
                    )
            except BaseException as exc:
                heartbeat_errors.append(exc)
                return

    heartbeat_thread = threading.Thread(
        target=heartbeat,
        name="operational-lease-heartbeat",
        daemon=True,
    )
    heartbeat_thread.start()

    try:
        yield
    finally:
        active_exception = sys.exc_info()[0] is not None
        stop_heartbeat.set()
        heartbeat_thread.join(timeout=min(timeout, 5.0))
        released = _rpc_bool(
            url=url,
            service_key=service_key,
            function="release_operational_run_lease",
            payload={
                "p_lease_name": LEASE_NAME,
                "p_token": token,
            },
            timeout=timeout,
        )
        if not released:
            raise OperationalRunnerError(
                "authoritative operational lease release was refused"
            )
        if heartbeat_errors and not active_exception:
            raise OperationalRunnerError(
                "authoritative operational lease heartbeat failed"
            ) from heartbeat_errors[0]


@contextmanager
def _exclusive_local_lock(path: Path) -> Iterator[None]:
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise OperationalRunnerError(
                "another operational runner holds the local lock"
            ) from exc
        yield
    finally:
        os.close(fd)


DEFAULT_JOB_TIMEOUT_SECONDS = 900

# Allowlisted HOLD stages only. Arbitrary exception text must never become a stage.
_KNOWN_HOLD_STAGES = frozenset(
    {
        "unknown",
        "env_loading",
        "concurrency_guard",
        "orchestrator",
        "seismic_editorial",
        "initialization",
        "audit_collector_start",
        "collection",
        "audit_collector_finish",
        "canonical_acceptance",
        "canonical_event_persistence",
        "event_persistence",
        "scientific_pipeline",
        "canonical_signal_persistence",
        "signal_persistence",
        "completed",
    }
)


class _HoldDiagnostics:
    stage: str = "unknown"


_HOLD = _HoldDiagnostics()


def _reset_hold_diagnostics() -> None:
    _HOLD.stage = "unknown"


def _safe_hold_stage(value: object) -> str:
    if isinstance(value, str) and value in _KNOWN_HOLD_STAGES:
        return value
    return "unknown"


def _set_hold_stage(stage: str) -> None:
    _HOLD.stage = _safe_hold_stage(stage)


def _safe_hold_error_type(exc: BaseException) -> str:
    return safe_error_type(exc) or "OperationalError"


def _attach_hold_stage_if_missing(exc: BaseException) -> None:
    attached = getattr(exc, "error_stage", None)
    if isinstance(attached, str) and attached in _KNOWN_HOLD_STAGES:
        return
    try:
        setattr(exc, "error_stage", _safe_hold_stage(_HOLD.stage))
    except Exception:
        return


def _resolve_hold_error_stage(exc: BaseException) -> str:
    attached = getattr(exc, "error_stage", None)
    if isinstance(attached, str) and attached in _KNOWN_HOLD_STAGES:
        return attached
    return _safe_hold_stage(_HOLD.stage)


def _print_operational_hold(exc: BaseException) -> None:
    print("O4C_OPERATIONAL_RUN=HOLD")
    print("O4C_OPERATIONAL_RUN_EXECUTED=UNKNOWN_OR_NO")
    print("O4C_AUTOMATIC_RETRY=NO")
    print(f"O4C_HOLD_ERROR_TYPE={_safe_hold_error_type(exc)}")
    print(f"O4C_HOLD_ERROR_STAGE={_resolve_hold_error_stage(exc)}")


class OperationalJobTimeout(OperationalRunnerError):
    """Raised when the bounded operational job runtime is exceeded."""


def _validate_sources(sources: tuple[str, ...]) -> tuple[str, ...]:
    if not sources:
        raise ValueError("operational source set must not be empty")

    unknown = tuple(
        source
        for source in sources
        if source not in ACTIVATION_SOURCES
    )

    if unknown:
        raise ValueError(
            "unknown operational source(s): "
            + ",".join(unknown)
        )

    if len(set(sources)) != len(sources):
        raise ValueError("operational source set contains duplicates")

    return sources


def _parse_sources(value: str) -> tuple[str, ...]:
    sources = tuple(
        part.strip()
        for part in value.split(",")
        if part.strip()
    )

    try:
        return _validate_sources(sources)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _positive_job_timeout_seconds(value: str) -> int:
    try:
        seconds = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "job timeout must be an integer"
        ) from exc

    if seconds <= 0:
        raise argparse.ArgumentTypeError(
            "job timeout must be greater than zero"
        )

    return seconds


@contextmanager
def _job_timeout(seconds: int):
    if seconds <= 0:
        raise ValueError(
            "job timeout must be greater than zero"
        )

    previous_delay, previous_interval = signal.getitimer(
        signal.ITIMER_REAL
    )

    if previous_delay or previous_interval:
        raise OperationalRunnerError(
            "ITIMER_REAL is already active; "
            "refusing to replace an existing timer"
        )

    previous_handler = signal.getsignal(signal.SIGALRM)

    def _raise_timeout(_signum, _frame):
        raise OperationalJobTimeout(
            f"operational job exceeded {seconds}s timeout"
        )

    signal.signal(signal.SIGALRM, _raise_timeout)
    signal.setitimer(signal.ITIMER_REAL, float(seconds))

    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0.0)
        signal.signal(signal.SIGALRM, previous_handler)


def run_once(
    *,
    env_file: Path = DEFAULT_ENV_FILE,
    lock_file: Path = DEFAULT_LOCK_FILE,
    sources: tuple[str, ...] = ACTIVATION_SOURCES,
    job_timeout_seconds: int = DEFAULT_JOB_TIMEOUT_SECONDS,
    guard: Callable[..., Any] | None = None,
    run_fn: Callable[..., RealSignalRun] = run_real_signals,
    audit_store_factory: Callable[..., Any] = (
        SupabasePipelineRunAuditStore
    ),
    canonical_store_factory: Callable[..., Any] = (
        SupabaseCanonicalProvenanceStore
    ),
    seismic_editorial_store_factory: Callable[..., Any] = (
        SupabaseSeismicEditorialStore
    ),
) -> RealSignalRun:
    _reset_hold_diagnostics()
    try:
        _set_hold_stage("env_loading")
        values = _load_environment(env_file)
        settings = RealSignalSettings.from_env()
        guard_fn = guard or _remote_concurrency_guard

        _set_hold_stage("concurrency_guard")
        with _exclusive_local_lock(lock_file):
            with guard_fn(
                url=values["SENTINELA_SUPABASE_URL"],
                service_key=values["SENTINELA_SUPABASE_SERVICE_KEY"],
                timeout=settings.timeout_seconds,
            ):
                _set_hold_stage("orchestrator")
                audit_store = audit_store_factory(
                    url=values["SENTINELA_SUPABASE_URL"],
                    service_key=values["SENTINELA_SUPABASE_SERVICE_KEY"],
                    timeout=settings.timeout_seconds,
                )

                canonical_store = canonical_store_factory(
                    url=values["SENTINELA_SUPABASE_URL"],
                    service_key=values["SENTINELA_SUPABASE_SERVICE_KEY"],
                    timeout=settings.timeout_seconds,
                )

                with _job_timeout(job_timeout_seconds):
                    run = run_fn(
                        settings=settings,
                        sources=_validate_sources(sources),
                        event_store=None,
                        store=None,
                        audit_store=audit_store,
                        canonical_store=canonical_store,
                        audit_mode="persist",
                        audit_initiated_by=INITIATED_BY,
                    )

                    if "usgs" in sources:
                        _set_hold_stage("seismic_editorial")
                        seismic_events = select_hourly_usgs_events(run)
                        if seismic_events:
                            editorial_store = seismic_editorial_store_factory(
                                url=values["SENTINELA_SUPABASE_URL"],
                                service_key=values["SENTINELA_SUPABASE_SERVICE_KEY"],
                                timeout=settings.timeout_seconds,
                            )
                            generate_and_persist(
                                seismic_events,
                                store=editorial_store,
                                generated_at=run.result.completed_at,
                            )

                    return run
    except OperationalLeaseHeld:
        raise
    except Exception as exc:
        _attach_hold_stage_if_missing(exc)
        raise


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the permanent degraded canonical ingestion path."
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Required explicit execution interlock.",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV_FILE,
    )
    parser.add_argument(
        "--lock-file",
        type=Path,
        default=DEFAULT_LOCK_FILE,
    )
    parser.add_argument(
        "--sources",
        type=_parse_sources,
        default=ACTIVATION_SOURCES,
        help=(
            "comma-separated operational source allowlist; "
            "defaults to all activation sources"
        ),
    )
    parser.add_argument(
        "--job-timeout-seconds",
        type=_positive_job_timeout_seconds,
        default=DEFAULT_JOB_TIMEOUT_SECONDS,
        help="bounded operational job runtime in seconds",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)

    if not args.execute:
        print("O4C_OPERATIONAL_EXECUTION_GATE=HOLD")
        print("O4C_OPERATIONAL_RUN_EXECUTED=NO")
        return 2

    _reset_hold_diagnostics()
    try:
        run = run_once(
            env_file=args.env_file,
            lock_file=args.lock_file,
            sources=args.sources,
            job_timeout_seconds=args.job_timeout_seconds,
        )
    except OperationalLeaseHeld:
        print("O4C_REMOTE_CONCURRENCY_GUARD=HELD")
        print("O4C_OPERATIONAL_RUN_EXECUTED=NO")
        return 3
    except (OperationalRunnerError, httpx.HTTPError, ValueError, RuntimeError) as exc:
        _print_operational_hold(exc)
        return 1

    print(f"run_id={run.result.run_id}")
    print(f"run_status={run.result.status}")
    print(f"sources_requested={len(run.result.requested_sources)}")
    print(f"sources_successful={len(run.result.successful_sources)}")
    print(f"sources_failed={len(run.result.failed_sources)}")

    return 1 if run.result.status == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
