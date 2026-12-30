import assert from 'node:assert/strict';
import worker, { RUN_TITLE_PREFIX, SERVICE } from '../compute/cloudflare-worker/worker.js';

const API = 'https://mock.github.test';
const REPO = 'example/toyo-icons';
const ZIP = new Uint8Array([0x50, 0x4b, 0x03, 0x04, 1, 2, 3, 4, 5]);
const PNG = new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10, 9, 8, 7, 6]);
const DATA_URL = 'data:image/png;base64,' + Buffer.from(PNG).toString('base64');

class FakeR2 {
  constructor() {
    this.store = new Map();
  }

  async put(key, value, options = {}) {
    const bytes = typeof value === 'string'
      ? new TextEncoder().encode(value)
      : (value instanceof Uint8Array ? value : new Uint8Array(value));
    this.store.set(key, {
      bytes: new Uint8Array(bytes),
      httpMetadata: options.httpMetadata || {},
    });
  }

  async get(key) {
    const row = this.store.get(key);
    if (!row) return null;
    return {
      size: row.bytes.length,
      httpMetadata: row.httpMetadata,
      body: new Blob([row.bytes]).stream(),
      async text() { return new TextDecoder().decode(row.bytes); },
      async arrayBuffer() { return row.bytes.slice().buffer; },
    };
  }

  async delete(key) {
    return this.store.delete(key);
  }
}

function fixture() {
  const control = {
    run: null,
    artifacts: [],
    failDispatch: false,
    calls: [],
  };
  const jsonResponse = (value, status = 200) => new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
  globalThis.fetch = async (input, init = {}) => {
    const url = String(input);
    const method = String(init.method || 'GET').toUpperCase();
    control.calls.push({ url, method, headers: init.headers || {}, body: init.body || '' });
    if (url === `${API}/repos/${REPO}/actions/workflows/icon-compute.yml/dispatches` && method === 'POST') {
      if (control.failDispatch) return jsonResponse({ message: 'Bad credentials' }, 401);
      const body = JSON.parse(init.body);
      assert.equal(body.ref, 'main');
      control.run = {
        id: 101,
        status: 'queued',
        conclusion: null,
        display_title: RUN_TITLE_PREFIX + body.inputs.request_id,
        html_url: 'https://github.test/example/toyo-icons/actions/runs/101',
      };
      return new Response(null, { status: 204 });
    }
    if (url.startsWith(`${API}/repos/${REPO}/actions/workflows/icon-compute.yml/runs?`)) {
      return jsonResponse({ workflow_runs: control.run ? [control.run] : [] });
    }
    if (url === `${API}/repos/${REPO}/actions/runs/101`) {
      return control.run ? jsonResponse(control.run) : jsonResponse({ message: 'Not Found' }, 404);
    }
    if (url === `${API}/repos/${REPO}/actions/runs/101/artifacts?per_page=100`) {
      return jsonResponse({ artifacts: control.artifacts });
    }
    if (url === `${API}/repos/${REPO}/actions/artifacts/202/zip`) {
      return new Response(ZIP.slice(), {
        status: 200,
        headers: { 'Content-Type': 'application/zip', 'Content-Length': String(ZIP.length) },
      });
    }
    throw new Error(`Unexpected fetch: ${method} ${url}`);
  };
  const env = {
    GITHUB_TOKEN: 'test-token-NEVER-LEAK',
    API_KEY: 'test-api-key-NEVER-LEAK',
    GITHUB_REPO: REPO,
    GITHUB_REF: 'main',
    WORKFLOW_FILE: 'icon-compute.yml',
    GITHUB_API_URL: API,
    PUBLIC_BASE_URL: 'https://compute.example',
    ALLOWED_ORIGINS: 'https://ui.yackorder.example',
    ICON_INPUTS: new FakeR2(),
  };
  return { env, control };
}

async function postJob(env, body, apiKey = 'test-api-key-NEVER-LEAK') {
  const headers = { 'Content-Type': 'application/json' };
  if (apiKey !== null) headers.Authorization = `Bearer ${apiKey}`;
  return worker.fetch(new Request('https://compute.example/api/icon-jobs', {
    method: 'POST', headers, body: JSON.stringify(body),
  }), env);
}

let passed = 0;
async function test(name, fn) {
  try {
    await fn();
    passed += 1;
    console.log(`PASS ${name}`);
  } catch (error) {
    console.error(`FAIL ${name}`);
    throw error;
  }
}

await test('health reports the workflow contract without secrets', async () => {
  const { env } = fixture();
  const response = await worker.fetch(new Request('https://compute.example/'), env);
  assert.equal(response.status, 200);
  const data = await response.json();
  assert.equal(data.service, SERVICE);
  assert.equal(data.configured, true);
  assert.equal(data.repository, REPO);
  assert.equal(data.artifactRetentionDays, 7);
  const text = JSON.stringify(data);
  assert.ok(!text.includes('NEVER-LEAK'));
});

