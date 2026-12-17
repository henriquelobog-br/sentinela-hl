export const PIPELINE_VERSION = "1.0.0";
export const CALCULATION_VERSION = "ocean_indicators_v1";

export type QualityStatus = "FRESH" | "STALE" | "UNAVAILABLE";
export type IndicatorKey = "I01" | "I02" | "I03" | "I04" | "I05";

export type FailureStage =
  | "SOURCE_FAILURE"
  | "LOCAL_VALIDATION_FAILURE"
  | "RPC_VALIDATION_REJECTION"
  | "RPC_RESPONSE_CONTRACT_FAILURE"
  | "PERSISTENCE_TRANSPORT_FAILURE";

export type IndicatorRecord = {
  indicator_key: IndicatorKey;
  title: string;
  value: number | null;
  display_value: string;
  unit: string | null;
  quality_status: QualityStatus;
  quality_reason: string;
  scientific_time: string | null;
  acquired_at: string;
  source_provider: string;
  source_dataset: string;
  source_variable: string | null;
  source_url: string;
  source_version: string | null;
  source_sha256: string | null;
  spatial_scope: string;
  methodology: string;
  methodology_version: string;
  calculation_version: string;
  coverage: number | null;
  sample_count: number | null;
  eligible_count: number | null;
  revision_identity: string;
  provenance: Record<string, unknown>;
  // Optional sanitized observability. Never persisted to the scientific schema; surfaced in the
  // execution report only. Never contains credentials, raw headers, or unsanitized provider errors.
  failure_stage?: FailureStage;
  failure_category?: string;
  source_http_status?: number | null;
  source_elapsed_ms?: number | null;
  local_validation_reason?: string | null;
  rpc_result?: string | null;
  rpc_result_reason?: string | null;
  // I01 partitioned-acquisition observability. Sanitized, execution-report only.
  acquisition_strategy?: "partitioned" | "single";
  headers_elapsed_ms?: number | null;
  body_elapsed_ms?: number | null;
  total_elapsed_ms?: number | null;
  partitions_expected?: number | null;
  partitions_completed?: number | null;
  frozen_scientific_time?: string | null;
  canonical_body_sha256?: string | null;
  canonical_body_bytes?: number | null;
  partition_plan?: Array<{
    index: number;
    lat_start: number;
    lat_end: number;
    rows: number;
    valid_cells: number;
    bytes: number;
    sha256: string;
  }> | null;
};

export type SeriesPoint = {
  day_utc: string;
  temperature_celsius: number | null;
  station_count: number;
  observation_count: number;
  coverage_status: "valid" | "insufficient" | "missing";
  depth_meters: number | null;
  quality_flag: string | null;
  source_url: string;
  provenance: Record<string, unknown>;
};

export type AcquisitionResult = {
  indicators: IndicatorRecord[];
  series: SeriesPoint[];
  records_acquired: number;
  records_rejected: number;
};

const HOUR_MS = 3_600_000;

export function freshness(
  scientificTime: string | null,
  maxAgeHours: number,
  hasValue: boolean,
  now: number,
): { status: QualityStatus; reason: string } {
  if (!hasValue) return { status: "UNAVAILABLE", reason: "sem_valor_valido" };
  if (!scientificTime) return { status: "UNAVAILABLE", reason: "tempo_cientifico_ausente" };
  const ts = Date.parse(scientificTime);
  if (!Number.isFinite(ts)) return { status: "UNAVAILABLE", reason: "tempo_cientifico_invalido" };
  const ageHours = (now - ts) / HOUR_MS;
  if (ageHours < -2) return { status: "STALE", reason: "tempo_cientifico_futuro" };
  if (ageHours <= maxAgeHours) return { status: "FRESH", reason: "dentro_do_contrato" };
  return { status: "STALE", reason: "ultima_versao_valida" };
}

