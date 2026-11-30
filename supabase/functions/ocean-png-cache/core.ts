export const EXPECTED_SUPABASE_HOST = "bugnxcgvnnxxfwnzskbm.supabase.co";
export const OCEAN_CACHE_BUCKET = "sentinela-ocean-png-cache";
export const PRECIPITATION_BUCKET = "precipitation-verification-artifacts";
export const MAX_PNG_BYTES = 5 * 1024 * 1024;
export const MAX_METADATA_BYTES = 1024 * 1024;
export const DOWNLOAD_TIMEOUT_MS = 30_000;
export const UPLOAD_TIMEOUT_MS = 30_000;
export const EXPECTED_PNG_DIMENSIONS = [1200, 800] as const;
export const REGION_BBOX = [-60.0, -45.0, -10.0, -5.0] as const;
export const PNG_SIGNATURE = new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]);
export const FORBIDDEN_CALLER_FIELDS = [
  "bucket",
  "source",
  "png",
  "object_path",
  "sql",
  "rpc",
  "metadata_url",
  "png_url",
  "dataset",
] as const;

export class OceanCacheError extends Error {
  constructor(readonly code: string, message: string) {
    super(message);
    this.name = "OceanCacheError";
  }
}

export type ProductSpec = {
  id: string;
  datasetId: string;
  variable: string;
  units: string;
  metadataUrl: string;
  pngUrl: string;
  objectPath: string;
  maxAgeMs: number;
  titleFragment: string;
  compositeWindowDays: number;
};

export const SST_ANOMALY: ProductSpec = {
  id: "sst_anomaly",
  datasetId: "noaacrwsstanomalyDaily",
  variable: "sea_surface_temperature_anomaly",
  units: "degree_C",
  metadataUrl:
    "https://coastwatch.noaa.gov/erddap/info/noaacrwsstanomalyDaily/index.json",
  pngUrl:
    "https://coastwatch.noaa.gov/erddap/griddap/noaacrwsstanomalyDaily.png?" +
    "sea_surface_temperature_anomaly%5B(last)%5D%5B(-45):(-5)%5D" +
    "%5B(-60):(-10)%5D&.draw=surface&.vars=longitude%7Clatitude%7C" +
    "sea_surface_temperature_anomaly&.colorBar=CRW_sstanomaly%7C%7C%7C" +
    "-5%7C5%7C&.land=over&.bgColor=0xffffffff&.size=1200%7C800&.trim=0",
  objectPath: "ocean/sst_anomaly_latest.png",
  maxAgeMs: 3 * 24 * 60 * 60 * 1000,
  titleFragment: "Sea Surface Temperature Anomaly",
  compositeWindowDays: 1,
};

export const CMEMS_PRODUCT_ID = "OCEANCOLOUR_GLO_BGC_L4_NRT_009_102";
export const CMEMS_DATASET_ID =
  "cmems_obs-oc_glo_bgc-plankton_nrt_l4-gapfree-multi-4km_P1D_202311";
export const CMEMS_LAYER_VERSION = "202311";
export const CMEMS_LAYER = `${CMEMS_PRODUCT_ID}/${CMEMS_DATASET_ID}/CHL`;
export const CMEMS_WMTS_ENDPOINT = "https://wmts.marine.copernicus.eu/teroWmts";
export const CMEMS_STYLE = "cmap:algae,logScale,range:0.03/30";
export const CMEMS_TILE_MATRIX_SET = "EPSG:4326@2x";
export const CMEMS_ZOOM = "3";
export const CMEMS_TILE_SIZE = 512;
export const CMEMS_MOSAIC_ORIGIN = { lon: -67.5, lat: 0.0 } as const;
export const CMEMS_MOSAIC_SPAN_DEG = 67.5;
export const CMEMS_TILES = [
  { col: 5, row: 4 },
  { col: 6, row: 4 },
  { col: 7, row: 4 },
  { col: 5, row: 5 },
  { col: 6, row: 5 },
  { col: 7, row: 5 },
  { col: 5, row: 6 },
  { col: 6, row: 6 },
  { col: 7, row: 6 },
] as const;
export const MAX_SINGLE_RESPONSE_BYTES = 5 * 1024 * 1024;
export const MAX_TOTAL_TILE_BYTES = 10 * 1024 * 1024;
export const MAX_TOTAL_ACQUISITION_DURATION_MS = 60_000;
export const PNGJS_DEPENDENCY = "npm:pngjs@7.0.0";
export const CMEMS_DOI = "https://doi.org/10.48670/moi-00279";
export const CMEMS_ATTRIBUTION =
  "Generated using E.U. Copernicus Marine Service Information; https://doi.org/10.48670/moi-00279";

export const CHLOROPHYLL: ProductSpec = {
  id: "chlorophyll",
  datasetId: CMEMS_LAYER,
  variable: "CHL",
  units: "mg m-3",
  metadataUrl:
    `${CMEMS_WMTS_ENDPOINT}/${CMEMS_PRODUCT_ID}/${CMEMS_DATASET_ID}` +
    "?service=WMTS&request=GetCapabilities",
  pngUrl:
    `${CMEMS_WMTS_ENDPOINT}?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0` +
    `&LAYER=${encodeURIComponent(CMEMS_LAYER)}` +
    `&STYLE=${encodeURIComponent(CMEMS_STYLE)}` +
    `&FORMAT=image/png&TILEMATRIXSET=${encodeURIComponent(CMEMS_TILE_MATRIX_SET)}` +
    `&TILEMATRIX=${CMEMS_ZOOM}`,
  objectPath: "ocean/chlorophyll_latest.png",
  maxAgeMs: 3 * 24 * 60 * 60 * 1000,
  titleFragment: CMEMS_DATASET_ID,
  compositeWindowDays: 1,
};

export const CURRENTS_PRODUCT_ID = "GLOBAL_ANALYSISFORECAST_PHY_001_024";
export const CURRENTS_DATASET_ID = "cmems_mod_glo_phy-cur_anfc_0.083deg_P1D-m_202406";
export const CURRENTS_LAYER_VERSION = "202406";
export const CURRENTS_LAYER = `${CURRENTS_PRODUCT_ID}/${CURRENTS_DATASET_ID}/sea_water_velocity`;
export const CURRENTS_STYLE = "cmap:speed,vectorStyle:solidAndVector,range:0/1.5";
export const CURRENTS_ELEVATION = "-0.49402499198913574";
export const CURRENTS_DOI = "https://doi.org/10.48670/moi-00016";
export const CURRENTS_ATTRIBUTION =
  "Generated using E.U. Copernicus Marine Service Information; https://doi.org/10.48670/moi-00016";
export const CURRENTS_MIN_OPAQUE_RATIO = 0.30;

