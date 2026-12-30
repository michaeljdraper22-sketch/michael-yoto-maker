/**
 * TOYO icon compute gateway (Cloudflare Worker).
 *
 * A small, server-side bridge between a website and the CPU-only GitHub
 * Actions workflow in .github/workflows/icon-compute.yml:
 *
 *   POST /api/icon-jobs                 create a job (requires API_KEY)
 *   GET  /api/icon-jobs/:id             poll status + get an artifact link
 *   GET  /api/icon-jobs/:id/result      stream the result ZIP from GitHub
 *   GET  /api/icon-jobs/:id/input?...   temporary input URL used by the runner
 *   GET  /                             service metadata
 *
 * Required Worker secrets: GITHUB_TOKEN and API_KEY.
 * Optional binding: ICON_INPUTS (R2 bucket) for browser image uploads.
 * Optional vars: GITHUB_REPO, GITHUB_REF, WORKFLOW_FILE, PUBLIC_BASE_URL,
 *                ALLOWED_ORIGINS (comma-separated; "*" allows any origin).
 *
 * The Worker never creates accounts, accepts provider credentials from a
 * browser, prints GITHUB_TOKEN or stores it anywhere outside Worker secrets.
 */

export const SERVICE = "toyo-icon-compute";
export const RUN_TITLE_PREFIX = "Icon compute ";
export const JOB_ID_RE = /^ic-[0-9a-f]{32}$/;
export const INPUT_TOKEN_RE = /^[0-9a-f]{48}$/;
const MAX_IMAGE_BYTES = 8 * 1024 * 1024;
const MAX_REQUEST_CHARS = 12 * 1024 * 1024;
const MAX_LABEL_CHARS = 80;
const MAX_SOURCE_URL_CHARS = 4096;
const ARTIFACT_RETENTION_DAYS = 7;
const DEFAULT_REPO = "michaeljdraper22-sketch/michael-yoto-maker";
const WORKFLOW_FILE_DEFAULT = "icon-compute.yml";
const DATA_URL_RE = /^data:(image\/(?:png|jpeg|webp|gif|bmp));base64,([A-Za-z0-9+/=\r\n]+)$/i;
const REPO_RE = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
const REF_RE = /^[A-Za-z0-9._/-]{1,200}$/;
const WORKFLOW_RE = /^[A-Za-z0-9._-]{1,120}$/;

export class WorkerError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

function randomHex(byteCount) {
  const bytes = new Uint8Array(byteCount);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function newJobId() {
  return "ic-" + randomHex(16);
}

function constantTimeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  let diff = a.length ^ b.length;
  const length = Math.max(a.length, b.length);
  for (let i = 0; i < length; i += 1) {
    diff |= (a.charCodeAt(i) || 0) ^ (b.charCodeAt(i) || 0);
  }
  return diff === 0;
}

function corsHeaders(request, env) {
  const origin = request.headers.get("Origin") || "";
  const allowed = String(env.ALLOWED_ORIGINS || "")
    .split(",").map((x) => x.trim()).filter(Boolean);
  if (allowed.includes("*")) {
    return { "Access-Control-Allow-Origin": "*" };
  }
  if (origin && allowed.includes(origin)) {
    return {
      "Access-Control-Allow-Origin": origin,
      "Vary": "Origin",
    };
  }
  return {};
}

function baseHeaders(request, env, extra) {
  return {
    "Cache-Control": "no-store",
    ...corsHeaders(request, env),
    ...(extra || {}),
  };
}

function json(request, env, data, status, extra) {
  return new Response(JSON.stringify(data), {
    status: status || 200,
    headers: baseHeaders(request, env, {
      "Content-Type": "application/json; charset=utf-8",
      ...(extra || {}),
    }),
  });
}

function cleanText(value, max) {
  return String(value == null ? "" : value)
    .replace(/[\u0000-\u001f\u007f]+/g, " ").trim().slice(0, max);
}

