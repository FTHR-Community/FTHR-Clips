import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, writeFile, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { BridgeClient, commands } from '../src/bridge.js';
import { Controller, presentation } from '../src/controller.js';
import { registerActions } from '../src/register.js';

const status = { ready: true, capturing: true, recording: 'idle', microphone_muted: null, capabilities: commands };
const key = () => ({ id: 'key', titles: [], alerts: 0, async setState(v) { this.state = v; }, async setTitle(v) { this.titles.push(v); }, async showAlert() { this.alerts++; } });

test('authenticated loopback bridge rediscovers rotating credentials and never retries', async t => {
  const dir = await mkdtemp(join(tmpdir(), 'fthr-companion-'));
  const discoveryPath = join(dir, 'discovery.json');
  const seen = [];
  let token = 'first';
  let reject = false;
  const server = createServer((req, res) => {
    seen.push({ url: req.url, auth: req.headers.authorization });
    assert.equal(req.headers.authorization, `Bearer ${token}`);
    let body = '';
    req.on('data', d => { body += d; });
    req.on('end', () => {
      res.setHeader('Content-Type', 'application/json');
      if (reject) { res.writeHead(409); res.end('{"ok":false}'); return; }
      if (req.method === 'POST') {
        assert.deepEqual(JSON.parse(body), { command: 'save_clip' });
        res.end('{"ok":true,"accepted":true}');
      } else res.end(JSON.stringify(status));
    });
  }).listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(async () => { server.closeAllConnections(); await new Promise(r => server.close(r)); await rm(dir, { recursive: true }); });
  const discover = () => writeFile(discoveryPath, JSON.stringify({ protocol: 1, port: server.address().port, token }));
  await discover();
  const bridge = new BridgeClient({ discoveryPath });
  assert.deepEqual(await bridge.status(), status);
  token = 'rotated'; await discover();
  await bridge.command('save_clip');
  reject = true;
  await assert.rejects(bridge.command('save_clip'));
  assert.equal(seen.length, 3);
  await writeFile(discoveryPath, JSON.stringify({ protocol: 1, port: 80, token: 'x', host: 'remote.example' }));
  const fake = new BridgeClient({ discoveryPath, fetchImpl: async url => {
    assert.equal(url, 'http://127.0.0.1:80/status'); return { ok: true, json: async () => status };
  }});
  await fake.status();
  await writeFile(discoveryPath, '{"protocol":2,"port":65536,"token":"x"}');
  await assert.rejects(fake.status());
});

test('timeouts are finite and malformed acknowledgements are rejected', async t => {
  const dir = await mkdtemp(join(tmpdir(), 'fthr-timeout-'));
  t.after(() => rm(dir, { recursive: true }));
  const discoveryPath = join(dir, 'discovery.json');
  await writeFile(discoveryPath, '{"protocol":1,"port":1234,"token":"x"}');
  const bridge = new BridgeClient({ discoveryPath, fetchImpl: async () => ({ ok: true, json: async () => ({ ok: true }) }) });
  await assert.rejects(bridge.command('save_clip'));
  await assert.rejects(bridge.status());
  let timeoutSeen;
  bridge.fetch = async (_, opts) => { timeoutSeen = opts.signal; throw new Error('Timeout'); };
  await assert.rejects(bridge.status());
  assert.ok(timeoutSeen instanceof AbortSignal);
});

test('live state remains truthful including transitions and idle capture', () => {
  assert.match(presentation('status', null).title, /Offline/);
  assert.equal(presentation('status', { ...status, capturing: false }).title, 'FTHRClips\nIdle');
  for (const phase of ['preparing', 'starting', 'stopping', 'finalizing']) assert.match(presentation('toggle_recording', { ...status, recording: phase }).title.toLowerCase(), new RegExp(phase));
  assert.equal(presentation('toggle_recording', { ...status, recording: 'recording' }).state, 1);
  assert.match(presentation('toggle_recording', { ...status, recording: 'future' }).title, /Unknown/);
});

test('commands are gated, serialized, debounced and acknowledgements never say saved', async () => {
  let now = 1000, count = 0, release;
  let current = status;
  const bridge = { status: async () => current, command: async () => { count++; await new Promise(r => { release = r; }); } };
  const controller = new Controller(bridge, { now: () => now });
  const k = key();
  await controller.appear(k, 'toggle_recording');
  const pending = controller.press(k, 'toggle_recording');
  await new Promise(r => setImmediate(r));
  await controller.press(k, 'toggle_recording');
  release(); await pending;
  await controller.press(k, 'toggle_recording');
  assert.equal(count, 1);
  assert.ok(k.titles.includes('Requested'));
  assert.ok(!k.titles.some(title => /saved|success/i.test(title)));
  now += 1000; current = { ...status, recording: 'finalizing' };
  await controller.press(k, 'toggle_recording');
  assert.equal(count, 1); assert.equal(k.alerts, 1);
  now += 1000; current = { ...status, capabilities: [] };
  await controller.press(k, 'save_clip');
  assert.equal(count, 1); assert.equal(k.alerts, 2);
  bridge.status = async () => { throw new Error('offline'); };
  await controller.poll(); assert.match(k.titles.at(-1), /Offline/);
});

test('SDK action registration maps hyphenated UUIDs to bridge commands', async () => {
  const registered = [], calls = [];
  const controller = Object.fromEntries(['appear', 'disappear', 'press'].map(method => [method, (...args) => calls.push([method, ...args])]));
  registerActions({ SingletonAction: class {}, action: meta => cls => class extends cls { uuid = meta.UUID; }, streamDeck: { actions: { registerAction: x => registered.push(x) } } }, controller);
  assert.equal(registered.length, 5);
  assert.equal(registered[0].uuid, 'com.fthr.clips.save-clip');
  const manifest = JSON.parse(await readFile(new URL('../com.fthr.clips.sdPlugin/manifest.json', import.meta.url), 'utf8'));
  assert.deepEqual(registered.map(x => x.uuid), manifest.Actions.map(x => x.UUID));
  const k = key();
  await registered[0].onWillAppear({ action: k });
  await registered[0].onKeyDown({ action: k });
  registered[0].onWillDisappear({ action: k });
  assert.deepEqual(calls, [['appear', k, 'save_clip'], ['press', k, 'save_clip'], ['disappear', k]]);
});
