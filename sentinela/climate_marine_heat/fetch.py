"""Download das fontes publicas (sem credenciais) com allowlist de host, 1 redirecionamento e teto de bytes."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from .sources import ALLOWED_HOSTS, REEF_MASK_URL

# Tetos (observado em 14/12/2026: estacao virtual 1,27 MB; OISST/ano 1,36 MB; baa5 0,6-0,9 MB; dhw 4,9 MB;
# mascara de recifes 140,2 MB).
MAX_BYTES_DEFAULT = 4_000_000
MAX_BYTES_DHW = 16_000_000
MAX_BYTES_MASK = 200_000_000
USER_AGENT = "SentinelaHL-MarineHeat/1.0 (+https://github.com/henriquelobog-br/sentinela-hl)"


class MarineHeatFetchError(RuntimeError):
    """Falha de rede/HTTP/contrato ao baixar uma fonte."""


class NotPublished(MarineHeatFetchError):
    """HTTP 404: o arquivo do dia ainda nao foi publicado."""


@dataclass(frozen=True)
class Fetched:
    url: str
    body: bytes
    sha256: str
    last_modified: str | None

    def ascii(self) -> str:
        try:
            return self.body.decode("ascii")
        except UnicodeDecodeError:
            raise MarineHeatFetchError(f"{self.url}: conteudo nao e texto ASCII") from None


def check_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or (parts.hostname or "") not in ALLOWED_HOSTS or parts.port or parts.username:
        raise MarineHeatFetchError(f"URL fora da allowlist: {parts.scheme}://{parts.hostname}")
    return url


def max_bytes_for(url: str) -> int:
    if url == REEF_MASK_URL:
        return MAX_BYTES_MASK
    if "/daily/dhw/" in url:
        return MAX_BYTES_DHW
    return MAX_BYTES_DEFAULT


class MarineHeatFetcher:
    """Sem redirecionamento automatico; aceita no maximo 1 redirecionamento para a MESMA allowlist."""

    def __init__(self, client: httpx.Client | None = None, timeout: float = 180.0) -> None:
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)

    def _once(self, url: str) -> httpx.Response:
        return self._client.get(url, headers={"user-agent": USER_AGENT, "accept": "*/*"})

    def _get(self, url: str) -> httpx.Response:
        try:
            try:
                return self._once(url)
            except (httpx.TimeoutException, httpx.NetworkError):
                return self._once(url)  # uma nova tentativa so para rede/timeout
        except httpx.HTTPError as exc:
            raise MarineHeatFetchError(f"{url}: falha de rede ({type(exc).__name__})") from None

    def fetch(self, url: str) -> Fetched:
        check_url(url)
        response = self._get(url)
        if response.status_code in (301, 302, 307, 308):
            target = urljoin(url, response.headers.get("location", ""))
            check_url(target)
            response = self._get(target)
        if response.status_code == 404:
            raise NotPublished(f"{url}: HTTP 404")
        if response.status_code != 200:
            raise MarineHeatFetchError(f"{url}: HTTP {response.status_code}")
        body = response.content
        limit = max_bytes_for(url)
        if len(body) > limit:
            raise MarineHeatFetchError(f"{url}: resposta maior que {limit} bytes")
        return Fetched(url, body, hashlib.sha256(body).hexdigest(), response.headers.get("last-modified"))
