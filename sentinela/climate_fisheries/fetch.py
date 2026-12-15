"""Download publico da FAO (sem credenciais) com allowlist de host e teto de bytes."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin, urlsplit

import httpx

from .sources import ALLOWED_HOSTS

MAX_BYTES = 40_000_000  # Capture_2026.1.0.zip tem 5,8 MB; o indice tem < 50 kB
USER_AGENT = "SentinelaHL-Fisheries/1.0 (+https://github.com/henriquelobog-br/sentinela-hl)"


class FisheriesFetchError(RuntimeError):
    """Falha de rede/HTTP/contrato ao baixar uma fonte."""


@dataclass(frozen=True)
class Fetched:
    url: str
    body: bytes
    sha256: str


def check_url(url: str) -> str:
    parts = urlsplit(url)
    if (parts.scheme != "https" or (parts.hostname or "") not in ALLOWED_HOSTS or parts.port
            or parts.username):
        raise FisheriesFetchError(f"URL fora da allowlist: {parts.scheme}://{parts.hostname}")
    return url


class FaoFetcher:
    """Sem redirecionamento automatico; aceita 1 redirecionamento para a MESMA allowlist."""

    def __init__(self, client: Optional[httpx.Client] = None, timeout: float = 120.0) -> None:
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
            raise FisheriesFetchError(f"{url}: falha de rede ({type(exc).__name__})") from None

    def fetch(self, url: str) -> Fetched:
        check_url(url)
        response = self._get(url)
        if response.status_code in (301, 302, 307, 308):
            target = urljoin(url, response.headers.get("location", ""))
            check_url(target)
            response = self._get(target)
        if response.status_code != 200:
            raise FisheriesFetchError(f"{url}: HTTP {response.status_code}")
        body = response.content
        if len(body) > MAX_BYTES:
            raise FisheriesFetchError(f"{url}: resposta maior que {MAX_BYTES} bytes")
        return Fetched(url, body, hashlib.sha256(body).hexdigest())
