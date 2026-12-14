"""Persistencia via Supabase REST (PostgREST) com service_role somente server-side."""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx

EXPECTED_SUPABASE_URL = "https://bugnxcgvnnxxfwnzskbm.supabase.co"
STATIONS_TABLE = "climate_marine_heat_stations"
VS_DAILY_TABLE = "climate_marine_heat_vs_daily"
VS_ANNUAL_TABLE = "climate_marine_heat_vs_annual"
MHW_DAILY_TABLE = "climate_marine_heat_mhw_daily"
MHW_EVENTS_TABLE = "climate_marine_heat_mhw_events"
GLOBAL_DAILY_TABLE = "climate_marine_heat_global_daily"
GLOBAL_ANNUAL_TABLE = "climate_marine_heat_global_annual"
MAP_TABLE = "climate_marine_heat_map"
CONFLICTS = {
    STATIONS_TABLE: "station_key",
    VS_DAILY_TABLE: "station_key,obs_date",
    VS_ANNUAL_TABLE: "station_key,year",
    MHW_DAILY_TABLE: "box_key,obs_date",
    MHW_EVENTS_TABLE: "box_key,start_date",
    GLOBAL_DAILY_TABLE: "obs_date",
    GLOBAL_ANNUAL_TABLE: "year",
    MAP_TABLE: "cell_lat,cell_lon",
}
GLOBAL_COUNT_COLUMNS = ("obs_date", "n_valid") + tuple(f"n_level{k}" for k in range(8))
CHUNK = 500
PAGE = 1000


class MarineHeatStoreError(RuntimeError):
    """Falha de persistencia (mensagem nunca contem a chave)."""


def _headers(service_key: str) -> dict[str, str]:
    headers = {"apikey": service_key, "content-type": "application/json"}
    if not service_key.startswith("sb_secret_"):
        headers["authorization"] = f"Bearer {service_key}"
    return headers


class SupabaseMarineHeatStore:
    def __init__(self, *, url: str, service_key: str, client: httpx.Client | None = None, timeout: float = 60.0) -> None:
        if (url or "").rstrip("/") != EXPECTED_SUPABASE_URL:
            raise MarineHeatStoreError("SUPABASE_URL diferente do alvo de producao esperado")
        if not service_key or not service_key.startswith(("sb_secret_", "eyJ")):
            raise MarineHeatStoreError("SUPABASE_SERVICE_ROLE_KEY ausente ou em formato inesperado")
        self._url = EXPECTED_SUPABASE_URL
        self._key = service_key
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)

    def _fail(self, what: str, response: httpx.Response | None = None, exc: Exception | None = None) -> MarineHeatStoreError:
        if exc is not None:
            return MarineHeatStoreError(f"{what}: falha de rede ({type(exc).__name__})")
        body = (response.text[:300] if response is not None else "").replace(self._key, "[REDACTED]")
        return MarineHeatStoreError(f"{what}: HTTP {response.status_code if response is not None else '-'} {body}")

    def upsert(self, table: str, records: list[dict[str, Any]]) -> int:
        if table not in CONFLICTS:
            raise MarineHeatStoreError(f"tabela fora do contrato: {table}")
        headers = _headers(self._key) | {"prefer": "resolution=merge-duplicates,return=minimal"}
        written = 0
        for i in range(0, len(records), CHUNK):
            chunk = records[i : i + CHUNK]
            try:
                response = self._client.post(
                    f"{self._url}/rest/v1/{table}", params={"on_conflict": CONFLICTS[table]}, headers=headers, json=chunk
                )
            except httpx.HTTPError as exc:
                raise self._fail(f"upsert {table}", exc=exc) from None
            if response.status_code not in (200, 201, 204):
                raise self._fail(f"upsert {table}", response)
            written += len(chunk)
        return written

    def delete_events(self, box_key: str, starts: list[str]) -> int:
        if not starts:
            return 0
        for s in starts:
            date.fromisoformat(s)  # so datas entram no filtro
        try:
            response = self._client.delete(
                f"{self._url}/rest/v1/{MHW_EVENTS_TABLE}",
                params={"box_key": f"eq.{box_key}", "start_date": f"in.({','.join(starts)})"},
                headers=_headers(self._key) | {"prefer": "return=minimal"},
            )
        except httpx.HTTPError as exc:
            raise self._fail("remocao de eventos absorvidos", exc=exc) from None
        if response.status_code not in (200, 204):
            raise self._fail("remocao de eventos absorvidos", response)
        return len(starts)

    def _select(self, table: str, params: dict[str, str], what: str, *, single: bool = False) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        offset = 0
        while True:
            page = params | {"limit": "1" if single else str(PAGE), "offset": str(offset)}
            try:
                response = self._client.get(f"{self._url}/rest/v1/{table}", params=page, headers=_headers(self._key))
            except httpx.HTTPError as exc:
                raise self._fail(what, exc=exc) from None
            if response.status_code != 200:
                raise self._fail(what, response)
            rows = response.json()
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise MarineHeatStoreError(f"{what}: resposta fora do contrato")
            out.extend(rows)
            if single or len(rows) < PAGE:
                return out
            offset += PAGE

    def vs_last_date(self, station_key: str) -> date | None:
        rows = self._select(
            VS_DAILY_TABLE,
            {"select": "obs_date", "station_key": f"eq.{station_key}", "order": "obs_date.desc"},
            "ultimo dia gravado da estacao", single=True,
        )
        return date.fromisoformat(str(rows[0]["obs_date"])[:10]) if rows else None

    def mhw_existing(self, box_key: str) -> dict[date, dict[str, Any]]:
        rows = self._select(
            MHW_DAILY_TABLE,
            {"select": "obs_date,sst_c,clim_c,p90_c,in_event,category,source_url,source_sha256",
             "box_key": f"eq.{box_key}", "order": "obs_date.asc"},
            "serie OISST gravada",
        )
        return {date.fromisoformat(str(r["obs_date"])[:10]): r for r in rows}

    def mhw_event_starts(self, box_key: str) -> set[str]:
        rows = self._select(
            MHW_EVENTS_TABLE, {"select": "start_date", "box_key": f"eq.{box_key}", "order": "start_date.asc"},
            "eventos gravados",
        )
        return {str(r["start_date"])[:10] for r in rows}

    def global_rows(self, start: date, end: date) -> list[dict[str, Any]]:
        return self._select(
            GLOBAL_DAILY_TABLE,
            {"select": ",".join(GLOBAL_COUNT_COLUMNS), "and": f"(obs_date.gte.{start},obs_date.lte.{end})",
             "order": "obs_date.asc"},
            "estatistica global gravada",
        )

    def global_last_date(self) -> date | None:
        rows = self._select(
            GLOBAL_DAILY_TABLE, {"select": "obs_date", "order": "obs_date.desc"},
            "ultimo dia da estatistica global", single=True,
        )
        return date.fromisoformat(str(rows[0]["obs_date"])[:10]) if rows else None
