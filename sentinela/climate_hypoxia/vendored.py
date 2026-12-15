"""Arquivo CC0 do GRIIDC versionado no repositorio (fonte padrao de 1985-2014).

data.griidc.org fica atras do Cloudflare e responde HTTP 403 aos IPs dos runners do GitHub Actions
(execucoes #1 e #2 de 15/12/2026). Por isso o pipeline le a copia versionada, conferida por sha256 e
tamanho fixos no codigo E pelo arquivo de proveniencia. Qualquer divergencia falha alto (nada e gravado).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .parse import HypoxiaContractError
from .sources import GRIIDC_FILE_NAME, GRIIDC_VENDORED_SHA256, GRIIDC_VENDORED_SIZE

VENDORED_DIR = Path(__file__).resolve().parent / "data" / "griidc_R4.x264.000-0032"
VENDORED_XLSX = VENDORED_DIR / GRIIDC_FILE_NAME
VENDORED_PROVENANCE = VENDORED_DIR / "PROVENIENCIA.json"


@dataclass(frozen=True)
class Vendored:
    body: bytes
    sha256: str
    size: int


def load_vendored(xlsx: Path | None = None, provenance: Path | None = None) -> Vendored:
    """Le a copia versionada e confere sha256/tamanho contra o pino do codigo e a proveniencia."""
    xlsx = xlsx or VENDORED_XLSX
    provenance = provenance or VENDORED_PROVENANCE
    try:
        body = xlsx.read_bytes()
        meta = json.loads(provenance.read_text(encoding="utf-8"))
    except OSError as exc:
        raise HypoxiaContractError(f"arquivo GRIIDC versionado ilegivel ({type(exc).__name__})") from None
    except json.JSONDecodeError:
        raise HypoxiaContractError("proveniencia do GRIIDC versionado nao e JSON") from None
    sha = hashlib.sha256(body).hexdigest()
    if sha != GRIIDC_VENDORED_SHA256 or len(body) != GRIIDC_VENDORED_SIZE:
        raise HypoxiaContractError(
            f"arquivo GRIIDC versionado diferente do esperado: sha256={sha[:12]} bytes={len(body)}; "
            f"esperado sha256={GRIIDC_VENDORED_SHA256[:12]} bytes={GRIIDC_VENDORED_SIZE}")
    if not isinstance(meta, dict) or meta.get("sha256") != sha or meta.get("size_bytes") != len(body):
        raise HypoxiaContractError("proveniencia do GRIIDC versionado nao confere com o arquivo")
    if meta.get("original_filename") != GRIIDC_FILE_NAME:
        raise HypoxiaContractError("proveniencia do GRIIDC versionado: nome original inesperado")
    return Vendored(body, sha, len(body))
