"""Download HTTPS allowlisted do GES DISC com token Earthdata (Bearer) sem vazamento."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin, urlsplit

import httpx

# Hosts que podem receber o header Authorization: Bearer.
# O GES DISC (data.gesdisc.earthdata.nasa.gov) redireciona para urs.earthdata.nasa.gov/oauth/authorize
# para validar o Bearer token e emitir o cookie de sessao de volta em data.gesdisc.earthdata.nasa.gov/login.
GESDISC_HOSTS = frozenset({"data.gesdisc.earthdata.nasa.gov"})
URS_HOST = "urs.earthdata.nasa.gov"
# Destinos de redirecionamento assinados (URL pre-assinada; nunca recebem o token nem cookies).
SIGNED_REDIRECT_HOSTS = frozenset(
    {
        "d2b3c3wh8s6en5.cloudfront.net",
        "gesdisc-cumulus-prod-protected.s3.us-west-2.amazonaws.com",
        "gesdisc-cumulus-prod-protected.s3.amazonaws.com",
    }
)
HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"
DEFAULT_MAX_BYTES = 250 * 1024 * 1024
_REDIRECTS = {301, 302, 303, 307, 308}


class EarthdataError(RuntimeError):
    """Falha de download (mensagem nunca contem o token)."""


class EarthdataAuthError(EarthdataError):
    """Token ausente, invalido/expirado ou EULA do GES DISC nao aceito."""


class EarthdataHostError(EarthdataError):
    """URL ou redirecionamento fora da allowlist."""


def redact(text: str, *secrets: Optional[str]) -> str:
    out = str(text)
    for secret in secrets:
        if secret:
            out = out.replace(secret, "[REDACTED]")
    return out


def _check_url(url: str, allowed: frozenset[str]) -> str:
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https":
        raise EarthdataHostError(f"esquema nao permitido: {parts.scheme or '-'}")
    if parts.username or parts.password:
        raise EarthdataHostError("credenciais embutidas em URL nao sao permitidas")
    if parts.port not in (None, 443):
        raise EarthdataHostError("porta nao permitida")
    if host not in allowed:
        raise EarthdataHostError(f"host fora da allowlist: {host or '-'}")
    return host


def _is_urs_authorize(url: str) -> bool:
    parts = urlsplit(url)
    return parts.hostname == URS_HOST and parts.path.startswith("/oauth/authorize")


@dataclass(frozen=True)
class DownloadResult:
    path: Path
    bytes: int
    final_host: str


class EarthdataDownloader:
    def __init__(
        self,
        token: str,
        *,
        client: Optional[httpx.Client] = None,
        max_bytes: int = DEFAULT_MAX_BYTES,
        max_redirects: int = 8,
        timeout: float = 180.0,
    ) -> None:
        if not token or not token.strip():
            raise EarthdataAuthError("SENTINELA_EARTHDATA_TOKEN ausente")
        self._token = token.strip()
        # trust_env=False: impede que httpx injete credenciais de ~/.netrc ou proxies do ambiente.
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)
        self._max_bytes = max_bytes
        self._max_redirects = max_redirects

    def download(self, url: str, dest: Path) -> DownloadResult:
        try:
            return self._download(url, dest)
        except EarthdataError as exc:
            dest.unlink(missing_ok=True)
            raise type(exc)(redact(str(exc), self._token)) from None
        except httpx.HTTPError as exc:
            dest.unlink(missing_ok=True)
            raise EarthdataError(f"falha de rede no download ({type(exc).__name__})") from None

    def _download(self, url: str, dest: Path) -> DownloadResult:
        host = _check_url(url, GESDISC_HOSTS)
        current = url
        urs_hops = 0
        for _ in range(self._max_redirects + 1):
            send_bearer = host in GESDISC_HOSTS or _is_urs_authorize(current)
            headers = {"Authorization": f"Bearer {self._token}"} if send_bearer else {}
            with self._client.stream("GET", current, headers=headers) as response:
                status = response.status_code
                if status in _REDIRECTS:
                    location = response.headers.get("location")
                    if not location:
                        raise EarthdataError(f"redirecionamento sem Location em {host}")
                    nxt = urljoin(current, location)
                    nxt_host = _check_url(nxt, GESDISC_HOSTS | SIGNED_REDIRECT_HOSTS | {URS_HOST})
                    if nxt_host == URS_HOST:
                        if not _is_urs_authorize(nxt) or urs_hops >= 1:
                            raise EarthdataAuthError(
                                "Earthdata recusou o token (redirecionou para o login URS): "
                                "token invalido/expirado ou EULA do GES DISC nao aceito"
                            )
                        urs_hops += 1
                    host = nxt_host
                    current = nxt
                    continue
                if status in (401, 403):
                    raise EarthdataAuthError(f"HTTP {status} em {host}: token invalido/expirado ou EULA nao aceito")
                if host == URS_HOST:
                    raise EarthdataAuthError(
                        f"Earthdata retornou HTTP {status} no login URS: "
                        "token invalido/expirado ou EULA do GES DISC nao aceito"
                    )
                if status != 200:
                    raise EarthdataError(f"HTTP {status} em {host}")
                declared = response.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > self._max_bytes:
                    raise EarthdataError("arquivo maior que o limite configurado")
                total = 0
                with dest.open("wb") as fh:
                    for chunk in response.iter_bytes():
                        total += len(chunk)
                        if total > self._max_bytes:
                            raise EarthdataError("arquivo maior que o limite configurado")
                        fh.write(chunk)
                with dest.open("rb") as fh:
                    if fh.read(8) != HDF5_SIGNATURE:
                        raise EarthdataError(f"conteudo de {host} nao e NetCDF4/HDF5")
                return DownloadResult(dest, total, host)
        raise EarthdataError("redirecionamentos demais")
