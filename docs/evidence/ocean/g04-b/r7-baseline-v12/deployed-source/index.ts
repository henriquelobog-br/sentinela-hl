import {
  CALCULATION_VERSION,
  PIPELINE_VERSION,
  combineCoralTempPartitions,
  coralTempCanonicalProvenance,
  coralTempPartitionPlan,
  freshness,
  mean,
  parseLatestObs,
  parseOniAscii,
  sha256Hex,
  type AcquisitionResult,
  type CoralTempPartitionBody,
  type CoralTempPartitionSummary,
  type FailureStage,
  type IndicatorRecord,
  type SeriesPoint,
} from "./science.ts";
import {
  authorizeInvocation,
  containedTaoIndicator,
  oniIndicator,
  parseModernSecretKeys,
  restHeaders,
  selectInternalSecretKey,
  TAO_CONTAINMENT_REASON,
} from "./containment.ts";
import {
  TAO_API_URL,
  TAO_OFFICIAL_CATALOG,
  computeI02,
  computeI05Days,
  i02Indicator,
  i02RevisionIdentity,
  i05Indicator,
  i05RevisionIdentity,
  i05SeriesPoint,
  lastConsolidatedI05Day,
  parseTaoApiJson,
  type TaoStationScience,
} from "./tao.ts";

const CORS: Record<string, string> = {
  "access-control-allow-origin": "*",
  "access-control-allow-methods": "GET, POST, OPTIONS",
  "access-control-allow-headers": "content-type, apikey, x-client-info",
};

const CORALTEMP_URL =
  "https://coastwatch.noaa.gov/erddap/griddap/noaacrwsstDaily.csv0?analysed_sst[(last)][(-89.975):40:(89.975)][(-179.975):40:(179.975)],sea_ice_fraction[(last)][(-89.975):40:(89.975)][(-179.975):40:(179.975)]";
// Official ERDDAP griddap endpoint for the same product; used for the partitioned
// official query and for resolving the one frozen scientific timestamp.
const CORALTEMP_ERDDAP = "https://coastwatch.noaa.gov/erddap/griddap/noaacrwsstDaily.csv0";
const CORALTEMP_PARTITION_COUNT = 6;
const CORALTEMP_RESOLVE_TIMEOUT_MS = 12_000;
const CORALTEMP_PARTITION_TIMEOUT_MS = 18_000;
// Hard I01 acquisition budget. The cron dispatch allows 120 s and the Edge wall
// clock is 150 s (free) / 400 s (paid); the legacy single request used 60 s.
const CORALTEMP_TOTAL_BUDGET_MS = 40_000;
// Official ERDDAP guidance advises splitting large requests and avoiding bursts
// of simultaneous requests. Two in-flight partitions is the conservative limit.
const CORALTEMP_PARTITION_CONCURRENCY = 2;
const TAO_STATION_TIMEOUT_MS = 12_000;
const TAO_TOTAL_BUDGET_MS = 35_000;
const TAO_STATION_CONCURRENCY = 2;
const TAO_MAX_BYTES_PER_STATION = 2_500_000;
const NDBC_LATEST_OBS = "https://www.ndbc.noaa.gov/data/latest_obs/latest_obs.txt";

// --- TAO acquisition observability (operational only; never part of scientific identity) ---
type TaoFetchTiming = {
  httpStatus: number | null;
  timeToHeadersMs: number | null;
  bodyReadMs: number | null;
  totalMs: number;
  bytesReceived: number;
};

type TaoStationTelemetry = {
  wmo: string;
  scheduled: boolean;
  started: boolean;
  completed: boolean;
  timing: TaoFetchTiming | null;
  bodySha256: string | null;
  identityValid: boolean;
  jsonValid: boolean;
  obsCount: number;
  acceptedCount: number;
  rejectedCount: number;
  failureCategory: string | null;
};

type TaoAcquisitionTelemetry = {
  catalog_station_count: number;
  eligible_station_count: number;
  scheduled_station_count: number;
  started_station_count: number;
  completed_station_count: number;
  successfully_acquired_station_count: number;
  failed_station_count: number;
  cancelled_station_count: number;
  not_scheduled_station_count: number;
  empty_meas_station_count: number;
  valid_recent_sst_station_count: number;
  stale_station_count: number;
  rejected_observation_station_count: number;
  total_response_bytes: number;
  total_elapsed_ms: number;
  configured_budget_ms: number;
  configured_concurrency: number;
  peak_in_flight: number;
  budget_exhausted: boolean;
  rate_limited: boolean;
  acquisition_complete: boolean;
  failure_category: string | null;
  stations: TaoStationTelemetry[];
};
const ONI_URL = "https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt";
const MONITORED_NDBC = new Set(["41013", "41043", "41121"]);

type SciErrorDetails = {
  stage?: string;
  httpStatus?: number | null;
  elapsedMs?: number | null;
  category?: string;
  scientificTime?: string | null;
  headersElapsedMs?: number | null;
  bodyElapsedMs?: number | null;
  partitionsExpected?: number;
  partitionsCompleted?: number;
};

class SciError extends Error {
  constructor(readonly code: string, message: string, readonly details: SciErrorDetails = {}) {
    super(message);
    this.name = "SciError";
  }
}

type SourceFailureMetadata = {
  failure_stage: "SOURCE_FAILURE" | "LOCAL_VALIDATION_FAILURE";
  failure_category: string;
  source_http_status: number | null;
  source_elapsed_ms: number | null;
  local_validation_reason: string | null;
};

function sourceFailureMetadata(error: unknown): SourceFailureMetadata {
  if (error instanceof SciError) {
    return {
      failure_stage: error.details.stage === "LOCAL_VALIDATION_FAILURE" ? "LOCAL_VALIDATION_FAILURE" : "SOURCE_FAILURE",
      failure_category: error.details.category ?? error.code,
      source_http_status: error.details.httpStatus ?? null,
      source_elapsed_ms: error.details.elapsedMs ?? null,
      local_validation_reason: error.code,
    };
  }
  return {
    failure_stage: "SOURCE_FAILURE",
    failure_category: "SOURCE_UNCLASSIFIED_FAILURE",
    source_http_status: null,
    source_elapsed_ms: null,
    local_validation_reason: "source_failure_unclassified",
  };
}

type CoralTempObservability = {
  acquisition_strategy: "partitioned";
  frozen_scientific_time: string | null;
  headers_elapsed_ms: number | null;
  body_elapsed_ms: number | null;
  total_elapsed_ms: number | null;
  partitions_expected: number;
  partitions_completed: number;
  canonical_body_sha256: string | null;
  canonical_body_bytes: number | null;
  partition_plan: IndicatorRecord["partition_plan"];
};

function coralTempObservability(error: unknown): CoralTempObservability {
  const details = error instanceof SciError ? error.details : {};
  return {
    acquisition_strategy: "partitioned",
    frozen_scientific_time: details.scientificTime ?? null,
    headers_elapsed_ms: details.headersElapsedMs ?? null,
    body_elapsed_ms: details.bodyElapsedMs ?? null,
    total_elapsed_ms: details.elapsedMs ?? null,
    partitions_expected: details.partitionsExpected ?? CORALTEMP_PARTITION_COUNT,
    partitions_completed: details.partitionsCompleted ?? 0,
    canonical_body_sha256: null,
    canonical_body_bytes: null,
    partition_plan: null,
  };
}

function abortDeadline(timeoutMs: number, parent?: AbortSignal): AbortSignal {
  const timeout = AbortSignal.timeout(Math.max(1, Math.floor(timeoutMs)));
  if (!parent) return timeout;
  const any = (AbortSignal as unknown as { any?: (signals: AbortSignal[]) => AbortSignal }).any;
  if (typeof any === "function") return any([timeout, parent]);
  const controller = new AbortController();
  const abort = () => {
    if (!controller.signal.aborted) controller.abort();
  };
  if (timeout.aborted || parent.aborted) {
    abort();
    return controller.signal;
  }
  timeout.addEventListener("abort", abort, { once: true });
  parent.addEventListener("abort", abort, { once: true });
  return controller.signal;
}

type EnvGetter = (name: string) => string | undefined;
type HandlerDependencies = {
  envGet?: EnvGetter;
  fetch?: typeof globalThis.fetch;
  acquire?: typeof acquire;
  persist?: (result: AcquisitionResult, source: string, startedAt: string) => Promise<PersistenceReport | void>;
  now?: () => number;
};

function runtimeEnvGet(name: string): string | undefined {
  return Deno.env.get(name);
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": status === 200 ? "public, max-age=60, stale-while-revalidate=300" : "no-store",
      "x-ocean-indicators-version": PIPELINE_VERSION,
      ...CORS,
    },
  });
}

