const { createHash } = require('node:crypto');
const { writeFileSync } = require('node:fs');
const lock = require('./package-lock.json');

async function prepare() {
  const dep = lock.packages['node_modules/playwright-core'];
  const url = `https://registry.npmjs.org/playwright-core/-/playwright-core-${dep.version}.tgz`;
  if (dep.version !== '1.65.1' || dep.resolved !== url) {
    throw new Error('The application lockfile and the browser image require the same Playwright release');
  }
  const response = await fetch(url);
  if (!response.ok) throw new Error(`Playwright registry returned ${response.status}`);
  const bytes = Buffer.from(await response.arrayBuffer());
  if ('sha512-' + createHash('sha512').update(bytes).digest('base64') !== dep.integrity) {
    throw new Error('Playwright archive differs from the application lockfile');
  }
  writeFileSync('playwright-core.tgz', bytes);
}

prepare().catch(error => { console.error(error.message); process.exitCode = 1; });