export async function sha256Hex(text: string): Promise<string> {
  const bytes = new TextEncoder().encode(text);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export function parseNumber(value: string): number | null {
  const trimmed = value.trim();
  if (!trimmed || trimmed === "MM" || trimmed === "NaN" || trimmed === "nan") return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

export function parseOniAscii(text: string): {
  season: string;
  year: number;
  total: number;
  anom: number;
  line: string;
} | null {
  const lines = text.trim().split(/\r?\n/).filter((line) => line.trim());
  for (let i = lines.length - 1; i >= 0; i--) {
    const match = lines[i].trim().match(/^([A-Z]{3})\s+(\d{4})\s+([-\d.]+)\s+([-\d.]+)$/);
    if (!match) continue;
    return {
      season: match[1],
      year: Number(match[2]),
      total: Number(match[3]),
      anom: Number(match[4]),
      line: lines[i].trim(),
    };
  }
  return null;
}

export function parseRoniAscii(text: string): {
  season: string;
  year: number;
  total: number;
  anom: number;
  line: string;
} | null {
  const lines = text.trim().split(/\r?\n/).filter((line) => line.trim());
  for (let i = lines.length - 1; i >= 0; i--) {
    const match = lines[i].trim().match(/^([A-Z]{3})\s+(\d{4})\s+([-\d.]+)\s+([-\d.]+)$/);
    if (!match) continue;
    return {
      season: match[1],
      year: Number(match[2]),
      total: Number(match[3]),
      anom: Number(match[4]),
      line: lines[i].trim(),
    };
  }
  return null;
}

export function oniSeasonEndUtc(season: string, year: number): string {
  const lastMonth: Record<string, number> = {
    DJF: 2, JFM: 3, FMA: 4, MAM: 5, AMJ: 6, MJJ: 7,
    JJA: 8, JAS: 9, ASO: 10, SON: 11, OND: 12, NDJ: 1,
  };
  const month = lastMonth[season] ?? 12;
  const endYear = season === "NDJ" ? year + 1 : year;
  const date = new Date(Date.UTC(endYear, month, 0, 12, 0, 0));
  return date.toISOString();
}

export type NdbcObs = {
  stationId: string;
  latitude: number;
  longitude: number;
  observedAt: string;
  wvht: number | null;
  wtmp: number | null;
};

export function parseLatestObs(text: string): NdbcObs[] {
  const rows: NdbcObs[] = [];
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim() || line.startsWith("#")) continue;
    const parts = line.trim().split(/\s+/);
    if (parts.length < 19) continue;
    const latitude = parseNumber(parts[1]);
    const longitude = parseNumber(parts[2]);
    const year = parseNumber(parts[3]);
    const month = parseNumber(parts[4]);
    const day = parseNumber(parts[5]);
    const hour = parseNumber(parts[6]);
    const minute = parseNumber(parts[7]);
    if (latitude === null || longitude === null || year === null || month === null || day === null || hour === null || minute === null) {
      continue;
    }
    const observedAt = new Date(Date.UTC(year, month - 1, day, hour, minute)).toISOString();
    const wvht = parseNumber(parts[11]);
    const wtmp = parseNumber(parts[18]);
    rows.push({
      stationId: parts[0],
      latitude,
      longitude,
      observedAt,
      wvht: wvht !== null && wvht >= 0.05 && wvht <= 20 ? wvht : null,
      wtmp: wtmp !== null && wtmp >= -2 && wtmp <= 40 ? wtmp : null,
    });
  }
  return rows;
}

export type TaoStation = { id: string; name: string };

export function parseTaoStationList(html: string): TaoStation[] {
  const stations: TaoStation[] = [];
  const seen = new Set<string>();
  const pattern = /<li>([^<]+)-\s*<a href="\/station\.php\?station=(\d+)">(\d+)<\/a>/gi;
  for (const match of html.matchAll(pattern)) {
    const id = match[2];
    if (seen.has(id)) continue;
    seen.add(id);
    stations.push({ id, name: match[1].trim() });
  }
  if (!stations.length) {
    for (const match of html.matchAll(/station\.php\?station=(\d+)/gi)) {
      const id = match[1];
      if (seen.has(id)) continue;
      seen.add(id);
      stations.push({ id, name: id });
    }
  }
  return stations;
}

export function parseCoralTempCsv(text: string): {
  scientificTime: string | null;
  mean: number | null;
  validCells: number;
  totalCells: number;
  coverage: number;
} {
  let validCells = 0;
  let totalCells = 0;
  let weighted = 0;
  let weightSum = 0;
  let scientificTime: string | null = null;
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim()) continue;
    const parts = line.split(",");
    if (parts.length < 4) continue;
    const lat = parseNumber(parts[1]);
    const sst = parseNumber(parts[3]);
    const ice = parts.length >= 5 ? parseNumber(parts[4]) : 0;
    if (!scientificTime && parts[0].includes("T")) scientificTime = parts[0].endsWith("Z") ? parts[0] : `${parts[0]}Z`;
    if (lat === null) continue;
    totalCells += 1;
    if (sst === null || sst < -2 || sst > 40) continue;
    if (ice !== null && ice >= 0.15) continue;
    const weight = Math.cos((lat * Math.PI) / 180);
    if (weight <= 0) continue;
    weighted += sst * weight;
    weightSum += weight;
    validCells += 1;
  }
  return {
    scientificTime,
    mean: weightSum > 0 ? weighted / weightSum : null,
    validCells,
    totalCells,
    coverage: totalCells > 0 ? validCells / totalCells : 0,
  };
}

