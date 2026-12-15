"""Persistencia da Fase Zonas mortas via Supabase REST (PostgREST) com service_role somente server-side.

A chave nunca e impressa: mensagens de erro passam por [REDACTED]. Leitura com colunas explicitas e paginada.
Escrita so por upsert (merge-duplicates); as revisoes sao gravadas pelo trigger da 058, nunca pelo cliente.
"""

from __future__ import annotations

from typing import Any, Optional

import httpx

EXPECTED_SUPABASE_URL = "https://bugnxcgvnnxxfwnzskbm.supabase.co"
ANNUAL_TABLE = "climate_hypoxia_annual"
ANNUAL_CONFLICT = "system_key,obs_year"
CHUNK = 500
PAGE = 1000


class HypoxiaStoreError(RuntimeError):
    """Falha de persistencia (mensagem nunca contem a chave)."""


def _headers(service_key: str) -> dict[str, str]:
    headers = {"apikey": service_key, "content-type": "application/json"}
    if not service_key.startswith("sb_secret_"):
        headers["authorization"] = f"Bearer {service_key}"
    return headers


class SupabaseHypoxiaStore:
    def __init__(self, *, url: str, service_key: str, client: Optional[httpx.Client] = None, timeout: float = 30.0) -> None:
        if (url or "").rstrip("/") != EXPECTED_SUPABASE_URL:
            raise HypoxiaStoreError("SUPABASE_URL diferente do alvo de producao esperado")
        if not service_key or not service_key.startswith(("sb_secret_", "eyJ")):
            raise HypoxiaStoreError("SUPABASE_SERVICE_ROLE_KEY ausente ou em formato inesperado")
        self._url = EXPECTED_SUPABASE_URL
        self._key = service_key
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)

    def _fail(self, what: str, response: Optional[httpx.Response] = None, exc: Optional[Exception] = None) -> HypoxiaStoreError:
        if exc is not None:
            return HypoxiaStoreError(f"{what}: falha de rede ({type(exc).__name__})")
        body = (response.text[:300] if response is not None else "").replace(self._key, "[REDACTED]")
        return HypoxiaStoreError(f"{what}: HTTP {response.status_code if response is not None else '-'} {body}")

    def upsert_annual(self, records: list[dict[str, Any]]) -> int:
        headers = _headers(self._key) | {"prefer": "resolution=merge-duplicates,return=minimal"}
        written = 0
        for i in range(0, len(records), CHUNK):
            chunk = records[i : i + CHUNK]
            try:
                response = self._client.post(f"{self._url}/rest/v1/{ANNUAL_TABLE}", params={"on_conflict": ANNUAL_CONFLICT},
                                             headers=headers, json=chunk)
            except httpx.HTTPError as exc:
                raise self._fail(f"upsert {ANNUAL_TABLE}", exc=exc) from None
            if response.status_code not in (200, 201, 204):
                raise self._fail(f"upsert {ANNUAL_TABLE}", response)
            written += len(chunk)
        return written

    def existing_annual(self) -> dict[int, float]:
        out: dict[int, float] = {}
        offset = 0
        while True:
            params = {"select": "system_key,obs_year,area_km2", "order": "system_key.asc,obs_year.asc",
                      "limit": str(PAGE), "offset": str(offset)}
            try:
                response = self._client.get(f"{self._url}/rest/v1/{ANNUAL_TABLE}", params=params, headers=_headers(self._key))
            except httpx.HTTPError as exc:
                raise self._fail(f"leitura {ANNUAL_TABLE}", exc=exc) from None
            if response.status_code != 200:
                raise self._fail(f"leitura {ANNUAL_TABLE}", response)
            rows = response.json()
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise HypoxiaStoreError(f"leitura {ANNUAL_TABLE}: resposta fora do contrato")
            for row in rows:
                year, area = row.get("obs_year"), row.get("area_km2")
                if not isinstance(year, int) or isinstance(area, bool) or not isinstance(area, (int, float)):
                    raise HypoxiaStoreError(f"leitura {ANNUAL_TABLE}: linha incompleta")
                out[year] = float(area)
            if len(rows) < PAGE:
                return out
            offset += PAGE
