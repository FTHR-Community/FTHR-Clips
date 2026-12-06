import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { fileURLToPath } from 'node:url';
import { WebSocketServer } from 'ws';

test('bundled official SDK starts, registers and renders a key via Stream Deck events', { timeout: 8000 }, async t => {
  const server = new WebSocketServer({ host: '127.0.0.1', port: 0 });
  await once(server, 'listening');
  const child = spawn(process.execPath, ['bin/plugin.cjs', '-port', String(server.address().port), '-pluginUUID', 'test-plugin', '-registerEvent', 'registerPlugin', '-info', JSON.stringify({ application: { version: '7.1.0', platform: 'windows', language: 'en' }, plugin: { uuid: 'com.fthr.clips', version: '1.0.0.0' }, devices: [{ id: 'deck', name: 'Test Deck', type: 0, size: { columns: 5, rows: 3 } }] })], {
    cwd: fileURLToPath(new URL('../com.fthr.clips.sdPlugin/', import.meta.url)), stdio: 'pipe'
  });
  let stderr = '';
  child.stderr.on('data', d => { stderr += d; });
  t.after(async () => { child.kill(); for (const client of server.clients) client.terminate(); await new Promise(r => server.close(r)); });
  const [socket] = await Promise.race([once(server, 'connection'), once(child, 'exit').then(([code]) => { throw new Error(`Bundle exited ${code}: ${stderr}`); })]);
  const [registration] = await once(socket, 'message');
  assert.deepEqual(JSON.parse(registration), { event: 'registerPlugin', uuid: 'test-plugin' });
  const title = new Promise(resolve => { socket.on('message', data => { const message = JSON.parse(data); if (message.event === 'setTitle') resolve(message); }); });
  socket.send(JSON.stringify({ event: 'willAppear', action: 'com.fthr.clips.save-clip', context: 'key', device: 'deck', payload: { controller: 'Keypad', settings: {}, coordinates: { column: 0, row: 0 }, state: 0, isInMultiAction: false } }));
  const message = await title;
  assert.equal(message.context, 'key');
  assert.equal(message.payload.title, 'Save Clip\nOffline');
});
