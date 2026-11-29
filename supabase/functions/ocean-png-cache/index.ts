import {
  OceanCacheError,
  OCEAN_CACHE_BUCKET,
  authorizeInvocation,
  createHttpFetcher,
  createSupabaseStoragePort,
  rejectCallerControlledTargets,
  resolveInvocationSecrets,
  runOceanCacheJob,
} from "./core.ts";

Deno.serve(handleOceanCacheRequest);

export async function handleOceanCacheRequest(request: Request): Promise<Response> {
  const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ?? "";
  try {
    const invocationSecrets = resolveInvocationSecrets(Deno.env);
    authorizeInvocation(request.headers, invocationSecrets);
  } catch (error) {
    const code = error instanceof OceanCacheError ? error.code : "invocation_unauthenticated";
    return json({ OCEAN_CACHE_EXECUTION: "HOLD", CODE: code }, 401);
  }
  if (request.method !== "POST") {
    return json({ OCEAN_CACHE_EXECUTION: "HOLD" }, 405);
  }
  let payload: Record<string, unknown> = {};
  try {
    payload = await request.json();
  } catch {
    return json({ OCEAN_CACHE_EXECUTION: "HOLD" }, 400);
  }
  try {
    rejectCallerControlledTargets(payload);
  } catch (error) {
    const code = error instanceof OceanCacheError ? error.code : "invocation_target_forbidden";
    return json({ OCEAN_CACHE_EXECUTION: "HOLD", CODE: code }, 400);
  }
  if (payload.execute !== true) {
    return json({ OCEAN_CACHE_EXECUTION: "HOLD" }, 400);
  }
  const url = Deno.env.get("SUPABASE_URL") ?? "";
  const fetcher = createHttpFetcher();
  try {
    const storage = createSupabaseStoragePort(url, serviceKey, OCEAN_CACHE_BUCKET, fetcher);
    const result = await runOceanCacheJob(fetcher, storage);
    return json({
      OCEAN_CACHE_JOB: "SUCCEEDED",
      published: result.published.map(summary),
      skipped: result.skipped.map(summary),
    }, 200);
  } catch (error) {
    const code = error instanceof OceanCacheError ? error.code : "unexpected_failure";
    const status = code === "job_partial_failure" ? 207 : 500;
    const message = error instanceof OceanCacheError ? error.message : "unexpected_failure";
    return json({
      OCEAN_CACHE_JOB: "FAILED",
      CODE: code,
      DETAIL: message.replace(/sb_secret_[A-Za-z0-9_-]+/g, "[redacted]"),
    }, status);
  }
}

function summary(snapshot: {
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

function json(body: Record<string, unknown>, status: number): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}
