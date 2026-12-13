"""Descoberta de granulos mensais MERRA-2 via NASA CMR (publico, sem credencial)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Iterable, Optional
from urllib.parse import urlsplit

import httpx

from .catalog import COLLECTION_VERSION, COLLECTIONS, Collection

CMR_GRANULES_URL = "https://cmr.earthdata.nasa.gov/search/granules.json"
DATA_HOST = "data.gesdisc.earthdata.nasa.gov"
# Lag normal do MERRA-2 mensal: 25-55 dias apos o fim do mes. Acima disso + folga = serie parada.
MAX_STALENESS_DAYS = 100
_YM = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


class CmrError(RuntimeError):
    """Falha na descoberta CMR (rede, contrato ou ausencia de granulo)."""


@dataclass(frozen=True)
class Granule:
    collection: str
    concept_id: str
    granule_name: str
    year_month: str
    url: str
    updated: Optional[datetime]


def validate_year_month(value: str) -> str:
    if not _YM.match(value or ""):
        raise ValueError("year_month deve ser YYYY-MM")
    return value


def month_end(year_month: str) -> date:
    y, m = (int(p) for p in year_month.split("-"))
    nxt = date(y + (m == 12), 1 if m == 12 else m + 1, 1)
    return date.fromordinal(nxt.toordinal() - 1)


def _parse_dt(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _data_link(entry: dict[str, Any], collection: Collection, granule_name: str) -> Optional[str]:
    prefix = f"/data/MERRA2_MONTHLY/{collection.short_name}.{COLLECTION_VERSION}/"
    for link in entry.get("links") or []:
        if not isinstance(link, dict):
            continue
        href = link.get("href")
        if not isinstance(href, str) or not str(link.get("rel", "")).endswith("/data#"):
            continue
        parts = urlsplit(href)
        if (
            parts.scheme == "https"
            and parts.hostname == DATA_HOST
            and parts.port is None
            and not parts.username
            and not parts.query
            and parts.path.startswith(prefix)
            and parts.path.endswith("/" + granule_name)
        ):
            return href
    return None


def parse_granules(payload: Any, collection: Collection) -> list[Granule]:
    if not isinstance(payload, dict) or not isinstance(payload.get("feed"), dict):
        raise CmrError("resposta CMR fora do contrato (feed ausente)")
    entries = payload["feed"].get("entry")
    if not isinstance(entries, list):
        raise CmrError("resposta CMR fora do contrato (entry ausente)")
    name_re = re.compile(rf"^MERRA2_\d{{3}}\.tavgM_2d_{collection.file_tag}_Nx\.(\d{{4}})(\d{{2}})\.nc4$")
    out: list[Granule] = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("collection_concept_id") != collection.concept_id:
            continue
        name = entry.get("producer_granule_id")
        match = name_re.match(name) if isinstance(name, str) else None
        if not match:
            continue
        ym = f"{match.group(1)}-{match.group(2)}"
        if not str(entry.get("time_start", "")).startswith(ym):
            continue
        url = _data_link(entry, collection, name)
        if url is None:
            continue
        out.append(Granule(collection.short_name, collection.concept_id, name, ym, url, _parse_dt(entry.get("updated"))))
    return out


class CmrClient:
    def __init__(self, client: Optional[httpx.Client] = None, timeout: float = 30.0) -> None:
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)

    def _search(self, collection: Collection, extra: dict[str, str]) -> list[Granule]:
        params = {
            "short_name": collection.short_name,
            "version": COLLECTION_VERSION,
            "provider": "GES_DISC",
            "sort_key": "-start_date",
            "page_size": "6",
            **extra,
        }
        try:
            response = self._client.get(CMR_GRANULES_URL, params=params)
        except httpx.HTTPError as exc:
            raise CmrError(f"falha de rede no CMR ({type(exc).__name__})") from None
        if response.status_code != 200:
            raise CmrError(f"CMR respondeu HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError:
            raise CmrError("CMR devolveu JSON invalido") from None
        return parse_granules(payload, collection)

    def latest(self, collection: Collection) -> Granule:
        granules = self._search(collection, {})
        if not granules:
            raise CmrError(f"nenhum granulo valido para {collection.short_name}")
        return max(granules, key=lambda g: g.year_month)

    def for_month(self, collection: Collection, year_month: str) -> Granule:
        validate_year_month(year_month)
        temporal = f"{year_month}-01T00:00:00Z,{year_month}-01T23:59:59Z"
        granules = [g for g in self._search(collection, {"temporal": temporal}) if g.year_month == year_month]
        if not granules:
            raise CmrError(f"{collection.short_name} ainda sem granulo publicado para {year_month}")
        epoch = datetime.min.replace(tzinfo=timezone.utc)
        return max(granules, key=lambda g: g.updated or epoch)


def latest_common_month(latest: Iterable[Granule], *, today: date) -> str:
    months = [g.year_month for g in latest]
    if not months:
        raise CmrError("nenhuma colecao consultada")
    common = min(months)
    age = (today - month_end(common)).days
    if age > MAX_STALENESS_DAYS:
        raise CmrError(f"ultimo mes comum {common} esta defasado ({age} dias apos o fim do mes)")
    return common


def discover(cmr: CmrClient, year_month: Optional[str], *, today: date) -> dict[str, Granule]:
    if year_month is None:
        year_month = latest_common_month([cmr.latest(c) for c in COLLECTIONS.values()], today=today)
    return {short: cmr.for_month(c, year_month) for short, c in COLLECTIONS.items()}
