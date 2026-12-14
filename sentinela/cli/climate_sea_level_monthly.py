"""CLI Fase Nivel do Mar: GMSL do CU + maregrafos (PSMSL/UHSLC) + GNSS (NGL MIDAS) + painel regional -> Supabase.

Exemplos:
  python -m sentinela.cli.climate_sea_level_monthly --dry-run
  python -m sentinela.cli.climate_sea_level_monthly
  python -m sentinela.cli.climate_sea_level_monthly --accept-rebase   # so em disparo manual, apos revisao humana

Ambiente (somente server-side / GitHub Actions; nunca impressos): SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY.
--dry-run nunca grava; se a chave existir, apenas LE a serie gravada para testar as travas.
Valores gravados sao NATIVOS (CU: mm no zero do CU; PSMSL/UHSLC: mm no datum de cada segmento). A linha de base
de exibicao (media de 1993 no global; media do proprio segmento nos maregrafos) e aplicada no servidor do site.
Nada aqui usa credenciais do Earthdata.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, timezone
from typing import Callable, Optional

from sentinela.climate_sea_level.fetch import (
    Fetched,
    SeaLevelFetcher,
    SeaLevelFetchError,
)
from sentinela.climate_sea_level.parse import (
    SeaLevelContractError,
    cu_releases,
    parse_cu_map,
    parse_midas,
)
from sentinela.climate_sea_level.pipeline import (
    build_cu,
    build_gnss,
    build_psmsl,
    build_regional,
    build_uhslc,
    freshness,
    guard,
    series_key,
)
from sentinela.climate_sea_level.sources import (
    CU_DATA_PAGE,
    CU_KEY,
    CU_KNOWN_RELEASE,
    CU_MAP_PAGE,
    CU_RELEASE_PAGE,
    GAUGES,
    GNSS_CANDIDATES,
    NGL_MIDAS_URL,
    PSMSL_ZIP_URL,
    cu_map_url,
    cu_series_url,
    tenv3_url,
    uhslc_fd_url,
)
from sentinela.climate_sea_level.store import (
    REGIONAL_TABLE,
    SERIES_TABLE,
    VLM_TABLE,
    SeaLevelStoreError,
    SupabaseSeaLevelStore,
)

EXIT_OK, EXIT_DATA, EXIT_CONFIG = 0, 1, 2
DATA_ERRORS = (SeaLevelFetchError, SeaLevelContractError, ValueError)


def _redact(text: str, *secrets: str) -> str:
    out = str(text)
    for secret in secrets:
        if secret:
            out = out.replace(secret, "[REDACTED]")
    return out


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Nivel do mar mensal (CU + PSMSL + UHSLC + NGL)")
    p.add_argument("--dry-run", action="store_true", help="valida e calcula sem gravar no Supabase")
    p.add_argument(
        "--accept-rebase",
        action="store_true",
        help="aceita mudanca do historico antigo (nova release/datum); so em disparo manual",
    )
    return p


def resolve_cu_release(fetcher, log) -> tuple[str, str]:
    """(release, url da serie). Le a pagina /data do CU; se falhar, usa a ultima release conhecida (com aviso)."""
    try:
        releases = cu_releases(fetcher.fetch(CU_DATA_PAGE).html())
        if not releases:
            raise SeaLevelContractError("nenhuma release listada em /data")
        release = releases[0]
        target = cu_series_url(release)
        slug = release.replace("_", "")
        for page in (slug, slug + "-0"):
            html = fetcher.fetch(CU_RELEASE_PAGE.format(slug=page)).html()
            if f'href="{target}"' in html:
                if release != CU_KNOWN_RELEASE:
                    log(f"info CU: release nova {release} (conhecida: {CU_KNOWN_RELEASE})")
                return release, target
        raise SeaLevelContractError(f"link da serie sazonal removida da {release} nao encontrado")
    except DATA_ERRORS as exc:
        log(f"aviso CU: resolucao da release falhou ({type(exc).__name__}: {exc}); usando {CU_KNOWN_RELEASE}")
        return CU_KNOWN_RELEASE, cu_series_url(CU_KNOWN_RELEASE)


def _summary(records: list[dict]) -> list[str]:
    groups: dict[tuple, list[dict]] = {}
    for r in records:
        groups.setdefault(series_key(r), []).append(r)
    lines = []
    for key, rows in sorted(groups.items()):
        rows.sort(key=lambda r: r["period_start"])
        lines.append(
            f"serie {'/'.join(key)} n={len(rows)} {rows[0]['period_start']}->{rows[-1]['period_start']} "
            f"primeiro={rows[0]['value_mm']:.3f} ultimo={rows[-1]['value_mm']:.3f} mm"
        )
    return lines


def main(
    argv: Optional[list[str]] = None,
    *,
    env: Optional[dict[str, str]] = None,
    fetcher: Optional[object] = None,
    store_factory: Optional[Callable[[str, str], object]] = None,
    today: Optional[date] = None,
    out=None,
) -> int:
    env = dict(os.environ) if env is None else env
    out = out or sys.stdout
    service_key = env.get("SUPABASE_SERVICE_ROLE_KEY", "")

    def log(message: str) -> None:
        print(_redact(message, service_key), file=out, flush=True)

    args = _parser().parse_args(argv)
    today = today or datetime.now(timezone.utc).date()

    store = None
    if not args.dry_run or service_key:
        try:
            store = (store_factory or (lambda u, k: SupabaseSeaLevelStore(url=u, service_key=k)))(
                env.get("SUPABASE_URL", ""), service_key
            )
        except SeaLevelStoreError as exc:
            if not args.dry_run:
                log(f"erro_config: {exc}")
                return EXIT_CONFIG
            log(f"dry_run sem leitura do banco: {exc}")
            store = None

    fetcher = fetcher or SeaLevelFetcher()
    status = EXIT_OK

    # 1) CU (primario, obrigatorio): qualquer falha => nada gravado.
    release, cu_url = resolve_cu_release(fetcher, log)
    try:
        cu_file = fetcher.fetch(cu_url)
        cu = build_cu(cu_file, release)
    except DATA_ERRORS as exc:
        log(f"erro_dados CU {type(exc).__name__}: {exc}")
        log("nao_gravado: o CU (nivel medio global) e obrigatorio")
        return EXIT_DATA
    log(f"fonte CU release={release} sha256={cu_file.sha256[:12]} last_modified={cu_file.last_modified or '-'}")
    series = list(cu.records)
    info, warnings = list(cu.info), list(cu.warnings)

    # 2) Fontes secundarias: falha nao impede gravar o resto, mas a execucao sai com erro.
    def secondary(label: str, fn):
        nonlocal status
        try:
            return fn()
        except DATA_ERRORS as exc:
            log(f"erro_dados {label} {type(exc).__name__}: {exc}")
            status = EXIT_DATA
            return None

    def _psmsl():
        f = fetcher.fetch(PSMSL_ZIP_URL)
        log(f"fonte PSMSL sha256={f.sha256[:12]} bytes={len(f.body)} last_modified={f.last_modified or '-'}")
        return build_psmsl(f)

    def _uhslc(station: str, uid: int):
        f = fetcher.fetch(uhslc_fd_url(uid))
        log(f"fonte UHSLC d{uid} sha256={f.sha256[:12]} last_modified={f.last_modified or '-'}")
        return build_uhslc(f, station)

    for built in [secondary("PSMSL", _psmsl)] + [
        secondary(f"UHSLC d{g.uhslc_fd_id}", lambda g=g: _uhslc(g.key, g.uhslc_fd_id))
        for g in GAUGES.values()
        if g.uhslc_fd_id is not None
    ]:
        if built is not None:
            series.extend(built.records)
            info.extend(built.info)
            warnings.extend(built.warnings)

    def _gnss():
        midas = fetcher.fetch(NGL_MIDAS_URL)
        midas_rows = parse_midas(midas.ascii())
        tenv: dict[str, Fetched] = {}
        for site in GNSS_CANDIDATES:
            got = secondary(f"NGL tenv3 {site}", lambda site=site: fetcher.fetch(tenv3_url(site)))
            if got is not None:
                tenv[site] = got
        log(f"fonte NGL MIDAS sha256={midas.sha256[:12]} last_modified={midas.last_modified or '-'} tenv3={len(tenv)}/{len(GNSS_CANDIDATES)}")
        return build_gnss(midas, midas_rows, tenv)

    gnss = secondary("NGL", _gnss)
    vlm = gnss.records if gnss is not None else []
    if gnss is not None:
        info.extend(gnss.info)

    def _map():
        page = fetcher.fetch(CU_MAP_PAGE).html()
        target = cu_map_url(release)
        if f'href="{target}"' not in page:
            raise SeaLevelContractError(f"mapa da {release} nao listado em {CU_MAP_PAGE}")
        f = fetcher.fetch(target)
        return parse_cu_map(f.body, release=release), f

    got_map = secondary("CU mapa", _map)
    regional = build_regional(got_map[0] if got_map else None, got_map[1] if got_map else None, cu.records)
    info.extend(regional.info)
    warnings.extend(regional.warnings)

    for line in _summary(series):
        log(line)
    log(f"vlm estacoes={len(vlm)} aprovadas={sum(1 for r in vlm if r['usable'])} aplicadas={sum(1 for r in vlm if r['applied'])}")
    log(f"regional linhas={len(regional.records)} (CU recalculadas={sum(1 for r in regional.records if not r['is_static'])})")
    for line in info:
        log(f"info {line}")
    for w in warnings:
        log(f"aviso {w}")
    stale = freshness(series, today)
    if stale:
        log(f"aviso {stale}")

    # 3) Travas contra o banco (series).
    try:
        existing = store.existing() if store is not None else {}
    except SeaLevelStoreError as exc:
        log(f"erro_dados {exc}")
        return EXIT_DATA
    reports = guard(series, existing, accept_rebase=args.accept_rebase)
    blocked: set[tuple] = set()
    for key, rep in sorted(reports.items()):
        for err in rep.errors:
            log(f"bloqueado {err}")
        if rep.errors:
            blocked.add(key)
    if any(k[0] == CU_KEY for k in blocked):
        log("nao_gravado: trava acionada no CU; nada gravado")
        return EXIT_DATA
    if blocked:
        status = EXIT_DATA
    to_write = [r for r in series if series_key(r) not in blocked]
    new_rows = sum(rep.new_rows for k, rep in reports.items() if k not in blocked)
    revised = sum(rep.revised_recent for k, rep in reports.items() if k not in blocked)
    log(f"travas ok novas={new_rows} revisadas_recentes={revised} bloqueadas={len(blocked)}")

    if args.dry_run:
        log(
            f"dry_run registros series={len(to_write)} vlm={len(vlm)} regional={len(regional.records)} (nada gravado)"
        )
        return status
    try:
        n1 = store.upsert(SERIES_TABLE, to_write)  # type: ignore[union-attr]
        n2 = store.upsert(VLM_TABLE, vlm) if vlm else 0  # type: ignore[union-attr]
        n3 = store.upsert(REGIONAL_TABLE, regional.records)  # type: ignore[union-attr]
    except SeaLevelStoreError as exc:
        log(f"erro_dados upsert {exc}")
        return EXIT_DATA
    log(f"upsert_ok series={n1} vlm={n2} regional={n3}")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
