"""Painel regional (12 resultados): 5 do mapa do CU (recalculados a cada release) + 7 estaticos do ESA CCI.

Os 7 resultados do ESA CCI foram calculados em 14/12/2026 a partir dos arquivos do CEDA (L4 v2.0 ate 2015 e
estacoes virtuais v3.0 ate 2021); esses produtos nao sao mais atualizados, por isso entram como constantes com
proveniencia. Taxas em mm/ano; IC 95 % por MQO com correcao AR(1) dos residuos.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .parse import CuMap

CCI_L4_URL = "https://dap.ceda.ac.uk/neodc/esacci/sea_level/data/L4/MSLA/v2.0/"
CCI_VS_URL = (
    "https://dap.ceda.ac.uk/neodc/esacci/sea_level/data/XTRACK_ALES_SLA/Trends_SelectedSites/v3.0/"
    "ESACCI-SEALEVEL-IND-MSLTR-MERGED-{track}-20250618-v3.0.nc"
)

# (region_key, rotulo, lat_min, lat_max, lon_min, lon_max) - mesmas caixas do plano (secao 1.4).
CU_BOXES: list[tuple[str, str, float, float, float, float]] = [
    ("abrolhos", "Banco dos Abrolhos (19,8-15,8 S; 40-37 W)", -19.8, -15.8, -40.0, -37.0),
    ("abrolhos_costa", "Faixa costeira de Abrolhos (19,8-15,8 S; 39,5-38 W)", -19.8, -15.8, -39.5, -38.0),
    ("abrolhos_offshore", "Abrolhos ao largo (19,8-15,8 S; 38-36 W)", -19.8, -15.8, -38.0, -36.0),
    ("salvador", "Salvador (13,5-12 S; 39-37,5 W)", -13.5, -12.0, -39.0, -37.5),
    ("atlantico_sul_oeste", "Atlantico Sul oeste (30-5 S; 50-25 W)", -30.0, -5.0, -50.0, -25.0),
]
GLOBAL_LAT_LIMIT = 66.0

CU_MAP_METHOD = (
    "media simples dos pixels validos do mapa CU Total Sea Level Change (0,5 grau); global = media ponderada por "
    "cos(lat) em |lat| <= 66; taxa = mudanca / duracao; o mapa nao publica incerteza"
)


def _row(**kw: Any) -> dict[str, Any]:
    base = {
        "change_cm": None,
        "rate_ci95_mm_yr": None,
        "global_ci95_mm_yr": None,
        "diff_ci95_mm_yr": None,
        "n_pixels": None,
        "release_label": None,
        "source_sha256": None,
        "source_last_modified": None,
    }
    return base | kw


# Calculados em 14/12/2026 (scripts em /workspace/nivel-mar-research e /workspace/sea-level-bahia/altimetry).
STATIC_ROWS: list[dict[str, Any]] = [
    _row(product="CCI_L4", region_key="abrolhos", region_label="Banco dos Abrolhos (19,8-15,8 S; 40-37 W)",
         window_start=1993.0, window_end=2016.0, rate_mm_yr=3.32, rate_ci95_mm_yr=0.42,
         global_rate_mm_yr=2.95, global_ci95_mm_yr=0.18, diff_mm_yr=0.37, diff_ci95_mm_yr=0.42, n_pixels=153,
         method_note="ESA CCI L4 MSLA v2.0 (0,25 grau, 276 meses 1993-2015); diferenca = serie regional menos global do mesmo produto",
         source_url=CCI_L4_URL),
    _row(product="CCI_L4", region_key="abrolhos_costa", region_label="Faixa costeira de Abrolhos (19,8-15,8 S; 39,5-38 W)",
         window_start=1993.0, window_end=2016.0, rate_mm_yr=3.46, rate_ci95_mm_yr=0.48,
         global_rate_mm_yr=2.95, global_ci95_mm_yr=0.18, diff_mm_yr=0.52, diff_ci95_mm_yr=0.48, n_pixels=83,
         method_note="ESA CCI L4 MSLA v2.0 (0,25 grau, 276 meses 1993-2015); diferenca = serie regional menos global do mesmo produto",
         source_url=CCI_L4_URL),
    _row(product="CCI_L4", region_key="abrolhos_offshore", region_label="Abrolhos ao largo (19,8-15,8 S; 38-36 W)",
         window_start=1993.0, window_end=2016.0, rate_mm_yr=3.14, rate_ci95_mm_yr=0.54,
         global_rate_mm_yr=2.95, global_ci95_mm_yr=0.18, diff_mm_yr=0.19, diff_ci95_mm_yr=0.53, n_pixels=128,
         method_note="ESA CCI L4 MSLA v2.0 (0,25 grau, 276 meses 1993-2015); diferenca = serie regional menos global do mesmo produto",
         source_url=CCI_L4_URL),
    _row(product="CCI_VS", region_key="caravelas_abrolhos", region_label="Estacao virtual Caravelas/Abrolhos (18 S; R3_JA_024_03)",
         window_start=2002.04, window_end=2021.45, rate_mm_yr=1.26, rate_ci95_mm_yr=1.26,
         global_rate_mm_yr=3.58, global_ci95_mm_yr=0.19, diff_mm_yr=-2.32,
         method_note="ESA CCI estacoes virtuais costeiras v3.0 (X-TRACK/ALES), media dos 10 pontos mais proximos da costa; global = CU 2026_rel2 na mesma janela; diferenca sem IC",
         source_url=CCI_VS_URL.format(track="R3_JA_024_03")),
    _row(product="CCI_VS", region_key="belmonte_canavieiras", region_label="Estacao virtual Belmonte-Canavieiras (15,2 S; R3_JA_239_04)",
         window_start=2002.04, window_end=2021.45, rate_mm_yr=2.27, rate_ci95_mm_yr=0.72,
         global_rate_mm_yr=3.58, global_ci95_mm_yr=0.19, diff_mm_yr=-1.31,
         method_note="ESA CCI estacoes virtuais costeiras v3.0 (X-TRACK/ALES), media dos 10 pontos mais proximos da costa; global = CU 2026_rel2 na mesma janela; diferenca sem IC",
         source_url=CCI_VS_URL.format(track="R3_JA_239_04")),
    _row(product="CCI_VS", region_key="salvador_norte", region_label="Estacao virtual Salvador-norte (12,4 S; R3_JA_239_03)",
         window_start=2002.04, window_end=2021.45, rate_mm_yr=3.02, rate_ci95_mm_yr=0.77,
         global_rate_mm_yr=3.58, global_ci95_mm_yr=0.19, diff_mm_yr=-0.56,
         method_note="ESA CCI estacoes virtuais costeiras v3.0 (X-TRACK/ALES), media dos 10 pontos mais proximos da costa; global = CU 2026_rel2 na mesma janela; diferenca sem IC",
         source_url=CCI_VS_URL.format(track="R3_JA_239_03")),
    _row(product="CCI_VS", region_key="es_norte", region_label="Estacao virtual ES norte (21,2 S; R3_JA_202_05)",
         window_start=2002.04, window_end=2021.45, rate_mm_yr=2.63, rate_ci95_mm_yr=1.39,
         global_rate_mm_yr=3.58, global_ci95_mm_yr=0.19, diff_mm_yr=-0.95,
         method_note="ESA CCI estacoes virtuais costeiras v3.0 (X-TRACK/ALES), media dos 10 pontos mais proximos da costa; global = CU 2026_rel2 na mesma janela; diferenca sem IC",
         source_url=CCI_VS_URL.format(track="R3_JA_202_05")),
]


def cu_global_mean_cm(cmap: CuMap) -> float:
    w = np.cos(np.deg2rad(cmap.lat))[:, None] * np.ones_like(cmap.lon)[None, :]
    ok = np.isfinite(cmap.change_cm) & (np.abs(cmap.lat)[:, None] <= GLOBAL_LAT_LIMIT)
    return float(np.sum(np.where(ok, cmap.change_cm * w, 0.0)) / np.sum(np.where(ok, w, 0.0)))


def cu_map_rows(cmap: CuMap, *, url: str, sha256: str, last_modified: str | None) -> list[dict[str, Any]]:
    duration = cmap.t1 - cmap.t0
    g = cu_global_mean_cm(cmap)
    g_rate = g * 10.0 / duration
    rows = []
    for key, label, la0, la1, lo0, lo1 in CU_BOXES:
        m = ((cmap.lat >= la0) & (cmap.lat <= la1))[:, None] & ((cmap.lon >= lo0) & (cmap.lon <= lo1))[None, :]
        m &= np.isfinite(cmap.change_cm)
        n = int(m.sum())
        if n == 0:
            raise ValueError(f"CU mapa: caixa {key} sem pixels validos")
        mean = float(cmap.change_cm[m].mean())
        rate = mean * 10.0 / duration
        rows.append(_row(
            product="CU_MAP", region_key=key, region_label=label,
            window_start=round(cmap.t0, 4), window_end=round(cmap.t1, 4),
            change_cm=round(mean, 2), rate_mm_yr=round(rate, 2),
            global_rate_mm_yr=round(g_rate, 2), diff_mm_yr=round(rate - g_rate, 2), n_pixels=n,
            method_note=CU_MAP_METHOD, release_label=cmap.release, source_url=url, source_sha256=sha256,
            source_last_modified=last_modified,
        ))
    return rows
