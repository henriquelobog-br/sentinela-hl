"""Coletor crw-coral (Sinais): regra de alerta, deduplicacao por nivel e integracao com o pipeline."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import httpx

from sentinela.cli.generate_real_signals import OPERATIONAL_SOURCES, _parser
from sentinela.climate_marine_heat.parse import parse_vs
from sentinela.climate_marine_heat.sources import STATIONS, vs_url
from sentinela.climate_marine_heat.tests.conftest_helpers import vs_text
from sentinela.real_signals import RealSignalSettings, run_real_signals
from sentinela.real_signals.coral import CrwCoralCollector, current_run
from sentinela.real_signals.orchestrator import _COLLECTOR_AREAS

ABROLHOS = vs_text("abrolhos")
LINES = ABROLHOS.splitlines()
FIRST_DATA = next(i for i, ln in enumerate(LINES) if ln.startswith("YYYY MM DD")) + 1


def truncated(until: date) -> str:
    keep = [ln for ln in LINES[FIRST_DATA:] if ln.strip() and date(*map(int, ln.split()[:3])) <= until]
    return "\n".join(LINES[:FIRST_DATA] + keep) + "\n"


def baa_by_day() -> dict[date, int]:
    vs = parse_vs(ABROLHOS, STATIONS["abrolhos"])
    return {r.day: r.baa for r in vs.rows if r.baa is not None}


def collector(until: date, broken: set[str] = frozenset()) -> CrwCoralCollector:
    texts = {vs_url(s): (truncated(until) if k == "abrolhos" else vs_text(k)) for k, s in STATIONS.items()}

    def handler(request):
        url = str(request.url)
        if any(b in url for b in broken):
            return httpx.Response(503)
        return httpx.Response(200, text=texts[url])

    return CrwCoralCollector(RealSignalSettings.from_env(), client=httpx.Client(transport=httpx.MockTransport(handler)))


def now(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 23, tzinfo=UTC)


def events_for(day: date):
    return collector(day).collect(now(day)).events


def test_alert_entry_same_level_keeps_same_event_id():
    baa = baa_by_day()
    entry = next(d for d in sorted(baa) if d.year == 2024 and baa[d] >= 3)
    first = events_for(entry)
    assert len(first) == 1 and first[0].category == "coral_bleaching_alert"
    ev = first[0].evidence[0]
    assert ev["level_since"] == entry.isoformat() and ev["alert_level"] == baa[entry] and ev["previous_level"] < 3
    same = next(d for d in sorted(baa) if d > entry and baa[d] == baa[entry] and baa[d - timedelta(days=1)] == baa[entry])
    assert events_for(same)[0].id == first[0].id  # mesmo nivel: mesmo evento, sem sinal novo


def test_level_change_creates_new_event_and_exit_is_signalled_once():
    baa = baa_by_day()
    days = sorted(d for d in baa if d.year == 2024)
    change = next(d for d in days if baa[d] >= 3 and baa[d - timedelta(days=1)] >= 3 and baa[d] != baa[d - timedelta(days=1)])
    before = events_for(change - timedelta(days=1))[0]
    after = events_for(change)[0]
    assert after.id != before.id and after.evidence[0]["previous_level"] == baa[change - timedelta(days=1)]
    exit_day = next(d for d in days if d > change and baa[d] < 3 and baa[d - timedelta(days=1)] >= 3)
    ended = events_for(exit_day)
    assert len(ended) == 1 and ended[0].category == "coral_bleaching_alert_ended"
    later = exit_day + timedelta(days=10)
    if all(baa[exit_day + timedelta(days=k)] == baa[exit_day] for k in range(11)):
        assert events_for(later) == ()


def test_quiet_december_has_no_events_and_watch_is_not_signalled():
    result = collector(date(2026, 12, 12)).collect(now(date(2026, 12, 12)))
    assert result.events == () and result.error is None and result.received > 0
    vs = parse_vs(truncated(date(2026, 12, 12)), STATIONS["abrolhos"])
    assert current_run(vs)[0] < 3


def test_failures_are_partial_or_total():
    partial = collector(date(2026, 12, 12), {"buzios"}).collect(now(date(2026, 12, 12)))
    assert partial.error is None and "buzios=HTTP 503" in partial.notice
    total = collector(date(2026, 12, 12), {"vs/data"}).collect(now(date(2026, 12, 12)))
    assert total.error and total.events == ()


def test_pipeline_produces_eligible_signal_with_stable_id():
    baa = baa_by_day()
    entry = next(d for d in sorted(baa) if d.year == 2019 and baa[d] >= 3)
    runs = [
        run_real_signals(settings=RealSignalSettings.from_env(), sources=("crw-coral",), now=now(day),
                         collectors={"crw-coral": collector(day)})
        for day in (entry, entry + timedelta(days=1))
    ]
    assert runs[0].result.status == "complete"
    assert len(runs[0].signals) == 1 and len(runs[0].eligible_signal_ids) == 1
    if baa[entry + timedelta(days=1)] == baa[entry]:
        assert runs[0].signals[0].id == runs[1].signals[0].id


def test_registration_follows_openmeteo_climate_precedent():
    assert _parser().parse_args(["--dry-run", "--source", "crw-coral"]).source == "crw-coral"
    assert "crw-coral" not in OPERATIONAL_SOURCES  # "all" nao muda; roda pelo workflow diario da fase
    assert _COLLECTOR_AREAS["crw-coral"] == ("oceanography",)
