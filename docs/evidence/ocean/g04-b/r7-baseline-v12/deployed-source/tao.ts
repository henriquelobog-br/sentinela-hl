import { sha256Hex, type IndicatorRecord, type SeriesPoint } from "./science.ts";
import {
  HAWAIIAN_EXCLUDED_WMO,
  TAO_CATALOG_ACTIVE_SOURCE,
  TAO_CATALOG_ACTIVE_STATION_COUNT,
  TAO_CATALOG_REVISION,
  TAO_OFFICIAL_CATALOG,
} from "./tao_catalog.ts";

export {
  HAWAIIAN_EXCLUDED_WMO,
  TAO_CATALOG_ACTIVE_SOURCE,
  TAO_CATALOG_ACTIVE_STATION_COUNT,
  TAO_CATALOG_REVISION,
  TAO_OFFICIAL_CATALOG,
};

export const TAO_API_URL = "https://tao.ndbc.noaa.gov/api/data.php";
export const TAO_CALCULATION_I02 = "i02_tao_sst24h_v1";
export const TAO_CALCULATION_I05 = "i05_tao_sst_stationmean_v1";
/** Documented NDBC OceanSITES SST valid range (same publisher/network), not an invented bound. */
export const TAO_SST_VALID_MIN_C = -5;
export const TAO_SST_VALID_MAX_C = 35;
export const TAO_SST_DEPTH_M = 1;
export const WINDOW_MS = 24 * 3600 * 1000;

export type TaoPoint = { timeMs: number; timeIso: string; sst: number };
export type TaoStationScience = {
  wmo: string;
  kind:
    | "ok_empty_meas"
    | "ok_with_meas"
    | "acquisition_failed"
    | "invalid_json"
    | "wmo_mismatch"
    | "excluded";
  measCount: number;
  points: TaoPoint[];
  rejectCounts: Record<string, number>;
  bodySha256: string | null;
};

const CATALOG_WMO = new Set(TAO_OFFICIAL_CATALOG.map((s) => s.wmo));
const HAWAII = new Set<string>(HAWAIIAN_EXCLUDED_WMO);

export function isOfficialTaoWmo(wmo: string): boolean {
  return CATALOG_WMO.has(wmo) && !HAWAII.has(wmo);
}

export function windowStartMs(asOfMs: number): number {
  return asOfMs - WINDOW_MS;
}

/** Inclusive of asOf, exclusive of window start: (asOf-24h, asOf] */
export function inI02Window(obsMs: number, asOfMs: number): boolean {
  const start = windowStartMs(asOfMs);
  return obsMs > start && obsMs <= asOfMs;
}

