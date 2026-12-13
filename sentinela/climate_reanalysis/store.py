"""Persistencia via Supabase REST (PostgREST) com service_role somente server-side."""

from __future__ import annotations

from typing import Any, Optional

import httpx

from .catalog import BASELINE_FIRST_YEAR, BASELINE_LAST_YEAR

EXPECTED_SUPABASE_URL = "https://bugnxcgvnnxxfwnzskbm.supabase.co"
TABLE = "climate_merra2_monthly"
CONFLICT = "year_month,region_key,variable"


class ClimateStoreError(RuntimeError):
    """Falha de persistencia (mensagem nunca contem a chave)."""


def _headers(service_key: str) -> dict[str, str]:
    headers = {"apikey": service_key, "content-type": "application/json"}
    if not service_key.startswith("sb_secret_"):
        headers["authorization"] = f"Bearer {service_key}"
    return headers


class SupabaseClimateStore:
    def __init__(self, *, url: str, service_key: str, client: Optional[httpx.Client] = None, timeout: float = 20.0) -> None:
        if (url or "").rstrip("/") != EXPECTED_SUPABASE_URL:
            raise ClimateStoreError("SUPABASE_URL diferente do alvo de producao esperado")
        if not service_key or not service_key.startswith(("sb_secret_", "eyJ")):
            raise ClimateStoreError("SUPABASE_SERVICE_ROLE_KEY ausente ou em formato inesperado")
        self._url = EXPECTED_SUPABASE_URL
        self._key = service_key
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)

    def _fail(self, what: str, response: Optional[httpx.Response] = None, exc: Optional[Exception] = None) -> ClimateStoreError:
        if exc is not None:
            return ClimateStoreError(f"{what}: falha de rede ({type(exc).__name__})")
        body = (response.text[:300] if response is not None else "").replace(self._key, "[REDACTED]")
        return ClimateStoreError(f"{what}: HTTP {response.status_code if response is not None else '-'} {body}")

    def upsert(self, records: list[dict[str, Any]]) -> int:
        if not records:
            return 0
        headers = _headers(self._key) | {"prefer": "resolution=merge-duplicates,return=minimal"}
        try:
            response = self._client.post(
                f"{self._url}/rest/v1/{TABLE}", params={"on_conflict": CONFLICT}, headers=headers, json=records
            )
        except httpx.HTTPError as exc:
            raise self._fail("upsert", exc=exc) from None
        if response.status_code not in (200, 201, 204):
            raise self._fail("upsert", response)
        return len(records)

    def baseline_values(self, region_key: str, variable: str, month: int) -> list[float]:
        dates = ",".join(f"{y}-{month:02d}-01" for y in range(BASELINE_FIRST_YEAR, BASELINE_LAST_YEAR + 1))
        params = {
            "select": "year_month,value",
            "region_key": f"eq.{region_key}",
            "variable": f"eq.{variable}",
            "year_month": f"in.({dates})",
        }
        try:
            response = self._client.get(f"{self._url}/rest/v1/{TABLE}", params=params, headers=_headers(self._key))
        except httpx.HTTPError as exc:
            raise self._fail("leitura da climatologia", exc=exc) from None
        if response.status_code != 200:
            raise self._fail("leitura da climatologia", response)
        rows = response.json()
        if not isinstance(rows, list):
            raise ClimateStoreError("leitura da climatologia: resposta fora do contrato")
        by_year: dict[str, float] = {}
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("value"), (int, float)):
                by_year[str(row.get("year_month"))[:4]] = float(row["value"])
        return list(by_year.values())