export const CURRENTS: ProductSpec = {
  id: "currents",
  datasetId: CURRENTS_LAYER,
  variable: "sea_water_velocity",
  units: "m s-1",
  metadataUrl:
    `${CMEMS_WMTS_ENDPOINT}/${CURRENTS_PRODUCT_ID}/${CURRENTS_DATASET_ID}` +
    "?service=WMTS&request=GetCapabilities",
  pngUrl:
    `${CMEMS_WMTS_ENDPOINT}?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0` +
    `&LAYER=${encodeURIComponent(CURRENTS_LAYER)}` +
    `&STYLE=${encodeURIComponent(CURRENTS_STYLE)}` +
    `&FORMAT=image/png&TILEMATRIXSET=${encodeURIComponent(CMEMS_TILE_MATRIX_SET)}` +
    `&TILEMATRIX=${CMEMS_ZOOM}`,
  objectPath: "ocean/currents_latest.png",
  maxAgeMs: 3 * 24 * 60 * 60 * 1000,
  titleFragment: CURRENTS_DATASET_ID,
  compositeWindowDays: 1,
};

export const PRODUCTS = [SST_ANOMALY, CHLOROPHYLL, CURRENTS] as const;
export const CANONICAL_OBJECT_PATHS = PRODUCTS.map((item) => item.objectPath);

export type FetchedResponse = {
  status: number;
  headers: Record<string, string>;
  body: Uint8Array;
};

export type Fetcher = (
  url: string,
  options: {
    maxBytes: number;
    timeoutMs: number;
    method?: string;
    headers?: Record<string, string>;
    body?: Uint8Array;
  },
) => Promise<FetchedResponse>;

export type StoragePort = {
  getScientificTime(objectPath: string): Promise<string | null>;
  publish(objectPath: string, body: Uint8Array, metadata: Record<string, unknown>): Promise<void>;
};

export type ProductSnapshot = {
  spec: ProductSpec;
  body: Uint8Array;
  scientificTime: Date;
  retrievedAt: Date;
  sha256: string;
  skipped: boolean;
};

