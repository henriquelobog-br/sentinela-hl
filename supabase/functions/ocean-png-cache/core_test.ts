import {
  CHLOROPHYLL,
  CURRENTS,
  OceanCacheError,
  PRODUCTS,
  SST_ANOMALY,
  authorizeInvocation,
  publishProduct,
  resolveInvocationSecrets,
  runOceanCacheJob,
  type Fetcher,
  type ProductSnapshot,
  type ProductSpec,
  type StoragePort,
} from "./core.ts";

const NOW = new Date("2026-11-29T08:00:00Z");
const SCIENTIFIC_TIME = new Date("2026-11-27T00:00:00Z");

function assert(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message);
}

function assertEquals(actual: unknown, expected: unknown, message: string): void {
  const left = JSON.stringify(actual);
  const right = JSON.stringify(expected);
  if (left !== right) throw new Error(`${message}: ${left} !== ${right}`);
}

function oceanErrorCode(callback: () => unknown): string {
  try {
    callback();
  } catch (error) {
    assert(error instanceof OceanCacheError, "expected OceanCacheError");
    return error.code;
  }
  throw new Error("expected callback to fail");
}

function secretFixture(name: string): string {
  return ["sb", "secret", name].join("_");
}

const offlineFetcher: Fetcher = async () => {
  throw new Error("network access is forbidden in local tests");
};

class MemoryStorage implements StoragePort {
  readonly published: string[] = [];

  constructor(
    private readonly existing: Record<string, string | null> = {},
    private readonly failPath: string | null = null,
  ) {}

  async getScientificTime(objectPath: string): Promise<string | null> {
    return this.existing[objectPath] ?? null;
  }

  async publish(objectPath: string): Promise<void> {
    if (objectPath === this.failPath) {
      throw new OceanCacheError("storage_upload_failed", "fixture storage failure");
    }
    this.published.push(objectPath);
  }
}

function snapshot(spec: ProductSpec): ProductSnapshot {
  return {
    spec,
    body: new Uint8Array([1, 2, 3]),
    scientificTime: SCIENTIFIC_TIME,
    retrievedAt: NOW,
    sha256: `sha256-${spec.id}`,
    skipped: false,
  };
}

const collectSuccess = async (spec: ProductSpec): Promise<ProductSnapshot> => snapshot(spec);

Deno.test("all products are published with offline fake ports", async () => {
  const storage = new MemoryStorage();
  const result = await runOceanCacheJob(offlineFetcher, storage, NOW, { collect: collectSuccess });

  assertEquals(result.published.map((item) => item.spec.id), PRODUCTS.map((item) => item.id), "published order");
  assertEquals(result.skipped, [], "no skipped products");
  assertEquals(result.failures, [], "no failures");
  assert(result.products.every((item) => item.status === "PUBLISHED"), "all statuses must be PUBLISHED");
  assertEquals(storage.published, PRODUCTS.map((item) => item.objectPath), "storage paths");
});

Deno.test("same scientific date is SKIPPED_SAME_DATE without storage writes", async () => {
  const existing = Object.fromEntries(PRODUCTS.map((item) => [item.objectPath, SCIENTIFIC_TIME.toISOString()]));
  const storage = new MemoryStorage(existing);
  const result = await runOceanCacheJob(offlineFetcher, storage, NOW, { collect: collectSuccess });

  assertEquals(result.published, [], "nothing published");
  assertEquals(result.skipped.map((item) => item.spec.id), PRODUCTS.map((item) => item.id), "skipped order");
  assert(result.products.every((item) => item.status === "SKIPPED_SAME_DATE"), "all statuses must be skipped");
  assertEquals(storage.published, [], "skip must not write storage");
});

Deno.test("one source failure does not block other products", async () => {
  const storage = new MemoryStorage();
  const collect = async (spec: ProductSpec): Promise<ProductSnapshot> => {
    if (spec.id === SST_ANOMALY.id) {
      throw new OceanCacheError("png_http_500", "fixture upstream failure");
    }
    return snapshot(spec);
  };
  const result = await runOceanCacheJob(offlineFetcher, storage, NOW, { collect });

  assertEquals(result.failures, [{ id: "sst_anomaly", code: "png_http_500" }], "failure identity");
  assertEquals(result.published.map((item) => item.spec.id), [CHLOROPHYLL.id, CURRENTS.id], "remaining products publish");
  assertEquals(result.products[0], {
    product: "sst_anomaly",
    status: "FAILED",
    scientificTime: null,
    code: "png_http_500",
  }, "failed product result");
});

Deno.test("storage failure preserves scientific time after collection", async () => {
  const storage = new MemoryStorage({}, CHLOROPHYLL.objectPath);
  const result = await runOceanCacheJob(offlineFetcher, storage, NOW, { collect: collectSuccess });
  const failed = result.products.find((item) => item.product === CHLOROPHYLL.id);

  assertEquals(result.failures, [{ id: CHLOROPHYLL.id, code: "storage_upload_failed" }], "storage failure");
  assert(failed?.scientificTime?.toISOString() === SCIENTIFIC_TIME.toISOString(), "scientific time must survive publish failure");
});

