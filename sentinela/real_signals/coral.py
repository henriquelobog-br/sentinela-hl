"""Sinais de estresse termico de corais: estacoes virtuais 5 km do NOAA Coral Reef Watch no Brasil.

Regra (decisao D5 do Henrique, 14/12/2026):
- gera um evento quando uma estacao esta em nivel de ALERTA (BAA maximo de 7 dias >= 3, isto e, Alerta 1 = DHW >= 4
  com HotSpot >= 1) e um evento quando ela SAI do alerta (nos ultimos 7 dias);
- deduplicacao: a identidade do evento e (estacao, nivel, data em que o nivel comecou). Enquanto o nivel nao muda, o
  mesmo evento (mesmo id, mesmo sinal) e regravado sem criar sinal novo; cada mudanca de nivel gera um sinal novo.
- Vigilancia/Aviso (BAA 1-2) nao geram sinal (oscilam quase todo dia no verao).
Nao altera nenhum outro coletor; a fonte e o mesmo arquivo publico usado pela fase climate_marine_heat.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import Any

import httpx

from sentinela.climate_marine_heat.parse import (
    MarineHeatContractError,
    VsFile,
    parse_vs,
)
from sentinela.climate_marine_heat.sources import (
    ALERT1,
    BAA_LABELS,
    STATIONS,
    Station,
    vs_url,
)
from sentinela.core.models import Event, EventStatus

from .collectors import CollectionResult, _event
from .config import RealSignalSettings

SOURCE = "crw-coral"
EXIT_LOOKBACK_DAYS = 7


def current_run(vs: VsFile) -> tuple[int, date, int | None, date] | None:
    """(nivel atual, dia em que comecou, nivel anterior, ultimo dia) pela coluna BAA_7day_max."""
    rows = [r for r in vs.rows if r.baa is not None]
    if not rows:
        return None
    level = rows[-1].baa
    i = len(rows) - 1
    while i > 0 and rows[i - 1].baa == level and (rows[i].day - rows[i - 1].day).days == 1:
        i -= 1
    previous = rows[i - 1].baa if i > 0 else None
    return int(level), rows[i].day, previous, rows[-1].day


class CrwCoralCollector:
    def __init__(self, settings: RealSignalSettings, client: Any | None = None):
        self.settings = settings
        self.client = client or httpx.Client(timeout=settings.timeout_seconds, follow_redirects=False)

    def collect(self, now: datetime) -> CollectionResult:
        events: list[Event] = []
        details: list[dict[str, Any]] = []
        failures: list[str] = []
        received = discarded = 0
        for key, station in STATIONS.items():
            try:
                response = self.client.get(vs_url(station))
                response.raise_for_status()
                vs = parse_vs(response.text, station)
            except (httpx.HTTPError, MarineHeatContractError, UnicodeDecodeError) as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                failures.append(f"{key}={'HTTP ' + str(status) if status else type(exc).__name__}")
                continue
            received += len(vs.rows)
            run = current_run(vs)
            if run is None:
                discarded += 1
                continue
            event = self._event(now, key, station, vs, *run)
            if event is None:
                discarded += 1
                continue
            events.append(event)
            ev = event.evidence[0]
            details.append({
                "source": "NOAA Coral Reef Watch", "region": key, "variable": "baa_7day_max",
                "value": ev["alert_level"], "unit": "nivel 0-7", "threshold": ALERT1,
                "window_start": ev["level_since"], "window_end": ev["last_observation"],
            })
        if failures and len(failures) == len(STATIONS):
            return CollectionResult(source=SOURCE, error="todas as estacoes falharam: " + ", ".join(failures))
        return CollectionResult(
            source=SOURCE, received=received, discarded=discarded, events=tuple(events), details=tuple(details),
            notice=("falhas parciais: " + ", ".join(failures)) if failures else None,
        )

    def _event(
        self, now: datetime, key: str, station: Station, vs: VsFile,
        level: int, since: date, previous: int | None, last_day: date,
    ) -> Event | None:
        last = next(r for r in reversed(vs.rows) if r.baa is not None)
        if level >= ALERT1:
            event_type = "coral_bleaching_alert"
            title = f"Estresse termico de corais em {station.label}: {BAA_LABELS[level]} (NOAA CRW)"
            what = f"esta em {BAA_LABELS[level]} desde {since.isoformat()}"
        elif previous is not None and previous >= ALERT1 and (last_day - since).days < EXIT_LOOKBACK_DAYS:
            event_type = "coral_bleaching_alert_ended"
            title = f"Estresse termico de corais em {station.label} saiu do nivel de alerta (NOAA CRW)"
            what = f"saiu de {BAA_LABELS[previous]} para {BAA_LABELS[level]} em {since.isoformat()}"
        else:
            return None
        summary = (
            f"A estacao virtual 5 km do NOAA Coral Reef Watch para {station.label} {what} "
            f"(BAA maximo de 7 dias). Em {last_day.isoformat()}: DHW {last.dhw:.2f} grau C-semana, "
            f"HotSpot (percentil 90) {last.hs_90:.2f} grau C, SST {last.sst_90hs:.2f} grau C. "
            "Alerta 1 = DHW >= 4 com HotSpot >= 1; niveis segundo o produto oficial da NOAA, sem inferencia local."
        )
        evidence = {
            "source": "NOAA Coral Reef Watch", "product": "Virtual Station 5km v3.1", "station_id": key,
            "station_name": vs.name, "source_url": vs_url(station), "alert_level": level,
            "alert_label": BAA_LABELS[level], "previous_level": previous, "level_since": since.isoformat(),
            "last_observation": last_day.isoformat(), "dhw": last.dhw, "hotspot_90": last.hs_90,
            "sst_90hs": last.sst_90hs, "mmm": vs.mmm, "threshold": ALERT1, "retrieved_at": now.isoformat(),
        }
        return _event(
            event_type=event_type, source="NOAA Coral Reef Watch", product="vs-5km", region=key,
            window=f"{level}|{since.isoformat()}", group=f"{SOURCE}:{key}:{level}:{since.isoformat()}",
            title=title, summary=summary, occurred_at=datetime.combine(since, time.min, tzinfo=UTC),
            evidence=evidence, keywords=["marine_heatwave", "sea_surface_temperature"],
            entities=[{"name": "NOAA Coral Reef Watch", "type": "source"}, {"name": station.label, "type": "location"}],
            scientific_area="oceanography", evidence_text="marine_heatwave", event_status=EventStatus.OBSERVED_FACT,
        )


__all__ = ["EXIT_LOOKBACK_DAYS", "SOURCE", "CrwCoralCollector", "current_run"]