function workerConfig(env) {
  const repo = cleanText(env.GITHUB_REPO, 200).replace(/^\/+|\/+$/g, "") || DEFAULT_REPO;
  const ref = cleanText(env.GITHUB_REF, 200) || "main";
  const workflow = cleanText(env.WORKFLOW_FILE, 120) || WORKFLOW_FILE_DEFAULT;
  if (!REPO_RE.test(repo)) throw new WorkerError(500, "Worker GITHUB_REPO is invalid.");
  if (!WORKFLOW_RE.test(workflow)) throw new WorkerError(500, "Worker WORKFLOW_FILE is invalid.");
  if (!REF_RE.test(ref) || ref.includes("..")) throw new WorkerError(500, "Worker GITHUB_REF is invalid.");
  const apiBase = (cleanText(env.GITHUB_API_URL, 200) || "https://api.github.com").replace(/\/+$/, "");
  return { repo, ref, workflow, apiBase };
}

function githubToken(env) {
  const token = String(env.GITHUB_TOKEN || "").trim();
  if (!token) throw new WorkerError(503, "Worker is missing the GITHUB_TOKEN secret.");
  return token;
}

function githubHeaders(env, extra) {
  return {
    "Authorization": `Bearer ${githubToken(env)}`,
    "Accept": "application/vnd.github+json",
    "User-Agent": "toyo-icon-compute-worker",
    "X-GitHub-Api-Version": "2022-11-28",
    ...(extra || {}),
  };
}

async function githubJson(env, path, init) {
  const cfg = workerConfig(env);
  let response;
  try {
    response = await fetch(cfg.apiBase + path, {
      ...(init || {}),
      headers: githubHeaders(env, (init && init.headers) || {}),
    });
  } catch (error) {
    throw new WorkerError(502, "Could not reach GitHub Actions.");
  }
  let data = null;
  try { data = await response.json(); } catch (error) { data = null; }
  if (!response.ok) {
    if (response.status === 401 || response.status === 403) {
      throw new WorkerError(502, "GitHub refused the Worker token or the token lacks Actions access.");
    }
    if (response.status === 404) {
      throw new WorkerError(502, "GitHub could not find the configured workflow or artifact.");
    }
    throw new WorkerError(502, `GitHub Actions returned HTTP ${response.status}.`);
  }
  return data || {};
}

function presentText(value, name) {
  const text = String(value == null ? "" : value).trim();
  if (!text) throw new WorkerError(400, `${name} is required.`);
  return text;
}

function validateCrop(value) {
  if (value == null || value === "") return "";
  if (!Array.isArray(value) || value.length !== 4
      || value.some((x) => typeof x !== "number" || !Number.isFinite(x))) {
    throw new WorkerError(400, "crop must be four finite fractions from 0 to 1.");
  }
  const [left, top, right, bottom] = value;
  if (!(left >= 0 && left < right && right <= 1 && top >= 0 && top < bottom && bottom <= 1)) {
    throw new WorkerError(400, "crop needs 0 <= left < right <= 1 and 0 <= top < bottom <= 1.");
  }
  return value.join(",");
}

function decodeDataUrl(value) {
  if (typeof value !== "string") throw new WorkerError(400, "image must be a base64 data URL.");
  const match = value.match(DATA_URL_RE);
  if (!match) throw new WorkerError(400, "image must be a PNG, JPEG, WebP, GIF or BMP base64 data URL.");
  let binary;
  try { binary = atob(match[2].replace(/\s+/g, "")); } catch (error) {
    throw new WorkerError(400, "image is not valid base64.");
  }
  if (!binary.length) throw new WorkerError(400, "image is empty.");
  if (binary.length > MAX_IMAGE_BYTES) throw new WorkerError(413, "image is larger than 8 MiB.");
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  const contentType = match[1].toLowerCase() === "image/jpg" ? "image/jpeg" : match[1].toLowerCase();
  return { bytes, contentType };
}

function validateSourceUrl(value) {
  const text = presentText(value, "sourceUrl");
  if (text.length > MAX_SOURCE_URL_CHARS) throw new WorkerError(400, "sourceUrl is too long.");
  let parsed;
  try { parsed = new URL(text); } catch (error) {
    throw new WorkerError(400, "sourceUrl must be an absolute https:// URL.");
  }
  if (parsed.protocol !== "https:" || !parsed.hostname || parsed.username || parsed.password) {
    throw new WorkerError(400, "sourceUrl must be an absolute https:// URL without credentials.");
  }
  parsed.hash = "";
  return parsed.toString();
}

