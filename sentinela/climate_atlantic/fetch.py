"""Download das fontes publicas da Fase Atlantico (sem credenciais) com allowlist de host e teto de bytes."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin, urlsplit

import httpx

from .sources import ALLOWED_HOSTS, RAPID_FILE_BASE

MAX_BYTES_TEXT = 1_000_000
MAX_BYTES_NETCDF = 20_000_000  # RAPID_transports_v2024-2.nc tem 7.050.022 bytes
USER_AGENT = "SentinelaHL-Atlantic/1.0 (+https://github.com/henriquelobog-br/sentinela-hl)"


class AtlanticFetchError(RuntimeError):
    """Falha de rede/HTTP/contrato ao baixar uma fonte."""


@dataclass(frozen=True)
class Fetched:
    url: str
    body: bytes
    sha256: str
    last_modified: Optional[str]

    @property
    def text(self) -> str:
        try:
            return self.body.decode("ascii")
        except UnicodeDecodeError:
            raise AtlanticFetchError(f"{self.url}: conteudo nao e texto ASCII") from None

    @property
    def html(self) -> str:
        """Pagina HTML (UTF-8; bytes invalidos substituidos): so usada para achar nomes de arquivo por regex."""
        return self.body.decode("utf-8", "replace")


def check_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or (parts.hostname or "") not in ALLOWED_HOSTS or parts.port or parts.username:
        raise AtlanticFetchError(f"URL fora da allowlist: {parts.scheme}://{parts.hostname}")
    return url


def max_bytes(url: str) -> int:
    return MAX_BYTES_NETCDF if url.startswith(RAPID_FILE_BASE) and url.endswith(".nc") else MAX_BYTES_TEXT


class AtlanticFetcher:
    """Sem redirecionamento automatico; aceita no maximo 1 redirecionamento para a MESMA allowlist."""

    def __init__(self, client: Optional[httpx.Client] = None, timeout: float = 120.0) -> None:
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)

    def _once(self, url: str) -> httpx.Response:
        return self._client.get(url, headers={"user-agent": USER_AGENT, "accept": "text/plain, text/html, application/x-netcdf, */*"})

    def _get(self, url: str) -> httpx.Response:
        try:
            try:
                return self._once(url)
            except (httpx.TimeoutException, httpx.NetworkError):
                return self._once(url)  # uma nova tentativa so para rede/timeout
        except httpx.HTTPError as exc:
            raise AtlanticFetchError(f"{url}: falha de rede ({type(exc).__name__})") from None

    def fetch(self, url: str) -> Fetched:
        check_url(url)
        response = self._get(url)
        if response.status_code in (301, 302, 307, 308):
            target = urljoin(url, response.headers.get("location", ""))
            check_url(target)
            response = self._get(target)
        if response.status_code != 200:
            raise AtlanticFetchError(f"{url}: HTTP {response.status_code}")
        body = response.content
        if len(body) > max_bytes(url):
            raise AtlanticFetchError(f"{url}: resposta maior que {max_bytes(url)} bytes")
        return Fetched(url, body, hashlib.sha256(body).hexdigest(), response.headers.get("last-modified"))