function crc32(bytes: Uint8Array): number {
  let crc = 0xffffffff;
  for (const value of bytes) {
    crc ^= value;
    for (let bit = 0; bit < 8; bit++) {
      const mask = -(crc & 1);
      crc = (crc >>> 1) ^ (0xedb88320 & mask);
    }
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function readU32(bytes: Uint8Array, offset: number): number {
  return (
    ((bytes[offset] << 24) |
      (bytes[offset + 1] << 16) |
      (bytes[offset + 2] << 8) |
      bytes[offset + 3]) >>>
    0
  );
}

function startsWithSignature(body: Uint8Array): boolean {
  if (body.length < PNG_SIGNATURE.length) return false;
  return PNG_SIGNATURE.every((value, index) => body[index] === value);
}

function encoderBytes(value: string): Uint8Array {
  return new TextEncoder().encode(value);
}

export function timingSafeEqual(left: string, right: string): boolean {
  const a = encoderBytes(left);
  const b = encoderBytes(right);
  const length = Math.max(a.length, b.length);
  let diff = a.length === b.length ? 0 : 1;
  for (let index = 0; index < length; index++) {
    diff |= (a[index] ?? 0) ^ (b[index] ?? 0);
  }
  return diff === 0;
}

export const AUTHORIZED_INVOCATION_SECRET_ENTRY = "default";
export const AUTHORIZED_INVOCATION_SECRET_PREFIX = "ocean_cron_";

type EnvReader =
  | { get(name: string): string | undefined }
  | Record<string, string | undefined>;

function readEnv(env: EnvReader, name: string): string {
  if (typeof (env as { get?: unknown }).get === "function") {
    return (env as { get(name: string): string | undefined }).get(name) ?? "";
  }
  return (env as Record<string, string | undefined>)[name] ?? "";
}

export function resolveInvocationSecrets(env: EnvReader): string[] {
  const raw = readEnv(env, "SUPABASE_SECRET_KEYS").trim();
  if (!raw) {
    throw new OceanCacheError("secret_config_missing", "Invocation secret configuration is missing");
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw new OceanCacheError("secret_config_malformed", "Invocation secret configuration is malformed");
  }
  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new OceanCacheError("secret_config_invalid", "Invocation secret configuration is invalid");
  }
  const record = parsed as Record<string, unknown>;
  const selected = Object.entries(record).filter(([name]) =>
    name === AUTHORIZED_INVOCATION_SECRET_ENTRY ||
    name.startsWith(AUTHORIZED_INVOCATION_SECRET_PREFIX)
  );
  if (!selected.length) {
    throw new OceanCacheError("secret_entry_missing", "Authorized invocation secret entry is missing");
  }
  return selected.map(([, value]) => validateInvocationSecret(value));
}

export function validateInvocationSecret(value: unknown): string {
  if (typeof value !== "string") {
    throw new OceanCacheError("secret_entry_invalid", "Authorized invocation secret entry is invalid");
  }
  const secret = value.trim();
  if (!secret) {
    throw new OceanCacheError("secret_entry_invalid", "Authorized invocation secret entry is invalid");
  }
  if (
    secret.startsWith("sb_publishable_") ||
    secret.startsWith("eyJ") ||
    !secret.startsWith("sb_secret_")
  ) {
    throw new OceanCacheError("secret_entry_invalid", "Authorized invocation secret entry is invalid");
  }
  return secret;
}

function headerValue(
  headers: Headers | Record<string, string>,
  name: string,
): string {
  if (headers instanceof Headers) {
    return headers.get(name) ?? "";
  }
  const direct = headers[name] ?? headers[name.toLowerCase()] ?? "";
  return direct;
}

export function authorizeInvocation(
  headers: Headers | Record<string, string>,
  configuredSecrets: string[],
): void {
  const secrets = configuredSecrets.map((item) => item.trim()).filter(Boolean);
  if (!secrets.length) {
    throw new OceanCacheError("secret_config_missing", "Invocation secret configuration is missing");
  }
  const authorization = headerValue(headers, "authorization").trim();
  if (authorization) {
    throw new OceanCacheError("invocation_header_conflict", "authorization header is not permitted");
  }
  const apiKey = headerValue(headers, "apikey").trim();
  if (!apiKey) {
    throw new OceanCacheError("invocation_unauthenticated", "invocation is not authenticated");
  }
  for (const secret of secrets) {
    if (timingSafeEqual(apiKey, secret)) return;
  }
  throw new OceanCacheError("invocation_unauthenticated", "invocation is not authenticated");
}

export function rejectCallerControlledTargets(payload: Record<string, unknown>): void {
  for (const field of FORBIDDEN_CALLER_FIELDS) {
    if (Object.prototype.hasOwnProperty.call(payload, field)) {
      throw new OceanCacheError("invocation_target_forbidden", "caller cannot select sources or destinations");
    }
  }
}

export function parseTime(value: string): Date {
  const parsed = new Date(value.replace("Z", "+00:00"));
  if (Number.isNaN(parsed.getTime())) throw new Error("invalid time");
  if (!/[zZ]|[+-]\d\d:\d\d$/.test(value)) throw new Error("timezone missing");
  return parsed;
}

export function parseScientificTime(spec: ProductSpec, body: Uint8Array): Date {
  let payload: { table?: { rows?: unknown } };
  try {
    payload = JSON.parse(new TextDecoder().decode(body));
  } catch {
    throw new OceanCacheError("metadata_invalid", "NOAA metadata is invalid");
  }
  const rows = payload.table?.rows;
  if (!Array.isArray(rows)) {
    throw new OceanCacheError("metadata_invalid", "NOAA metadata rows are invalid");
  }
  const globals: Record<string, string> = {};
  const variableAttributes: Record<string, string> = {};
  let variablePresent = false;
  for (const row of rows) {
    if (!Array.isArray(row) || row.length !== 5) continue;
    const [rowType, variable, attribute, , value] = row;
    if (rowType === "attribute" && variable === "NC_GLOBAL") {
      globals[String(attribute)] = String(value);
    }
    if (rowType === "variable" && variable === spec.variable) variablePresent = true;
    if (rowType === "attribute" && variable === spec.variable) {
      variableAttributes[String(attribute)] = String(value);
    }
  }
  if (!variablePresent) {
    throw new OceanCacheError("metadata_product_mismatch", "expected variable is absent");
  }
  if (variableAttributes.units !== spec.units) {
    throw new OceanCacheError("metadata_product_mismatch", "unexpected scientific units");
  }
  if (!globals.title?.includes(spec.titleFragment)) {
    throw new OceanCacheError("metadata_product_mismatch", "unexpected NOAA dataset title");
  }
  const rawTime = globals.time_coverage_end;
  if (!rawTime) {
    throw new OceanCacheError("scientific_time_missing", "scientific time is unavailable");
  }
  try {
    return parseTime(rawTime);
  } catch {
    throw new OceanCacheError("scientific_time_invalid", "scientific time is invalid");
  }
}

export function ensureFresh(spec: ProductSpec, scientificTime: Date, now: Date): void {
  if (scientificTime.getTime() > now.getTime()) {
    throw new OceanCacheError("scientific_time_future", "scientific time is in the future");
  }
  if (now.getTime() - scientificTime.getTime() > spec.maxAgeMs) {
    throw new OceanCacheError("scientific_data_stale", "scientific data is stale");
  }
}

async function inflateZlib(data: Uint8Array, maxBytes: number): Promise<Uint8Array> {
  try {
    const copy = new Uint8Array(data.length);
    copy.set(data);
    const stream = new Blob([copy.buffer]).stream().pipeThrough(new DecompressionStream("deflate"));
    const buffer = new Uint8Array(await new Response(stream).arrayBuffer());
    if (buffer.byteLength > maxBytes) {
      throw new OceanCacheError("png_data_too_large", "PNG decoded data exceeds limit");
    }
    if (buffer.byteLength === 0) {
      throw new OceanCacheError("png_data_invalid", "PNG image data is empty");
    }
    return buffer;
  } catch (error) {
    if (error instanceof OceanCacheError) throw error;
    throw new OceanCacheError("png_data_invalid", "PNG image data is invalid");
  }
}

export async function validatePng(
  body: Uint8Array,
  expectedDimensions: readonly [number, number] = EXPECTED_PNG_DIMENSIONS,
): Promise<void> {
  if (body.length < 64) throw new OceanCacheError("png_empty", "PNG body is empty or too small");
  if (body.length > MAX_PNG_BYTES) {
    throw new OceanCacheError("response_too_large", "PNG exceeds size limit");
  }
  if (!startsWithSignature(body)) {
    throw new OceanCacheError("png_signature_invalid", "response is not a PNG");
  }
  let offset = PNG_SIGNATURE.length;
  let chunkIndex = 0;
  let width = 0;
  let height = 0;
  let sawIhdr = false;
  let sawIdat = false;
  let sawIend = false;
  const compressedParts: Uint8Array[] = [];
  while (offset < body.length) {
    if (offset + 12 > body.length) {
      throw new OceanCacheError("png_truncated", "PNG chunk is truncated");
    }
    const length = readU32(body, offset);
    const type = body.subarray(offset + 4, offset + 8);
    const end = offset + 12 + length;
    if (end > body.length) {
      throw new OceanCacheError("png_truncated", "PNG chunk body is truncated");
    }
    const data = body.subarray(offset + 8, offset + 8 + length);
    const expectedCrc = readU32(body, offset + 8 + length);
    const actualCrc = crc32(body.subarray(offset + 4, offset + 8 + length));
    if (expectedCrc !== actualCrc) {
      throw new OceanCacheError("png_crc_invalid", "PNG chunk checksum is invalid");
    }
    const label = new TextDecoder().decode(type);
    if (label === "IHDR") {
      if (chunkIndex !== 0 || sawIhdr || length !== 13) {
        throw new OceanCacheError("png_ihdr_invalid", "PNG header is invalid");
      }
      width = readU32(data, 0);
      height = readU32(data, 4);
      sawIhdr = true;
    } else if (label === "IDAT") {
      sawIdat = true;
      compressedParts.push(data);
    } else if (label === "IEND") {
      if (length !== 0) throw new OceanCacheError("png_iend_invalid", "PNG end marker is invalid");
      sawIend = true;
      offset = end;
      break;
    }
    offset = end;
    chunkIndex += 1;
  }
  if (width !== expectedDimensions[0] || height !== expectedDimensions[1]) {
    throw new OceanCacheError("png_dimensions_invalid", "PNG dimensions are unexpected");
  }
  if (!sawIdat || !sawIend || offset !== body.length) {
    throw new OceanCacheError("png_structure_invalid", "PNG structure is incomplete");
  }
  const maxDecoded = expectedDimensions[0] * expectedDimensions[1] * 8 + expectedDimensions[1];
  const compressedLength = compressedParts.reduce((sum, part) => sum + part.length, 0);
  const compressed = new Uint8Array(compressedLength);
  let compressedOffset = 0;
  for (const part of compressedParts) {
    compressed.set(part, compressedOffset);
    compressedOffset += part.length;
  }
  await inflateZlib(compressed, maxDecoded);
}

export async function sha256Hex(body: Uint8Array): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", Uint8Array.from(body));
  return [...new Uint8Array(digest)].map((value) => value.toString(16).padStart(2, "0")).join("");
}