Deno.test("failure before scientific identity reports null scientific time", async () => {
  const collect = async (spec: ProductSpec): Promise<ProductSnapshot> => {
    if (spec.id === CURRENTS.id) {
      throw new OceanCacheError("metadata_invalid", "fixture metadata failure");
    }
    return snapshot(spec);
  };
  const result = await runOceanCacheJob(offlineFetcher, new MemoryStorage(), NOW, { collect });
  const failed = result.products.find((item) => item.product === CURRENTS.id);

  assert(failed?.status === "FAILED", "currents must fail");
  assert(failed?.scientificTime === null, "scientific time must be null before collection");
  assert(failed?.code === "metadata_invalid", "failure code must be preserved");
});

Deno.test("all products can fail without throwing job_partial_failure", async () => {
  const collect = async (spec: ProductSpec): Promise<ProductSnapshot> => {
    throw new OceanCacheError(`fixture_${spec.id}`, "fixture failure");
  };
  const result = await runOceanCacheJob(offlineFetcher, new MemoryStorage(), NOW, { collect });

  assertEquals(result.published, [], "no published products");
  assertEquals(result.skipped, [], "no skipped products");
  assert(result.failures.length === 3, "all products must fail");
  assert(result.products.every((item) => item.status === "FAILED"), "all statuses must be FAILED");
});

Deno.test("default publisher behavior remains available to injected collectors", async () => {
  const storage = new MemoryStorage();
  const result = await runOceanCacheJob(offlineFetcher, storage, NOW, {
    collect: collectSuccess,
    publish: publishProduct,
  });
  assert(result.published.length === 3, "real publishProduct must remain the default-compatible path");
});

Deno.test("resolveInvocationSecrets accepts only the default secret", () => {
  const secret = secretFixture("default_fixture");
  const resolved = resolveInvocationSecrets({
    SUPABASE_SECRET_KEYS: JSON.stringify({ default: secret }),
  });

  assertEquals(resolved, [secret], "default secret selection");
  authorizeInvocation(new Headers({ apikey: secret }), resolved);
});

Deno.test("resolveInvocationSecrets accepts an ocean_cron_ named secret without default", () => {
  const secret = secretFixture("cron_fixture");
  const resolved = resolveInvocationSecrets({
    SUPABASE_SECRET_KEYS: JSON.stringify({ ocean_cron_next: secret }),
  });

  assertEquals(resolved, [secret], "cron secret selection");
  authorizeInvocation(new Headers({ apikey: secret }), resolved);
});

Deno.test("default and ocean_cron_ secrets both authenticate during rotation", () => {
  const defaultSecret = secretFixture("default_fixture");
  const cronSecret = secretFixture("cron_fixture");
  const resolved = resolveInvocationSecrets({
    SUPABASE_SECRET_KEYS: JSON.stringify({
      default: defaultSecret,
      ocean_cron_rotated: cronSecret,
    }),
  });

  assertEquals(resolved, [defaultSecret, cronSecret], "rotation secret selection");
  authorizeInvocation(new Headers({ apikey: defaultSecret }), resolved);
  authorizeInvocation(new Headers({ apikey: cronSecret }), resolved);
});

Deno.test("unrelated named secret is ignored and cannot authenticate", () => {
  const defaultSecret = secretFixture("default_fixture");
  const unrelatedSecret = secretFixture("unrelated_fixture");
  const resolved = resolveInvocationSecrets({
    SUPABASE_SECRET_KEYS: JSON.stringify({
      default: defaultSecret,
      outra: unrelatedSecret,
    }),
  });

  assertEquals(resolved, [defaultSecret], "unrelated entry must be ignored");
  assertEquals(
    oceanErrorCode(() => authorizeInvocation(new Headers({ apikey: unrelatedSecret }), resolved)),
    "invocation_unauthenticated",
    "unrelated secret authentication",
  );
});

Deno.test("ocean_cron_ entries reject publishable and legacy JWT formats", () => {
  const invalidSecrets = [
    ["sb", "publishable", "fixture"].join("_"),
    "ey" + "J.fixture.jwt",
  ];

  for (const secret of invalidSecrets) {
    assertEquals(
      oceanErrorCode(() =>
        resolveInvocationSecrets({
          SUPABASE_SECRET_KEYS: JSON.stringify({ ocean_cron_invalid: secret }),
        })
      ),
      "secret_entry_invalid",
      "invalid cron secret format",
    );
  }
});

Deno.test("object without default or ocean_cron_ entry is rejected", () => {
  assertEquals(
    oceanErrorCode(() =>
      resolveInvocationSecrets({
        SUPABASE_SECRET_KEYS: JSON.stringify({ outra: secretFixture("unrelated_fixture") }),
      })
    ),
    "secret_entry_missing",
    "missing authorized secret entry",
  );
});
