import {
  CALCULATION_VERSION,
  freshness,
  oniSeasonEndUtc,
  type IndicatorRecord,
} from "./science.ts";

export const TAO_CONTAINMENT_REASON =
  "CONTENCAO_CIENTIFICA_TEMPORARIA_IDENTIDADE_TAO_NAO_VALIDADA";

// Canonical ONI methodology already persisted for the official revision. Kept verbatim so the
// atomic RPC reports SKIPPED_IDENTICAL_REVISION instead of a content-divergence conflict.
export const ONI_METHODOLOGY =
  "Índice oficial vigente: Oceanic Niño Index (ONI). Média móvel trimestral das anomalias ERSST.v5 em Niño 3.4. Unidade °C. CPC também publica a SST absoluta (TOTAL) da região. Não se infere evento El Niño/La Niña a partir de um único valor. Atualização conforme publicação mensal, não diária.";

type CurrentIndicator = (
  Pick<IndicatorRecord, "quality_status"> &
  Partial<Pick<IndicatorRecord, "scientific_time" | "revision_identity" | "value" | "source_sha256">>
) | undefined;

export type PersistenceDecision = {
  keepPrevious: boolean;
  payload: Record<string, unknown>;
  writeHistory: boolean;
  apply: boolean;
  reason: string;
};

function timingSafeEqual(left: string, right: string): boolean {
  const a = new TextEncoder().encode(left);
  const b = new TextEncoder().encode(right);
  const length = Math.max(a.length, b.length);
  let diff = a.length === b.length ? 0 : 1;
  for (let i = 0; i < length; i++) diff |= (a[i] ?? 0) ^ (b[i] ?? 0);
  return diff === 0;
}

export function parseModernSecretKeys(raw: string): Record<string, string> {
  if (!raw.trim()) throw new Error("secret_config_missing");
  const parsed = JSON.parse(raw) as Record<string, unknown>;
  const result: Record<string, string> = {};
  for (const [name, value] of Object.entries(parsed)) {
    if (typeof value !== "string" || !value.startsWith("sb_secret_")) {
      throw new Error("secret_entry_invalid");
    }
    result[name] = value.trim();
  }
  return result;
}

export function selectInternalSecretKey(keys: Record<string, string>): string {
  const oceanCronKeys = Object.entries(keys).filter(([name]) => name.startsWith("ocean_cron_"));
  if (oceanCronKeys.length !== 1) throw new Error("internal_secret_key_unavailable");
  return oceanCronKeys[0][1];
}

export function authorizeInvocation(headers: Headers, rawSecrets: string): void {
  if ((headers.get("authorization") ?? "").trim()) {
    throw new Error("invocation_header_conflict");
  }
  const apiKey = (headers.get("apikey") ?? "").trim();
  if (!apiKey) throw new Error("invocation_unauthenticated");
  const secrets = parseModernSecretKeys(rawSecrets);
  const allowed = Object.entries(secrets)
    .filter(([name]) => name === "default" || name.startsWith("ocean_cron_"))
    .map(([, value]) => value);
  if (!allowed.length) throw new Error("secret_entry_missing");
  if (!allowed.some((secret) => timingSafeEqual(apiKey, secret))) {
    throw new Error("invocation_unauthenticated");
  }
}

export function restHeaders(secretKey: string): Record<string, string> {
  if (!secretKey.startsWith("sb_secret_")) throw new Error("secret_entry_invalid");
  return {
    apikey: secretKey,
    "content-type": "application/json",
    prefer: "return=minimal",
  };
}

export function containedTaoIndicator(
  key: "I02" | "I05",
  acquiredAt: string,
): IndicatorRecord {
  if (key === "I02") {
    return {
      indicator_key: "I02",
      title: "Boias TAO ativas",
      value: null,
      display_value: "Indisponível",
      unit: "estações",
      quality_status: "UNAVAILABLE",
      quality_reason: TAO_CONTAINMENT_REASON,
      scientific_time: null,
      acquired_at: acquiredAt,
      source_provider: "NOAA NDBC TAO",
      source_dataset: "TAO station identity pending validation",
      source_variable: null,
      source_url: "https://tao.ndbc.noaa.gov/tao-stations.php",
      source_version: null,
      source_sha256: null,
      spatial_scope: "Rede oficial TAO/TRITON do Pacífico equatorial",
      methodology:
        "Observações TAO não são promovidas enquanto a identidade científica das estações não estiver validada.",
      methodology_version: CALCULATION_VERSION,
      calculation_version: "i02_tao_v1",
      coverage: null,
      sample_count: 0,
      eligible_count: null,
      revision_identity: "i02:contained:tao-identity-unvalidated",
      provenance: {
        containment: true,
        tao_identity_validated: false,
        observations_promoted: false,
      },
    };
  }

  return {
    indicator_key: "I05",
    title: "SST Pacífico equatorial (TAO)",
    value: null,
    display_value: "Indisponível",
    unit: "°C",
    quality_status: "UNAVAILABLE",
    quality_reason: TAO_CONTAINMENT_REASON,
    scientific_time: null,
    acquired_at: acquiredAt,
    source_provider: "NOAA PMEL / NDBC TAO",
    source_dataset: "TAO daily SST",
    source_variable: null,
    source_url: "https://tao.ndbc.noaa.gov/",
    source_version: null,
    source_sha256: null,
    spatial_scope: "Estações TAO do Pacífico equatorial",
    methodology:
      "Indicador contido sem estação substituta, interpolação, simulação ou promoção de série temporal.",
    methodology_version: CALCULATION_VERSION,
    calculation_version: "i05_tao_sst_v1",
    coverage: null,
    sample_count: 0,
    eligible_count: null,
    revision_identity: "i05:contained:tao-identity-unvalidated",
    provenance: {
      containment: true,
      tao_identity_validated: false,
      observations_promoted: false,
      series_points_promoted: 0,
      substitute_station: false,
      interpolated: false,
      simulated: false,
    },
  };
}

