"""Download das fontes publicas ENSO (sem credenciais) com allowlist de host e teto de bytes."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

import httpx

from .sources import ALLOWED_HOSTS

MAX_BYTES = 1_000_000
USER_AGENT = "SentinelaHL-ENSO/1.0 (+https://github.com/henriquelobog-br/sentinela-hl)"


class EnsoFetchError(RuntimeError):
    """Falha de rede/HTTP/contrato ao baixar uma fonte."""


@dataclass(frozen=True)
class Fetched:
    url: str
    text: str
    sha256: str
    last_modified: Optional[str]


def check_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or (parts.hostname or "") not in ALLOWED_HOSTS or parts.port or parts.username:
        raise EnsoFetchError(f"URL fora da allowlist: {parts.scheme}://{parts.hostname}")
    return url


class EnsoFetcher:
    def __init__(self, client: Optional[httpx.Client] = None, timeout: float = 30.0) -> None:
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)

    def _once(self, url: str) -> httpx.Response:
        return self._client.get(url, headers={"user-agent": USER_AGENT, "accept": "text/plain, */*"})

    def fetch(self, url: str) -> Fetched:
        check_url(url)
        try:
            try:
                response = self._once(url)
            except (httpx.TimeoutException, httpx.NetworkError):
                response = self._once(url)  # uma nova tentativa so para rede/timeout
        except httpx.HTTPError as exc:
            raise EnsoFetchError(f"{url}: falha de rede ({type(exc).__name__})") from None
        if response.status_code != 200:
            raise EnsoFetchError(f"{url}: HTTP {response.status_code}")
        body = response.content
        if len(body) > MAX_BYTES:
            raise EnsoFetchError(f"{url}: resposta maior que {MAX_BYTES} bytes")
        try:
            text = body.decode("ascii")
        except UnicodeDecodeError:
            raise EnsoFetchError(f"{url}: conteudo nao e texto ASCII") from None
        return Fetched(url, text, hashlib.sha256(body).hexdigest(), response.headers.get("last-modified"))
