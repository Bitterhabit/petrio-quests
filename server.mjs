import http from 'node:http';
import { readFile, mkdir, rename, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { randomUUID, timingSafeEqual } from 'node:crypto';
import { fileURLToPath } from 'node:url';

const ROOT = dirname(fileURLToPath(import.meta.url));
const HOST = process.env.QUESTS_HOST || '127.0.0.1';
const PORT = Number(process.env.QUESTS_PORT || 8782);
const DATA_DIR = process.env.QUESTS_DATA_DIR || join(ROOT, 'data');
const DATA_FILE = join(DATA_DIR, 'quests.json');
const API_TOKEN = process.env.QUESTS_API_TOKEN || '';
const MAX_BODY = 64 * 1024;

let store = { version: 1, quests: [] };
let writeQueue = Promise.resolve();

function send(res, status, body) {
  res.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
    'x-content-type-options': 'nosniff'
  });
  res.end(JSON.stringify(body));
}
function validDate(value) {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.valueOf()) && parsed.toISOString().slice(0, 10) === value;
}
function cleanText(value, max = 180) {
  return typeof value === 'string' ? value.trim().slice(0, max) : '';
}
async function persist() {
  const payload = JSON.stringify(store, null, 2) + '\n';
  const temp = `${DATA_FILE}.${process.pid}.tmp`;
  await mkdir(DATA_DIR, { recursive: true });
  await writeFile(temp, payload, { mode: 0o600 });
  await rename(temp, DATA_FILE);
}
function save() {
  writeQueue = writeQueue.then(persist);
  return writeQueue;
}
async function readBody(req) {
  let raw = '';
  for await (const chunk of req) {
    raw += chunk;
    if (raw.length > MAX_BODY) throw Object.assign(new Error('Request body too large'), { status: 413 });
  }
  try { return raw ? JSON.parse(raw) : {}; }
  catch { throw Object.assign(new Error('Request body must be valid JSON'), { status: 400 }); }
}
function authorized(req) {
  if (!API_TOKEN) return true;
  const supplied = (req.headers.authorization || '').replace(/^Bearer\s+/i, '');
  const a = Buffer.from(supplied);
  const b = Buffer.from(API_TOKEN);
  return a.length === b.length && timingSafeEqual(a, b);
}
function normalizeQuest(input, existing = {}) {
  const title = input.title === undefined ? existing.title : cleanText(input.title);
  const date = input.date === undefined ? existing.date : input.date;
  const difficulty = input.difficulty === undefined ? (existing.difficulty || 'squire') : input.difficulty;
  const xp = input.xp === undefined ? (existing.xp ?? 10) : input.xp;
  const status = input.status === undefined ? (existing.status || 'active') : input.status;
  if (!title || title.length > 180) throw Object.assign(new Error('title is required (1–180 characters)'), { status: 400 });
  if (!validDate(date)) throw Object.assign(new Error('date must use YYYY-MM-DD'), { status: 400 });
  if (!['squire', 'knight', 'dragon'].includes(difficulty)) throw Object.assign(new Error('difficulty must be squire, knight, or dragon'), { status: 400 });
  if (!Number.isInteger(xp) || xp < 1 || xp > 500) throw Object.assign(new Error('xp must be an integer from 1 to 500'), { status: 400 });
  if (!['pending', 'active', 'completed'].includes(status)) throw Object.assign(new Error('status must be pending, active, or completed'), { status: 400 });
  const now = new Date().toISOString();
  return {
    ...existing,
    title, date, difficulty, xp, status,
    source: input.source === undefined ? (existing.source || 'manual') : cleanText(input.source, 40),
    journal_ref: input.journal_ref === undefined ? (existing.journal_ref || null) : cleanText(input.journal_ref, 500) || null,
    created_at: existing.created_at || now,
    updated_at: now,
    completed_at: status === 'completed' ? (existing.completed_at || now) : null
  };
}

async function load() {
  try {
    const parsed = JSON.parse(await readFile(DATA_FILE, 'utf8'));
    if (parsed?.version === 1 && Array.isArray(parsed.quests)) store = parsed;
    else throw new Error('Unsupported quest data format');
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
    await persist();
  }
}

const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, `http://${req.headers.host || 'localhost'}`);
    if (url.pathname === '/api/v1/health' && req.method === 'GET') return send(res, 200, { ok: true, service: 'petrio-quests', version: 1 });
    if (!url.pathname.startsWith('/api/v1/')) return send(res, 404, { error: 'Not found' });
    if (!authorized(req)) return send(res, 401, { error: 'Unauthorized' });

    if (url.pathname === '/api/v1/quests' && req.method === 'GET') {
      const from = url.searchParams.get('from');
      const to = url.searchParams.get('to');
      if ((from && !validDate(from)) || (to && !validDate(to))) return send(res, 400, { error: 'from and to must use YYYY-MM-DD' });
      const quests = store.quests.filter(q => (!from || q.date >= from) && (!to || q.date <= to));
      return send(res, 200, { quests });
    }
    if (url.pathname === '/api/v1/quests' && req.method === 'POST') {
      const body = await readBody(req);
      const quest = { id: randomUUID(), ...normalizeQuest(body) };
      store.quests.push(quest);
      await save();
      return send(res, 201, { quest });
    }
    const match = url.pathname.match(/^\/api\/v1\/quests\/([a-f0-9-]{36})$/i);
    if (match) {
      const index = store.quests.findIndex(q => q.id === match[1]);
      if (index < 0) return send(res, 404, { error: 'Quest not found' });
      if (req.method === 'PATCH') {
        const body = await readBody(req);
        store.quests[index] = { id: match[1], ...normalizeQuest(body, store.quests[index]) };
        await save();
        return send(res, 200, { quest: store.quests[index] });
      }
      if (req.method === 'DELETE') {
        const [quest] = store.quests.splice(index, 1);
        await save();
        return send(res, 200, { deleted: true, id: quest.id });
      }
    }
    return send(res, 405, { error: 'Method not allowed' });
  } catch (error) {
    return send(res, error.status || 500, { error: error.status ? error.message : 'Internal server error' });
  }
});

load().then(() => server.listen(PORT, HOST, () => {
  console.log(`Petrio Quests API listening on http://${HOST}:${PORT}`);
  if (!API_TOKEN && HOST !== '127.0.0.1' && HOST !== '::1' && HOST !== 'localhost') {
    console.warn('WARNING: API is exposed beyond localhost without a bearer token.');
  }
})).catch(error => {
  console.error('Failed to load quest store:', error);
  process.exitCode = 1;
});
