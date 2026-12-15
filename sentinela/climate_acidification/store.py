"""Persistencia de acidificacao via Supabase REST (PostgREST) com service_role somente server-side."""

from __future__ import annotations

from typing import Any, Optional

import httpx

EXPECTED_SUPABASE_URL = "https://bugnxcgvnnxxfwnzskbm.supabase.co"
SERIES_TABLE = "climate_acidification_series"
SERIES_CONFLICT = "station_key,cruise_id"
MLO_TABLE = "climate_atm_co2_monthly"
MLO_CONFLICT = "source_key,obs_month"
CHUNK = 500
PAGE = 1000


class AcidStoreError(RuntimeError):
    """Falha de persistencia (mensagem nunca contem a chave)."""


def _headers(service_key: str) -> dict[str, str]:
    headers = {"apikey": service_key, "content-type": "application/json"}
    if not service_key.startswith("sb_secret_"):
        headers["authorization"] = f"Bearer {service_key}"
    return headers


def _num(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


class SupabaseAcidStore:
    def __init__(self, *, url: str, service_key: str, client: Optional[httpx.Client] = None, timeout: float = 30.0) -> None:
        if (url or "").rstrip("/") != EXPECTED_SUPABASE_URL:
            raise AcidStoreError("SUPABASE_URL diferente do alvo de producao esperado")
        if not service_key or not service_key.startswith(("sb_secret_", "eyJ")):
            raise AcidStoreError("SUPABASE_SERVICE_ROLE_KEY ausente ou em formato inesperado")
        self._url = EXPECTED_SUPABASE_URL
        self._key = service_key
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)

    def _fail(self, what: str, response: Optional[httpx.Response] = None, exc: Optional[Exception] = None) -> AcidStoreError:
        if exc is not None:
            return AcidStoreError(f"{what}: falha de rede ({type(exc).__name__})")
        body = (response.text[:300] if response is not None else "").replace(self._key, "[REDACTED]")
        return AcidStoreError(f"{what}: HTTP {response.status_code if response is not None else '-'} {body}")

    def _upsert(self, table: str, conflict: str, records: list[dict[str, Any]]) -> int:
        headers = _headers(self._key) | {"prefer": "resolution=merge-duplicates,return=minimal"}
        written = 0
        for i in range(0, len(records), CHUNK):
            chunk = records[i : i + CHUNK]
            try:
                response = self._client.post(f"{self._url}/rest/v1/{table}", params={"on_conflict": conflict}, headers=headers, json=chunk)
            except httpx.HTTPError as exc:
                raise self._fail(f"upsert {table}", exc=exc) from None
            if response.status_code not in (200, 201, 204):
                raise self._fail(f"upsert {table}", response)
            written += len(chunk)
        return written

    def upsert_series(self, records: list[dict[str, Any]]) -> int:
        return self._upsert(SERIES_TABLE, SERIES_CONFLICT, records)

    def upsert_mlo(self, records: list[dict[str, Any]]) -> int:
        return self._upsert(MLO_TABLE, MLO_CONFLICT, records)

    def _pages(self, table: str, select: str, order: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        offset = 0
        while True:
            params = {"select": select, "order": order, "limit": str(PAGE), "offset": str(offset)}
            try:
                response = self._client.get(f"{self._url}/rest/v1/{table}", params=params, headers=_headers(self._key))
            except httpx.HTTPError as exc:
                raise self._fail(f"leitura {table}", exc=exc) from None
            if response.status_code != 200:
                raise self._fail(f"leitura {table}", response)
            rows = response.json()
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise AcidStoreError(f"leitura {table}: resposta fora do contrato")
            out.extend(rows)
            if len(rows) < PAGE:
                return out
            offset += PAGE

    def existing(self) -> dict[tuple[str, str], dict[str, Any]]:
        """(serie, chave) -> valores gravados usados pelas travas; paginado nas duas tabelas."""
        out: dict[tuple[str, str], dict[str, Any]] = {}
        cols = "station_key,cruise_id,sample_date,ph_total_insitu,pco2_insitu_uatm,dic_umolkg,ta_umolkg"
        for row in self._pages(SERIES_TABLE, cols, "station_key.asc,cruise_id.asc"):
            vals = {c: _num(row.get(c)) for c in ("ph_total_insitu", "pco2_insitu_uatm", "dic_umolkg", "ta_umolkg")}
            if None in vals.values() or not isinstance(row.get("sample_date"), str):
                raise AcidStoreError("leitura da serie gravada: linha incompleta")
            out[(str(row.get("station_key")), str(row.get("cruise_id")))] = vals | {"date": str(row["sample_date"])[:10]}
        for row in self._pages(MLO_TABLE, "source_key,obs_month,co2_ppm", "source_key.asc,obs_month.asc"):
            co2 = _num(row.get("co2_ppm"))
            if co2 is None or not isinstance(row.get("obs_month"), str):
                raise AcidStoreError("leitura do CO2 atmosferico gravado: linha incompleta")
            month = str(row["obs_month"])[:10]
            out[(str(row.get("source_key")), month)] = {"co2_ppm": co2, "date": month}
        return out