function supabaseConfig(envGet: EnvGetter = runtimeEnvGet): { url: string; key: string } {
  const url = (envGet("SUPABASE_URL") ?? "").replace(/\/+$/, "");
  if (!url) throw new SciError("supabase_config_missing", "missing modern supabase config");
  try {
    const keys = parseModernSecretKeys(envGet("SUPABASE_SECRET_KEYS") ?? "");
    return { url, key: selectInternalSecretKey(keys) };
  } catch {
    throw new SciError("supabase_config_missing", "missing modern supabase config");
  }
}

async function fetchText(url: string, timeoutMs = 45_000): Promise<string> {
  const started = performance.now();
  let response: Response;
  try {
    response = await fetch(url, {
      headers: { accept: "text/plain,text/csv,text/html,*/*", "user-agent": "SentinelaHub-ocean-indicators/1.0" },
      redirect: "follow",
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (error) {
    const elapsedMs = Math.round(performance.now() - started);
    const message = error instanceof Error ? `${error.name} ${error.message}` : String(error);
    const category = /abort|timeout/i.test(message) ? "SOURCE_TIMEOUT" : "SOURCE_CONNECTION_FAILURE";
    throw new SciError("source_failure", category, { elapsedMs, category });
  }
  const elapsedMs = Math.round(performance.now() - started);
  if (!response.ok) {
    throw new SciError("source_http", `HTTP ${response.status}`, {
      httpStatus: response.status,
      elapsedMs,
      category: "SOURCE_HTTP_FAILURE",
    });
  }
  try {
    return await response.text();
  } catch {
    throw new SciError("source_body", "source body read failure", {
      httpStatus: response.status,
      elapsedMs: Math.round(performance.now() - started),
      category: "SOURCE_RESPONSE_BODY_FAILURE",
    });
  }
}

type TimedTextResponse = {
  text: string;
  httpStatus: number;
  contentType: string | null;
  headersElapsedMs: number;
  bodyElapsedMs: number;
  totalElapsedMs: number;
};

// Phase-aware fetch for I01 only. Separates time-to-headers from full body read so
// the failure stage is observable instead of collapsing into a single elapsed time.
// I03/I04 keep the untouched fetchText path.
async function fetchTimedText(
  url: string,
  timeoutMs: number,
  accept: string,
  parentSignal?: AbortSignal,
): Promise<TimedTextResponse> {
  const started = performance.now();
  const signal = abortDeadline(timeoutMs, parentSignal);
  let response: Response;
  try {
    response = await fetch(url, {
      headers: { accept, "user-agent": "SentinelaHub-ocean-indicators/1.0" },
      redirect: "follow",
      signal,
    });
  } catch (error) {
    const elapsedMs = Math.round(performance.now() - started);
    const message = error instanceof Error ? `${error.name} ${error.message}` : String(error);
    const category = /abort|timeout/i.test(message) ? "SOURCE_TIMEOUT" : "SOURCE_CONNECTION_FAILURE";
    throw new SciError("source_failure", category, { elapsedMs, category });
  }
  const headersElapsedMs = Math.round(performance.now() - started);
  if (!response.ok) {
    // Release the socket without reading a provider error page (sanitized output only).
    try {
      await response.body?.cancel();
    } catch {
      // ignore cancellation failures
    }
    // HTTP 429 is explicitly classified and never retried: the caller stops
    // scheduling further partitions to respect provider rate limits.
    throw new SciError("source_http", `HTTP ${response.status}`, {
      httpStatus: response.status,
      elapsedMs: headersElapsedMs,
      category: response.status === 429 ? "SOURCE_RATE_LIMITED" : "SOURCE_HTTP_FAILURE",
    });
  }
  const contentType = response.headers.get("content-type");
  let text: string;
  try {
    text = await response.text();
  } catch {
    throw new SciError("source_body", "source body read failure", {
      httpStatus: response.status,
      elapsedMs: Math.round(performance.now() - started),
      category: "SOURCE_RESPONSE_BODY_FAILURE",
    });
  }
  const totalElapsedMs = Math.round(performance.now() - started);
  return {
    text,
    httpStatus: response.status,
    contentType,
    headersElapsedMs,
    bodyElapsedMs: Math.max(0, totalElapsedMs - headersElapsedMs),
    totalElapsedMs,
  };
}

function coralTempPartitionUrl(
  spec: { latStart: number; latEnd: number },
  frozenTime: string,
): string {
  const lat = `(${spec.latStart}):40:(${spec.latEnd})`;
  const lon = "(-179.975):40:(179.975)";
  return `${CORALTEMP_ERDDAP}?analysed_sst[(${frozenTime})][${lat}][${lon}],sea_ice_fraction[(${frozenTime})][${lat}][${lon}]`;
}

type CoralTempAcquisition = {
  frozenTime: string;
  canonicalBody: string;
  sha256: string;
  mean: number | null;
  validCells: number;
  totalCells: number;
  coverage: number;
  partitions: CoralTempPartitionSummary[];
  headersElapsedMs: number;
  bodyElapsedMs: number;
  totalElapsedMs: number;
  partitionsExpected: number;
  partitionsCompleted: number;
};

type TimedPartitionBody = CoralTempPartitionBody & {
  headersElapsedMs: number;
  bodyElapsedMs: number;
};

function maxElapsed(values: number[]): number | null {
  if (!values.length) return null;
  return values.reduce((max, value) => (value > max ? value : max), 0);
}

async function acquireCoralTempPartitioned(): Promise<CoralTempAcquisition> {
  const started = performance.now();
  const remaining = () => CORALTEMP_TOTAL_BUDGET_MS - (performance.now() - started);
  const plan = coralTempPartitionPlan(CORALTEMP_PARTITION_COUNT);
  const budgetAbort = new AbortController();
  const budgetTimer = setTimeout(() => budgetAbort.abort(), CORALTEMP_TOTAL_BUDGET_MS);

  // D03: resolve and freeze the official timestamp once, before any partition.
  // No partition ever uses `(last)` independently.
  const resolveBudget = Math.min(CORALTEMP_RESOLVE_TIMEOUT_MS, Math.max(1, Math.floor(remaining())));
  let resolved: TimedTextResponse;
  try {
    resolved = await fetchTimedText(
      `${CORALTEMP_ERDDAP}?time%5B(last)%5D`,
      resolveBudget,
      "text/plain,text/csv,*/*",
      budgetAbort.signal,
    );
  } catch (error) {
    clearTimeout(budgetTimer);
    throw error;
  }
  try {
    const frozenTime = resolved.text.trim();
    if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/.test(frozenTime)) {
      throw new SciError("source_time_resolution", "official scientific time is unavailable", {
        category: "SOURCE_TIME_RESOLUTION_FAILURE",
        elapsedMs: Math.round(performance.now() - started),
        headersElapsedMs: resolved.headersElapsedMs,
        bodyElapsedMs: resolved.bodyElapsedMs,
        partitionsExpected: plan.length,
        partitionsCompleted: 0,
      });
    }

    const bodies: TimedPartitionBody[] = [];
    const failures: { index: number; error: SciError }[] = [];
    let nextIndex = 0;
    let stopped = false;

    const worker = async () => {
      while (!stopped && !budgetAbort.signal.aborted) {
        const index = nextIndex;
        if (index >= plan.length) return;
        nextIndex += 1;
        const spec = plan[index];
        const budget = Math.floor(remaining());
        if (budget <= 0 || budgetAbort.signal.aborted) {
          failures.push({
            index,
            error: new SciError("source_failure", "CoralTemp acquisition budget exhausted", {
              category: "SOURCE_TIMEOUT",
              elapsedMs: Math.round(performance.now() - started),
              scientificTime: frozenTime,
              partitionsExpected: plan.length,
              partitionsCompleted: bodies.length,
              headersElapsedMs: maxElapsed(bodies.map((body) => body.headersElapsedMs)),
              bodyElapsedMs: maxElapsed(bodies.map((body) => body.bodyElapsedMs)),
            }),
          });
          stopped = true;
          if (!budgetAbort.signal.aborted) budgetAbort.abort();
          return;
        }
        try {
          const response = await fetchTimedText(
            coralTempPartitionUrl(spec, frozenTime),
            Math.min(CORALTEMP_PARTITION_TIMEOUT_MS, budget),
            "text/csv,text/plain,*/*",
            budgetAbort.signal,
          );
          const sha256 = await sha256Hex(response.text);
          bodies.push({
            index,
            latStart: spec.latStart,
            latEnd: spec.latEnd,
            body: response.text,
            sha256,
            headersElapsedMs: response.headersElapsedMs,
            bodyElapsedMs: response.bodyElapsedMs,
          });
        } catch (error) {
          const failure = error instanceof SciError
            ? error
            : new SciError("source_failure", "CoralTemp partition acquisition failed", {
              category: "SOURCE_CONNECTION_FAILURE",
            });
          failures.push({ index, error: failure });
          // Stop scheduling new partitions after a failure. HTTP 429 does not abort
          // in-flight requests; a total-budget abort does, via budgetAbort.
          stopped = true;
          if (failure.details.category === "SOURCE_TIMEOUT" && !budgetAbort.signal.aborted) {
            budgetAbort.abort();
          }
          return;
        }
      }
    };

    await Promise.all(
      Array.from({ length: Math.min(CORALTEMP_PARTITION_CONCURRENCY, plan.length) }, () => worker()),
    );

    if (failures.length > 0) {
      // Deterministic representative: the lowest partition index, independent of
      // completion order. It preserves the first logical failure without mixing.
      failures.sort((left, right) => left.index - right.index);
      const representative = failures[0].error;
      throw new SciError(representative.code, representative.message, {
        ...representative.details,
        category: representative.details.category ?? representative.code,
        scientificTime: frozenTime,
        partitionsExpected: plan.length,
        partitionsCompleted: bodies.length,
        headersElapsedMs: maxElapsed(bodies.map((body) => body.headersElapsedMs)),
        bodyElapsedMs: maxElapsed(bodies.map((body) => body.bodyElapsedMs)),
        elapsedMs: Math.round(performance.now() - started),
      });
    }

    const combination = combineCoralTempPartitions(
      bodies.map(({ index, latStart, latEnd, body, sha256 }) => ({ index, latStart, latEnd, body, sha256 })),
      frozenTime,
    );
    if (!combination.ok) {
      throw new SciError("source_validation", combination.failureDetail ?? "CoralTemp partition validation failed", {
        stage: "LOCAL_VALIDATION_FAILURE",
        category: combination.failureCategory ?? "I01_PARTITION_VALIDATION_FAILURE",
        elapsedMs: Math.round(performance.now() - started),
        scientificTime: frozenTime,
        partitionsExpected: plan.length,
        partitionsCompleted: bodies.length,
        headersElapsedMs: maxElapsed(bodies.map((body) => body.headersElapsedMs)),
        bodyElapsedMs: maxElapsed(bodies.map((body) => body.bodyElapsedMs)),
      });
    }

    // Identity is preserved: the reconstructed body is the canonical full-grid body,
    // so the legacy single-body SHA256 (and revision_identity) is reproduced exactly.
    const sha256 = await sha256Hex(combination.canonicalBody.slice(0, 1_000_000));

    return {
      frozenTime,
      canonicalBody: combination.canonicalBody,
      sha256,
      mean: combination.mean,
      validCells: combination.validCells,
      totalCells: combination.totalCells,
      coverage: combination.coverage,
      partitions: combination.partitions,
      headersElapsedMs: maxElapsed(bodies.map((body) => body.headersElapsedMs)) ?? 0,
      bodyElapsedMs: maxElapsed(bodies.map((body) => body.bodyElapsedMs)) ?? 0,
      totalElapsedMs: Math.round(performance.now() - started),
      partitionsExpected: plan.length,
      partitionsCompleted: bodies.length,
    };
  } finally {
    clearTimeout(budgetTimer);
  }
}

type TaoFetchResult = {
  text: string;
  httpStatus: number;
  timeToHeadersMs: number;
  bodyReadMs: number;
  totalMs: number;
  bytesReceived: number;
};

async function fetchTaoStationText(wmo: string, timeoutMs: number, parent: AbortSignal): Promise<TaoFetchResult> {
  const url = `${TAO_API_URL}?station=${encodeURIComponent(wmo)}`;
  const started = performance.now();
  const signal = abortDeadline(timeoutMs, parent);
  const response = await fetch(url, {
    headers: { accept: "application/json", "user-agent": "SentinelaHub-ocean-indicators/1.0" },
    redirect: "follow",
    signal,
  });
  const headersTime = performance.now();
  const timeToHeadersMs = Math.round(headersTime - started);
  if (!response.ok) {
    try { await response.body?.cancel(); } catch { /* ignore */ }
    throw new SciError("source_http", `HTTP ${response.status}`, {
      httpStatus: response.status,
      elapsedMs: Math.round(performance.now() - started),
      category: response.status === 429 ? "SOURCE_RATE_LIMITED" : "SOURCE_HTTP_FAILURE",
    });
  }
  const contentType = (response.headers.get("content-type") ?? "").toLowerCase();
  if (contentType && !contentType.includes("json") && !contentType.includes("text/plain") && !contentType.includes("octet-stream")) {
    try { await response.body?.cancel(); } catch { /* ignore */ }
    throw new SciError("source_body", "TAO content-type rejected", { category: "SOURCE_CONTENT_TYPE_REJECTED", httpStatus: response.status });
  }
  const length = Number(response.headers.get("content-length") ?? "0");
  if (Number.isFinite(length) && length > TAO_MAX_BYTES_PER_STATION) {
    try { await response.body?.cancel(); } catch { /* ignore */ }
    throw new SciError("source_body", "TAO response exceeds byte limit", { category: "SOURCE_RESPONSE_TOO_LARGE" });
  }
  const text = await response.text();
  const bodyTime = performance.now();
  const bodyReadMs = Math.round(bodyTime - headersTime);
  const totalMs = Math.round(bodyTime - started);
  const bytesReceived = new TextEncoder().encode(text).length;
  if (text.length > TAO_MAX_BYTES_PER_STATION) {
    throw new SciError("source_body", "TAO response exceeds byte limit", { category: "SOURCE_RESPONSE_TOO_LARGE" });
  }
  return {
    text,
    httpStatus: response.status,
    timeToHeadersMs,
    bodyReadMs,
    totalMs,
    bytesReceived,
  };
}

type TaoSnapshotResult = {
  stations: TaoStationScience[];
  telemetry: TaoAcquisitionTelemetry;
};

async function acquireTaoSnapshot(asOfMs: number): Promise<TaoSnapshotResult> {
  const started = performance.now();
  const budgetAbort = new AbortController();
  const timer = setTimeout(() => {
    budgetExhausted = true;
    budgetAbort.abort();
  }, TAO_TOTAL_BUDGET_MS);
  const results: TaoStationScience[] = [];
  const perStation = new Map<string, TaoStationTelemetry>();
  let next = 0;
  let stopped = false;
  let rateLimited = false;
  let budgetExhausted = false;
  let inFlight = 0;
  let peakInFlight = 0;
  let totalBytes = 0;
  const catalogWmos = TAO_OFFICIAL_CATALOG.map((st) => st.wmo);
  const scheduledWmos = new Set<string>();
  const startedWmos = new Set<string>();
  const completedWmos = new Set<string>();
  const worker = async () => {
    while (!stopped && !budgetAbort.signal.aborted) {
      const i = next;
      if (i >= TAO_OFFICIAL_CATALOG.length) return;
      next += 1;
      const wmo = TAO_OFFICIAL_CATALOG[i].wmo;
      scheduledWmos.add(wmo);
      const remaining = TAO_TOTAL_BUDGET_MS - (performance.now() - started);
      if (remaining <= 0) {
        budgetExhausted = true;
        stopped = true;
        perStation.set(wmo, {
          wmo,
          scheduled: true,
          started: false,
          completed: false,
          timing: null,
          bodySha256: null,
          identityValid: false,
          jsonValid: false,
          obsCount: 0,
          acceptedCount: 0,
          rejectedCount: 0,
          failureCategory: "SOURCE_BUDGET_EXHAUSTED",
        });
        if (!budgetAbort.signal.aborted) budgetAbort.abort();
        return;
      }
      const entry: TaoStationTelemetry = {
        wmo,
        scheduled: true,
        started: true,
        completed: false,
        timing: null,
        bodySha256: null,
        identityValid: false,
        jsonValid: false,
        obsCount: 0,
        acceptedCount: 0,
        rejectedCount: 0,
        failureCategory: null,
      };
      perStation.set(wmo, entry);
      inFlight += 1;
      if (inFlight > peakInFlight) peakInFlight = inFlight;
      startedWmos.add(wmo);
      try {
        const result = await fetchTaoStationText(wmo, Math.min(TAO_STATION_TIMEOUT_MS, remaining), budgetAbort.signal);
        const parsed = parseTaoApiJson(result.text, wmo, asOfMs);
        // invalid_json and wmo_mismatch are acquisition failures, not successful acquisitions.
        if (parsed.kind === "invalid_json" || parsed.kind === "wmo_mismatch") {
          throw new SciError("source_validation", `TAO station ${wmo} rejected: ${parsed.kind}`, {
            category: "SOURCE_INVALID_JSON",
          });
        }
        parsed.bodySha256 = await sha256Hex(result.text);
        results.push(parsed);
        completedWmos.add(wmo);
        entry.completed = true;
        entry.timing = {
          httpStatus: result.httpStatus,
          timeToHeadersMs: result.timeToHeadersMs,
          bodyReadMs: result.bodyReadMs,
          totalMs: result.totalMs,
          bytesReceived: result.bytesReceived,
        };
        entry.bodySha256 = parsed.bodySha256;
        entry.jsonValid = true;
        entry.identityValid = parsed.kind !== "excluded";
        entry.obsCount = parsed.points.length;
        entry.acceptedCount = parsed.points.length;
        entry.rejectedCount = Object.values(parsed.rejectCounts).reduce((sum, v) => sum + v, 0);
        totalBytes += result.bytesReceived;
      } catch (error) {
        const failure = error instanceof SciError ? error : new SciError("source_failure", "TAO station fetch failed", { category: "SOURCE_CONNECTION_FAILURE" });
        results.push({
          wmo,
          kind: "acquisition_failed",
          measCount: 0,
          points: [],
          rejectCounts: { [failure.details.category ?? "SOURCE_FAILURE"]: 1 },
          bodySha256: null,
        });
        entry.timing = {
          httpStatus: failure.details.httpStatus ?? null,
          timeToHeadersMs: null,
          bodyReadMs: null,
          totalMs: failure.details.elapsedMs ?? Math.round(performance.now() - started),
          bytesReceived: 0,
        };
        entry.bodySha256 = null;
        entry.jsonValid = false;
        entry.identityValid = false;
        entry.failureCategory = failure.details.category ?? "SOURCE_FAILURE";
        totalBytes += 0;
        if (failure.details.category === "SOURCE_RATE_LIMITED") {
          rateLimited = true;
          stopped = true;
          if (!budgetAbort.signal.aborted) budgetAbort.abort();
          return;
        }
      } finally {
        inFlight -= 1;
      }
    }
  };
  try {
    await Promise.all(Array.from({ length: Math.min(TAO_STATION_CONCURRENCY, TAO_OFFICIAL_CATALOG.length) }, () => worker()));
    const seen = new Set(results.map((r) => r.wmo));
    for (const st of TAO_OFFICIAL_CATALOG) {
      if (!seen.has(st.wmo)) {
        results.push({ wmo: st.wmo, kind: "acquisition_failed", measCount: 0, points: [], rejectCounts: { not_scheduled: 1 }, bodySha256: null });
        if (!perStation.has(st.wmo)) {
          perStation.set(st.wmo, {
            wmo: st.wmo,
            scheduled: scheduledWmos.has(st.wmo),
            started: startedWmos.has(st.wmo),
            completed: false,
            timing: null,
            bodySha256: null,
            identityValid: false,
            jsonValid: false,
            obsCount: 0,
            acceptedCount: 0,
            rejectedCount: 0,
            failureCategory: "SOURCE_NOT_SCHEDULED",
          });
        }
      }
    }
    const counts = computeI02(results, asOfMs);
    const totalElapsedMs = Math.round(performance.now() - started);
    const telemetry: TaoAcquisitionTelemetry = {
      catalog_station_count: TAO_OFFICIAL_CATALOG.length,
      eligible_station_count: TAO_OFFICIAL_CATALOG.length,
      scheduled_station_count: scheduledWmos.size,
      started_station_count: startedWmos.size,
      completed_station_count: completedWmos.size,
      successfully_acquired_station_count: counts.successfully_acquired_station_count,
      failed_station_count: counts.failed_acquisition_station_count,
      cancelled_station_count: budgetExhausted || rateLimited ? 1 : 0,
      not_scheduled_station_count: TAO_OFFICIAL_CATALOG.length - scheduledWmos.size,
      empty_meas_station_count: results.filter((s) => s.kind === "ok_empty_meas").length,
      valid_recent_sst_station_count: counts.valid_recent_sst_station_count,
      stale_station_count: counts.stale_station_count,
      rejected_observation_station_count: counts.rejected_observation_station_count,
      total_response_bytes: totalBytes,
      total_elapsed_ms: totalElapsedMs,
      configured_budget_ms: TAO_TOTAL_BUDGET_MS,
      configured_concurrency: TAO_STATION_CONCURRENCY,
      peak_in_flight: peakInFlight,
      budget_exhausted: budgetExhausted,
      rate_limited: rateLimited,
      acquisition_complete: counts.acquisition_complete,
      failure_category: budgetExhausted ? "SOURCE_BUDGET_EXHAUSTED" : rateLimited ? "SOURCE_RATE_LIMITED" : null,
      stations: [...perStation.values()].sort((a, b) => a.wmo.localeCompare(b.wmo)),
    };
    return { stations: results, telemetry };
  } finally {
    clearTimeout(timer);
  }
}

async function acquire(now: number, mode: string = "cron"): Promise<AcquisitionResult> {
  const acquiredAt = new Date(now).toISOString();
  const indicators: IndicatorRecord[] = [];
  let rejected = 0;

  // --- Mode: i03-hourly only -------------------------------------------------
  if (mode === "i03-hourly") {
    const latestObsText = await fetchText(NDBC_LATEST_OBS, 30_000);
    const obs = parseLatestObs(latestObsText);
    const valid = obs.filter((row) => row.wvht !== null);
    const byStation = new Map<string, typeof valid[number]>();
    for (const row of valid) {
      const previous = byStation.get(row.stationId);
      if (!previous || Date.parse(row.observedAt) > Date.parse(previous.observedAt)) {
        byStation.set(row.stationId, row);
      }
    }
    const unique = [...byStation.values()];
    const values = unique.map((row) => row.wvht!);
    const avg = mean(values);
    const latest = unique.reduce((acc, row) => (Date.parse(row.observedAt) > Date.parse(acc) ? row.observedAt : acc), unique[0]?.observedAt ?? acquiredAt);
    const monitored = unique.filter((row) => MONITORED_NDBC.has(row.stationId));
    const has = avg !== null;
    const state = freshness(latest, 6, has, now);
    const hash = await sha256Hex(latestObsText);

    indicators.push({
      indicator_key: "I03",
      title: "Altura significativa das ondas",
      value: has ? Number(avg!.toFixed(2)) : null,
      display_value: has ? `${avg!.toFixed(1)} m` : "Indisponível",
      unit: "m",
      quality_status: state.status,
      quality_reason: state.reason,
      scientific_time: latest,
      acquired_at: acquiredAt,
      source_provider: "NOAA NDBC",
      source_dataset: "latest_obs",
      source_variable: "WVHT",
      source_url: NDBC_LATEST_OBS,
      source_version: "realtime latest_obs",
      source_sha256: hash,
      spatial_scope: "Média da rede NDBC com WVHT válida na observação mais recente — não é altura significativa global.",
      methodology:
        "Uma observação WVHT por estação; exclusão de MM e valores fora de 0,05–20 m. Distinto de previsão. Estações monitoradas 41013/41043/41121 reportadas na proveniência. Execução horária isolada — I03 only.",
      methodology_version: CALCULATION_VERSION,
      calculation_version: "i03_wvht_v1",
      coverage: valid.length > 0 ? unique.length / valid.length : 0,
      sample_count: unique.length,
      eligible_count: obs.length,
      revision_identity: `wvht:${latest}:${unique.length}:${hash.slice(0, 12)}`,
      provenance: {
        aggregation: "mean_of_latest_valid_wvht_per_station",
        monitored_stations: [...MONITORED_NDBC],
        monitored_with_wvht: monitored.map((row) => ({ id: row.stationId, wvht_m: row.wvht, time: row.observedAt })),
        classification: "observation",
        hourly_cron: true,
      },
    });

    // Preserve last known: mark other indicators as UNAVAILABLE so they don't overwrite
    indicators.push(unavailable("I01", "SST média oceânica CoralTemp", "°C", "NOAA Coral Reef Watch", "noaacrwsstDaily", CORALTEMP_URL, acquiredAt, "i03-hourly-mode:preserved"));
    indicators.push(containedTaoIndicator("I02", acquiredAt));
    indicators.push(unavailable("I04", "Oceanic Niño Index (ONI)", "°C", "NOAA CPC", "ONI", ONI_URL, acquiredAt, "i03-hourly-mode:preserved"));
    indicators.push(containedTaoIndicator("I05", acquiredAt));

    return {
      indicators,
      series: [],
      records_acquired: 1,
      records_rejected: 0,
    };
  }

  // --- Full acquisition mode (cron / manual) ---------------------------------
  // TAO acquisition is started concurrently with CoralTemp/I03/I04 so its 35 s budget
  // is not delayed by CoralTemp timestamp resolution. Each acquisition keeps its own
  // independent budget and failure isolation.
  const [coralResp, latestObsResp, oniResp, taoResp] = await Promise.allSettled([
    acquireCoralTempPartitioned(),
    fetchText(NDBC_LATEST_OBS, 30_000),
    fetchText(ONI_URL, 20_000),
    acquireTaoSnapshot(now),
  ]);

  const coral = coralResp;
  const latestObs = latestObsResp;
  const oniText = oniResp;
  const taoSnapshot = taoResp.status === "fulfilled" ? taoResp.value : { stations: [], telemetry: null };
  const taoStations = taoSnapshot.stations;
  const taoTelemetry = taoSnapshot.telemetry;

  if (coral.status === "fulfilled") {
    const acquisition = coral.value;
    const has = acquisition.mean !== null;
    const state = freshness(acquisition.frozenTime, 72, has, now);
    indicators.push({
      indicator_key: "I01",
      title: "SST média oceânica CoralTemp",
      value: has ? Number(acquisition.mean!.toFixed(2)) : null,
      display_value: has ? `${acquisition.mean!.toFixed(1)} °C` : "Indisponível",
      unit: "°C",
      quality_status: state.status,
      quality_reason: state.reason,
      scientific_time: acquisition.frozenTime,
      acquired_at: acquiredAt,
      source_provider: "NOAA/NESDIS/STAR Coral Reef Watch",
      source_dataset: "noaacrwsstDaily CoralTemp v3.1",
      source_variable: "analysed_sst",
      source_url: "https://coastwatch.noaa.gov/erddap/info/noaacrwsstDaily/index.json",
      source_version: "3.1",
      source_sha256: acquisition.sha256,
      spatial_scope:
        "Células oceânicas válidas de CoralTemp v3.1 (subamostra 2° da grade nativa 0,05°). Não é média de todos os oceanos se a cobertura for parcial.",
      methodology:
        "Média ponderada por área (peso = cos latitude) de analysed_sst; exclusão de NaN/fill, valores fora de −2 a 40 °C e gelo (sea_ice_fraction ≥ 0,15).",
      methodology_version: CALCULATION_VERSION,
      calculation_version: "i01_areawt_v1",
      coverage: acquisition.coverage,
      sample_count: acquisition.validCells,
      eligible_count: acquisition.totalCells,
      revision_identity: `${acquisition.frozenTime}:${acquisition.sha256.slice(0, 16)}`,
      provenance: coralTempCanonicalProvenance(acquisition.validCells, acquisition.totalCells),
      acquisition_strategy: "partitioned",
      headers_elapsed_ms: acquisition.headersElapsedMs,
      body_elapsed_ms: acquisition.bodyElapsedMs,
      total_elapsed_ms: acquisition.totalElapsedMs,
      partitions_expected: acquisition.partitionsExpected,
      partitions_completed: acquisition.partitionsCompleted,
      frozen_scientific_time: acquisition.frozenTime,
      canonical_body_sha256: acquisition.sha256,
      canonical_body_bytes: acquisition.canonicalBody.length,
      partition_plan: acquisition.partitions.map((part) => ({
        index: part.index,
        lat_start: part.latStart,
        lat_end: part.latEnd,
        rows: part.rows,
        valid_cells: part.validCells,
        bytes: part.bytes,
        sha256: part.sha256,
      })),
      ...(has ? {} : {
        failure_stage: "LOCAL_VALIDATION_FAILURE" as const,
        failure_category: "I01_SCIENTIFIC_VALIDATION_FAILURE",
        source_http_status: 200,
        source_elapsed_ms: acquisition.totalElapsedMs,
        local_validation_reason: "no_valid_weighted_mean",
      }),
    });
  } else {
    rejected += 1;
    const metadata = sourceFailureMetadata(coral.reason);
    indicators.push(unavailable("I01", "SST média oceânica CoralTemp", "°C", "NOAA Coral Reef Watch", "noaacrwsstDaily", CORALTEMP_URL, acquiredAt, metadata.failure_category, metadata, coralTempObservability(coral.reason)));
  }

  const obs = latestObs.status === "fulfilled" ? parseLatestObs(latestObs.value) : [];

  const i02counts = computeI02(taoStations, now);
  const asOfIso = new Date(now).toISOString();
  const i02Contributors = taoStations
    .filter((s) => s.kind === "ok_with_meas" && s.points.some((p) => p.timeMs > now - 24 * 3600 * 1000 && p.timeMs <= now))
    .map((s) => s.wmo)
    .sort();
  const i02rev = await i02RevisionIdentity(asOfIso, i02Contributors);
  const i02 = i02Indicator(i02counts, asOfIso, acquiredAt, i02rev, i02Contributors);
  // Operational acquisition telemetry is attached to provenance but is not part of
  // the scientific identity (revision_identity). It is surfaced in the execution
  // report and runs detail without requiring a schema migration.
  if (taoTelemetry) {
    (i02.provenance as Record<string, unknown>).acquisition_telemetry = taoTelemetry;
  }
  indicators.push(i02);
  if (i02.quality_status === "UNAVAILABLE") rejected += 1;

  if (latestObs.status === "fulfilled") {
    const hash = await sha256Hex(latestObs.value);
    const valid = obs.filter((row) => row.wvht !== null);
    const byStation = new Map<string, typeof valid[number]>();
    for (const row of valid) {
      const previous = byStation.get(row.stationId);
      if (!previous || Date.parse(row.observedAt) > Date.parse(previous.observedAt)) {
        byStation.set(row.stationId, row);
      }
    }
    const unique = [...byStation.values()];
    const values = unique.map((row) => row.wvht!);
    const avg = mean(values);
    const latest = unique.reduce((acc, row) => (Date.parse(row.observedAt) > Date.parse(acc) ? row.observedAt : acc), unique[0]?.observedAt ?? acquiredAt);
    const monitored = unique.filter((row) => MONITORED_NDBC.has(row.stationId));
    const has = avg !== null;
    const state = freshness(latest, 6, has, now);
    indicators.push({
      indicator_key: "I03",
      title: "Altura significativa das ondas",
      value: has ? Number(avg!.toFixed(2)) : null,
      display_value: has ? `${avg!.toFixed(1)} m` : "Indisponível",
      unit: "m",
      quality_status: state.status,
      quality_reason: state.reason,
      scientific_time: latest,
      acquired_at: acquiredAt,
      source_provider: "NOAA NDBC",
      source_dataset: "latest_obs",
      source_variable: "WVHT",
      source_url: NDBC_LATEST_OBS,
      source_version: "realtime latest_obs",
      source_sha256: hash,
      spatial_scope: "Média da rede NDBC com WVHT válida na observação mais recente — não é altura significativa global.",
      methodology:
        "Uma observação WVHT por estação; exclusão de MM e valores fora de 0,05–20 m. Distinto de previsão. Estações monitoradas 41013/41043/41121 reportadas na proveniência.",
      methodology_version: CALCULATION_VERSION,
      calculation_version: "i03_wvht_v1",
      coverage: obs.length > 0 ? unique.length / obs.length : 0,
      sample_count: unique.length,
      eligible_count: obs.length,
      revision_identity: `wvht:${latest}:${unique.length}:${hash.slice(0, 12)}`,
      provenance: {
        aggregation: "mean_of_latest_valid_wvht_per_station",
        monitored_stations: [...MONITORED_NDBC],
        monitored_with_wvht: monitored.map((row) => ({ id: row.stationId, wvht_m: row.wvht, time: row.observedAt })),
        classification: "observation",
      },
    });
  } else {
    rejected += 1;
    const metadata = sourceFailureMetadata(latestObs.reason);
    indicators.push(unavailable("I03", "Altura significativa das ondas", "m", "NOAA NDBC", "latest_obs", NDBC_LATEST_OBS, acquiredAt, metadata.failure_category, metadata));
  }

  // I04: exclusively the officially identified ONI product.
  if (oniText.status === "fulfilled") {
    const parsedOn = parseOniAscii(oniText.value);
    const hashOn = await sha256Hex(oniText.value);
    if (parsedOn) {
      indicators.push(oniIndicator(parsedOn, acquiredAt, hashOn, now));
    } else {
      rejected += 1;
      indicators.push(unavailable(
        "I04",
        "Oceanic Niño Index (ONI)",
        "°C",
        "NOAA CPC",
        "ONI",
        ONI_URL,
        acquiredAt,
        "I04_PARSE_FAILURE",
        {
          failure_stage: "LOCAL_VALIDATION_FAILURE",
          failure_category: "I04_PARSE_FAILURE",
          source_http_status: null,
          source_elapsed_ms: null,
          local_validation_reason: "oni_ascii_parse_failure",
        },
      ));
    }
  } else {
    rejected += 1;
    const metadata = sourceFailureMetadata(oniText.reason);
    indicators.push(unavailable("I04", "Oceanic Niño Index (ONI)", "°C", "NOAA CPC", "ONI", ONI_URL, acquiredAt, metadata.failure_category, metadata));
  }

  const i05days = computeI05Days(taoStations, now);
  const consolidated = lastConsolidatedI05Day(i05days);
  const series: SeriesPoint[] = [];
  for (const day of i05days) {
    const point = i05SeriesPoint(day, acquiredAt);
    if (point) series.push(point);
  }
  if (!i02counts.acquisition_complete) {
    rejected += 1;
    indicators.push(unavailable("I05", "SST média observada — Rede TAO", "°C", "NOAA NDBC TAO", "NDBC TAO JSON API", `${TAO_API_URL}?station={wmo}`, acquiredAt, "SOURCE_ACQUISITION_INCOMPLETE"));
  } else if (consolidated && consolidated.meanC !== null) {
    const i05rev = await i05RevisionIdentity(consolidated);
    indicators.push(i05Indicator(consolidated, acquiredAt, i05rev, TAO_OFFICIAL_CATALOG.length));
  } else {
    rejected += 1;
    indicators.push(unavailable("I05", "SST média observada — Rede TAO", "°C", "NOAA NDBC TAO", "NDBC TAO JSON API", `${TAO_API_URL}?station={wmo}`, acquiredAt, "no_consolidated_utc_day"));
  }

  return {
    indicators,
    series,
    records_acquired: indicators.filter((item) => item.quality_status !== "UNAVAILABLE").length,
    records_rejected: rejected,
  };
}

function unavailable(
  key: IndicatorRecord["indicator_key"],
  title: string,
  unit: string,
  provider: string,
  dataset: string,
  url: string,
  acquiredAt: string,
  reason: string,
  metadata?: SourceFailureMetadata,
  observability?: CoralTempObservability,
): IndicatorRecord {
  return {
    indicator_key: key,
    title,
    value: null,
    display_value: "Indisponível",
    unit,
    quality_status: "UNAVAILABLE",
    quality_reason: reason.slice(0, 180),
    scientific_time: null,
    acquired_at: acquiredAt,
    source_provider: provider,
    source_dataset: dataset,
    source_variable: null,
    source_url: url,
    source_version: null,
    source_sha256: null,
    spatial_scope: "não aplicável nesta execução",
    methodology: "Aquisição não produziu valor válido; o último registro válido é preservado se existir.",
    methodology_version: CALCULATION_VERSION,
    calculation_version: `${key.toLowerCase()}_v1`,
    coverage: null,
    sample_count: 0,
    eligible_count: null,
    revision_identity: `${key}:unavailable:${acquiredAt}`,
    provenance: { failure: (metadata?.failure_category ?? reason).slice(0, 300) },
    ...(metadata ?? {}),
    ...(observability
      ? {
        acquisition_strategy: observability.acquisition_strategy,
        frozen_scientific_time: observability.frozen_scientific_time,
        headers_elapsed_ms: observability.headers_elapsed_ms,
        body_elapsed_ms: observability.body_elapsed_ms,
        total_elapsed_ms: observability.total_elapsed_ms,
        partitions_expected: observability.partitions_expected,
        partitions_completed: observability.partitions_completed,
        canonical_body_sha256: observability.canonical_body_sha256,
        canonical_body_bytes: observability.canonical_body_bytes,
        partition_plan: observability.partition_plan,
      }
      : {}),
  };
}

type PersistenceKeyResult = {
  key: string;
  incoming_status: IndicatorRecord["quality_status"];
  source_acquisition_success: boolean;
  scientific_validation_success: boolean;
  scientific_persistence_success: boolean;
  outcome: string;
  attempt_persistence_success: boolean | null;
  failure_stage: FailureStage | null;
  failure_category: string | null;
  source_http_status: number | null;
  source_elapsed_ms: number | null;
  local_validation_reason: string | null;
  rpc_result: string | null;
  rpc_result_reason: string | null;
  acquisition_strategy?: "partitioned" | "single";
  headers_elapsed_ms?: number | null;
  body_elapsed_ms?: number | null;
  total_elapsed_ms?: number | null;
  partitions_expected?: number | null;
  partitions_completed?: number | null;
  scientific_time?: string | null;
  frozen_scientific_time?: string | null;
  canonical_body_sha256?: string | null;
  canonical_body_bytes?: number | null;
  partition_plan?: IndicatorRecord["partition_plan"];
  revision_identity?: string | null;
};

function indicatorObservability(indicator: IndicatorRecord): Pick<
  PersistenceKeyResult,
  | "failure_stage"
  | "failure_category"
  | "source_http_status"
  | "source_elapsed_ms"
  | "local_validation_reason"
  | "rpc_result"
  | "rpc_result_reason"
  | "acquisition_strategy"
  | "headers_elapsed_ms"
  | "body_elapsed_ms"
  | "total_elapsed_ms"
  | "partitions_expected"
  | "partitions_completed"
  | "scientific_time"
  | "frozen_scientific_time"
  | "canonical_body_sha256"
  | "canonical_body_bytes"
  | "partition_plan"
  | "revision_identity"
> {
  return {
    failure_stage: indicator.failure_stage ?? null,
    failure_category: indicator.failure_category ?? null,
    source_http_status: indicator.source_http_status ?? null,
    source_elapsed_ms: indicator.source_elapsed_ms ?? null,
    local_validation_reason: indicator.local_validation_reason ?? null,
    rpc_result: indicator.rpc_result ?? null,
    rpc_result_reason: indicator.rpc_result_reason ?? null,
    acquisition_strategy: indicator.acquisition_strategy,
    headers_elapsed_ms: indicator.headers_elapsed_ms ?? null,
    body_elapsed_ms: indicator.body_elapsed_ms ?? null,
    total_elapsed_ms: indicator.total_elapsed_ms ?? null,
    partitions_expected: indicator.partitions_expected ?? null,
    partitions_completed: indicator.partitions_completed ?? null,
    scientific_time: indicator.scientific_time ?? null,
    frozen_scientific_time: indicator.frozen_scientific_time ?? indicator.scientific_time ?? null,
    canonical_body_sha256: indicator.canonical_body_sha256 ?? null,
    canonical_body_bytes: indicator.canonical_body_bytes ?? null,
    partition_plan: indicator.partition_plan ?? null,
    revision_identity: indicator.revision_identity ?? null,
  };
}

function persistenceFailure(error: unknown): { failure_stage: FailureStage; failure_category: string } {
  if (error instanceof SciError && error.code === "rpc_response_contract") {
    return { failure_stage: "RPC_RESPONSE_CONTRACT_FAILURE", failure_category: error.details.category ?? "RPC_RESPONSE_CONTRACT_FAILURE" };
  }
  if (error instanceof SciError) {
    return { failure_stage: "PERSISTENCE_TRANSPORT_FAILURE", failure_category: error.details.category ?? error.code };
  }
  return { failure_stage: "PERSISTENCE_TRANSPORT_FAILURE", failure_category: "PERSISTENCE_UNCLASSIFIED_FAILURE" };
}

type PersistenceReport = {
  keys: PersistenceKeyResult[];
  promoted: number;
  skipped_identical: number;
  rejected: number;
  failed: number;
  source_unavailable: number;
  contained_untouched: number;
};

const AUTHORIZED_PERSISTENCE_KEYS = new Set(["I01", "I02", "I03", "I04", "I05"]);
const CONTAINED_KEYS = new Set(["I02", "I05"]);

async function persist(result: AcquisitionResult, source: string, startedAt: string): Promise<PersistenceReport> {
  const { url, key } = supabaseConfig();
  const headers = restHeaders(key);
  const report: PersistenceReport = { keys: [], promoted: 0, skipped_identical: 0, rejected: 0, failed: 0, source_unavailable: 0, contained_untouched: 0 };

  for (const indicator of result.indicators) {
    const incomingUnavailable = indicator.quality_status === "UNAVAILABLE";
    const sourceAcquisitionSuccess = !incomingUnavailable;
    const scientificValidationSuccess = !incomingUnavailable; // SQL revalidation remains authoritative; RPC rejection is reported separately.

    // Hourly I03 mode still emits contained TAO placeholders; those remain untouched.
    if (CONTAINED_KEYS.has(indicator.indicator_key) && indicator.quality_reason === TAO_CONTAINMENT_REASON) {
      report.contained_untouched += 1;
      report.keys.push({ key: indicator.indicator_key, incoming_status: indicator.quality_status, source_acquisition_success: sourceAcquisitionSuccess, scientific_validation_success: scientificValidationSuccess, scientific_persistence_success: true, outcome: "CONTAINED_UNTOUCHED", attempt_persistence_success: null, failure_stage: null, failure_category: null, source_http_status: null, source_elapsed_ms: null, local_validation_reason: null, rpc_result: null, rpc_result_reason: null });
      continue;
    }
    if (!AUTHORIZED_PERSISTENCE_KEYS.has(indicator.indicator_key)) {
      report.rejected += 1;
      report.keys.push({ key: indicator.indicator_key, incoming_status: indicator.quality_status, source_acquisition_success: sourceAcquisitionSuccess, scientific_validation_success: scientificValidationSuccess, scientific_persistence_success: false, outcome: "REJECTED_INDICATOR_SCOPE", attempt_persistence_success: null, failure_stage: "LOCAL_VALIDATION_FAILURE", failure_category: "REJECTED_INDICATOR_SCOPE", source_http_status: null, source_elapsed_ms: null, local_validation_reason: "indicator_key_not_allowed", rpc_result: null, rpc_result_reason: null });
      continue;
    }

    try {
      if (incomingUnavailable) {
        // Source failure: preserve last science + provenance + revision + scientific_time + acquired_at + last_success_at.
        // Record only real attempt + failure times. No source `UNAVAILABLE` payload is sent to scientific RPC.
        report.source_unavailable += 1;
        const response = await fetch(`${url}/rest/v1/ocean_scientific_indicators?indicator_key=eq.${indicator.indicator_key}`, {
          method: "PATCH",
          headers,
          body: JSON.stringify({ last_attempt_at: indicator.acquired_at, last_failure_at: indicator.acquired_at }),
        });
        if (!response.ok) throw new SciError("persistence_http", `source failure attempt persistence HTTP ${response.status}`, { httpStatus: response.status, category: `PERSISTENCE_HTTP_${response.status}` });
        report.keys.push({ key: indicator.indicator_key, incoming_status: indicator.quality_status, source_acquisition_success: false, scientific_validation_success: false, scientific_persistence_success: true, outcome: "SOURCE_UNAVAILABLE_LAST_VALID_PRESERVED", attempt_persistence_success: true, ...indicatorObservability(indicator) });
      } else {
        const localValidationReasons: string[] = [];
        if (indicator.value === null || !Number.isFinite(indicator.value)) localValidationReasons.push("value_not_finite");
        if (!indicator.scientific_time || !Number.isFinite(Date.parse(indicator.scientific_time))) localValidationReasons.push("scientific_time_invalid");
        if (!indicator.acquired_at || !Number.isFinite(Date.parse(indicator.acquired_at))) localValidationReasons.push("acquired_at_invalid");
        const rejectedLocally = localValidationReasons.length > 0;

        let outcome = "REJECTED_INVALID_PAYLOAD";
        let failureStage: FailureStage | null = rejectedLocally ? "LOCAL_VALIDATION_FAILURE" : null;
        let failureCategory: string | null = rejectedLocally ? "LOCAL_SCIENTIFIC_PAYLOAD_INVALID" : null;
        let scientificValidationSuccess = !rejectedLocally;
        let rpcResult: string | null = null;
        let rpcResultReason: string | null = null;

        if (!rejectedLocally) {
          const rpcBody = {
            p_indicator_key: indicator.indicator_key,
            p_title: indicator.title,
            p_value: indicator.value,
            p_display_value: indicator.display_value,
            p_unit: indicator.unit,
            p_quality_status: indicator.quality_status,
            p_quality_reason: indicator.quality_reason,
            p_scientific_time: indicator.scientific_time,
            p_acquired_at: indicator.acquired_at,
            p_source_provider: indicator.source_provider,
            p_source_dataset: indicator.source_dataset,
            p_source_variable: indicator.source_variable,
            p_source_url: indicator.source_url,
            p_source_version: indicator.source_version,
            p_source_sha256: indicator.source_sha256,
            p_spatial_scope: indicator.spatial_scope,
            p_methodology: indicator.methodology,
            p_methodology_version: indicator.methodology_version,
            p_calculation_version: indicator.calculation_version,
            p_coverage: indicator.coverage,
            p_sample_count: indicator.sample_count,
            p_eligible_count: indicator.eligible_count,
            p_revision_identity: indicator.revision_identity,
            p_provenance: indicator.provenance,
            // No invented official revision order. Absent proof, same-scientific-time revision is rejected.
            ...(indicator.indicator_key === "I05"
              ? {
                p_series_points: result.series
                  .filter((point) => point.quality_flag !== "PROVISIONAL_UTC_DAY")
                  .map((point) => ({
                    day_utc: point.day_utc,
                    temperature_celsius: point.temperature_celsius,
                    station_count: point.station_count,
                    observation_count: point.observation_count,
                    coverage_status: point.coverage_status,
                    depth_meters: point.depth_meters,
                    quality_flag: point.quality_flag,
                    source_url: point.source_url,
                    provenance: point.provenance,
                  })),
              }
              : {}),
          };
          const response = await fetch(`${url}/rest/v1/rpc/ocean_scientific_indicator_apply_if_newer`, { method: "POST", headers, body: JSON.stringify(rpcBody) });
          if (!response.ok) {
            throw new SciError("persistence_http", `scientific RPC HTTP ${response.status}`, {
              httpStatus: response.status,
              category: `RPC_HTTP_${response.status}`,
            });
          }
          let rpcJson: unknown;
          try {
            rpcJson = await response.json();
          } catch {
            throw new SciError("rpc_response_contract", "scientific RPC response is not JSON", { category: "RPC_RESPONSE_NOT_JSON" });
          }
          const first = Array.isArray(rpcJson) ? rpcJson[0] : rpcJson;
          const rpcObject = (first ?? {}) as Record<string, unknown>;
          rpcResult = typeof rpcObject.result === "string"
            ? rpcObject.result
            : typeof rpcObject.outcome === "string"
              ? rpcObject.outcome
              : null;
          rpcResultReason = typeof rpcObject.result_reason === "string"
            ? rpcObject.result_reason
            : typeof rpcObject.reason === "string"
              ? rpcObject.reason
              : null;

          if (!rpcResult) {
            // An unknown response shape is a contract failure, never an invalid scientific payload.
            outcome = "RPC_RESPONSE_CONTRACT_FAILURE";
            failureStage = "RPC_RESPONSE_CONTRACT_FAILURE";
            failureCategory = "RPC_RESULT_MISSING";
            scientificValidationSuccess = true;
          } else if (rpcResult.startsWith("REJECTED_")) {
            outcome = rpcResult;
            failureStage = "RPC_VALIDATION_REJECTION";
            failureCategory = rpcResult;
            scientificValidationSuccess = rpcResult !== "REJECTED_INVALID_PAYLOAD";
            if (rpcResult === "REJECTED_INVALID_PAYLOAD" && rpcResultReason) {
              failureCategory = `REJECTED_INVALID_PAYLOAD:${rpcResultReason}`;
            }
          } else if (
            rpcResult === "PROMOTED_NEW_SCIENTIFIC_TIME"
            || rpcResult === "PROMOTED_OFFICIAL_REVISION"
            || rpcResult === "SKIPPED_IDENTICAL_REVISION"
          ) {
            outcome = rpcResult;
            failureStage = null;
            failureCategory = null;
          } else {
            // Unknown non-rejection result: preserve it verbatim but do not claim scientific success.
            outcome = rpcResult;
            failureStage = "RPC_RESPONSE_CONTRACT_FAILURE";
            failureCategory = "UNKNOWN_RPC_RESULT";
            scientificValidationSuccess = true;
          }
        }

        const promoted = outcome === "PROMOTED_NEW_SCIENTIFIC_TIME" || outcome === "PROMOTED_OFFICIAL_REVISION";
        const skippedIdentical = outcome === "SKIPPED_IDENTICAL_REVISION";
        const rejected = outcome.startsWith("REJECTED_");
        if (promoted) report.promoted += 1;
        if (skippedIdentical) report.skipped_identical += 1;
        if (rejected) report.rejected += 1;
        // Unknown non-promotion + non-rejection responses are not called successful scientific persistence.
        const persistenceSuccess = promoted || skippedIdentical;
        if (!persistenceSuccess && !rejected) report.failed += 1;
        report.keys.push({
          key: indicator.indicator_key,
          incoming_status: indicator.quality_status,
          source_acquisition_success: true,
          scientific_validation_success: scientificValidationSuccess,
          scientific_persistence_success: persistenceSuccess,
          outcome,
          attempt_persistence_success: null,
          ...indicatorObservability(indicator),
          local_validation_reason: rejectedLocally ? localValidationReasons.join(";") : indicator.local_validation_reason ?? null,
          rpc_result: rpcResult,
          rpc_result_reason: rpcResultReason,
          failure_stage: failureStage,
          failure_category: failureCategory,
          scientific_time: indicator.scientific_time ?? null,
        });
      }
    } catch (error) {
      report.failed += 1;
      const failure = persistenceFailure(error);
      report.keys.push({
        key: indicator.indicator_key,
        incoming_status: indicator.quality_status,
        source_acquisition_success: sourceAcquisitionSuccess,
        scientific_validation_success: scientificValidationSuccess,
        scientific_persistence_success: false,
        outcome: "PERSISTENCE_FAILED",
        attempt_persistence_success: incomingUnavailable ? false : null,
        ...indicatorObservability(indicator),
        failure_stage: failure.failure_stage,
        failure_category: failure.failure_category,
        rpc_result: null,
        rpc_result_reason: null,
      });
      // Continue other independent indicators. No insecure PATCH/history fallback. No raw provider error output.
    }
  }

  const persistenceRejected = report.rejected + report.failed;
  const runResponse = await fetch(`${url}/rest/v1/ocean_scientific_indicator_runs`, {
    method: "POST",
    headers,
    body: JSON.stringify({
      source,
      status: result.records_rejected + persistenceRejected ? "PARTIAL" : "SUCCEEDED",
      started_at: startedAt,
      finished_at: new Date().toISOString(),
      records_acquired: result.records_acquired,
      records_rejected: result.records_rejected + persistenceRejected,
      versions_promoted: report.promoted,
      detail: {
        pipeline: PIPELINE_VERSION,
        persistence: report,
        keys: report.keys,
        source_rejected: result.records_rejected,
        persistence_rejected: persistenceRejected,
        scientific_persistence_success: report.promoted + report.skipped_identical,
      },
    }),
  });
  if (!runResponse.ok) throw new SciError("persistence_run_http", `run persistence HTTP ${runResponse.status}`);
  return report;
}

async function manifest(
  envGet: EnvGetter = runtimeEnvGet,
  fetchImpl: typeof globalThis.fetch = globalThis.fetch,
): Promise<unknown> {
  let url: string;
  let headers: Record<string, string>;
  try {
    const config = supabaseConfig(envGet);
    url = config.url;
    headers = restHeaders(config.key);
  } catch (error) {
    if (error instanceof SciError) {
      throw new SciError(error.code, error.message, { stage: "config", category: error.code });
    }
    throw new SciError("manifest_failure", "manifest config failure", { stage: "config", category: "MANIFEST_CONFIG_FAILURE" });
  }

  let ind: Response;
  let series: Response;
  try {
    [ind, series] = await Promise.all([
      fetchImpl(`${url}/rest/v1/ocean_scientific_indicators?select=*&order=indicator_key.asc`, { headers }),
      fetchImpl(`${url}/rest/v1/ocean_scientific_indicator_series?select=*&order=day_utc.asc`, { headers }),
    ]);
  } catch {
    throw new SciError("manifest_failure", "manifest transport failure", { stage: "transport", category: "MANIFEST_TRANSPORT_FAILURE" });
  }
  if (!ind.ok) throw new SciError("manifest_failure", `indicators HTTP ${ind.status}`, { stage: "indicators", httpStatus: ind.status, category: "MANIFEST_INDICATORS_HTTP_FAILURE" });
  if (!series.ok) throw new SciError("manifest_failure", `series HTTP ${series.status}`, { stage: "series", httpStatus: series.status, category: "MANIFEST_SERIES_HTTP_FAILURE" });

  let indicatorsData: unknown;
  let seriesData: unknown;
  try {
    indicatorsData = await ind.json();
  } catch {
    throw new SciError("manifest_failure", "indicators response is not JSON", { stage: "indicators", httpStatus: ind.status, category: "MANIFEST_INDICATORS_RESPONSE_INVALID" });
  }
  try {
    seriesData = await series.json();
  } catch {
    throw new SciError("manifest_failure", "series response is not JSON", { stage: "series", httpStatus: series.status, category: "MANIFEST_SERIES_RESPONSE_INVALID" });
  }

  return {
    schema_version: "ocean_scientific_indicators_v1",
    generated_at: new Date().toISOString(),
    pipeline_version: PIPELINE_VERSION,
    indicators: indicatorsData,
    series: seriesData,
  };
}

function sanitizedRequestId(value: string | null): string | undefined {
  const trimmed = (value ?? "").trim();
  return /^[A-Za-z0-9._:-]{1,96}$/.test(trimmed) ? trimmed : undefined;
}

export async function handleRequest(
  request: Request,
  dependencies: HandlerDependencies = {},
): Promise<Response> {
  const envGet = dependencies.envGet ?? runtimeEnvGet;
  const url = new URL(request.url);
  if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
  if (request.method === "GET" && url.pathname.endsWith("/health")) {
    return json({ status: "ok", service: "ocean-scientific-indicators", version: PIPELINE_VERSION });
  }
  if (request.method === "GET" && (url.pathname.endsWith("/manifest") || url.pathname.endsWith("/ocean-scientific-indicators"))) {
    try {
      return json(await manifest(envGet, dependencies.fetch ?? globalThis.fetch));
    } catch (error) {
      const sci = error instanceof SciError ? error : null;
      const requestId = sanitizedRequestId(request.headers.get("x-request-id"));
      // Sanitized failure metadata only: no credentials, headers, URLs, or raw provider errors.
      return json({
        error: sci?.code ?? "manifest_failure",
        failure_stage: sci?.details.stage ?? "unknown",
        failure_category: sci?.details.category ?? "MANIFEST_UNCLASSIFIED_FAILURE",
        upstream_http_status: sci?.details.httpStatus ?? null,
        ...(requestId ? { request_id: requestId } : {}),
      }, 500);
    }
  }
  if (request.method !== "POST") return json({ error: "method_not_allowed" }, 405);
  try {
    authorizeInvocation(request.headers, envGet("SUPABASE_SECRET_KEYS") ?? "");
  } catch (error) {
    const code = error instanceof SciError ? error.code : "invocation_unauthenticated";
    return json({ OCEAN_INDICATORS_EXECUTION: "HOLD", error: code }, 401);
  }
  let payload: Record<string, unknown> = {};
  try {
    const text = await request.text();
    payload = text.trim() ? JSON.parse(text) as Record<string, unknown> : {};
  } catch {
    return json({ OCEAN_INDICATORS_EXECUTION: "HOLD", error: "payload_invalid" }, 400);
  }
  if (payload.execute !== true) return json({ OCEAN_INDICATORS_EXECUTION: "HOLD", error: "execute_must_be_true" }, 400);
  const mode = payload.mode === "cron" || payload.mode === "smoke" ? payload.mode : "manual";
  const now = dependencies.now ?? Date.now;
  const startedAt = new Date(now()).toISOString();
  try {
    const result = await (dependencies.acquire ?? acquire)(now(), mode);
    const persistenceReport = mode === "smoke" ? null : await (dependencies.persist ?? persist)(result, mode, startedAt);
    const persistenceRejected = persistenceReport && typeof persistenceReport === "object" ? persistenceReport.rejected + persistenceReport.failed : 0;
    return json({
      OCEAN_INDICATORS_EXECUTION: result.records_rejected + persistenceRejected ? "PARTIAL" : "COMPLETED",
      pipeline_version: PIPELINE_VERSION,
      mode,
      records_acquired: result.records_acquired,
      records_rejected: result.records_rejected,
      persistence_rejected: persistenceRejected,
      indicators: result.indicators.map((item) => ({
        key: item.indicator_key,
        value: item.value,
        display: item.display_value,
        status: item.quality_status,
        scientific_time: item.scientific_time,
        sample_count: item.sample_count,
      })),
      persistence: persistenceReport,
    });
  } catch (error) {
    const code = error instanceof SciError ? error.code : "execution_failure";
    return json({ OCEAN_INDICATORS_EXECUTION: "HOLD", error: code }, 500);
  }
}

if (import.meta.main) Deno.serve((request) => handleRequest(request));
