"""Persistencia da Fase Pesca global via Supabase REST (PostgREST), service_role somente server-side.

A chave nunca e impressa: mensagens de erro passam por [REDACTED]. Leitura com colunas explicitas e
paginada. Escrita so por upsert (merge-duplicates); revisoes sao gravadas pelos triggers da 059 e da 060.
"""

from __future__ import annotations

from typing import Any, Optional

import httpx

EXPECTED_SUPABASE_URL = "https://bugnxcgvnnxxfwnzskbm.supabase.co"
ANNUAL_TABLE = "climate_fisheries_capture_annual"
AREA_TABLE = "climate_fisheries_capture_area_annual"
TOP_TABLE = "climate_fisheries_top_countries"
STOCK_TABLE = "climate_fisheries_stock_status"
CONFLICT = {
    ANNUAL_TABLE: "series_key,obs_year",
    AREA_TABLE: "fao_area,obs_year",
    TOP_TABLE: "obs_year,rank",
    STOCK_TABLE: "obs_year,method",
}
CHUNK = 500
PAGE = 1000


class FisheriesStoreError(RuntimeError):
    """Falha de persistencia (mensagem nunca contem a chave)."""


def _headers(service_key: str) -> dict[str, str]:
    headers = {"apikey": service_key, "content-type": "application/json"}
    if not service_key.startswith("sb_secret_"):
        headers["authorization"] = f"Bearer {service_key}"
    return headers


class SupabaseFisheriesStore:
    def __init__(self, *, url: str, service_key: str, client: Optional[httpx.Client] = None,
                 timeout: float = 30.0) -> None:
        if (url or "").rstrip("/") != EXPECTED_SUPABASE_URL:
            raise FisheriesStoreError("SUPABASE_URL diferente do alvo de producao esperado")
        if not service_key or not service_key.startswith(("sb_secret_", "eyJ")):
            raise FisheriesStoreError("SUPABASE_SERVICE_ROLE_KEY ausente ou em formato inesperado")
        self._url = EXPECTED_SUPABASE_URL
        self._key = service_key
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)

    def _fail(self, what: str, response: Optional[httpx.Response] = None,
              exc: Optional[Exception] = None) -> FisheriesStoreError:
        if exc is not None:
            return FisheriesStoreError(f"{what}: falha de rede ({type(exc).__name__})")
        body = (response.text[:300] if response is not None else "").replace(self._key, "[REDACTED]")
        return FisheriesStoreError(f"{what}: HTTP {response.status_code if response is not None else '-'} {body}")

    def upsert(self, table: str, records: list[dict[str, Any]]) -> int:
        if table not in CONFLICT:
            raise FisheriesStoreError(f"tabela fora da allowlist: {table}")
        headers = _headers(self._key) | {"prefer": "resolution=merge-duplicates,return=minimal"}
        written = 0
        for i in range(0, len(records), CHUNK):
            chunk = records[i : i + CHUNK]
            try:
                response = self._client.post(f"{self._url}/rest/v1/{table}", params={"on_conflict": CONFLICT[table]},
                                             headers=headers, json=chunk)
            except httpx.HTTPError as exc:
                raise self._fail(f"upsert {table}", exc=exc) from None
            if response.status_code not in (200, 201, 204):
                raise self._fail(f"upsert {table}", response)
            written += len(chunk)
        return written

    def existing_annual(self) -> dict[tuple[str, int], float]:
        return self._existing(ANNUAL_TABLE, "series_key")

    def existing_area(self) -> dict[tuple[str, int], float]:
        return self._existing(AREA_TABLE, "fao_area")

    def _existing(self, table: str, key_col: str) -> dict[tuple[str, int], float]:
        if table not in CONFLICT:
            raise FisheriesStoreError(f"tabela fora da allowlist: {table}")
        out: dict[tuple[str, int], float] = {}
        offset = 0
        while True:
            params = {"select": f"{key_col},obs_year,catch_t", "order": f"{key_col}.asc,obs_year.asc",
                      "limit": str(PAGE), "offset": str(offset)}
            try:
                response = self._client.get(f"{self._url}/rest/v1/{table}", params=params,
                                            headers=_headers(self._key))
            except httpx.HTTPError as exc:
                raise self._fail(f"leitura {table}", exc=exc) from None
            if response.status_code != 200:
                raise self._fail(f"leitura {table}", response)
            rows = response.json()
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise FisheriesStoreError(f"leitura {table}: resposta fora do contrato")
            for row in rows:
                key, year, value = row.get(key_col), row.get("obs_year"), row.get("catch_t")
                if (not isinstance(key, str) or not isinstance(year, int) or isinstance(value, bool)
                        or not isinstance(value, (int, float))):
                    raise FisheriesStoreError(f"leitura {table}: linha incompleta")
                out[(key, year)] = float(value)
            if len(rows) < PAGE:
                return out
            offset += PAGE
