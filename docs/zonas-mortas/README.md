# Fase Zonas mortas (pipeline)

Serie anual da **zona hipoxica do Golfo do Mexico** (plataforma Louisiana-Texas): area de fundo com oxigenio
dissolvido < 2 mg/L, medida no cruzeiro de meio de verao (LUMCON/LSU).

| Anos | Fonte | Termos (conferidos em 15/12/2026) |
|---|---|---|
| 1985-2014 | GRIIDC R4.x264.000:0032, doi 10.7266/N7GF0RKZ, arquivo `O2 area.xlsx` (km2) | CC0 (JSON-LD da pagina do dataset) |
| 2015-2026 | Comunicados da NOAA (um por ano; URL e trecho literal em `sentinela/climate_hypoxia/data/gulf_noaa_releases.csv`) | Obra do governo dos EUA; "Most of NOAA's information is in the public domain" (https://oceanservice.noaa.gov/about/faq.html) |

- 1989 (nao mapeado) e 2016 (so metade da area) **nao tem linha**. Nada e interpolado.
- Quando o comunicado so traz mi2, a area em km2 e convertida (fator exato 2,589988110336) e a linha fica com
  `km2_converted = true`, mantendo o valor e a unidade publicados. 2018 tem km2 publicado (7.040).
- **Fora (sem termos de republicacao verificados):** Baltico (SMHI; valores anuais so em grafico do relatorio RO 82)
  e Chesapeake (VIMS; tabela so 2021-2026, modelo, sem licenca declarada).
- O inventario de Diaz & Rosenberg (2008) **nao entra neste repositorio** (permissao pendente).

## Atualizacao anual
1. Em agosto a NOAA publica o tamanho do ano. Acrescentar a linha no CSV (PR revisado): ano, valor, unidade,
   km2 (convertido se mi2), data do comunicado, URL `https://www.noaa.gov/...-release/...` e o trecho literal.
2. Os testes recusam conversao inconsistente, trecho sem o numero, URL fora da NOAA e ano repetido.
## Arquivo do GRIIDC versionado
O Cloudflare de `data.griidc.org` responde HTTP 403 aos IPs dos runners do GitHub Actions (execucoes #1 e #2
de 15/12/2026). Por isso o arquivo CC0 fica no repositorio em
`sentinela/climate_hypoxia/data/griidc_R4.x264.000-0032/` (com `PROVENIENCIA.json`: URL de origem, data do
download, tamanho e sha256). O pipeline confere o sha256 fixo no codigo e falha se o arquivo mudar.
A consulta ao GRIIDC ao vivo e opcional: se responder 200, o log diz `griidc_ao_vivo: igual` ou
`griidc_ao_vivo: diferente` (aviso para revisao humana; nunca troca os dados); se falhar (403, rede),
diz `griidc_ao_vivo: indisponivel (...)` e segue. `--offline` pula a consulta. As paginas da NOAA nao sao
baixadas: a fonte de 2015+ e o CSV curado.

Se o GRIIDC publicar um arquivo novo (aviso `diferente`), baixar fora do Actions, conferir os valores,
trocar a copia, a proveniencia e `GRIIDC_VENDORED_SHA256`/`GRIIDC_VENDORED_SIZE` por PR revisado.

3. O workflow `climate-hypoxia-annual.yml` roda em 15/09 (11:41 BRT) ou por disparo manual (`dry_run` padrao true).

## Banco
Migracao `supabase/migrations/058_climate_hypoxia.sql`; verificacao `docs/zonas-mortas/058_verificacao.sql`
(8 linhas, todas `ok = true`). Contrato igual ao da 057: RLS ligado, zero policies, REVOKE ALL de
public/anon/authenticated/service_role, grants minimos so ao service_role (4).
