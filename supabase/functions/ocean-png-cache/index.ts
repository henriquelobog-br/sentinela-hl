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
import { buildJobHttpResult } from "./response.ts";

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
    const httpResult = buildJobHttpResult(result);
    return json(httpResult.body, httpResult.status);
  } catch (error) {
    const code = error instanceof OceanCacheError ? error.code : "unexpected_failure";
    const message = error instanceof OceanCacheError ? error.message : "unexpected_failure";
    return json({
      OCEAN_CACHE_JOB: "FAILED",
      CODE: code,
      DETAIL: message.replace(/sb_secret_[A-Za-z0-9_-]+/g, "[redacted]"),
    }, 500);
  }
}

function json(body: Record<string, unknown>, status: number): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}