export function parseTaoTimestamp(raw: string): number | null {
  const iso = raw.includes("T") ? raw : raw.replace(" ", "T");
  const withZ = /Z$/i.test(iso) || /[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}Z`;
  const ms = Date.parse(withZ);
  return Number.isFinite(ms) ? ms : null;
}

export function canonicalObsEntries(obs: Record<string, unknown>): Array<[string, unknown]> {
  return Object.keys(obs).sort().map((key) => [key, obs[key]]);
}

function finiteSst(value: unknown): number | null {
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  if (value <= -900) return null;
  if (value < TAO_SST_VALID_MIN_C || value > TAO_SST_VALID_MAX_C) return null;
  return value;
}

export function parseTaoApiJson(text: string, expectedWmo: string, asOfMs: number): TaoStationScience {
  const empty = (kind: TaoStationScience["kind"], extra: Partial<TaoStationScience> = {}): TaoStationScience => ({
    wmo: expectedWmo,
    kind,
    measCount: 0,
    points: [],
    rejectCounts: {},
    bodySha256: null,
    ...extra,
  });
  if (HAWAII.has(expectedWmo) || !CATALOG_WMO.has(expectedWmo)) {
    return empty("excluded");
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return empty("invalid_json");
  }
  if (!parsed || typeof parsed !== "object") return empty("invalid_json");
  const body = parsed as {
    errormsg?: unknown;
    station?: { wmoid?: unknown };
    meas?: unknown;
  };
  const wmoid = String(body.station?.wmoid ?? "");
  if (wmoid && wmoid !== expectedWmo) return empty("wmo_mismatch");
  if (!Array.isArray(body.meas)) return empty("invalid_json");
  if (body.meas.length === 0) return empty("ok_empty_meas");

  const rejectCounts: Record<string, number> = {};
  const bump = (reason: string) => {
    rejectCounts[reason] = (rejectCounts[reason] ?? 0) + 1;
  };
  const points: TaoPoint[] = [];
  let wtmpSeries = 0;
  const byTime = new Map<number, { sst: number; conflict: boolean }>();
  for (const meas of body.meas) {
    if (!meas || typeof meas !== "object") continue;
    const m = meas as {
      meas_type?: unknown;
      mooring_depth?: unknown;
      uom?: unknown;
      obs?: unknown;
    };
    if (m.meas_type !== "WATER TEMPERATURE") continue;
    if (m.mooring_depth !== TAO_SST_DEPTH_M) {
      bump("incompatible_depth");
      continue;
    }
    if (m.uom !== "°C" && m.uom !== "degC" && m.uom !== "degree_C") {
      bump("incompatible_unit");
      continue;
    }
    if (!m.obs || typeof m.obs !== "object" || Array.isArray(m.obs)) {
      bump("obs_not_object");
      continue;
    }
    wtmpSeries += 1;
    for (const [stamp, raw] of canonicalObsEntries(m.obs as Record<string, unknown>)) {
      const ms = parseTaoTimestamp(stamp);
      if (ms === null) {
        bump("invalid_timestamp");
        continue;
      }
      if (ms > asOfMs + 3600_000) {
        bump("future_timestamp");
        continue;
      }
      if (raw !== null && typeof raw === "object") {
        bump("unproven_qc_or_structured_value");
        continue;
      }
      const sst = finiteSst(raw);
      if (sst === null) {
        bump("nonfinite_or_out_of_documented_range");
        continue;
      }
      const prev = byTime.get(ms);
      if (prev) {
        if (prev.sst !== sst) {
          prev.conflict = true;
          bump("conflicting_observation");
        }
        continue;
      }
      byTime.set(ms, { sst, conflict: false });
    }
  }
  for (const [ms, slot] of byTime) {
    if (slot.conflict) continue;
    points.push({ timeMs: ms, timeIso: new Date(ms).toISOString(), sst: slot.sst });
  }
  if (wtmpSeries === 0 && Object.keys(rejectCounts).length === 0) bump("no_1m_water_temperature");
  return {
    wmo: expectedWmo,
    kind: "ok_with_meas",
    measCount: body.meas.length,
    points,
    rejectCounts,
    bodySha256: null,
  };
}

export function stationHasValidSstInWindow(station: TaoStationScience, asOfMs: number): boolean {
  if (station.kind !== "ok_with_meas" && station.kind !== "ok_empty_meas") return false;
  return station.points.some((p) => inI02Window(p.timeMs, asOfMs));
}

export type I02Counts = {
  catalog_station_count: number;
  eligible_station_count: number;
  catalog_active_station_count: number;
  successfully_acquired_station_count: number;
  nonempty_meas_station_count: number;
  transmitting_recent_station_count: number;
  valid_recent_sst_station_count: number;
  stale_station_count: number;
  unknown_station_count: number;
  failed_acquisition_station_count: number;
  rejected_observation_station_count: number;
  acquisition_complete: boolean;
};

function uniqueStations(stations: TaoStationScience[]): TaoStationScience[] {
  const seen = new Map<string, TaoStationScience>();
  for (const s of stations) {
    if (!seen.has(s.wmo)) seen.set(s.wmo, s);
  }
  return [...seen.values()];
}

export function computeI02(stations: TaoStationScience[], asOfMs: number): I02Counts {
  const eligible = TAO_OFFICIAL_CATALOG.length;
  let acquired = 0;
  let nonempty = 0;
  let valid = 0;
  let stale = 0;
  let failed = 0;
  let unknown = 0;
  let rejectedOnly = 0;
  for (const s of uniqueStations(stations)) {
    if (s.kind === "acquisition_failed" || s.kind === "invalid_json" || s.kind === "wmo_mismatch") {
      failed += 1;
      unknown += 1;
      continue;
    }
    if (s.kind === "excluded") continue;
    acquired += 1;
    if (s.kind === "ok_empty_meas") continue;
    if (s.kind === "ok_with_meas") {
      nonempty += 1;
      if (stationHasValidSstInWindow(s, asOfMs)) valid += 1;
      else if (s.points.length > 0) stale += 1;
      else rejectedOnly += 1;
    }
  }
  return {
    catalog_station_count: eligible,
    eligible_station_count: eligible,
    catalog_active_station_count: TAO_CATALOG_ACTIVE_STATION_COUNT,
    successfully_acquired_station_count: acquired,
    nonempty_meas_station_count: nonempty,
    transmitting_recent_station_count: valid,
    valid_recent_sst_station_count: valid,
    stale_station_count: stale,
    unknown_station_count: unknown,
    failed_acquisition_station_count: failed,
    rejected_observation_station_count: rejectedOnly,
    acquisition_complete: acquired === eligible && failed === 0,
  };
}

export type I05Day = {
  dayUtc: string;
  completeness: "COMPLETE_UTC_DAY" | "PROVISIONAL_UTC_DAY" | "MISSING_DAY";
  firstRecoveredPartial: boolean;
  nStations: number;
  nObs: number;
  meanC: number | null;
  stations: string[];
};

export function utcDay(isoOrMs: string | number): string {
  const iso = typeof isoOrMs === "number" ? new Date(isoOrMs).toISOString() : isoOrMs;
  return iso.slice(0, 10);
}

export function computeI05Days(stations: TaoStationScience[], asOfMs: number): I05Day[] {
  const asOfDay = utcDay(asOfMs);
  const byStationDay = new Map<string, { sum: number; n: number }>();
  for (const s of uniqueStations(stations)) {
    if (s.kind !== "ok_with_meas") continue;
    const acc = new Map<string, { sum: number; n: number }>();
    for (const p of s.points) {
      if (p.timeMs > asOfMs) continue;
      const day = utcDay(p.timeIso);
      const cur = acc.get(day) ?? { sum: 0, n: 0 };
      cur.sum += p.sst;
      cur.n += 1;
      acc.set(day, cur);
    }
    for (const [day, cur] of acc) {
      const key = `${s.wmo}|${day}`;
      byStationDay.set(key, { sum: cur.sum / cur.n, n: cur.n });
    }
  }
  const days = new Map<string, { stations: string[]; nObs: number; means: number[] }>();
  for (const [key, cur] of byStationDay) {
    const [wmo, day] = key.split("|");
    const slot = days.get(day) ?? { stations: [], nObs: 0, means: [] };
    slot.stations.push(wmo);
    slot.nObs += cur.n;
    slot.means.push(cur.sum);
    days.set(day, slot);
  }
  const sorted = [...days.keys()].sort();
  if (!sorted.length) return [];
  const out: I05Day[] = [];
  const start = new Date(`${sorted[0]}T00:00:00Z`);
  const end = new Date(`${sorted[sorted.length - 1]}T00:00:00Z`);
  for (let t = start.getTime(); t <= end.getTime(); t += 86400000) {
    const day = utcDay(t);
    const slot = days.get(day);
    if (!slot) {
      out.push({
        dayUtc: day,
        completeness: "MISSING_DAY",
        firstRecoveredPartial: false,
        nStations: 0,
        nObs: 0,
        meanC: null,
        stations: [],
      });
      continue;
    }
    const meanC = slot.means.reduce((a, b) => a + b, 0) / slot.means.length;
    out.push({
      dayUtc: day,
      completeness: day === asOfDay ? "PROVISIONAL_UTC_DAY" : "COMPLETE_UTC_DAY",
      firstRecoveredPartial: false,
      nStations: slot.stations.length,
      nObs: slot.nObs,
      meanC,
      stations: slot.stations.sort(),
    });
  }
  const firstWithData = out.find((d) => d.completeness !== "MISSING_DAY");
  if (firstWithData) firstWithData.firstRecoveredPartial = true;
  return out;
}

export function lastConsolidatedI05Day(days: I05Day[]): I05Day | null {
  for (let i = days.length - 1; i >= 0; i -= 1) {
    if (days[i].completeness === "COMPLETE_UTC_DAY" && days[i].meanC !== null) return days[i];
  }
  return null;
}

export async function i02RevisionIdentity(asOfIso: string, wmos: string[]): Promise<string> {
  const canonical = wmos.slice().sort().join(",");
  const hash = await sha256Hex(`${TAO_CATALOG_REVISION}|${asOfIso}|${canonical}`);
  return `i02:${asOfIso}:${wmos.length}:${hash.slice(0, 16)}`;
}

export async function i05RevisionIdentity(day: I05Day): Promise<string> {
  const payload = `${TAO_CATALOG_REVISION}|${day.dayUtc}|${day.nStations}|${day.nObs}|${day.meanC}|${day.stations.join(",")}`;
  const hash = await sha256Hex(payload);
  return `i05:${day.dayUtc}:${day.nStations}:${hash.slice(0, 16)}`;
}

export function i02Indicator(
  counts: I02Counts,
  asOfIso: string,
  acquiredAt: string,
  revision: string,
  contributing: string[],
): IndicatorRecord {
  const complete = counts.acquisition_complete;
  const value = complete ? counts.valid_recent_sst_station_count : null;
  return {
    indicator_key: "I02",
    title: "Estações TAO com SST válida (24 h)",
    value,
    display_value: value === null ? "Indisponível" : `${value} estações`,
    unit: "estações",
    quality_status: value === null ? "UNAVAILABLE" : "FRESH",
    quality_reason: value === null
      ? (complete ? "no_valid_sst_in_window" : "SOURCE_ACQUISITION_INCOMPLETE")
      : "dentro_do_contrato",
    scientific_time: asOfIso,
    acquired_at: acquiredAt,
    source_provider: "NOAA NDBC TAO",
    source_dataset: "NDBC TAO JSON API api/data.php",
    source_variable: "WATER TEMPERATURE",
    source_url: `${TAO_API_URL}?station={wmo}`,
    source_version: TAO_CATALOG_REVISION,
    source_sha256: null,
    spatial_scope: "Estações oficiais TAO do catálogo NDBC (Pacífico equatorial); não é integral espacial.",
    methodology:
      "Contagem de estações do catálogo oficial com ≥1 SST válida a 1 m no intervalo (as_of-24h, as_of]. Cada estação conta no máximo 1. Denominador = universo elegível do catálogo, não reduzido por falha de aquisição. meas vazio ≠ falha de aquisição.",
    methodology_version: "ocean_indicators_v1",
    calculation_version: TAO_CALCULATION_I02,
    coverage: counts.eligible_station_count > 0 ? counts.valid_recent_sst_station_count / counts.eligible_station_count : 0,
    sample_count: counts.valid_recent_sst_station_count,
    eligible_count: counts.eligible_station_count,
    revision_identity: revision,
    provenance: {
      catalog_revision: TAO_CATALOG_REVISION,
      window: { start_exclusive: new Date(Date.parse(asOfIso) - WINDOW_MS).toISOString(), end_inclusive: asOfIso },
      counts,
      contributing_wmos: contributing,
      hawaiian_excluded: [...HAWAIIAN_EXCLUDED_WMO],
      catalog_active_station_count: TAO_CATALOG_ACTIVE_STATION_COUNT,
      catalog_active_source: TAO_CATALOG_ACTIVE_SOURCE,
      qc_flags_in_source: "absent",
      physical_range_c: [TAO_SST_VALID_MIN_C, TAO_SST_VALID_MAX_C],
      physical_range_source: "NDBC OceanSITES SST valid_min/valid_max on OS_*_R_SST_10min.nc",
    },
  };
}

export function i05Indicator(
  day: I05Day,
  acquiredAt: string,
  revision: string,
  eligible: number,
): IndicatorRecord {
  const value = day.meanC === null ? null : Number(day.meanC.toFixed(2));
  return {
    indicator_key: "I05",
    title: "SST média observada — Rede TAO",
    value,
    display_value: value === null ? "Indisponível" : `${value.toFixed(1)} °C`,
    unit: "°C",
    quality_status: value === null ? "UNAVAILABLE" : "FRESH",
    quality_reason: value === null ? "no_consolidated_utc_day" : "dentro_do_contrato",
    scientific_time: `${day.dayUtc}T12:00:00.000Z`,
    acquired_at: acquiredAt,
    source_provider: "NOAA NDBC TAO",
    source_dataset: "NDBC TAO JSON API api/data.php",
    source_variable: "WATER TEMPERATURE",
    source_url: `${TAO_API_URL}?station={wmo}`,
    source_version: TAO_CATALOG_REVISION,
    source_sha256: null,
    spatial_scope: "Média não ponderada das médias diárias por estação TAO a 1 m; não é média espacial integral do Pacífico equatorial.",
    methodology:
      "SST 1 m. Média das observações válidas por estação e dia UTC; depois média não ponderada entre estações. Dia UTC corrente é provisório e não alimenta current. Lacunas preservadas.",
    methodology_version: "ocean_indicators_v1",
    calculation_version: TAO_CALCULATION_I05,
    coverage: eligible > 0 ? day.nStations / eligible : 0,
    sample_count: day.nObs,
    eligible_count: eligible,
    revision_identity: revision,
    provenance: {
      catalog_revision: TAO_CATALOG_REVISION,
      day_utc: day.dayUtc,
      completeness: day.completeness,
      first_recovered_partial: day.firstRecoveredPartial,
      n_stations: day.nStations,
      contributing_wmos: day.stations,
      aggregation: "unweighted_mean_of_station_daily_means",
      depth_m: TAO_SST_DEPTH_M,
    },
  };
}

export function i05SeriesPoint(day: I05Day, acquiredAt: string): SeriesPoint | null {
  if (day.completeness === "PROVISIONAL_UTC_DAY") return null;
  if (day.completeness === "MISSING_DAY") {
    return {
      day_utc: day.dayUtc,
      temperature_celsius: null,
      station_count: 0,
      observation_count: 0,
      coverage_status: "missing",
      depth_meters: TAO_SST_DEPTH_M,
      quality_flag: "MISSING_DAY",
      source_url: `${TAO_API_URL}?station={wmo}`,
      provenance: {
        completeness: day.completeness,
        first_recovered_partial: day.firstRecoveredPartial,
        catalog_revision: TAO_CATALOG_REVISION,
      },
    };
  }
  return {
    day_utc: day.dayUtc,
    temperature_celsius: day.meanC,
    station_count: day.nStations,
    observation_count: day.nObs,
    coverage_status: day.meanC === null ? "insufficient" : "valid",
    depth_meters: TAO_SST_DEPTH_M,
    quality_flag: day.completeness,
    source_url: `${TAO_API_URL}?station={wmo}`,
    provenance: {
      completeness: day.completeness,
      first_recovered_partial: day.firstRecoveredPartial,
      contributing_wmos: day.stations,
      catalog_revision: TAO_CATALOG_REVISION,
      aggregation: "unweighted_mean_of_station_daily_means",
    },
  };
}
