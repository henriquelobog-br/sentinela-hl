"""Persistencia da Fase Atlantico via Supabase REST (PostgREST) com service_role somente server-side.

A chave nunca e impressa: mensagens de erro passam por [REDACTED]. Leituras com colunas explicitas e paginadas.
Escrita so por upsert (merge-duplicates); as revisoes sao gravadas pelos triggers da 057, nunca pelo cliente.
"""

from __future__ import annotations

from typing import Any, Optional

import httpx

EXPECTED_SUPABASE_URL = "https://bugnxcgvnnxxfwnzskbm.supabase.co"
AMOC_TABLE = "climate_amoc_monthly"
AMOC_CONFLICT = "series_key,obs_month"
SST_TABLE = "climate_atlantic_sst_monthly"
SST_CONFLICT = "index_key,obs_month"
CHUNK = 500
PAGE = 1000


class AtlanticStoreError(RuntimeError):
    """Falha de persistencia (mensagem nunca contem a chave)."""


def _headers(service_key: str) -> dict[str, str]:
    headers = {"apikey": service_key, "content-type": "application/json"}
    if not service_key.startswith("sb_secret_"):
        headers["authorization"] = f"Bearer {service_key}"
    return headers


def _num(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


class SupabaseAtlanticStore:
    def __init__(self, *, url: str, service_key: str, client: Optional[httpx.Client] = None, timeout: float = 30.0) -> None:
        if (url or "").rstrip("/") != EXPECTED_SUPABASE_URL:
            raise AtlanticStoreError("SUPABASE_URL diferente do alvo de producao esperado")
        if not service_key or not service_key.startswith(("sb_secret_", "eyJ")):
            raise AtlanticStoreError("SUPABASE_SERVICE_ROLE_KEY ausente ou em formato inesperado")
        self._url = EXPECTED_SUPABASE_URL
        self._key = service_key
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)

    def _fail(self, what: str, response: Optional[httpx.Response] = None, exc: Optional[Exception] = None) -> AtlanticStoreError:
        if exc is not None:
            return AtlanticStoreError(f"{what}: falha de rede ({type(exc).__name__})")
        body = (response.text[:300] if response is not None else "").replace(self._key, "[REDACTED]")
        return AtlanticStoreError(f"{what}: HTTP {response.status_code if response is not None else '-'} {body}")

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

    def upsert_amoc(self, records: list[dict[str, Any]]) -> int:
        return self._upsert(AMOC_TABLE, AMOC_CONFLICT, records)

    def upsert_sst(self, records: list[dict[str, Any]]) -> int:
        return self._upsert(SST_TABLE, SST_CONFLICT, records)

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
                raise AtlanticStoreError(f"leitura {table}: resposta fora do contrato")
            out.extend(rows)
            if len(rows) < PAGE:
                return out
            offset += PAGE

    def existing_amoc(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        cols = "series_key,obs_month,amoc_sv,florida_straits_sv,ekman_sv,umo_sv,source_version"
        for row in self._pages(AMOC_TABLE, cols, "series_key.asc,obs_month.asc"):
            vals = {c: _num(row.get(c)) for c in ("amoc_sv", "florida_straits_sv", "ekman_sv", "umo_sv")}
            if None in vals.values() or not isinstance(row.get("obs_month"), str) or not isinstance(row.get("source_version"), str):
                raise AtlanticStoreError("leitura do AMOC gravado: linha incompleta")
            out[str(row["obs_month"])[:10]] = vals | {"source_version": row["source_version"]}
        return out

    def existing_sst(self) -> dict[tuple[str, str], float]:
        out: dict[tuple[str, str], float] = {}
        for row in self._pages(SST_TABLE, "index_key,obs_month,anomaly_c", "index_key.asc,obs_month.asc"):
            v = _num(row.get("anomaly_c"))
            if v is None or not isinstance(row.get("obs_month"), str):
                raise AtlanticStoreError("leitura do TNA/TSA gravado: linha incompleta")
            out[(str(row.get("index_key")), str(row["obs_month"])[:10])] = v
        return out
