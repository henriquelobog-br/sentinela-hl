import type { JobResult, ProductResult } from "./core.ts";

export type JobHttpResult = {
  status: 200 | 207;
  body: Record<string, unknown>;
};

export function buildJobHttpResult(result: JobResult): JobHttpResult {
  const published = result.published.map(snapshotSummary);
  const skipped = result.skipped.map(snapshotSummary);
  const failed = result.failures.map((failure) => ({
    product: failure.id,
    code: failure.code,
  }));
  const products = result.products.map(productSummary);

  if (failed.length) {
    const hasSuccess = published.length > 0 || skipped.length > 0;
    return {
      status: 207,
      body: {
        OCEAN_CACHE_JOB: hasSuccess ? "PARTIAL" : "FAILED",
        CODE: "job_partial_failure",
        DETAIL: `ocean cache job failed: ${
          result.failures.map((item) => `${item.id}:${item.code}`).join(",")
        }`,
        published,
        skipped,
        failed,
        products,
      },
    };
  }

  return {
    status: 200,
    body: {
      OCEAN_CACHE_JOB: "SUCCEEDED",
      published,
      skipped,
      failed,
      products,
    },
  };
}

function snapshotSummary(snapshot: {
  spec: { id: string; objectPath: string };
  sha256: string;
  scientificTime: Date;
}) {
  return {
    id: snapshot.spec.id,
    object_path: snapshot.spec.objectPath,
    sha256: snapshot.sha256,
    scientific_time: snapshot.scientificTime.toISOString(),
  };
}

function productSummary(result: ProductResult) {
  return {
    product: result.product,
    status: result.status,
    scientific_time: result.scientificTime?.toISOString() ?? null,
    code: result.code,
  };
}