export function snapshotMetadata(snapshot: ProductSnapshot): Record<string, unknown> {
  const scientificTime = snapshot.scientificTime.toISOString().replace(/\.000Z$/, "Z");
  const retrievedAt = snapshot.retrievedAt.toISOString().replace(/\.000Z$/, "Z");
  if (snapshot.spec.id === "currents") {
    return {
      provider: "Copernicus Marine",
      dataset_id: snapshot.spec.datasetId,
      variable: snapshot.spec.variable,
      units: snapshot.spec.units,
      scientific_time: scientificTime,
      retrieved_at: retrievedAt,
      cache_updated_at: retrievedAt,
      source_url: snapshot.spec.pngUrl,
      metadata_url: snapshot.spec.metadataUrl,
      region_bbox: [...REGION_BBOX],
      sha256: snapshot.sha256,
      product_id: CURRENTS_PRODUCT_ID,
      layer: CURRENTS_LAYER,
      layer_version: CURRENTS_LAYER_VERSION,
      product_level: "L4",
      style: CURRENTS_STYLE,
      rendering_style: CURRENTS_STYLE,
      tile_matrix_set: CMEMS_TILE_MATRIX_SET,
      zoom: CMEMS_ZOOM,
      elevation_m: Number(CURRENTS_ELEVATION),
      attribution: CURRENTS_ATTRIBUTION,
      doi: CURRENTS_DOI,
    };
  }
  if (snapshot.spec.id === "chlorophyll") {
    return {
      provider: "Copernicus Marine",
      dataset_id: snapshot.spec.datasetId,
      variable: snapshot.spec.variable,
      units: snapshot.spec.units,
      scientific_time: scientificTime,
      retrieved_at: retrievedAt,
      cache_updated_at: retrievedAt,
      source_url: snapshot.spec.pngUrl,
      metadata_url: snapshot.spec.metadataUrl,
      region_bbox: [...REGION_BBOX],
      sha256: snapshot.sha256,
      product: CMEMS_PRODUCT_ID,
      layer: CMEMS_LAYER,
      layer_version: CMEMS_LAYER_VERSION,
      product_level: "L4",
      gap_free: "YES",
      rendering_style: CMEMS_STYLE,
      tile_matrix_set: CMEMS_TILE_MATRIX_SET,
      zoom: CMEMS_ZOOM,
      attribution: CMEMS_ATTRIBUTION,
      doi: CMEMS_DOI,
    };
  }
  return {
    provider: "NOAA CoastWatch ERDDAP",
    dataset_id: snapshot.spec.datasetId,
    variable: snapshot.spec.variable,
    units: snapshot.spec.units,
    scientific_time: scientificTime,
    retrieved_at: retrievedAt,
    cache_updated_at: retrievedAt,
    source_url: snapshot.spec.pngUrl,
    metadata_url: snapshot.spec.metadataUrl,
    region_bbox: [...REGION_BBOX],
    sha256: snapshot.sha256,
  };
}

export function extractXmlTag(xml: string, tag: string): string {
  const match = xml.match(new RegExp(`<${tag}[^>]*>([^<]*)</${tag}>`));
  return match?.[1] ?? "";
}

export function parseCmemsCapabilities(body: Uint8Array): {
  layer: string;
  scientificTime: Date;
  units: string;
  variable: string;
  tileMatrixSet: string;
} {
  const xml = new TextDecoder().decode(body);
  const layerStart = xml.indexOf(`<ows:Identifier>${CMEMS_LAYER}</ows:Identifier>`);
  if (layerStart < 0) {
    throw new OceanCacheError("metadata_product_mismatch", "expected CMEMS layer is absent");
  }
  if (!CMEMS_LAYER.includes(`_${CMEMS_LAYER_VERSION}/`) && !CMEMS_LAYER.endsWith(`_${CMEMS_LAYER_VERSION}/CHL`)) {
    throw new OceanCacheError("metadata_product_mismatch", "CMEMS layer version suffix changed");
  }
  if (!CMEMS_DATASET_ID.endsWith(`_${CMEMS_LAYER_VERSION}`)) {
    throw new OceanCacheError("metadata_product_mismatch", "CMEMS dataset version suffix changed");
  }
  const layerEnd = xml.indexOf("</Layer>", layerStart);
  if (layerEnd < 0) {
    throw new OceanCacheError("metadata_invalid", "CMEMS layer block is truncated");
  }
  const layerXml = xml.slice(layerStart, layerEnd);
  if (!layerXml.includes(`_${CMEMS_LAYER_VERSION}`)) {
    throw new OceanCacheError("metadata_product_mismatch", "CMEMS layer version suffix changed");
  }
  if (!layerXml.includes(`<TileMatrixSet>${CMEMS_TILE_MATRIX_SET}</TileMatrixSet>`)) {
    throw new OceanCacheError("metadata_product_mismatch", "expected tile matrix set is absent");
  }
  const variable = extractXmlTag(layerXml, "Id");
  if (variable !== "CHL") {
    throw new OceanCacheError("metadata_product_mismatch", "expected variable is absent");
  }
  const units = extractXmlTag(layerXml, "Unit");
  if (units !== "milligram m-3" && units !== "mg m-3") {
    throw new OceanCacheError("metadata_product_mismatch", "unexpected scientific units");
  }
  const timeDefaultMatch = layerXml.match(
    /<ows:Identifier>time<\/ows:Identifier>[\s\S]*?<Default>([^<]+)<\/Default>/,
  );
  const rawTime = timeDefaultMatch?.[1] ?? "";
  if (!rawTime) {
    throw new OceanCacheError("scientific_time_missing", "scientific time is unavailable");
  }
  let scientificTime: Date;
  try {
    scientificTime = parseTime(rawTime);
  } catch {
    throw new OceanCacheError("scientific_time_invalid", "scientific time is invalid");
  }
  return {
    layer: CMEMS_LAYER,
    scientificTime,
    units,
    variable,
    tileMatrixSet: CMEMS_TILE_MATRIX_SET,
  };
}

