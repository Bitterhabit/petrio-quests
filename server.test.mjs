import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const port = 19000 + Math.floor(Math.random() * 1000);
const dataDir = await mkdtemp(join(tmpdir(), 'petrio-quests-'));
const child = spawn(process.execPath, ['server.mjs'], {
  cwd: new URL('.', import.meta.url),
  env: { ...process.env, QUESTS_HOST: '127.0.0.1', QUESTS_PORT: String(port), QUESTS_DATA_DIR: dataDir },
  stdio: 'ignore'
});
const base = `http://127.0.0.1:${port}`;

async function waitForServer() {
  for (let i = 0; i < 50; i++) {
    try { if ((await fetch(`${base}/api/v1/health`)).ok) return; } catch {}
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error('API did not start');
}

test('quest API creates, lists, updates, deletes and persists quests', async t => {
  t.after(async () => { child.kill(); await rm(dataDir, { recursive: true, force: true }); });
  await waitForServer();

  let response = await fetch(`${base}/api/v1/quests`, {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ title: 'Take the bins out', date: '2026-12-08', difficulty: 'squire', xp: 10, source: 'alfie' })
  });
  assert.equal(response.status, 201);
  const created = (await response.json()).quest;
  assert.equal(created.status, 'active');
  assert.equal(created.source, 'alfie');

  response = await fetch(`${base}/api/v1/quests?from=2026-12-08&to=2026-12-08`);
  assert.equal((await response.json()).quests.length, 1);

  response = await fetch(`${base}/api/v1/quests/${created.id}`, {
    method: 'PATCH', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ status: 'completed' })
  });
  assert.equal(response.status, 200);
  assert.ok((await response.json()).quest.completed_at);

  response = await fetch(`${base}/api/v1/quests`, {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ title: 'Start a daily meditation routine', date: '2026-12-08', difficulty: 'knight', xp: 30, status: 'pending', source: 'alfie' })
  });
  assert.equal((await response.json()).quest.status, 'pending');

  response = await fetch(`${base}/api/v1/quests`, {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ title: 'Invalid date', date: '2026-02-31' })
  });
  assert.equal(response.status, 400);

  response = await fetch(`${base}/api/v1/quests/${created.id}`, { method: 'DELETE' });
  assert.equal(response.status, 200);
  response = await fetch(`${base}/api/v1/quests`);
  assert.equal((await response.json()).quests.length, 1);
  const disk = JSON.parse(await readFile(join(dataDir, 'quests.json'), 'utf8'));
  assert.equal(disk.quests.length, 1);
});