async function requireApiKey(request, env) {
  const expected = String(env.API_KEY || "");
  if (!expected) throw new WorkerError(503, "Worker is missing the API_KEY secret.");
  const header = request.headers.get("Authorization") || "";
  const match = header.match(/^Bearer\s+(.+)$/i);
  if (!match || !constantTimeEqual(match[1], expected)) {
    throw new WorkerError(401, "A valid Worker API key is required to create jobs.");
  }
}

async function dispatchWorkflow(env, inputs) {
  const cfg = workerConfig(env);
  const path = `/repos/${cfg.repo}/actions/workflows/${encodeURIComponent(cfg.workflow)}/dispatches`;
  const response = await fetch(cfg.apiBase + path, {
    method: "POST",
    headers: githubHeaders(env, { "Content-Type": "application/json" }),
    body: JSON.stringify({ ref: cfg.ref, inputs }),
  });
  if (response.status !== 204) {
    if (response.status === 401 || response.status === 403) {
      throw new WorkerError(502, "GitHub refused the Worker token for workflow dispatch.");
    }
    throw new WorkerError(502, `GitHub Actions dispatch returned HTTP ${response.status}.`);
  }
}

function runTitle(jobId) {
  return RUN_TITLE_PREFIX + jobId;
}

async function findRun(env, jobId, runId) {
  const cfg = workerConfig(env);
  if (runId) {
    if (!/^\d{1,20}$/.test(String(runId))) throw new WorkerError(400, "run_id is invalid.");
    const run = await githubJson(env, `/repos/${cfg.repo}/actions/runs/${encodeURIComponent(String(runId))}`);
    if (!run || run.display_title !== runTitle(jobId)) {
      throw new WorkerError(404, "That workflow run does not belong to this job.");
    }
    return run;
  }
  const query = new URLSearchParams({
    event: "workflow_dispatch",
    branch: cfg.ref,
    per_page: "100",
  });
  const data = await githubJson(
    env,
    `/repos/${cfg.repo}/actions/workflows/${encodeURIComponent(cfg.workflow)}/runs?${query.toString()}`,
  );
  const runs = Array.isArray(data.workflow_runs) ? data.workflow_runs : [];
  return runs.find((run) => run && run.display_title === runTitle(jobId)) || null;
}

async function artifactForRun(env, run, jobId) {
  const cfg = workerConfig(env);
  const data = await githubJson(
    env,
    `/repos/${cfg.repo}/actions/runs/${encodeURIComponent(String(run.id))}/artifacts?per_page=100`,
  );
  const artifacts = Array.isArray(data.artifacts) ? data.artifacts : [];
  return artifacts.find((artifact) => artifact
    && artifact.name === `icon-result-${jobId}` && !artifact.expired) || null;
}

function jobState(run) {
  if (!run) return "queued";
  if (run.status === "queued" || run.status === "waiting" || run.status === "pending") return "queued";
  if (run.status !== "completed") return "running";
  if (run.conclusion === "success") return "completed";
  if (run.conclusion === "cancelled" || run.conclusion === "timed_out") return "cancelled";
  return "failed";
}

async function cleanupInput(env, jobId) {
  if (!env.ICON_INPUTS) return;
  try {
    const metaKey = `jobs/${jobId}.json`;
    const metaObject = await env.ICON_INPUTS.get(metaKey);
    if (!metaObject) return;
    let meta = null;
    try { meta = JSON.parse(await metaObject.text()); } catch (error) { meta = null; }
    if (meta && typeof meta.inputKey === "string" && meta.inputKey.startsWith(`requests/${jobId}/`)) {
      await env.ICON_INPUTS.delete(meta.inputKey);
    }
    await env.ICON_INPUTS.delete(metaKey);
  } catch (error) {
    // R2 cleanup is best-effort; bucket lifecycle rules are the backstop.
  }
}