export function parseCurrentsCapabilities(
  body: Uint8Array,
  now = new Date(),
): {
  layer: string;
  scientificTime: Date;
  forecastReferenceTime: Date;
  advertisedDefaultTime: Date;
  units: string;
  variable: string;
  elevation: string;
  tileMatrixSet: string;
} {
  const xml = new TextDecoder().decode(body);
  const layerStart = xml.indexOf(`<ows:Identifier>${CURRENTS_LAYER}</ows:Identifier>`);
  if (layerStart < 0) {
    throw new OceanCacheError("metadata_product_mismatch", "expected currents layer is absent");
  }
  if (!CURRENTS_DATASET_ID.endsWith(`_${CURRENTS_LAYER_VERSION}`)) {
    throw new OceanCacheError("metadata_product_mismatch", "currents dataset version suffix changed");
  }
  const layerEnd = xml.indexOf("</Layer>", layerStart);
  if (layerEnd < 0) {
    throw new OceanCacheError("metadata_invalid", "currents layer block is truncated");
  }
  const layerXml = xml.slice(layerStart, layerEnd);
  if (!layerXml.includes(`<TileMatrixSet>${CMEMS_TILE_MATRIX_SET}</TileMatrixSet>`)) {
    throw new OceanCacheError("metadata_product_mismatch", "expected currents tile matrix set is absent");
  }
  if (!layerXml.includes(`<ows:Identifier>${CURRENTS_STYLE.replace(",range:0/1.5", "")}</ows:Identifier>`)) {
    throw new OceanCacheError("metadata_product_mismatch", "expected currents vector style is absent");
  }
  const variable = extractXmlTag(layerXml, "Id");
  if (variable !== "sea_water_velocity") {
    throw new OceanCacheError("metadata_product_mismatch", "expected currents variable is absent");
  }
  const units = extractXmlTag(layerXml, "Unit");
  if (units !== "m s-1") {
    throw new OceanCacheError("metadata_product_mismatch", "unexpected currents units");
  }
  const elevationMatch = layerXml.match(
    /<ows:Identifier>elevation<\/ows:Identifier>[\s\S]*?<Default>([^<]+)<\/Default>/,
  );
  const elevation = elevationMatch?.[1] ?? "";
  if (elevation !== CURRENTS_ELEVATION) {
    throw new OceanCacheError("metadata_product_mismatch", "unexpected currents surface elevation");
  }
  const timeDefaultMatch = layerXml.match(
    /<ows:Identifier>time<\/ows:Identifier>[\s\S]*?<Default>([^<]+)<\/Default>/,
  );
  const timeValueMatch = layerXml.match(
    /<ows:Identifier>time<\/ows:Identifier>[\s\S]*?<Value>([^<]+)<\/Value>/,
  );
  const rawDefault = timeDefaultMatch?.[1] ?? "";
  const rawRange = timeValueMatch?.[1] ?? "";
  const updatedData = extractXmlTag(layerXml, "admp_updated_data");
  if (!rawDefault || !rawRange || !updatedData) {
    throw new OceanCacheError("scientific_time_missing", "currents temporal identity is unavailable");
  }
  let advertisedDefaultTime: Date;
  let updateTime: Date;
  try {
    advertisedDefaultTime = parseTime(rawDefault);
    updateTime = parseTime(updatedData);
  } catch {
    throw new OceanCacheError("scientific_time_invalid", "currents temporal identity is invalid");
  }
  const forecastReferenceTime = new Date(Date.UTC(
    updateTime.getUTCFullYear(),
    updateTime.getUTCMonth(),
    updateTime.getUTCDate(),
  ));
  if (forecastReferenceTime.getTime() > now.getTime()) {
    throw new OceanCacheError("scientific_time_future", "currents forecast reference time is in the future");
  }
  const scientificTime = new Date(forecastReferenceTime.getTime() - 24 * 60 * 60 * 1000);
  const [rawStart, rawEnd, period] = rawRange.split("/");
  if (!rawStart || !rawEnd || period !== "P1D") {
    throw new OceanCacheError("scientific_time_invalid", "currents daily time range is invalid");
  }
  let rangeStart: Date;
  let rangeEnd: Date;
  try {
    rangeStart = parseTime(rawStart);
    rangeEnd = parseTime(rawEnd);
  } catch {
    throw new OceanCacheError("scientific_time_invalid", "currents daily time range is invalid");
  }
  if (
    scientificTime.getTime() < rangeStart.getTime() ||
    scientificTime.getTime() > rangeEnd.getTime() ||
    scientificTime.getTime() >= forecastReferenceTime.getTime()
  ) {
    throw new OceanCacheError("scientific_time_invalid", "safe currents analysis time is unavailable");
  }
  return {
    layer: CURRENTS_LAYER,
    scientificTime,
    forecastReferenceTime,
    advertisedDefaultTime,
    units,
    variable,
    elevation,
    tileMatrixSet: CMEMS_TILE_MATRIX_SET,
  };
}

export function cmemsTileUrl(scientificTime: Date, col: number, row: number): string {
  const time = scientificTime.toISOString().replace(/\.000Z$/, "Z");
  const params = new URLSearchParams({
    SERVICE: "WMTS",
    REQUEST: "GetTile",
    VERSION: "1.0.0",
    LAYER: CMEMS_LAYER,
    STYLE: CMEMS_STYLE,
    FORMAT: "image/png",
    TILEMATRIXSET: CMEMS_TILE_MATRIX_SET,
    TILEMATRIX: CMEMS_ZOOM,
    TILEROW: String(row),
    TILECOL: String(col),
    TIME: time,
  });
  return `${CMEMS_WMTS_ENDPOINT}?${params.toString()}`;
}

export function currentsTileUrl(scientificTime: Date, col: number, row: number): string {
  const time = scientificTime.toISOString().replace(/\.000Z$/, "Z");
  const params = new URLSearchParams({
    SERVICE: "WMTS",
    REQUEST: "GetTile",
    VERSION: "1.0.0",
    LAYER: CURRENTS_LAYER,
    STYLE: CURRENTS_STYLE,
    FORMAT: "image/png",
    TILEMATRIXSET: CMEMS_TILE_MATRIX_SET,
    TILEMATRIX: CMEMS_ZOOM,
    TILEROW: String(row),
    TILECOL: String(col),
    TIME: time,
    ELEVATION: CURRENTS_ELEVATION,
  });
  return `${CMEMS_WMTS_ENDPOINT}?${params.toString()}`;
}

export function requiredCmemsTiles(): ReadonlyArray<{ col: number; row: number }> {
  return CMEMS_TILES;
}

function sampleBilinear(
  data: Uint8Array,
  width: number,
  height: number,
  x: number,
  y: number,
): [number, number, number, number] {
  if (x < 0 || y < 0 || x > width - 1 || y > height - 1) {
    return [0, 0, 0, 0];
  }
  const x0 = Math.floor(x);
  const y0 = Math.floor(y);
  const x1 = Math.min(x0 + 1, width - 1);
  const y1 = Math.min(y0 + 1, height - 1);
  const tx = x - x0;
  const ty = y - y0;
  const idx = (ix: number, iy: number) => (iy * width + ix) * 4;
  const mix = (a: number, b: number, t: number) => a + (b - a) * t;
  const i00 = idx(x0, y0);
  const i10 = idx(x1, y0);
  const i01 = idx(x0, y1);
  const i11 = idx(x1, y1);
  const a00 = data[i00 + 3] / 255;
  const a10 = data[i10 + 3] / 255;
  const a01 = data[i01 + 3] / 255;
  const a11 = data[i11 + 3] / 255;
  const a0 = mix(a00, a10, tx);
  const a1 = mix(a01, a11, tx);
  const alpha = mix(a0, a1, ty);
  if (alpha <= 0) return [0, 0, 0, 0];
  const chan = (offset: number) => {
    const c00 = data[i00 + offset] * a00;
    const c10 = data[i10 + offset] * a10;
    const c01 = data[i01 + offset] * a01;
    const c11 = data[i11 + offset] * a11;
    const c0 = mix(c00, c10, tx);
    const c1 = mix(c01, c11, tx);
    return mix(c0, c1, ty) / alpha;
  };
  return [
    Math.round(chan(0)),
    Math.round(chan(1)),
    Math.round(chan(2)),
    Math.round(alpha * 255),
  ];
}

