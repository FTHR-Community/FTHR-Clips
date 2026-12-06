export const labels = { save_clip: 'Save Clip', mark_highlight: 'Highlight', toggle_recording: 'Record', save_screenshot: 'Screenshot', status: 'FTHRClips' };

export function presentation(command, status) {
  if (!status) return { title: `${labels[command]}\nOffline`, state: 0 };
  if (!status.ready) return { title: `${labels[command]}\nNot ready`, state: 0 };
  if (command !== 'status' && !status.capabilities.includes(command)) return { title: `${labels[command]}\nUnavailable`, state: 0 };
  const recording = ['recording', 'active'].includes(status.recording.toLowerCase());
  if (command === 'toggle_recording') {
    const idle = ['idle', 'stopped', 'inactive'].includes(status.recording.toLowerCase());
    const transitions = { preparing: 'Preparing', starting: 'Starting', stopping: 'Stopping', finalizing: 'Finalizing' };
    return { title: recording ? 'Recording\nStop' : idle ? 'Record\nStart' : `Record\n${transitions[status.recording] || 'Unknown'}`, state: recording ? 1 : 0 };
  }
  const phase = { preparing: 'Preparing', starting: 'Starting', stopping: 'Stopping', finalizing: 'Finalizing' }[status.recording];
  return { title: `${labels[command]}\n${phase || (recording ? 'Recording' : status.capturing ? 'Capturing' : 'Idle')}`, state: status.capturing || recording ? 1 : 0 };
}

export class Controller {
  constructor(bridge, { now = Date.now, debounceMs = 700 } = {}) {
    this.bridge = bridge;
    this.now = now;
    this.debounceMs = debounceMs;
    this.status = null;
    this.keys = new Map();
    this.busy = false;
    this.polling = null;
    this.lastPress = -Infinity;
  }
  async render() {
    await Promise.allSettled([...this.keys.values()].map(async ({ key, command }) => {
      const p = presentation(command, this.status);
      await key.setState(p.state);
      await key.setTitle(p.title);
    }));
  }
  async appear(key, command) {
    this.keys.set(key.id, { key, command });
    await this.render();
    await this.poll();
  }
  disappear(key) { this.keys.delete(key.id); }
  poll() {
    if (this.polling) return this.polling;
    this.polling = (async () => {
      try { this.status = await this.bridge.status(); }
      catch { this.status = null; }
      await this.render();
    })().finally(() => { this.polling = null; });
    return this.polling;
  }
  async press(key, command) {
    // Drop overlapping/rapid presses globally, including the same toggle on other keys.
    if (this.busy || this.now() - this.lastPress < this.debounceMs) return;
    this.busy = true;
    this.lastPress = this.now();
    try {
      await this.poll();
      if (command === 'status') return;
      if (!this.status?.ready || !this.status.capabilities.includes(command)) {
        await key.showAlert(); return;
      }
      if (command === 'toggle_recording' && !['idle', 'recording'].includes(this.status.recording)) {
        await key.showAlert(); return;
      }
      await this.bridge.command(command);
      // An HTTP acknowledgement is dispatch acceptance, never proof of a saved file.
      await key.setTitle('Requested');
      await this.poll();
    } catch {
      this.status = null;
      await this.render();
      await key.showAlert();
    } finally { this.busy = false; }
  }
}
