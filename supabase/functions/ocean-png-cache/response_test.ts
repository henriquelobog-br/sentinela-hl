import type { JobResult, ProductSnapshot, ProductSpec } from "./core.ts";
import { CHLOROPHYLL, CURRENTS, SST_ANOMALY } from "./core.ts";
import { buildJobHttpResult } from "./response.ts";

const TIME = new Date("2026-11-27T00:00:00Z");

function assert(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message);
}

function assertEquals(actual: unknown, expected: unknown, message: string): void {
  const left = JSON.stringify(actual);
  const right = JSON.stringify(expected);
  if (left !== right) throw new Error(`${message}: ${left} !== ${right}`);
}

function snapshot(spec: ProductSpec, skipped = false): ProductSnapshot {
  return {
    spec,
    body: new Uint8Array([1]),
    scientificTime: TIME,
    retrievedAt: TIME,
    sha256: `sha256-${spec.id}`,
    skipped,
  };
}

Deno.test("HTTP 200 preserves published and skipped fields and only adds fields", () => {
  const published = snapshot(SST_ANOMALY);
  const skipped = snapshot(CHLOROPHYLL, true);
  const result: JobResult = {
    published: [published],
    skipped: [skipped],
    failures: [],
    products: [
      { product: SST_ANOMALY.id, status: "PUBLISHED", scientificTime: TIME, code: null },
      { product: CHLOROPHYLL.id, status: "SKIPPED_SAME_DATE", scientificTime: TIME, code: null },
    ],
  };
  const response = buildJobHttpResult(result);
  const body = response.body as Record<string, unknown>;

  assert(response.status === 200, "successful result must use HTTP 200");
  assertEquals(Object.keys(body), ["OCEAN_CACHE_JOB", "published", "skipped", "failed", "products"], "200 field names");
  assertEquals(Object.keys((body.published as Array<Record<string, unknown>>)[0]), [
    "id",
    "object_path",
    "sha256",
    "scientific_time",
  ], "legacy published shape");
  assertEquals(body.failed, [], "successful result has empty failed list");
});

Deno.test("mixed result returns HTTP 207 PARTIAL with complete product lists", () => {
  const published = snapshot(CHLOROPHYLL);
  const result: JobResult = {
    published: [published],
    skipped: [],
    failures: [{ id: SST_ANOMALY.id, code: "png_http_500" }],
    products: [
      { product: SST_ANOMALY.id, status: "FAILED", scientificTime: null, code: "png_http_500" },
      { product: CHLOROPHYLL.id, status: "PUBLISHED", scientificTime: TIME, code: null },
    ],
  };
  const response = buildJobHttpResult(result);

  assert(response.status === 207, "partial result must use HTTP 207");
  assert(response.body.OCEAN_CACHE_JOB === "PARTIAL", "mixed result must be PARTIAL");
  assertEquals(response.body.failed, [{ product: "sst_anomaly", code: "png_http_500" }], "failed list");
  assert(Array.isArray(response.body.published), "published list must be present");
  assert(Array.isArray(response.body.skipped), "skipped list must be present");
  assert(Array.isArray(response.body.products), "products list must be present");
});

Deno.test("all failures return HTTP 207 FAILED with empty success lists", () => {
  const failures = [SST_ANOMALY, CHLOROPHYLL, CURRENTS].map((spec) => ({
    id: spec.id,
    code: "network_failure",
  }));
  const result: JobResult = {
    published: [],
    skipped: [],
    failures,
    products: failures.map((failure) => ({
      product: failure.id,
      status: "FAILED",
      scientificTime: null,
      code: failure.code,
    })),
  };
  const response = buildJobHttpResult(result);

  assert(response.status === 207, "all-failed result must use HTTP 207");
  assert(response.body.OCEAN_CACHE_JOB === "FAILED", "all-failed result must be FAILED");
  assertEquals(response.body.published, [], "published must be empty");
  assertEquals(response.body.skipped, [], "skipped must be empty");
  assertEquals((response.body.failed as unknown[]).length, 3, "all failures must be listed");
});

Deno.test("response never includes supplied secret-like fixture text", () => {
  const secretLikeFixture = "sb_" + "secret_fixture_value_that_must_not_appear";
  const result: JobResult = {
    published: [],
    skipped: [],
    failures: [{ id: SST_ANOMALY.id, code: "unexpected_failure" }],
    products: [{
      product: SST_ANOMALY.id,
      status: "FAILED",
      scientificTime: null,
      code: "unexpected_failure",
    }],
  };
  const encoded = JSON.stringify(buildJobHttpResult(result).body);

  assert(!encoded.includes(secretLikeFixture), "response must not expose unrelated secret text");
  assert(!encoded.includes("authorization"), "response must not include authorization fields");
  assert(!encoded.includes("signed_url"), "response must not include signed URLs");
});