export async function composeCmemsMosaic(
  tiles: Array<{ col: number; row: number; body: Uint8Array }>,
): Promise<Uint8Array> {
  const pngMod = await import("npm:pngjs@7.0.0");
  const { Buffer } = await import("node:buffer");
  const PNG = pngMod.PNG;
  const mosaicWidth = 3 * CMEMS_TILE_SIZE;
  const mosaicHeight = 3 * CMEMS_TILE_SIZE;
  const mosaic = new PNG({ width: mosaicWidth, height: mosaicHeight });
  mosaic.data.fill(0);
  if (tiles.length !== CMEMS_TILES.length) {
    throw new OceanCacheError("tile_mosaic_incomplete", "chlorophyll mosaic is incomplete");
  }
  for (const tile of tiles) {
    const parsed = PNG.sync.read(Buffer.from(tile.body));
    if (parsed.width !== CMEMS_TILE_SIZE || parsed.height !== CMEMS_TILE_SIZE) {
      throw new OceanCacheError("png_dimensions_invalid", "WMTS tile dimensions are unexpected");
    }
    const dx = (tile.col - 5) * CMEMS_TILE_SIZE;
    const dy = (tile.row - 4) * CMEMS_TILE_SIZE;
    if (dx < 0 || dy < 0 || dx >= mosaicWidth || dy >= mosaicHeight) {
      throw new OceanCacheError("tile_identity_invalid", "WMTS tile position is unexpected");
    }
    const src = parsed.data as Uint8Array;
    const dest = mosaic.data as Uint8Array;
    const rowBytes = CMEMS_TILE_SIZE * 4;
    for (let row = 0; row < CMEMS_TILE_SIZE; row++) {
      const srcOffset = row * rowBytes;
      const destOffset = ((dy + row) * mosaicWidth + dx) * 4;
      if (srcOffset < 0 || destOffset < 0 || srcOffset + rowBytes > src.length || destOffset + rowBytes > dest.length) {
        throw new OceanCacheError("tile_identity_invalid", "WMTS tile copy exceeds buffer");
      }
      dest.set(src.subarray(srcOffset, srcOffset + rowBytes), destOffset);
    }
  }
  const west = REGION_BBOX[0];
  const south = REGION_BBOX[1];
  const east = REGION_BBOX[2];
  const north = REGION_BBOX[3];
  const outWidth = EXPECTED_PNG_DIMENSIONS[0];
  const outHeight = EXPECTED_PNG_DIMENSIONS[1];
  const out = new PNG({ width: outWidth, height: outHeight });
  for (let row = 0; row < outHeight; row++) {
    const lat = north - ((row + 0.5) / outHeight) * (north - south);
    const srcY = (CMEMS_MOSAIC_ORIGIN.lat - lat) / CMEMS_MOSAIC_SPAN_DEG * mosaicHeight;
    for (let col = 0; col < outWidth; col++) {
      const lon = west + ((col + 0.5) / outWidth) * (east - west);
      const srcX = (lon - CMEMS_MOSAIC_ORIGIN.lon) / CMEMS_MOSAIC_SPAN_DEG * mosaicWidth;
      const [r, g, b, a] = sampleBilinear(mosaic.data, mosaicWidth, mosaicHeight, srcX, srcY);
      const index = (row * outWidth + col) * 4;
      out.data[index] = r;
      out.data[index + 1] = g;
      out.data[index + 2] = b;
      out.data[index + 3] = a;
    }
  }
  return new Uint8Array(PNG.sync.write(out));
}

export async function collectChlorophyll(
  spec: ProductSpec,
  fetcher: Fetcher,
  now: Date,
): Promise<ProductSnapshot> {
  const started = Date.now();
  const metadata = await fetcher(spec.metadataUrl, {
    maxBytes: MAX_METADATA_BYTES,
    timeoutMs: DOWNLOAD_TIMEOUT_MS,
  });
  if (metadata.status !== 200) {
    throw new OceanCacheError(`metadata_http_${metadata.status}`, "CMEMS capabilities request failed");
  }
  const parsed = parseCmemsCapabilities(metadata.body);
  ensureFresh(spec, parsed.scientificTime, now);
  const remainingMs = () => MAX_TOTAL_ACQUISITION_DURATION_MS - (Date.now() - started);
  if (remainingMs() <= 0) {
    throw new OceanCacheError("timeout", "chlorophyll acquisition exceeded duration limit");
  }
  const tiles: Array<{ col: number; row: number; body: Uint8Array }> = [];
  let totalTileBytes = 0;
  for (const tile of CMEMS_TILES) {
    const timeoutMs = Math.min(DOWNLOAD_TIMEOUT_MS, remainingMs());
    if (timeoutMs <= 0) {
      throw new OceanCacheError("timeout", "chlorophyll acquisition exceeded duration limit");
    }
    const url = cmemsTileUrl(parsed.scientificTime, tile.col, tile.row);
    const png = await fetcher(url, {
      maxBytes: MAX_SINGLE_RESPONSE_BYTES,
      timeoutMs,
    });
    if (png.status !== 200) {
      throw new OceanCacheError(`png_http_${png.status}`, "WMTS tile request failed");
    }
    const contentType = (png.headers["content-type"] ?? "").split(";", 1)[0].trim().toLowerCase();
    if (contentType !== "image/png") {
      throw new OceanCacheError("png_content_type_invalid", "WMTS response is not image/png");
    }
    totalTileBytes += png.body.byteLength;
    if (totalTileBytes > MAX_TOTAL_TILE_BYTES) {
      throw new OceanCacheError("response_too_large", "WMTS tiles exceed aggregate size limit");
    }
    await validatePng(png.body, [CMEMS_TILE_SIZE, CMEMS_TILE_SIZE]);
    tiles.push({ col: tile.col, row: tile.row, body: png.body });
  }
  const composed = await composeCmemsMosaic(tiles);
  await validatePng(composed);
  if (composed.byteLength > MAX_PNG_BYTES) {
    throw new OceanCacheError("response_too_large", "composed PNG exceeds size limit");
  }
  ensureFresh(spec, parsed.scientificTime, new Date());
  return {
    spec,
    body: composed,
    scientificTime: parsed.scientificTime,
    retrievedAt: now,
    sha256: await sha256Hex(composed),
    skipped: false,
  };
}