await test('POST requires the Worker API key before reading a job payload', async () => {
  const { env, control } = fixture();
  let response = await postJob(env, { sourceUrl: 'https://images.example/a.png' }, null);
  assert.equal(response.status, 401);
  response = await postJob(env, { sourceUrl: 'https://images.example/a.png' }, 'wrong');
  assert.equal(response.status, 401);
  assert.equal(control.calls.length, 0);
});

await test('browser upload stages in R2, dispatches GHA and keeps secrets out of replies', async () => {
  const { env, control } = fixture();
  const response = await postJob(env, {
    image: DATA_URL,
    crop: [0.1, 0.2, 0.8, 0.9],
    label: '  Moonrise  ',
  });
  assert.equal(response.status, 202);
  const data = await response.json();
  const id = data.job.id;
  assert.match(id, /^ic-[0-9a-f]{32}$/);
  assert.deepEqual(data.job, { id, status: 'queued', workflow: 'icon-compute.yml' });
  assert.ok(!JSON.stringify(data).includes(env.API_KEY));
  assert.ok(!JSON.stringify(data).includes(env.GITHUB_TOKEN));
  assert.equal(control.calls.length, 1);
  assert.equal(control.calls[0].method, 'POST');
  assert.equal(control.calls[0].headers.Authorization, `Bearer ${env.GITHUB_TOKEN}`);
  assert.equal(control.calls[0].headers['X-GitHub-Api-Version'], '2022-11-28');
  const dispatched = JSON.parse(control.calls[0].body);
  assert.equal(dispatched.ref, 'main');
  assert.equal(dispatched.inputs.request_id, id);
  assert.equal(dispatched.inputs.crop, '0.1,0.2,0.8,0.9');
  assert.equal(dispatched.inputs.label, 'Moonrise');
  const inputUrl = dispatched.inputs.source_url;
  assert.ok(inputUrl.startsWith(`https://compute.example/api/icon-jobs/${id}/input?token=`));
  assert.ok(!JSON.stringify(data).includes('token='));

  const input = await worker.fetch(new Request(inputUrl), env);
  assert.equal(input.status, 200);
  assert.equal(input.headers.get('Content-Type'), 'image/png');
  assert.deepEqual(new Uint8Array(await input.arrayBuffer()), PNG);
  const wrongToken = inputUrl.replace(/token=.*/, 'token=' + '0'.repeat(48));
  assert.equal((await worker.fetch(new Request(wrongToken), env)).status, 404);
});

await test('status polling maps GitHub run states and returns only its own artifact', async () => {
  const { env, control } = fixture();
  const created = await (await postJob(env, { image: DATA_URL })).json();
  const id = created.job.id;
  let response = await worker.fetch(new Request(`https://compute.example/api/icon-jobs/${id}`), env);
  assert.equal(response.status, 200);
  let data = await response.json();
  assert.equal(data.job.status, 'queued');
  assert.equal(data.job.runId, 101);

  control.run.status = 'in_progress';
  data = await (await worker.fetch(new Request(`https://compute.example/api/icon-jobs/${id}?run_id=101`), env)).json();
  assert.equal(data.job.status, 'running');
  response = await worker.fetch(new Request(`https://compute.example/api/icon-jobs/${id}/result?run_id=101`), env);
  assert.equal(response.status, 409);

  control.artifacts = [{
    id: 999, name: 'icon-result-someone-else', expired: false, size_in_bytes: 4,
  }];
  control.run.status = 'completed';
  control.run.conclusion = 'success';
  data = await (await worker.fetch(new Request(`https://compute.example/api/icon-jobs/${id}`), env)).json();
  assert.equal(data.job.status, 'finalizing');
  assert.equal(data.job.artifact, undefined);

  control.artifacts.push({
    id: 202,
    name: `icon-result-${id}`,
    expired: false,
    size_in_bytes: ZIP.length,
    expires_at: '2027-01-05T00:00:00Z',
  });
  response = await worker.fetch(new Request(`https://compute.example/api/icon-jobs/${id}?run_id=101`), env);
  data = await response.json();
  assert.equal(data.job.status, 'completed');
  assert.equal(data.job.artifact.name, `icon-result-${id}`);
  assert.equal(data.job.artifact.downloadUrl, `/api/icon-jobs/${id}/result?run_id=101`);
  assert.ok(!JSON.stringify(data).includes(env.GITHUB_TOKEN));
  // A terminal successful poll removes the staged private input.
  assert.equal([...env.ICON_INPUTS.store.keys()].length, 0);
});

