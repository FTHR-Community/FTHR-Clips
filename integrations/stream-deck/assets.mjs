// Source for the small, original vector artwork and manifest.
import { mkdir, writeFile } from 'node:fs/promises';
import { Resvg } from '@resvg/resvg-js';
const dir = 'com.fthr.clips.sdPlugin';
await mkdir(`${dir}/imgs`, { recursive: true });
const actions = [
  ['save_clip', 'Save Clip', 'Request a replay clip from the current capture.', '<path d="M25 24h48v34H25zM33 32h32M33 41h23M49 58v12m-10-8 10 10 10-10"/>'],
  ['mark_highlight', 'Mark Highlight', 'Mark a highlight in the current capture.', '<path d="m48 20 8 17 19 3-14 13 4 19-17-9-17 9 4-19-14-13 19-3z"/>'],
  ['toggle_recording', 'Toggle Recording', 'Start or stop recording. Live state comes from FTHRClips.', '<circle cx="48" cy="45" r="22"/><circle cx="48" cy="45" r="10" fill="currentColor" stroke="none"/>'],
  ['save_screenshot', 'Save Screenshot', 'Request a screenshot from the current capture.', '<path d="M21 32h14l5-9h16l5 9h14v34H21z"/><circle cx="48" cy="48" r="12"/>'],
  ['status', 'FTHRClips Status', 'Show connection, capture and recording status. Press to refresh.', '<path d="M22 56h10l8-25 14 38 10-25h10"/>']
];
const svg = (art, color, size = 144) => `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 96 96"><rect width="96" height="96" rx="15" fill="#11191b"/><g color="${color}" stroke="currentColor" stroke-width="4" stroke-linecap="round" stroke-linejoin="round" fill="none">${art}</g></svg>`;
for (const [id,,,art] of actions) {
  await writeFile(`${dir}/imgs/${id}.svg`, svg(art, '#9aafb0'));
  await writeFile(`${dir}/imgs/${id}-active.svg`, svg(art, '#37e7ca'));
}
await writeFile(`${dir}/imgs/plugin.svg`, svg('<path d="M27 70V25h42M27 45h32M48 70V45h21"/>', '#37e7ca', 288));
for (const [suffix, size] of [['', 72], ['@2x', 144]]) await writeFile(`${dir}/imgs/marketplace${suffix}.png`, new Resvg(svg('<path d="M27 70V25h42M27 45h32M48 70V45h21"/>', '#37e7ca', size)).render().asPng());
const manifest = {
  $schema: 'https://schemas.elgato.com/streamdeck/plugins/manifest.json',
  UUID: 'com.fthr.clips', Name: 'FTHRClips', Version: '1.0.0.0', Author: 'FTHR',
  Description: 'Control FTHRClips capture and recording through its local authenticated bridge.',
  Category: 'FTHRClips', CategoryIcon: 'imgs/plugin', Icon: 'imgs/marketplace',
  CodePath: 'bin/plugin.cjs', SDKVersion: 2, Nodejs: { Version: '20' },
  Software: { MinimumVersion: '7.1' }, OS: [{ Platform: 'windows', MinimumVersion: '10' }],
  PropertyInspectorPath: 'inspector.html',
  Actions: actions.map(([id,Name,Tooltip]) => ({
    UUID: `com.fthr.clips.${id.replaceAll('_', '-')}`, Name, Tooltip, Controllers: ['Keypad'],
    Icon: `imgs/${id}`, DisableAutomaticStates: true, UserTitleEnabled: false,
    States: ['', '-active'].map(suffix => ({ Image: `imgs/${id}${suffix}`, TitleAlignment: 'bottom', FontSize: 12 }))
  }))
};
await writeFile(`${dir}/manifest.json`, JSON.stringify(manifest, null, 2) + '\n');