export async function currentsOpaqueRatio(body: Uint8Array): Promise<number> {
  const pngMod = await import("npm:pngjs@7.0.0");
  const { Buffer } = await import("node:buffer");
  const parsed = pngMod.PNG.sync.read(Buffer.from(body));
  if (parsed.width !== EXPECTED_PNG_DIMENSIONS[0] || parsed.height !== EXPECTED_PNG_DIMENSIONS[1]) {
    throw new OceanCacheError("png_dimensions_invalid", "currents PNG dimensions are unexpected");
  }
  let visiblePixels = 0;
  const totalPixels = parsed.width * parsed.height;
  for (let index = 3; index < parsed.data.length; index += 4) {
    if (parsed.data[index] > 0) visiblePixels += 1;
  }
  return visiblePixels / totalPixels;
}

export async function collectCurrents(
  spec: ProductSpec,
  fetcher: Fetcher,
  now: Date,
): Promise<ProductSnapshot> {
  const started = Date.now();
  const metadata = await fetcher(spec.metadataUrl, {
    maxBytes: MAX_METADATA_BYTES,
    timeoutMs: DOWNLOAD_TIMEOUT_MS,
  });
  if (metadata.status !== 200) {
    throw new OceanCacheError(`metadata_http_${metadata.status}`, "currents capabilities request failed");
  }
  const parsed = parseCurrentsCapabilities(metadata.body, now);
  ensureFresh(spec, parsed.scientificTime, now);
  const remainingMs = () => MAX_TOTAL_ACQUISITION_DURATION_MS - (Date.now() - started);
  if (remainingMs() <= 0) {
    throw new OceanCacheError("timeout", "currents acquisition exceeded duration limit");
  }
  const tiles: Array<{ col: number; row: number; body: Uint8Array }> = [];
  let totalTileBytes = 0;
  for (const tile of CMEMS_TILES) {
    const timeoutMs = Math.min(DOWNLOAD_TIMEOUT_MS, remainingMs());
    if (timeoutMs <= 0) {
      throw new OceanCacheError("timeout", "currents acquisition exceeded duration limit");
    }
    const url = currentsTileUrl(parsed.scientificTime, tile.col, tile.row);
    const png = await fetcher(url, {
      maxBytes: MAX_SINGLE_RESPONSE_BYTES,
      timeoutMs,
    });
    if (png.status !== 200) {
      throw new OceanCacheError(`png_http_${png.status}`, "currents WMTS tile request failed");
    }
    const contentType = (png.headers["content-type"] ?? "").split(";", 1)[0].trim().toLowerCase();
    if (contentType !== "image/png") {
      throw new OceanCacheError("png_content_type_invalid", "currents WMTS response is not image/png");
    }
    totalTileBytes += png.body.byteLength;
    if (totalTileBytes > MAX_TOTAL_TILE_BYTES) {
      throw new OceanCacheError("response_too_large", "currents WMTS tiles exceed aggregate size limit");
    }
    await validatePng(png.body, [CMEMS_TILE_SIZE, CMEMS_TILE_SIZE]);
    tiles.push({ col: tile.col, row: tile.row, body: png.body });
  }
  const composed = await composeCmemsMosaic(tiles);
  await validatePng(composed);
  if (composed.byteLength > MAX_PNG_BYTES) {
    throw new OceanCacheError("response_too_large", "composed currents PNG exceeds size limit");
  }
  const opaqueRatio = await currentsOpaqueRatio(composed);
  if (opaqueRatio < CURRENTS_MIN_OPAQUE_RATIO) {
    throw new OceanCacheError(
      "currents_opacity_below_threshold",
      "currents PNG opacity is below the required threshold",
    );
  }
  ensureFresh(spec, parsed.scientificTime, new Date());
  return {
    spec,
    body: composed,
    scientificTime: parsed.scientificTime,
    retrievedAt: now,
    sha256: await sha256Hex(composed),
    skipped: false,
  };
}

export async function collectProduct(
  spec: ProductSpec,
  fetcher: Fetcher,
  now: Date,
): Promise<ProductSnapshot> {
  if (spec.id === "chlorophyll") {
    return collectChlorophyll(spec, fetcher, now);
  }
  if (spec.id === "currents") {
    return collectCurrents(spec, fetcher, now);
  }
  const metadata = await fetcher(spec.metadataUrl, {
    maxBytes: MAX_METADATA_BYTES,
    timeoutMs: DOWNLOAD_TIMEOUT_MS,
  });
  if (metadata.status !== 200) {
    throw new OceanCacheError(`metadata_http_${metadata.status}`, "NOAA metadata request failed");
  }
  const scientificTime = parseScientificTime(spec, metadata.body);
  ensureFresh(spec, scientificTime, now);
  const png = await fetcher(spec.pngUrl, {
    maxBytes: MAX_PNG_BYTES,
    timeoutMs: DOWNLOAD_TIMEOUT_MS,
  });
  if (png.status !== 200) {
    throw new OceanCacheError(`png_http_${png.status}`, "NOAA PNG request failed");
  }
  const contentType = (png.headers["content-type"] ?? "").split(";", 1)[0].trim().toLowerCase();
  if (contentType !== "image/png") {
    throw new OceanCacheError("png_content_type_invalid", "NOAA response is not image/png");
  }
  await validatePng(png.body);
  return {
    spec,
    body: png.body,
    scientificTime,
    retrievedAt: now,
    sha256: await sha256Hex(png.body),
    skipped: false,
  };
}

export function shouldSkipOverwrite(existingIso: string | null, incoming: Date): boolean {
  if (!existingIso) return false;
  let existing: Date;
  try {
    existing = parseTime(existingIso);
  } catch {
    return false;
  }
  return existing.getTime() >= incoming.getTime();
}

export async function publishProduct(
  snapshot: ProductSnapshot,
  storage: StoragePort,
): Promise<ProductSnapshot> {
  if (!CANONICAL_OBJECT_PATHS.includes(snapshot.spec.objectPath)) {
    throw new OceanCacheError("storage_object_invalid", "unexpected ocean cache object");
  }
  const initial = await storage.getScientificTime(snapshot.spec.objectPath);
  if (shouldSkipOverwrite(initial, snapshot.scientificTime)) {
    return { ...snapshot, skipped: true };
  }
  const existing = await storage.getScientificTime(snapshot.spec.objectPath);
  if (shouldSkipOverwrite(existing, snapshot.scientificTime)) {
    return { ...snapshot, skipped: true };
  }
  await storage.publish(
    snapshot.spec.objectPath,
    snapshot.body,
    snapshotMetadata(snapshot),
  );
  return snapshot;
}

