# Mapa global de atividade de pesca aparente (Global Fishing Watch) — geração dos arquivos estáticos

Execução **manual**, no mesmo molde do mapa de OMZ (`sentinela/climate_hypoxia/omz/`). O resultado são
arquivos estáticos versionados no repositório do site (`src/assets/gfw/`); não há tabela, migração,
token nem chave, e nada é gravado no Supabase. Os zips brutos (cerca de 1,1 GB) **não** vão para o git.

## Definição (escolhida por Henrique, 15/12/2026)

- Fonte: **Global Fishing Watch, Global AIS-based Apparent Fishing Effort Dataset, versão 3.0**
  (Zenodo, registro 14982712, doi:10.5281/zenodo.14982712), arquivos mensais em grade de 0,1°,
  um zip por ano. Cada zip tem tamanho, md5 (publicado no Zenodo) e sha256 fixados em `sources.py`.
- Anos: **2013–2024** (12 imagens; o site abre em 2024). 2012 fica de fora (cobertura AIS muito menor).
  2024 é **provisório** segundo o próprio conjunto de dados.
- Métrica: soma anual de `fishing_hours` (todas as bandeiras e todos os tipos de arte) por célula de **0,5°**.
  São **horas de pesca aparente**, não toneladas capturadas.
- Classes logarítmicas fixas, iguais em todos os anos (horas/ano por célula):
  < 10 (quase transparente), 10–100, 100–1.000, 1.000–10.000, 10.000–100.000, ≥ 100.000.
  Células sem pesca aparente detectada ficam transparentes. Cores: paleta viridis, com transparência
  crescente nas classes baixas para o relevo do mapa-base continuar visível.
- Tipos de arte agrupados em 7 grupos (mapeamento completo em `sources.GEAR_GROUPS`): arrasto, espinhel
  pelágico, artes fixas (fundo, emalhe, covos, espinhel de fundo, draga), cerco, pota/lula, linha
  (vara e corrico) e arte não identificada (`fishing`). Um tipo de arte desconhecido faz o script parar.
- Projeção: **Web Mercator** (EPSG:3857), PNG indexado quadrado de 1440 px, lon −180..180,
  lat −85,0511..85,0511, vizinho mais próximo, para `L.imageOverlay(url, [[-85.0511,-180],[85.0511,180]])`.

## Como rodar de novo

Requisitos: as dependências do projeto (`numpy`). Não precisa de login, token nem chave.

```bash
python -m sentinela.climate_fisheries.gfw.generate --out /tmp/gfw --cache /tmp/gfw-cache
```

- `--cache` guarda os zips e os reutiliza; `--offline` proíbe baixar (exige os 12 zips no cache).
- Se tamanho, md5 ou sha256 de qualquer zip diferir do fixado, ou se faltar algum mês, aparecer uma
  coluna, ano ou tipo de arte inesperado, o script para com erro (código 2).
- Saída: `gfw-2013.png` … `gfw-2024.png` e `gfw-map.json` (classes, projeção, totais por ano,
  participação por grupo de arte, células que somam 50% das horas, proveniência com md5/sha256 de cada zip
  e sha256 de cada PNG). Leva poucos minutos depois do download.
- Copiar os 13 arquivos para o site (`src/assets/gfw/`) em um PR próprio. O teste do site confere o
  sha256 de cada PNG contra o `gfw-map.json`.

### Nota sobre o download do Zenodo (User-Agent)

O Zenodo já respondeu **403** a downloads automáticos sem um User-Agent de navegador (comportamento
observado em 15/12/2026; parece depender de cabeçalho e de limite de taxa). Por isso o script envia
`User-Agent: Mozilla/5.0 (compatible; SentinelaHub-generator/1.0; …)` (`sources.USER_AGENT`).
Se ainda assim vier 403/429, baixe os zips pelo navegador em https://zenodo.org/records/14982712
(não precisa de login), coloque-os na pasta do `--cache` com o nome original
(`fleet-monthly-csvs-10-v3-AAAA.zip`) e rode com `--offline`; os hashes são conferidos do mesmo jeito.
O portal de download da própria Global Fishing Watch exige cadastro; o Zenodo, não.

## Testes

```bash
python -m pytest sentinela/climate_fisheries/gfw
```

Os testes usam zips minúsculos criados na hora (sem rede e sem os 1,1 GB).

## Licença, atribuição e citação

- Licença dos dados: **CC BY-NC 4.0** (uso não comercial), https://creativecommons.org/licenses/by-nc/4.0/.
  O mapa derivado herda a mesma licença. Termos da GFW: https://globalfishingwatch.org/terms-of-use/.
- Atribuição exigida, visível junto ao mapa: **"Powered by Global Fishing Watch."**
  (link para https://globalfishingwatch.org). Não sugerir que a GFW endossa o site.
- Conjunto de dados: Global Fishing Watch. 2025. Global AIS-based Apparent Fishing Effort Dataset,
  Version 3.0. doi:10.5281/zenodo.14982712.
- Artigo de método: Kroodsma, D. A. et al. (2018). Tracking the global footprint of fisheries.
  *Science* 359(6378), 904–908. doi:10.1126/science.aao5646 (conferido no doi.org em 15/12/2026).

## Ressalvas (também mostradas no site, em português)

- Horas de pesca aparente, não captura. Não comparar diretamente com a captura por área da FAO.
- O AIS cobre só parte da frota mundial, sobretudo barcos maiores; a pesca artesanal e costeira
  (boa parte da brasileira) aparece pouco ou não aparece.
- A cobertura do AIS cresceu ao longo dos anos (receptores por satélite, Dynamic AIS a partir de 2022);
  parte do aumento das horas, sobretudo de 2022 em diante perto da China e do Sudeste Asiático,
  reflete a melhora da recepção.
- "Aparente": a classificação de pesca é feita por modelo de aprendizado de máquina; há falsos positivos.
- O mapa atual no site da GFW usa um modelo mais novo (v5); os números diferem um pouco da v3.0 estática.
- Na escala mundial, células costeiras de 0,5° podem invadir 1 pixel de terra.