export function oniIndicator(
  parsed: { season: string; year: number; total: number; anom: number },
  acquiredAt: string,
  sourceSha256: string,
  now: number,
): IndicatorRecord {
  const scientificTime = oniSeasonEndUtc(parsed.season, parsed.year);
  const state = freshness(scientificTime, 24 * 70, true, now);
  return {
    indicator_key: "I04",
    title: "Oceanic Niño Index (ONI)",
    value: parsed.anom,
    display_value: `${parsed.anom >= 0 ? "+" : ""}${parsed.anom.toFixed(2)} °C`,
    unit: "°C",
    quality_status: state.status,
    quality_reason: state.reason,
    scientific_time: scientificTime,
    acquired_at: acquiredAt,
    source_provider: "NOAA Climate Prediction Center",
    source_dataset: "ONI based on ERSST.v5 Niño 3.4",
    source_variable: "ONI anomaly",
    source_url: "https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt",
    source_version: "ERSST.v5 ONI",
    source_sha256: sourceSha256,
    spatial_scope: "Niño 3.4 (5°N–5°S, 170°W–120°W)",
    // Canonical methodology already persisted for revision oni:SON2026:2.73. It contains no
    // standalone RONI token, so it satisfies the RPC i04_oni_only guard without weakening it.
    methodology: ONI_METHODOLOGY,
    methodology_version: CALCULATION_VERSION,
    calculation_version: "i04_oni_v1",
    coverage: 1,
    sample_count: 1,
    eligible_count: 1,
    revision_identity: `oni:${parsed.season}${parsed.year}:${parsed.anom}`,
    provenance: {
      index_name: "Oceanic Niño Index (ONI)",
      season: parsed.season,
      year: parsed.year,
      nino34_sst_c: parsed.total,
      anomaly_c: parsed.anom,
      publication: "https://www.cpc.ncep.noaa.gov/products/analysis_monitoring/ensostuff/ONI_v5.php",
      // Explicitly records that RONI was not substituted; matches the persisted canonical revision.
      roni_not_substituted: true,
    },
  };
}

export function persistenceDecision(
  indicator: IndicatorRecord,
  current: CurrentIndicator,
): PersistenceDecision {
  const incomingUnavailable = indicator.quality_status === "UNAVAILABLE";

  // Hourly I03 still emits contained TAO placeholders; scientific I02/I05 follow the atomic RPC path.
  if (
    (indicator.indicator_key === "I02" || indicator.indicator_key === "I05")
    && indicator.quality_reason === TAO_CONTAINMENT_REASON
  ) {
    return { keepPrevious: true, payload: {}, writeHistory: false, apply: false, reason: "CONTAINED_UNTOUCHED" };
  }
  if (
    indicator.indicator_key !== "I01"
    && indicator.indicator_key !== "I02"
    && indicator.indicator_key !== "I03"
    && indicator.indicator_key !== "I04"
    && indicator.indicator_key !== "I05"
  ) {
    return { keepPrevious: true, payload: {}, writeHistory: false, apply: false, reason: "REJECTED_INDICATOR_SCOPE" };
  }

  // Source acquisition failure: preserve all science + provenance; update attempts + failure only.
  if (incomingUnavailable) {
    return {
      keepPrevious: Boolean(current && current.quality_status !== "UNAVAILABLE"),
      payload: { last_attempt_at: indicator.acquired_at, last_failure_at: indicator.acquired_at },
      writeHistory: false,
      apply: true,
      reason: current && current.quality_status !== "UNAVAILABLE" ? "SOURCE_FAILURE_LAST_VALID_PRESERVED" : "SOURCE_FAILURE_ATTEMPT_RECORDED",
    };
  }

  // Cheap local precheck only. Ordering + revision + content + concurrency decision is atomic in RPC.
  const incomingScientificTime = indicator.scientific_time ? Date.parse(indicator.scientific_time) : Number.NaN;
  const currentScientificTime = current?.scientific_time ? Date.parse(current.scientific_time) : Number.NaN;
  if (
    Number.isFinite(incomingScientificTime) && Number.isFinite(currentScientificTime) &&
    incomingScientificTime < currentScientificTime
  ) {
    return { keepPrevious: true, payload: {}, writeHistory: false, apply: false, reason: "REJECTED_OLDER_SCIENTIFIC_TIME" };
  }
  if (
    Number.isFinite(incomingScientificTime) && Number.isFinite(currentScientificTime) &&
    incomingScientificTime === currentScientificTime && current?.revision_identity === indicator.revision_identity
  ) {
    return { keepPrevious: true, payload: {}, writeHistory: false, apply: true, reason: "ATOMIC_REVISION_RETRY_REQUIRED" };
  }
  return { keepPrevious: false, payload: {}, writeHistory: false, apply: true, reason: "ATOMIC_SCIENTIFIC_PROMOTION_REQUIRED" };
}
