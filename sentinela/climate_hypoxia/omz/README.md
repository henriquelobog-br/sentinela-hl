# Mapa global das zonas de mínimo de oxigênio (OMZ) — geração dos arquivos estáticos

Execução **manual**. O World Ocean Atlas é atualizado raramente (cerca de 5 anos entre edições), então
não há workflow agendado. O resultado são arquivos estáticos versionados no repositório do site;
não há tabela nem migração e nada é gravado no Supabase.

## Definição (aprovada por Henrique, 15/12/2026)

- Fonte: **WOA23**, oxigênio dissolvido, climatologia anual "all" (1965–2022), grade de 1°, versão 1.1.
  Arquivo `woa23_all_o00_01.nc`, sha256 fixo em `sources.py`.
- Métrica: **menor O2 (`o_an`, µmol/kg) entre 0 e 1000 m** em cada célula.
- Classes: **< 20** (OMZ intensa), **20 a < 60** (hipóxica), **≥ 60 µmol/kg** (sem OMZ); terra/sem dado transparente.
- Projeção: as imagens são **Web Mercator** (EPSG:3857), quadradas, cobrindo lon −180..180 e
  lat −85,0511..85,0511, para `L.imageOverlay(url, [[-85.0511,-180],[85.0511,180]])` no Leaflet.
  Classes por vizinho mais próximo (1440 px); base por interpolação bilinear (1536 px).
- Base com relevo colorido: **Natural Earth 1:50m Cross Blended Hypso with Shaded Relief and Water**
  (`HYP_50M_SR_W.zip`, domínio público), com saturação ×1,35 e contraste ×1,06, gravada em WebP pelo ffmpeg.

## Como rodar de novo

Requisitos: as dependências do projeto (`netcdf4`, `numpy`) e o **ffmpeg** com `libwebp`.

```bash
python -m sentinela.climate_hypoxia.omz.generate --out /tmp/omz --cache /tmp/omz-cache
```

- `--cache` guarda os downloads e os reutiliza; `--offline` proíbe baixar.
- Se o sha256 de qualquer fonte for diferente do fixado, o script para com erro (código 2).
  Uma nova edição do WOA exige conferir o arquivo novo e atualizar o sha256, a versão e o período em `sources.py`.
- Saída: `omz-overlay.png`, `omz-basemap.webp`, `omz-map.json` (legenda, projeção, proveniência, sha256).
- Copiar os três arquivos para o site (`src/assets/omz/`) em um PR próprio.
- O WebP depende da versão do ffmpeg; o sha256 da base pode mudar com outra versão (o PNG da camada não).

## Testes

```bash
python -m pytest sentinela/climate_hypoxia/omz
```

## Licenças

- WOA23: CC0 1.0 (catálogo data.gov, NCEI Accession 0270533). Citar Garcia et al. (2024), doi 10.25923/rb67-ns53.
- Natural Earth: domínio público, https://www.naturalearthdata.com/about/terms-of-use/ ("Made with Natural Earth").
