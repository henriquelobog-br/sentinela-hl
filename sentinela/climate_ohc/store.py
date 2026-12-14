"""Persistencia de OHC via Supabase REST (PostgREST) com service_role somente server-side."""

from __future__ import annotations

from typing import Any, Optional

import httpx

EXPECTED_SUPABASE_URL = "https://bugnxcgvnnxxfwnzskbm.supabase.co"
TABLE = "climate_ohc_series"
CONFLICT = "source_key,basin,layer,period_type,period_start"
KEY_COLUMNS = ("source_key", "basin", "layer", "period_type", "period_start")
CHUNK = 500
PAGE = 1000


class OhcStoreError(RuntimeError):
    """Falha de persistencia (mensagem nunca contem a chave)."""


def _headers(service_key: str) -> dict[str, str]:
    headers = {"apikey": service_key, "content-type": "application/json"}
    if not service_key.startswith("sb_secret_"):
        headers["authorization"] = f"Bearer {service_key}"
    return headers


class SupabaseOhcStore:
    def __init__(self, *, url: str, service_key: str, client: Optional[httpx.Client] = None, timeout: float = 30.0) -> None:
        if (url or "").rstrip("/") != EXPECTED_SUPABASE_URL:
            raise OhcStoreError("SUPABASE_URL diferente do alvo de producao esperado")
        if not service_key or not service_key.startswith(("sb_secret_", "eyJ")):
            raise OhcStoreError("SUPABASE_SERVICE_ROLE_KEY ausente ou em formato inesperado")
        self._url = EXPECTED_SUPABASE_URL
        self._key = service_key
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)

    def _fail(self, what: str, response: Optional[httpx.Response] = None, exc: Optional[Exception] = None) -> OhcStoreError:
        if exc is not None:
            return OhcStoreError(f"{what}: falha de rede ({type(exc).__name__})")
        body = (response.text[:300] if response is not None else "").replace(self._key, "[REDACTED]")
        return OhcStoreError(f"{what}: HTTP {response.status_code if response is not None else '-'} {body}")

    def upsert(self, records: list[dict[str, Any]]) -> int:
        headers = _headers(self._key) | {"prefer": "resolution=merge-duplicates,return=minimal"}
        written = 0
        for i in range(0, len(records), CHUNK):
            chunk = records[i : i + CHUNK]
            try:
                response = self._client.post(
                    f"{self._url}/rest/v1/{TABLE}", params={"on_conflict": CONFLICT}, headers=headers, json=chunk
                )
            except httpx.HTTPError as exc:
                raise self._fail("upsert", exc=exc) from None
            if response.status_code not in (200, 201, 204):
                raise self._fail("upsert", response)
            written += len(chunk)
        return written

    def existing(self) -> dict[tuple[str, str, str, str, str], float]:
        """Chave (source, basin, layer, period_type, period_start) -> valor gravado; paginado."""
        out: dict[tuple[str, str, str, str, str], float] = {}
        offset = 0
        while True:
            params = {
                "select": ",".join(KEY_COLUMNS) + ",value_1e22j",
                "order": ",".join(f"{c}.asc" for c in KEY_COLUMNS),
                "limit": str(PAGE),
                "offset": str(offset),
            }
            try:
                response = self._client.get(f"{self._url}/rest/v1/{TABLE}", params=params, headers=_headers(self._key))
            except httpx.HTTPError as exc:
                raise self._fail("leitura da serie gravada", exc=exc) from None
            if response.status_code != 200:
                raise self._fail("leitura da serie gravada", response)
            rows = response.json()
            if not isinstance(rows, list):
                raise OhcStoreError("leitura da serie gravada: resposta fora do contrato")
            for row in rows:
                if isinstance(row, dict) and isinstance(row.get("value_1e22j"), (int, float)):
                    key = tuple(str(row.get(c))[:10] if c == "period_start" else str(row.get(c)) for c in KEY_COLUMNS)
                    out[key] = float(row["value_1e22j"])  # type: ignore[index]
            if len(rows) < PAGE:
                return out
            offset += PAGE
