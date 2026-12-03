import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, writeFile, readFile, rm, symlink } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { request } from 'node:http';
import { startCaptureSite } from './capture-site.mjs';

async function fixture() {
  const root = await mkdtemp(join(tmpdir(), 'mines-capture-site-'));
  const source = join(root, 'dist'), snapshot = join(root, 'snapshot');
  await mkdir(join(source, 'assets'), { recursive: true });
  await writeFile(join(source, 'index.html'), '<!doctype html><main>Original Mines</main>');
  await writeFile(join(source, 'assets/app.js'), 'console.log("frozen");');
  await writeFile(join(source, 'assets/app.css'), 'body { color: purple; }');
  await writeFile(join(source, 'assets/font.woff2'), Buffer.from([0, 1, 2, 3]));
  return { root, source, snapshot };
}

const rawRequest = (url, path, method = 'GET') => new Promise((fulfill, reject) => {
  const target = new URL(url);
  const req = request({ hostname: target.hostname, port: target.port, path, method }, (res) => {
    const chunks = [];
    res.on('data', (chunk) => chunks.push(chunk));
    res.on('end', () => fulfill({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks).toString() }));
  });
  req.on('error', reject); req.end();
});

async function startOrSkip(t, directories) {
  try { return await startCaptureSite({ sourceDirectory: directories.source, snapshotDirectory: directories.snapshot }); }
  catch (error) {
    if (['EPERM', 'EACCES'].includes(error.code)) { t.skip('Sandbox does not permit a local HTTP bind.'); return null; }
    throw error;
  }
}

test('snapshot copying rejects source symlinks and preserves existing snapshots', async (t) => {
  const paths = await fixture();
  try {
    await symlink(join(paths.source, 'assets/app.js'), join(paths.source, 'linked.js'));
    await assert.rejects(startCaptureSite({ sourceDirectory: paths.source, snapshotDirectory: paths.snapshot }), /Symlinks/);
    await rm(join(paths.source, 'linked.js'));
    const site = await startOrSkip(t, paths);
    if (!site) return;
    const digest = site.digest;
    assert.match(digest, /^[0-9a-f]{64}$/);
    await writeFile(join(paths.source, 'assets/app.js'), 'changed source');
    assert.equal((await rawRequest(site.url, '/assets/app.js')).body, 'console.log("frozen");');
    await site.close();
    const resumed = await startOrSkip(t, paths);
    if (!resumed) return;
    try {
      assert.equal(resumed.digest, digest);
      assert.equal((await readFile(join(paths.snapshot, 'assets/app.js'), 'utf8')), 'console.log("frozen");');
    } finally { await resumed.close(); }
  } finally { await rm(paths.root, { recursive: true, force: true }); }
});

test('static server supports routes, assets, MIME, HEAD and immutable bytes', async (t) => {
  const paths = await fixture();
  let site;
  try {
    site = await startOrSkip(t, paths); if (!site) return;
    const index = await rawRequest(site.url, '/mines');
    assert.equal(index.status, 200); assert.match(index.headers['content-type'], /text\/html/);
    assert.match(index.body, /Original Mines/);
    assert.equal((await rawRequest(site.url, '/')).body, index.body);
    assert.match((await rawRequest(site.url, '/assets/app.js')).headers['content-type'], /javascript/);
    assert.match((await rawRequest(site.url, '/assets/app.css')).headers['content-type'], /text\/css/);
    assert.equal((await rawRequest(site.url, '/assets/font.woff2')).headers['content-type'], 'font/woff2');
    const head = await rawRequest(site.url, '/assets/app.js', 'HEAD');
    assert.equal(head.status, 200); assert.equal(head.body, ''); assert.ok(Number(head.headers['content-length']) > 0);
    assert.equal((await rawRequest(site.url, '/assets/missing.js')).status, 404);
    assert.equal((await rawRequest(site.url, '/assets/missing')).status, 404);
    assert.equal((await rawRequest(site.url, '/mines', 'POST')).status, 405);
    for (const path of ['/../secret', '/%2e%2e/secret', '/assets/%2e%2e/secret', '/%252e%252e/secret', '/assets%5c..%5csecret']) {
      assert.equal((await rawRequest(site.url, path)).status, 403);
    }
    await writeFile(join(paths.snapshot, 'assets/app.js'), 'changed disk after start');
    assert.equal((await rawRequest(site.url, '/assets/app.js')).body, 'console.log("frozen");');
  } finally { await site?.close(); await rm(paths.root, { recursive: true, force: true }); }
});

test('digest depends on filenames and bytes but not source directory location', async (t) => {
  const first = await fixture(), second = await fixture();
  let one, two, three;
  try {
    one = await startOrSkip(t, first); if (!one) return;
    two = await startOrSkip(t, second); if (!two) return;
    assert.equal(one.digest, two.digest);
    await writeFile(join(second.source, 'assets/extra.css'), 'extra');
    three = await startCaptureSite({ sourceDirectory: second.source, snapshotDirectory: join(second.root, 'another') });
    assert.notEqual(three.digest, one.digest);
  } finally {
    await Promise.all([one?.close(), two?.close(), three?.close()]);
    await rm(first.root, { recursive: true, force: true }); await rm(second.root, { recursive: true, force: true });
  }
});

test('resume rejects symlinks introduced into a preserved snapshot', async (t) => {
  const paths = await fixture();
  let site;
  try {
    site = await startOrSkip(t, paths); if (!site) return;
    await site.close();
    await symlink(join(paths.source, 'assets/app.js'), join(paths.snapshot, 'assets/linked.js'));
    await assert.rejects(startCaptureSite({ sourceDirectory: paths.source, snapshotDirectory: paths.snapshot }), /Symlinks/);
  } finally { await site?.close(); await rm(paths.root, { recursive: true, force: true }); }
});
