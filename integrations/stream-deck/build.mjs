import { build } from 'esbuild';
import { readFile, writeFile } from 'node:fs/promises';
await import('./assets.mjs');
await build({ entryPoints: ['src/plugin.js'], bundle: true, platform: 'node', target: 'node20', format: 'cjs', outfile: 'com.fthr.clips.sdPlugin/bin/plugin.cjs' });
const packages = ['@elgato/streamdeck', '@elgato/utils', 'ws', 'zod'];
const notices = [];
for (const pkg of packages) {
  const base = `node_modules/${pkg}`;
  const meta = JSON.parse(await readFile(`${base}/package.json`, 'utf8'));
  let license;
  for (const name of ['LICENSE', 'LICENSE.txt', 'LICENSE.md']) {
    try { license = await readFile(`${base}/${name}`, 'utf8'); break; } catch {}
  }
  if (!license) throw new Error(`Missing license for ${pkg}`);
  notices.push(`${pkg} ${meta.version}\n${license}`);
}
await writeFile('com.fthr.clips.sdPlugin/THIRD_PARTY_NOTICES.txt', notices.join('\n\n----------------------------------------\n\n'));