export type JobResult = {
  published: ProductSnapshot[];
  skipped: ProductSnapshot[];
  failures: Array<{ id: string; code: string }>;
  products: ProductResult[];
};

export type ProductStatus = "PUBLISHED" | "SKIPPED_SAME_DATE" | "FAILED";

export type ProductResult = {
  product: string;
  status: ProductStatus;
  scientificTime: Date | null;
  code: string | null;
};

export type JobDependencies = {
  collect: typeof collectProduct;
  publish: typeof publishProduct;
};

export async function runOceanCacheJob(
  fetcher: Fetcher,
  storage: StoragePort,
  now = new Date(),
  dependencies: Partial<JobDependencies> = {},
): Promise<JobResult> {
  const published: ProductSnapshot[] = [];
  const skipped: ProductSnapshot[] = [];
  const failures: Array<{ id: string; code: string }> = [];
  const products: ProductResult[] = [];
  const collect = dependencies.collect ?? collectProduct;
  const publish = dependencies.publish ?? publishProduct;
  for (const spec of PRODUCTS) {
    let scientificTime: Date | null = null;
    try {
      const snapshot = await collect(spec, fetcher, now);
      scientificTime = snapshot.scientificTime;
      const outcome = await publish(snapshot, storage);
      if (outcome.skipped) {
        skipped.push(outcome);
        products.push({
          product: spec.id,
          status: "SKIPPED_SAME_DATE",
          scientificTime: outcome.scientificTime,
          code: null,
        });
      } else {
        published.push(outcome);
        products.push({
          product: spec.id,
          status: "PUBLISHED",
          scientificTime: outcome.scientificTime,
          code: null,
        });
      }
    } catch (error) {
      const code = error instanceof OceanCacheError ? error.code : "unexpected_failure";
      failures.push({ id: spec.id, code });
      products.push({
        product: spec.id,
        status: "FAILED",
        scientificTime,
        code,
      });
    }
  }
  return { published, skipped, failures, products };
}

export function assertProjectUrl(url: string): string {
  const normalized = url.replace(/\/+$/, "");
  let parsed: URL;
  try {
    parsed = new URL(normalized);
  } catch {
    throw new OceanCacheError("storage_target_invalid", "unexpected Supabase project");
  }
  const host = parsed.hostname;
  const local = host === "127.0.0.1" || host === "localhost" || host === "kong" ||
    host.endsWith(".supabase.internal");
  if (host !== EXPECTED_SUPABASE_HOST && !local) {
    throw new OceanCacheError("storage_target_invalid", "unexpected Supabase project");
  }
  return normalized;
}

function concatChunks(chunks: Uint8Array[], total: number): Uint8Array {
  const buffer = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    buffer.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return buffer;
}

export function createHttpFetcher(): Fetcher {
  return async (url, options) => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), options.timeoutMs);
    try {
      const response = await fetch(url, {
        method: options.method ?? "GET",
        headers: options.headers,
        body: options.body ? Uint8Array.from(options.body) : undefined,
        signal: controller.signal,
      });
      const declared = Number(response.headers.get("content-length") ?? "");
      if (Number.isFinite(declared) && declared > options.maxBytes) {
        try {
          await response.body?.cancel();
        } catch {
          // Limit is enforced even if cancellation of the unused body fails.
        }
        throw new OceanCacheError("response_too_large", "response exceeds size limit");
      }
      const reader = response.body?.getReader();
      const chunks: Uint8Array[] = [];
      let total = 0;
      if (reader) {
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          if (!value) continue;
          total += value.byteLength;
          if (total > options.maxBytes) {
            try {
              await reader.cancel();
            } catch {
              // Stream cancelled after the byte limit was exceeded.
            }
            throw new OceanCacheError("response_too_large", "response exceeds size limit");
          }
          chunks.push(value);
        }
      }
      const buffer = concatChunks(chunks, total);
      const headers: Record<string, string> = {};
      response.headers.forEach((value, key) => {
        headers[key.toLowerCase()] = value;
      });
      return { status: response.status, headers, body: buffer };
    } catch (error) {
      if (error instanceof OceanCacheError) throw error;
      if ((error as Error).name === "AbortError") {
        throw new OceanCacheError("timeout", "request timed out");
      }
      throw new OceanCacheError("network_failure", "network request failed");
    } finally {
      clearTimeout(timer);
    }
  };
}

export function createSupabaseStoragePort(
  projectUrl: string,
  serviceKey: string,
  bucket: string,
  fetcher: Fetcher,
): StoragePort {
  if (bucket !== OCEAN_CACHE_BUCKET) {
    throw new OceanCacheError("storage_bucket_invalid", "unexpected ocean cache bucket");
  }
  if (!serviceKey.trim() || serviceKey.startsWith("sb_publishable_")) {
    throw new OceanCacheError("storage_config_missing", "Storage configuration is incomplete");
  }
  const base = assertProjectUrl(projectUrl);
  const authHeaders = {
    apikey: serviceKey,
    authorization: `Bearer ${serviceKey}`,
  };
  return {
    async getScientificTime(objectPath) {
      const response = await fetcher(
        `${base}/storage/v1/object/info/${encodeURIComponent(bucket)}/${objectPath}`,
        { maxBytes: 64 * 1024, timeoutMs: UPLOAD_TIMEOUT_MS, headers: authHeaders },
      );
      if (response.status === 404) return null;
      if (response.status !== 200) {
        try {
          const payload = JSON.parse(new TextDecoder().decode(response.body)) as {
            statusCode?: string | number;
            error?: string;
          };
          if (payload.error === "not_found" || String(payload.statusCode) === "404") {
            return null;
          }
        } catch {
          // Fall through to the generic lookup failure.
        }
        throw new OceanCacheError("storage_info_failed", "Storage metadata lookup failed");
      }
      try {
        const payload = JSON.parse(new TextDecoder().decode(response.body)) as {
          user_metadata?: { scientific_time?: string };
          metadata?: { scientific_time?: string };
        };
        return payload.user_metadata?.scientific_time ?? payload.metadata?.scientific_time ?? null;
      } catch {
        return null;
      }
    },
    async publish(objectPath, body, metadata) {
      const encodedMetadata = btoa(JSON.stringify(metadata));
      const response = await fetcher(
        `${base}/storage/v1/object/${encodeURIComponent(bucket)}/${objectPath}`,
        {
          maxBytes: 64 * 1024,
          timeoutMs: UPLOAD_TIMEOUT_MS,
          method: "POST",
          headers: {
            ...authHeaders,
            "content-type": "image/png",
            "cache-control": "3600",
            "x-upsert": "true",
            "x-metadata": encodedMetadata,
          },
          body,
        },
      );
      if (response.status !== 200 && response.status !== 201) {
        throw new OceanCacheError("storage_upload_failed", "Storage rejected the upload");
      }
    },
  };
}