async function createJob(request, env, url) {
  await requireApiKey(request, env);
  const cfg = workerConfig(env);
  githubToken(env);
  const text = await request.text();
  if (text.length > MAX_REQUEST_CHARS) throw new WorkerError(413, "Request body is too large.");
  let body;
  try { body = JSON.parse(text); } catch (error) { throw new WorkerError(400, "Invalid JSON body."); }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    throw new WorkerError(400, "Request body must be a JSON object.");
  }
  const hasImage = body.image != null && body.image !== "";
  const hasSourceUrl = body.sourceUrl != null && body.sourceUrl !== "";
  if (hasImage === hasSourceUrl) {
    throw new WorkerError(400, "Provide exactly one of image (base64 data URL) or sourceUrl.");
  }
  const crop = validateCrop(body.crop);
  const label = cleanText(body.label, MAX_LABEL_CHARS);
  const jobId = newJobId();
  const publicBase = (String(env.PUBLIC_BASE_URL || "").trim() || url.origin).replace(/\/+$/, "");
  let sourceUrl;
  let uploaded = false;
  let token = "";
  let inputKey = "";
  if (hasImage) {
    if (!env.ICON_INPUTS) {
      throw new WorkerError(503, "This Worker has no ICON_INPUTS R2 binding; use sourceUrl or bind an R2 bucket.");
    }
    const image = decodeDataUrl(body.image);
    token = randomHex(24);
    inputKey = `requests/${jobId}/${token}/source`;
    await env.ICON_INPUTS.put(inputKey, image.bytes, {
      httpMetadata: { contentType: image.contentType },
      customMetadata: { jobId },
    });
    uploaded = true;
    await env.ICON_INPUTS.put(`jobs/${jobId}.json`, JSON.stringify({ inputKey }), {
      httpMetadata: { contentType: "application/json" },
    });
    sourceUrl = `${publicBase}/api/icon-jobs/${jobId}/input?token=${token}`;
  } else {
    sourceUrl = validateSourceUrl(body.sourceUrl);
  }
  try {
    await dispatchWorkflow(env, {
      request_id: jobId,
      source_url: sourceUrl,
      crop,
      label,
    });
  } catch (error) {
    if (uploaded) {
      try {
        await env.ICON_INPUTS.delete(inputKey);
        await env.ICON_INPUTS.delete(`jobs/${jobId}.json`);
      } catch (cleanupError) {
        // Reported failure is still the dispatch failure.
      }
    }
    throw error;
  }
  return json(request, env, {
    ok: true,
    job: { id: jobId, status: "queued", workflow: cfg.workflow },
  }, 202);
}

async function serveInput(request, env, jobId, url) {
  if (!env.ICON_INPUTS) throw new WorkerError(404, "Input storage is not configured.");
  const token = url.searchParams.get("token") || "";
  if (!INPUT_TOKEN_RE.test(token)) throw new WorkerError(404, "Input not found.");
  const key = `requests/${jobId}/${token}/source`;
  const object = await env.ICON_INPUTS.get(key);
  if (!object) throw new WorkerError(404, "Input not found.");
  return new Response(object.body, {
    status: 200,
    headers: baseHeaders(request, env, {
      "Content-Type": object.httpMetadata?.contentType || "application/octet-stream",
      "Content-Length": String(object.size),
      "Content-Disposition": "inline; filename=source",
    }),
  });
}

async function serveJob(request, env, jobId, url) {
  const runId = url.searchParams.get("run_id") || "";
  const run = await findRun(env, jobId, runId);
  let status = jobState(run);
  let artifact = null;
  if (status === "completed") {
    artifact = await artifactForRun(env, run, jobId);
    if (!artifact) {
      status = "finalizing";
    } else {
      await cleanupInput(env, jobId);
    }
  } else if (run && run.status === "completed") {
    await cleanupInput(env, jobId);
  }
  const job = {
    id: jobId,
    status,
    runId: run ? run.id : null,
    runUrl: run ? run.html_url : null,
  };
  if (run && run.conclusion) job.conclusion = run.conclusion;
  if (artifact) {
    job.artifact = {
      name: artifact.name,
      sizeInBytes: artifact.size_in_bytes,
      expiresAt: artifact.expires_at || null,
      downloadUrl: `/api/icon-jobs/${jobId}/result?run_id=${encodeURIComponent(String(run.id))}`,
    };
  }
  return json(request, env, { ok: true, job }, 200);
}

