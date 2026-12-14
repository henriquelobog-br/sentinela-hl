"""Persistencia ENSO via Supabase REST (PostgREST) com service_role somente server-side."""

from __future__ import annotations

from typing import Any, Optional

import httpx

EXPECTED_SUPABASE_URL = "https://bugnxcgvnnxxfwnzskbm.supabase.co"
TABLE = "climate_enso_seasonal"
CONFLICT = "series_key,center_month"
CHUNK = 500
PAGE = 1000


class EnsoStoreError(RuntimeError):
    """Falha de persistencia (mensagem nunca contem a chave)."""


def _headers(service_key: str) -> dict[str, str]:
    headers = {"apikey": service_key, "content-type": "application/json"}
    if not service_key.startswith("sb_secret_"):
        headers["authorization"] = f"Bearer {service_key}"
    return headers


class SupabaseEnsoStore:
    def __init__(self, *, url: str, service_key: str, client: Optional[httpx.Client] = None, timeout: float = 30.0) -> None:
        if (url or "").rstrip("/") != EXPECTED_SUPABASE_URL:
            raise EnsoStoreError("SUPABASE_URL diferente do alvo de producao esperado")
        if not service_key or not service_key.startswith(("sb_secret_", "eyJ")):
            raise EnsoStoreError("SUPABASE_SERVICE_ROLE_KEY ausente ou em formato inesperado")
        self._url = EXPECTED_SUPABASE_URL
        self._key = service_key
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)

    def _fail(self, what: str, response: Optional[httpx.Response] = None, exc: Optional[Exception] = None) -> EnsoStoreError:
        if exc is not None:
            return EnsoStoreError(f"{what}: falha de rede ({type(exc).__name__})")
        body = (response.text[:300] if response is not None else "").replace(self._key, "[REDACTED]")
        return EnsoStoreError(f"{what}: HTTP {response.status_code if response is not None else '-'} {body}")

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

    def existing(self, series_key: str) -> dict[str, float]:
        """center_month (YYYY-MM-01) -> anomalia ja gravada, paginado (PostgREST limita linhas por resposta)."""
        out: dict[str, float] = {}
        offset = 0
        while True:
            params = {
                "select": "center_month,anomaly",
                "series_key": f"eq.{series_key}",
                "order": "center_month.asc",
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
                raise EnsoStoreError("leitura da serie gravada: resposta fora do contrato")
            for row in rows:
                if isinstance(row, dict) and isinstance(row.get("anomaly"), (int, float)):
                    out[str(row.get("center_month"))[:10]] = float(row["anomaly"])
            if len(rows) < PAGE:
                return out
            offset += PAGE
