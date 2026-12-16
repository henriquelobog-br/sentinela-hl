# Fase Pesca global (pipeline)

Captura **marinha** anual de animais aquaticos (peixes, crustaceos, moluscos etc.) da FAO, por oceano,
1950 ate o ultimo ano publicado; top 10 paises do ultimo ano; estado dos estoques segundo a SOFIA.

| Dado | Fonte | Termos (conferidos em 15/12/2026) |
|---|---|---|
| Captura 1950-2024 | FAO FishStat, Global capture production, `Capture_2026.1.0.zip` (30/03/2026), https://www.fao.org/fishery/static/Data/ | CC BY 4.0 + termos das bases estatisticas da FAO (https://www.fao.org/contact-us/terms/db-terms-of-use/en): sem sugerir endosso, sem deturpar, atribuicao no formato da FAO |
| Estoques | Textos da SOFIA 2020, 2022, 2024 e 2026 (URL e trecho literal por linha em `sentinela/climate_fisheries/data/fao_stock_status.csv`) | Fatos citados com fonte; nenhuma tabela copiada |

## Recorte
- `MEASURE = Q_tlw` (toneladas, peso vivo), grupo do Anuario "Aquatic animals (Fish, crustaceans and molluscs, etc.)".
  Fora: algas, mamiferos/repteis (contados em unidades), perolas, corais, esponjas, pesca continental
  (areas 01-08) e aquicultura (outro arquivo da FAO).
- `imputed_t`: parte com flag `I` (imputada pela FAO, pais nao informou); `estimated_t`: flag `E` (estimada pelo pais).

## Oceanos (mapeamento explicito; decisao de 15/12/2026)
| series_key | Areas FAO | Observacao |
|---|---|---|
| ATLANTIC | 18, 21, 27, 31, 34, 41, 47 | Inclui o Artico (18, < 0,03 Mt/ano), como a coluna Ocean_Group_En da FAO |
| MED_BLACK_SEA | 37 | A FAO junta ao Atlantico; aqui fica separado |
| INDIAN | 51, 57 | |
| PACIFIC | 61, 67, 71, 77, 81, 87 | |
| SOUTHERN | 48, 58, 88 | Primeira captura registrada em 1966 |
| WORLD | soma das 19 areas | |

As areas 98 e 99 existem na tabela de codigos como marinhas, mas nao tem captura de animais na edicao
2026.1.0; se aparecerem, o parser falha (nada e gravado) ate o mapeamento ser revisto.

## Numeros da edicao 2026.1.0 (calculados do arquivo)
Mundo: 1950 = 16,80 Mt; pico 1996 = 86,36 Mt; 2024 = 79,62 Mt (12,2% do volume de 2024 imputado pela FAO).
Pesca continental (fora das tabelas): 12,30 Mt em 2024; marinha + continental = 91,92 Mt.
**2025 e 2026 ainda nao foram publicados pela FAO** (a edicao sai ~2 anos depois do ano de referencia).

## Estoques (SOFIA)
- `FAO_1974_SERIES`: serie historica da FAO (lista fixa de estoques): 1974 = 90 (SOFIA 2024), 2017 = 65,8
  (SOFIA 2020), 2019 = 64,6 (SOFIA 2022), 2021 = 62,3 (SOFIA 2024).
- `FAO_2026_METHOD`: metodologia atualizada da SOFIA 2026: 2021 = 64,5 e 2023 = 62,4.
- Valores = % de estoques avaliados em niveis biologicamente sustentaveis; `overfished_pct = 100 - sustentavel`.
  Pontos bienais, sem interpolacao. Valores do Our World in Data **nao** sao usados (nao e fonte primaria).

## FAO ao vivo e copia versionada
`www.fao.org` fica atras do Cloudflare. A partir do box (saida Cloudflare WARP) o indice e o zip respondem 200;
o comportamento com os IPs dos runners do GitHub **nao foi testado** (licao do GRIIDC: 403). Por isso o
pipeline le o agregado versionado (`sentinela/climate_fisheries/data/fao_capture_2026.1.0/`, derivado do zip,
com `PROVENIENCIA.json`: URL, tamanho e sha256 do zip e sha256 de cada CSV) e consulta a FAO ao vivo:
- edicao mais nova no indice: baixa, agrega e usa (log `fao_ao_vivo: edicao nova ...`); atualizar a copia por PR;
- mesma edicao e mesmo sha256: `fao_ao_vivo: igual`;
- mesma edicao e sha256 diferente: aviso e segue com a copia;
- 403/rede/fora do contrato: `fao_ao_vivo: indisponivel (...)` e segue com a copia. `--offline` pula a consulta.

Regenerar a copia (fora do Actions): `python -m sentinela.climate_fisheries.vendored Capture_AAAA.N.N.zip AAAA.N.N`
e atualizar `PINNED_RELEASE`, `PINNED_ZIP_SHA256` e `PINNED_ZIP_SIZE` em `sources.py` por PR revisado.

## Trava de revisao
A FAO revisa anos anteriores a cada edicao (ex.: 2022 era 92,3 Mt no total da SOFIA 2024; 90,38 Mt na edicao 2026).
Toda mudanca >= 0,5 t vira linha em `climate_fisheries_capture_revisions` (trigger). Mudanca > 2% **e** > 10 mil t
num valor ja gravado bloqueia a gravacao; so um disparo manual com `accept_rebase` (apos revisao humana) grava.

## Workflow
`climate-fisheries-annual.yml`: dia 5 de marco a outubro, 10:23 BRT (`23 13 5 3-10 *`), idempotente;
disparo manual com `dry_run` (padrao true) e `accept_rebase` (padrao false; o agendado nunca usa).

## Banco
Migracao `supabase/migrations/059_climate_fisheries.sql`; verificacao `docs/pesca/059_verificacao.sql`
(8 linhas, todas `ok = true`). RLS ligado, zero policies, REVOKE ALL de public/anon/authenticated/service_role,
grants minimos so ao service_role (10).

## Mapa por area (060)
Tabela `public.climate_fisheries_capture_area_annual`: captura marinha anual por area principal de pesca da FAO
(19 areas, 18-88), mesmo recorte e proveniencia da 059, para o mapa com seletor de ano no site.
- Area sem registro num ano **nao tem linha** (ausente, nunca zero): 18 comeca em 1956, 48 em 1966, 58 e 88 em 1970.
  Edicao 2026.1.0: 1.363 linhas.
- Antes de gravar, o pipeline confere ano a ano: soma das 19 areas == linha WORLD (tolerancia 1 t); se nao bater,
  nada e gravado.
- Mesma trava de revisao da serie por oceano (> 2% **e** > 10 mil t bloqueia sem `accept_rebase`); o trigger grava
  as revisoes em `climate_fisheries_capture_revisions` com `series_key = 'AREA_<codigo>'`.
- Mesmo workflow (`climate-fisheries-annual.yml`); o log do dry run mostra `areas n=19 linhas=...`, uma linha
  `area <codigo> n=... <primeiro>-><ultimo> ultimo=... Mt` por area e `trava_areas ...`.
- Migracao `supabase/migrations/060_climate_fisheries_areas.sql` (rodar **antes** do merge desta fase: sem a tabela,
  a leitura da trava falha e a execucao sai com 1, sem gravar nada); verificacao `docs/pesca/060_verificacao.sql`
  (8 linhas, todas `ok = true`). RLS ligado, zero policies, REVOKE ALL de public/anon/authenticated/service_role,
  grants so ao service_role (select, insert, update); funcao do trigger sem EXECUTE para ninguem.