async function serveResult(request, env, jobId, url) {
  const runId = url.searchParams.get("run_id") || "";
  const run = await findRun(env, jobId, runId);
  if (!run) throw new WorkerError(404, "No workflow run exists for this job yet.");
  if (jobState(run) !== "completed") throw new WorkerError(409, "The job has not completed successfully.");
  const artifact = await artifactForRun(env, run, jobId);
  if (!artifact) throw new WorkerError(404, "The result artifact is not available yet.");
  const cfg = workerConfig(env);
  let response;
  try {
    response = await fetch(
      `${cfg.apiBase}/repos/${cfg.repo}/actions/artifacts/${encodeURIComponent(String(artifact.id))}/zip`,
      { headers: githubHeaders(env) },
    );
  } catch (error) {
    throw new WorkerError(502, "Could not download the result artifact from GitHub.");
  }
  if (!response.ok || !response.body) {
    throw new WorkerError(502, `GitHub artifact download returned HTTP ${response.status}.`);
  }
  await cleanupInput(env, jobId);
  const headers = baseHeaders(request, env, {
    "Content-Type": "application/zip",
    "Content-Disposition": `attachment; filename="${jobId}-icons.zip"`,
  });
  const length = response.headers.get("Content-Length");
  if (length) headers["Content-Length"] = length;
  return new Response(response.body, { status: 200, headers });
}

async function health(request, env) {
  let configured = false;
  let repository = null;
  let workflow = null;
  try {
    const cfg = workerConfig(env);
    configured = Boolean(env.GITHUB_TOKEN && env.API_KEY);
    repository = cfg.repo;
    workflow = cfg.workflow;
  } catch (error) {
    configured = false;
  }
  return json(request, env, {
    ok: true,
    service: SERVICE,
    configured,
    repository,
    workflow,
    artifactRetentionDays: ARTIFACT_RETENTION_DAYS,
    limits: { imageBytes: MAX_IMAGE_BYTES, labelCharacters: MAX_LABEL_CHARS },
    auth: "POST /api/icon-jobs requires Authorization: Bearer <API_KEY>",
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const method = String(request.method || "GET").toUpperCase();
    try {
      if (method === "OPTIONS") {
        return new Response(null, {
          status: 204,
          headers: baseHeaders(request, env, {
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Access-Control-Max-Age": "86400",
          }),
        });
      }
      if (method === "GET" && url.pathname === "/") return await health(request, env);
      if (method === "POST" && url.pathname === "/api/icon-jobs") {
        return await createJob(request, env, url);
      }
      let match = url.pathname.match(/^\/api\/icon-jobs\/([^/]+)\/input$/);
      if (method === "GET" && match) {
        if (!JOB_ID_RE.test(match[1])) throw new WorkerError(404, "Input not found.");
        return await serveInput(request, env, match[1], url);
      }
      match = url.pathname.match(/^\/api\/icon-jobs\/([^/]+)\/result$/);
      if (method === "GET" && match) {
        if (!JOB_ID_RE.test(match[1])) throw new WorkerError(404, "Job not found.");
        return await serveResult(request, env, match[1], url);
      }
      match = url.pathname.match(/^\/api\/icon-jobs\/([^/]+)$/);
      if (method === "GET" && match) {
        if (!JOB_ID_RE.test(match[1])) throw new WorkerError(404, "Job not found.");
        return await serveJob(request, env, match[1], url);
      }
      return json(request, env, { error: "Not found" }, 404);
    } catch (error) {
      if (error instanceof WorkerError) {
        const extra = error.status === 401 ? { "WWW-Authenticate": 'Bearer realm="toyo-icon-compute"' } : {};
        return json(request, env, { ok: false, error: error.message }, error.status, extra);
      }
      return json(request, env, { ok: false, error: "Unexpected compute gateway error." }, 500);
    }
  },
};