await test('result endpoint streams the GitHub artifact ZIP and enforces run ownership', async () => {
  const { env, control } = fixture();
  const id = (await (await postJob(env, { sourceUrl: 'https://images.example/source.png' })).json()).job.id;
  control.run.status = 'completed';
  control.run.conclusion = 'success';
  control.artifacts = [{ id: 202, name: `icon-result-${id}`, expired: false, size_in_bytes: ZIP.length }];
  let response = await worker.fetch(new Request(`https://compute.example/api/icon-jobs/${id}/result?run_id=101`), env);
  assert.equal(response.status, 200);
  assert.equal(response.headers.get('Content-Type'), 'application/zip');
  assert.equal(response.headers.get('Cache-Control'), 'no-store');
  assert.match(response.headers.get('Content-Disposition'), /^attachment; filename="ic-[0-9a-f]{32}-icons\.zip"$/);
  assert.deepEqual(new Uint8Array(await response.arrayBuffer()), ZIP);
  const artifactCalls = control.calls.filter((c) => c.url.includes('/actions/artifacts/202/zip'));
  assert.equal(artifactCalls.length, 1);
  assert.equal(artifactCalls[0].headers.Authorization, `Bearer ${env.GITHUB_TOKEN}`);

  const otherId = 'ic-' + '0'.repeat(32);
  assert.notEqual(otherId, id);
  response = await worker.fetch(new Request(`https://compute.example/api/icon-jobs/${otherId}/result?run_id=101`), env);
  assert.equal(response.status, 404);
});

await test('sourceUrl jobs work without R2 and preserve validated inputs', async () => {
  const { env, control } = fixture();
  delete env.ICON_INPUTS;
  const response = await postJob(env, {
    sourceUrl: 'https://images.example/source.png?edition=2#fragment',
    crop: [0, 0.1, 1, 0.9],
    label: '<b>not html, just a label</b>',
  });
  assert.equal(response.status, 202);
  const dispatched = JSON.parse(control.calls[0].body);
  assert.equal(dispatched.inputs.source_url, 'https://images.example/source.png?edition=2');
  assert.equal(dispatched.inputs.crop, '0,0.1,1,0.9');
});

await test('failed dispatch is reported and removes staged input', async () => {
  const { env, control } = fixture();
  control.failDispatch = true;
  const response = await postJob(env, { image: DATA_URL });
  assert.equal(response.status, 502);
  const data = await response.json();
  assert.match(data.error, /token|workflow dispatch/i);
  assert.ok(!JSON.stringify(data).includes(env.GITHUB_TOKEN));
  assert.equal([...env.ICON_INPUTS.store.keys()].length, 0);
});

await test('input validation fails closed with useful 4xx responses', async () => {
  const { env } = fixture();
  for (const body of [
    {},
    { image: DATA_URL, sourceUrl: 'https://images.example/a.png' },
    { image: 'data:text/html;base64,PGgxPm5vPC9oMT4=' },
    { image: DATA_URL, crop: [0.9, 0, 0.1, 1] },
    { image: DATA_URL, crop: [0, 0, 1, '1'] },
    { sourceUrl: 'http://images.example/a.png' },
    { sourceUrl: 'https://user:pass@images.example/a.png' },
  ]) {
    const response = await postJob(env, body);
    assert.ok(response.status >= 400 && response.status < 500, JSON.stringify(body));
  }
  delete env.ICON_INPUTS;
  assert.equal((await postJob(env, { image: DATA_URL })).status, 503);
  assert.equal((await worker.fetch(new Request('https://compute.example/nope'), env)).status, 404);
});

await test('CORS preflight and responses honour the configured website origin', async () => {
  const { env } = fixture();
  let response = await worker.fetch(new Request('https://compute.example/api/icon-jobs', {
    method: 'OPTIONS',
    headers: { Origin: 'https://ui.yackorder.example' },
  }), env);
  assert.equal(response.status, 204);
  assert.equal(response.headers.get('Access-Control-Allow-Origin'), 'https://ui.yackorder.example');
  assert.match(response.headers.get('Access-Control-Allow-Headers'), /Authorization/);

  response = await worker.fetch(new Request('https://compute.example/', {
    headers: { Origin: 'https://ui.yackorder.example' },
  }), env);
  assert.equal(response.headers.get('Access-Control-Allow-Origin'), 'https://ui.yackorder.example');
  assert.equal(response.headers.get('Vary'), 'Origin');
  response = await worker.fetch(new Request('https://compute.example/', {
    headers: { Origin: 'https://untrusted.example' },
  }), env);
  assert.equal(response.headers.get('Access-Control-Allow-Origin'), null);
});

console.log(`${passed}/${passed} passed`);
