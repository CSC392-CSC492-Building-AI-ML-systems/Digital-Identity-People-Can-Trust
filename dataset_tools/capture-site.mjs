import { createServer } from 'node:http';
import { createHash } from 'node:crypto';
import { lstat, readdir, readFile, mkdir, mkdtemp, copyFile, rename, rm } from 'node:fs/promises';
import { resolve, join, dirname, basename, extname, relative, sep } from 'node:path';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.woff2': 'font/woff2',
  '.woff': 'font/woff',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.json': 'application/json; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
};

async function directoryFiles(root) {
  const rootStat = await lstat(root);
  if (!rootStat.isDirectory() || rootStat.isSymbolicLink()) throw new Error(`Capture site must be a real directory: ${root}`);
  const files = [];
  async function visit(folder, prefix = '') {
    const entries = (await readdir(folder, { withFileTypes: true })).sort((a, b) => a.name < b.name ? -1 : a.name > b.name ? 1 : 0);
    for (const entry of entries) {
      const filename = join(folder, entry.name), name = prefix ? `${prefix}/${entry.name}` : entry.name;
      const stat = await lstat(filename);
      if (stat.isSymbolicLink()) throw new Error(`Symlinks are not allowed in capture sites: ${name}`);
      if (stat.isDirectory()) await visit(filename, name);
      else if (stat.isFile()) files.push({ name, filename });
      else throw new Error(`Unsupported capture-site entry: ${name}`);
    }
  }
  await visit(root);
  return files.sort((a, b) => a.name < b.name ? -1 : a.name > b.name ? 1 : 0);
}

async function ensureSnapshot(source, snapshot) {
  try {
    await lstat(snapshot);
    // Resume preserves the first snapshot rather than copying changed sources.
    return;
  } catch (error) { if (error.code !== 'ENOENT') throw error; }
  const relation = relative(source, snapshot);
  if (relation === '' || (!relation.startsWith(`..${sep}`) && relation !== '..' && !relation.startsWith(sep))) {
    throw new Error('Snapshot directory must be outside the source directory.');
  }
  const files = await directoryFiles(source);
  if (!files.some((file) => file.name === 'index.html')) throw new Error('Capture source has no index.html. Build the frontend first.');
  await mkdir(dirname(snapshot), { recursive: true });
  const temporary = await mkdtemp(join(dirname(snapshot), `.${basename(snapshot)}.tmp-`));
  try {
    for (const file of files) {
      const destination = join(temporary, ...file.name.split('/'));
      await mkdir(dirname(destination), { recursive: true });
      await copyFile(file.filename, destination);
    }
    await rename(temporary, snapshot);
  } catch (error) {
    await rm(temporary, { recursive: true, force: true });
    throw error;
  }
}

/**
 * Freeze a production build once, then serve only those immutable bytes locally.
 *
 * Paths and bytes are hashed with explicit lengths, in sorted relative-path order.
 * The HTTP handler serves an in-memory file map, so neither request paths nor
 * changes to the source/snapshot files can reach arbitrary filesystem content.
 */
export async function startCaptureSite({ sourceDirectory, snapshotDirectory }) {
  if (typeof sourceDirectory !== 'string' || !sourceDirectory || typeof snapshotDirectory !== 'string' || !snapshotDirectory) {
    throw new TypeError('sourceDirectory and snapshotDirectory are required.');
  }
  const source = resolve(sourceDirectory), snapshot = resolve(snapshotDirectory);
  await ensureSnapshot(source, snapshot);
  const files = await directoryFiles(snapshot), content = new Map(), hash = createHash('sha256');
  for (const file of files) {
    const bytes = await readFile(file.filename), encodedName = Buffer.from(file.name);
    const lengths = Buffer.alloc(16);
    lengths.writeBigUInt64BE(BigInt(encodedName.length), 0);
    lengths.writeBigUInt64BE(BigInt(bytes.length), 8);
    hash.update(lengths).update(encodedName).update(bytes);
    content.set(file.name, bytes);
  }
  if (!content.has('index.html')) throw new Error('Capture snapshot has no index.html.');
  const digest = hash.digest('hex');
  const server = createServer((request, response) => {
    if (!['GET', 'HEAD'].includes(request.method)) {
      response.writeHead(405, { Allow: 'GET, HEAD' }); response.end(); return;
    }
    let pathname;
    try {
      const raw = (request.url ?? '/').split('?')[0];
      if (!raw.startsWith('/') || raw.startsWith('//')) throw new Error('Invalid URL');
      pathname = decodeURIComponent(raw);
      if (pathname.includes('\\') || pathname.includes('\0') || /%[0-9a-f]{2}/i.test(pathname) ||
          pathname.split('/').some((part) => part === '.' || part === '..' || part.startsWith('.'))) {
        response.writeHead(403); response.end(); return;
      }
    } catch { response.writeHead(400); response.end(); return; }
    const name = pathname.replace(/^\/+/, '');
    const routeFallback = !extname(name) && !name.startsWith('assets/') && name !== 'assets';
    const selected = content.has(name) ? name : routeFallback ? 'index.html' : null;
    const type = selected && MIME[extname(selected).toLowerCase()];
    if (!selected || !type) { response.writeHead(404); response.end(); return; }
    const body = content.get(selected);
    response.writeHead(200, {
      'Content-Type': type,
      'Content-Length': body.length,
      'Cache-Control': selected === 'index.html' ? 'no-store' : 'public, max-age=31536000, immutable',
      'X-Content-Type-Options': 'nosniff',
    });
    response.end(request.method === 'HEAD' ? undefined : body);
  });
  await new Promise((fulfill, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => { server.off('error', reject); fulfill(); });
  });
  let closing;
  return {
    url: `http://127.0.0.1:${server.address().port}`,
    digest,
    close: () => {
      closing ??= new Promise((fulfill, reject) => {
        server.close((error) => error ? reject(error) : fulfill());
        server.closeIdleConnections?.();
      });
      return closing;
    },
  };
}
