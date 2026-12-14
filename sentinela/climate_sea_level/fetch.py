"""Download das fontes publicas do nivel do mar (sem credenciais) com allowlist de host e teto de bytes."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin, urlsplit

import httpx

from .sources import ALLOWED_HOSTS

# Tetos por tipo (observado em 14/12/2026: zip PSMSL 18,97 MB; mapa CU 1,05 MB; tenv3 ate 1,62 MB).
MAX_BYTES_DEFAULT = 2_000_000
MAX_BYTES_ZIP = 40_000_000
MAX_BYTES_TENV3 = 8_000_000
USER_AGENT = "SentinelaHL-SeaLevel/1.0 (+https://github.com/henriquelobog-br/sentinela-hl)"


class SeaLevelFetchError(RuntimeError):
    """Falha de rede/HTTP/contrato ao baixar uma fonte."""


@dataclass(frozen=True)
class Fetched:
    url: str
    body: bytes
    sha256: str
    last_modified: Optional[str]

    def ascii(self) -> str:
        try:
            return self.body.decode("ascii")
        except UnicodeDecodeError:
            raise SeaLevelFetchError(f"{self.url}: conteudo nao e texto ASCII") from None

    def html(self) -> str:
        return self.body.decode("utf-8", errors="replace")


def check_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or (parts.hostname or "") not in ALLOWED_HOSTS or parts.port or parts.username:
        raise SeaLevelFetchError(f"URL fora da allowlist: {parts.scheme}://{parts.hostname}")
    return url


def max_bytes_for(url: str) -> int:
    if url.endswith(".zip"):
        return MAX_BYTES_ZIP
    if url.endswith(".tenv3"):
        return MAX_BYTES_TENV3
    return MAX_BYTES_DEFAULT


class SeaLevelFetcher:
    """Sem redirecionamento automatico; aceita no maximo 1 redirecionamento para a MESMA allowlist."""

    def __init__(self, client: Optional[httpx.Client] = None, timeout: float = 60.0) -> None:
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
            raise SeaLevelFetchError(f"{url}: falha de rede ({type(exc).__name__})") from None

    def fetch(self, url: str) -> Fetched:
        check_url(url)
        response = self._get(url)
        if response.status_code in (301, 302, 307, 308):
            target = urljoin(url, response.headers.get("location", ""))
            check_url(target)
            response = self._get(target)
        if response.status_code != 200:
            raise SeaLevelFetchError(f"{url}: HTTP {response.status_code}")
        body = response.content
        limit = max_bytes_for(url)
        if len(body) > limit:
            raise SeaLevelFetchError(f"{url}: resposta maior que {limit} bytes")
        return Fetched(url, body, hashlib.sha256(body).hexdigest(), response.headers.get("last-modified"))
