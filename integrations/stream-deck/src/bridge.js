import { readFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { join } from 'node:path';

export const commands = ['save_clip', 'mark_highlight', 'toggle_recording', 'save_screenshot'];

export class BridgeClient {
  constructor({ discoveryPath = join(homedir(), '.fthr', 'stream-deck-bridge.json'), timeoutMs = 1500, fetchImpl = fetch } = {}) {
    this.discoveryPath = discoveryPath;
    this.timeoutMs = timeoutMs;
    this.fetch = fetchImpl;
  }

  async request(path, command) {
    // Discovery is intentionally reread for every request: host restarts rotate credentials.
    const raw = await readFile(this.discoveryPath, 'utf8');
    if (raw.length > 16384) throw new Error('Invalid bridge discovery');
    const info = JSON.parse(raw);
    if (info.protocol !== 1 || !Number.isInteger(info.port) || info.port < 1 || info.port > 65535 ||
        typeof info.token !== 'string' || !info.token.length || info.token.length > 4096 || /[\r\n]/.test(info.token)) {
      throw new Error('Invalid bridge discovery');
    }
    const response = await this.fetch(`http://127.0.0.1:${info.port}${path}`, {
      method: command ? 'POST' : 'GET',
      headers: { Authorization: `Bearer ${info.token}`, ...(command ? { 'Content-Type': 'application/json' } : {}) },
      ...(command ? { body: JSON.stringify({ command }) } : {}),
      signal: AbortSignal.timeout(this.timeoutMs), redirect: 'error'
    });
    if (!response.ok) throw new Error('Bridge request rejected');
    return response.json();
  }

  async status() {
    const data = await this.request('/status');
    if (typeof data.ready !== 'boolean' || typeof data.capturing !== 'boolean' || typeof data.recording !== 'string' ||
        !Array.isArray(data.capabilities) || !data.capabilities.every(x => typeof x === 'string') ||
        (data.microphone_muted !== null && typeof data.microphone_muted !== 'boolean')) throw new Error('Invalid bridge status');
    return data;
  }

  async command(command) {
    if (!commands.includes(command)) throw new Error('Unsupported command');
    const data = await this.request('/command', command);
    if (data.ok !== true || data.accepted !== true) throw new Error('Command not accepted');
  }
}