// ---------------------------------------------------------------------------
// I01 CoralTemp partitioned acquisition (scientific helpers, no network).
//
// The canonical V9 query samples the native 0.05 degree grid every 2 degrees
// (stride 40) over 90 latitudes x 180 longitudes = 16200 cells. Partitioning
// only splits the latitude band; timestamp, variables, stride and longitude
// span are identical for every partition, and each partition uses the same
// explicitly frozen official timestamp.
// ---------------------------------------------------------------------------

export const CORALTEMP_GRID = {
  latStart: -89.975,
  latStep: 2,
  latCount: 90,
  lonStart: -179.975,
  lonStep: 2,
  lonCount: 180,
} as const;

export const CORALTEMP_PARTITION_COUNT = 6;

// Scientific provenance persisted to current/history and compared by the RPC.
// Transport metadata must never be added here: extra keys would diverge from
// a V9 observation of the same official body and trip REJECTED_REVISION_IDENTITY_CONFLICT.
export function coralTempCanonicalProvenance(validCells: number, totalCells: number): {
  valid_cells: number;
  total_cells: number;
  native_resolution: "0.05 degrees";
  analysis_stride_degrees: 2;
  ice_threshold: 0.15;
  doi: "https://doi.org/10.25921/6jgr-pt28";
} {
  return {
    valid_cells: validCells,
    total_cells: totalCells,
    native_resolution: "0.05 degrees",
    analysis_stride_degrees: 2,
    ice_threshold: 0.15,
    doi: "https://doi.org/10.25921/6jgr-pt28",
  };
}

export type CoralTempPartitionSpec = {
  index: number;
  latStart: number;
  latEnd: number;
  latRows: number;
};

export type CoralTempPartitionBody = {
  index: number;
  latStart: number;
  latEnd: number;
  body: string;
  sha256: string;
};

export type CoralTempPartitionSummary = {
  index: number;
  latStart: number;
  latEnd: number;
  rows: number;
  validCells: number;
  bytes: number;
  sha256: string;
};

export type CoralTempCombination = {
  ok: boolean;
  failureCategory: string | null;
  failureDetail: string | null;
  scientificTime: string | null;
  canonicalBody: string;
  mean: number | null;
  validCells: number;
  totalCells: number;
  coverage: number;
  partitions: CoralTempPartitionSummary[];
};

function roundCoordinate(value: number): number {
  return Math.round(value * 1000) / 1000;
}

export function coralTempPartitionPlan(count: number = CORALTEMP_PARTITION_COUNT): CoralTempPartitionSpec[] {
  if (!Number.isInteger(count) || count <= 0 || CORALTEMP_GRID.latCount % count !== 0) {
    throw new Error("invalid CoralTemp partition count");
  }
  const latRows = CORALTEMP_GRID.latCount / count;
  const specs: CoralTempPartitionSpec[] = [];
  for (let index = 0; index < count; index += 1) {
    const first = index * latRows;
    const last = first + latRows - 1;
    specs.push({
      index,
      latStart: roundCoordinate(CORALTEMP_GRID.latStart + first * CORALTEMP_GRID.latStep),
      latEnd: roundCoordinate(CORALTEMP_GRID.latStart + last * CORALTEMP_GRID.latStep),
      latRows,
    });
  }
  return specs;
}

function partitionLines(body: string): string[] {
  const lines = body.split(/\r?\n/);
  while (lines.length > 0 && lines[lines.length - 1] === "") lines.pop();
  return lines;
}

