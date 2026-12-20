/**
 * Michael Yoto Maker report relay (Cloudflare Worker).
 *
 * POST /report  {title, body, category, appVersion, installId}
 *   -> creates a GitHub issue in GITHUB_REPO and returns {ok, issueUrl, number}
 *
 * The GitHub token lives only in the Worker secret GITHUB_TOKEN
 * (fine-grained PAT with Issues: Read and write on GITHUB_REPO).
 * Rate limiting uses the REPORTS KV namespace when bound, with a small
 * per-isolate in-memory fallback so the Worker still works before KV is set.
 */

const MAX_BODY_BYTES = 120000;
const MAX_TITLE = 120;
const MAX_ISSUE_BODY = 60000;
const CATEGORIES = new Set(["bug", "feedback"]);

const memHits = new Map();

function cors(extra) {
  return {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Max-Age": "86400",
    ...(extra || {}),
  };
}

function json(data, status, extra) {
  return new Response(JSON.stringify(data), {
    status: status || 200,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      ...cors(extra),
    },
  });
}

function cleanText(value, max) {
  return String(value == null ? "" : value).replace(/\u0000/g, "").trim().slice(0, max);
}

function memHit(key, limit, windowSec) {
  const now = Date.now();
  const bucket = Math.floor(now / (windowSec * 1000));
  const k = `${key}:${bucket}`;
  const count = memHits.get(k) || 0;
  if (memHits.size > 5000) memHits.clear();
  if (count >= limit) return false;
  memHits.set(k, count + 1);
  return true;
}

async function hit(env, key, limit, windowSec) {
  const bucket = Math.floor(Date.now() / (windowSec * 1000));
  if (env.REPORTS) {
    const k = `rl:${key}:${bucket}`;
    const count = Number((await env.REPORTS.get(k)) || "0");
    if (count >= limit) return false;
    await env.REPORTS.put(k, String(count + 1), {
      expirationTtl: windowSec + 60,
    });
    return true;
  }
  return memHit(key, limit, windowSec);
}

async function postIssue(token, repo, payload) {
  const url = `https://api.github.com/repos/${repo}/issues`;
  const res = await fetch(url, {
    method: "POST",
    headers: {
      "Authorization": `Bearer ${token}`,
      "Accept": "application/vnd.github+json",
      "User-Agent": "MichaelYotoMaker-report-relay",
      "Content-Type": "application/json",
      "X-GitHub-Api-Version": "2022-11-28",
    },
    body: JSON.stringify(payload),
  });
  let data = {};
  try { data = await res.json(); } catch (err) { data = {}; }
  return { res, data };
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: cors() });
    }
    if (request.method === "GET" && url.pathname === "/") {
      return json({ ok: true, service: "mym-report-relay" });
    }
    if (url.pathname !== "/report") return json({ error: "Not found" }, 404);
    if (request.method !== "POST") return json({ error: "Method not allowed" }, 405);

    const length = Number(request.headers.get("Content-Length") || "0");
    if (length > MAX_BODY_BYTES) return json({ error: "Report is too large" }, 413);
    let raw;
    try {
      raw = await request.json();
    } catch (err) {
      return json({ error: "Invalid JSON" }, 400);
    }
    if (!raw || typeof raw !== "object") return json({ error: "Invalid report" }, 400);
    if (raw.website) return json({ ok: true }); // honeypot: quietly drop bots

    const category = CATEGORIES.has(String(raw.category || "")) ? String(raw.category) : "bug";
    const title = cleanText(raw.title, MAX_TITLE) || "MYM report";
    const body = cleanText(raw.body, MAX_ISSUE_BODY);
    if (body.length < 40) return json({ error: "Report body is empty" }, 400);
    const installId = cleanText(raw.installId, 40).replace(/[^a-f0-9]/gi, "");
    const token = (env.GITHUB_TOKEN || "").trim();
    if (!token) return json({ error: "Relay is missing GITHUB_TOKEN" }, 500);
    const repo = cleanText(env.GITHUB_REPO, 120)
      || "michaeljdraper22-sketch/michael-yoto-maker";

    const ip = request.headers.get("CF-Connecting-IP") || "unknown";
    const idKey = installId || "anon";
    try {
      if (!(await hit(env, `id:${idKey}`, 5, 3600))) {
        return json({ error: "Too many reports from this install — try again later." }, 429);
      }
      if (!(await hit(env, `ip:${ip}`, 12, 3600))) {
        return json({ error: "Too many reports from this network — try again later." }, 429);
      }
      if (env.REPORTS && !(await hit(env, "all", 100, 3600))) {
        return json({ error: "Report queue is busy — try again later." }, 429);
      }
    } catch (err) {
      // A KV outage must not block reports; fall back to the in-memory limiter.
      if (!memHit(`id:${idKey}`, 5, 3600) || !memHit(`ip:${ip}`, 12, 3600)) {
        return json({ error: "Too many reports — try again later." }, 429);
      }
    }

    const labels = category === "feedback"
      ? ["feedback", "diagnostics"]
      : ["bug", "diagnostics"];
    const issueBody = body + "\n\n---\n_Submitted from the Michael Yoto Maker in-app report button._";
    const payload = { title, body: issueBody, labels };
    try {
      let { res, data } = await postIssue(token, repo, payload);
      if ((res.status === 403 || res.status === 422) && labels.length) {
        // A missing label shouldn't lose the report; retry once without labels.
        ({ res, data } = await postIssue(token, repo, { title, body: issueBody }));
      }
      if (res.status !== 200 && res.status !== 201) {
        const detail = cleanText(data && (data.message || data.error), 200);
        return json({ error: `GitHub refused the issue (HTTP ${res.status})${detail ? ": " + detail : ""}` }, 502);
      }
      return json({
        ok: true,
        number: data.number,
        issueUrl: data.html_url || "",
      });
    } catch (err) {
      return json({ error: "GitHub could not be reached" }, 502);
    }
  },
};