export function combineCoralTempPartitions(
  parts: CoralTempPartitionBody[],
  frozenTime: string,
): CoralTempCombination {
  const empty: CoralTempCombination = {
    ok: false,
    failureCategory: null,
    failureDetail: null,
    scientificTime: frozenTime,
    canonicalBody: "",
    mean: null,
    validCells: 0,
    totalCells: 0,
    coverage: 0,
    partitions: [],
  };
  const fail = (failureCategory: string, failureDetail: string): CoralTempCombination => ({
    ...empty,
    failureCategory,
    failureDetail,
  });

  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/.test(frozenTime)) {
    return fail("I01_SCIENTIFIC_TIME_INVALID", "frozen scientific time is not an official ISO-8601 UTC timestamp");
  }

  const plan = coralTempPartitionPlan();
  if (parts.length !== plan.length) {
    return fail("I01_PARTITION_SET_INCOMPLETE", `expected ${plan.length} partitions, received ${parts.length}`);
  }

  const indexes = parts.map((part) => part.index);
  if (new Set(indexes).size !== plan.length || indexes.some((index) => index < 0 || index >= plan.length)) {
    return fail("I01_PARTITION_DUPLICATE", "partition indexes are duplicated or outside the canonical plan");
  }

  const ordered = [...parts].sort((left, right) => left.index - right.index);
  const summaries: CoralTempPartitionSummary[] = [];

  for (let position = 0; position < plan.length; position += 1) {
    const spec = plan[position];
    const part = ordered[position];
    if (part.index !== spec.index) {
      return fail("I01_PARTITION_SET_INCOMPLETE", `partition ${spec.index} is missing or out of canonical order`);
    }
    if (roundCoordinate(part.latStart) !== spec.latStart || roundCoordinate(part.latEnd) !== spec.latEnd) {
      return fail("I01_PARTITION_GRID_MISMATCH", `partition ${spec.index} latitude band does not match the canonical plan`);
    }
    if (!part.body) {
      return fail("I01_PARTITION_SET_INCOMPLETE", `partition ${spec.index} body is empty`);
    }

    const lines = partitionLines(part.body);
    const expectedRows = spec.latRows * CORALTEMP_GRID.lonCount;
    if (lines.length !== expectedRows) {
      return fail(
        "I01_PARTITION_ROW_COUNT_MISMATCH",
        `partition ${spec.index} has ${lines.length} rows, expected ${expectedRows}`,
      );
    }

    let partitionValid = 0;
    for (let row = 0; row < expectedRows; row += 1) {
      const rowLat = roundCoordinate(
        spec.latStart + Math.floor(row / CORALTEMP_GRID.lonCount) * CORALTEMP_GRID.latStep,
      );
      const rowLon = roundCoordinate(
        CORALTEMP_GRID.lonStart + (row % CORALTEMP_GRID.lonCount) * CORALTEMP_GRID.lonStep,
      );
      const fields = lines[row].split(",");
      if (fields.length !== 5) {
        return fail("I01_PARTITION_GRID_MISMATCH", `partition ${spec.index} row ${row} does not have five columns`);
      }
      if (fields[0] !== frozenTime) {
        return fail(
          "I01_PARTITION_TEMPORAL_MIX",
          `partition ${spec.index} row ${row} scientific time differs from the frozen timestamp`,
        );
      }
      const lat = parseNumber(fields[1]);
      const lon = parseNumber(fields[2]);
      if (lat === null || lon === null || Math.abs(lat - rowLat) > 1e-6 || Math.abs(lon - rowLon) > 1e-6) {
        return fail(
          "I01_PARTITION_GRID_MISMATCH",
          `partition ${spec.index} row ${row} coordinate does not match the canonical grid`,
        );
      }
      // Same physical/ice criteria as parseCoralTempCsv. A NaN or out-of-range cell is
      // scientifically invalid, never "not acquired": acquisition completeness is
      // already proven by the exact row/coordinate checks above.
      const sst = parseNumber(fields[3]);
      const ice = parseNumber(fields[4]);
      if (sst === null || sst < -2 || sst > 40) continue;
      if (ice !== null && ice >= 0.15) continue;
      if (Math.cos((lat * Math.PI) / 180) <= 0) continue;
      partitionValid += 1;
    }

    summaries.push({
      index: spec.index,
      latStart: spec.latStart,
      latEnd: spec.latEnd,
      rows: lines.length,
      validCells: partitionValid,
      bytes: part.body.length,
      sha256: part.sha256,
    });
  }

  // Canonical order reconstruction: the full-grid body produced by the official
  // endpoint, so the legacy SHA256 of the single body is reproduced exactly.
  const canonicalBody = ordered.map((part) => part.body).join("");
  const parsed = parseCoralTempCsv(canonicalBody);
  if (parsed.scientificTime !== frozenTime) {
    return fail("I01_PARTITION_TEMPORAL_MIX", "reconstructed body scientific time differs from the frozen timestamp");
  }
  const expectedCells = CORALTEMP_GRID.latCount * CORALTEMP_GRID.lonCount;
  if (parsed.totalCells !== expectedCells) {
    return fail("I01_PARTITION_SET_INCOMPLETE", `reconstructed body has ${parsed.totalCells} cells, expected ${expectedCells}`);
  }

  return {
    ok: true,
    failureCategory: null,
    failureDetail: null,
    scientificTime: parsed.scientificTime,
    canonicalBody,
    mean: parsed.mean,
    validCells: parsed.validCells,
    totalCells: parsed.totalCells,
    coverage: parsed.coverage,
    partitions: summaries,
  };
}

export function mean(values: number[]): number | null {
  if (!values.length) return null;
  return values.reduce((sum, value) => sum + value, 0) / values.length;
}
