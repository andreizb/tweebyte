const { randomBytes } = require('node:crypto');
const { chromium } = require('./package');

async function journey() {
  const origin = 'http://127.0.0.1';
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext({ baseURL: origin });
    await context.route('**/*', route =>
      new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
    const page = await context.newPage();
    const config = await (await page.request.get('/assets/config.json')).json();
    if (config.useMock !== false) throw new Error('Expected the production API configuration');
    await page.goto('/register');
    await page.getByRole('heading', { name: 'Create your account' }).waitFor();
    await page.locator('input[formcontrolname="userName"]').fill('phasebrowser');
    await page.getByLabel('Email').fill('phasebrowser@example.invalid');
    await page.getByLabel('Password').fill('Tb1!' + randomBytes(12).toString('hex'));
    await page.locator('input[formcontrolname="birthDate"]').fill('1990-01-01');
    const [signUp] = await Promise.all([
      page.waitForResponse(r => r.url() === origin + '/user-service/auth/register' && r.request().method() === 'POST'),
      page.getByRole('button', { name: 'Create account' }).click()
    ]);
    if (signUp.status() !== 200 || signUp.fromServiceWorker()) throw new Error(`Registration HTTP ${signUp.status()}`);
    await page.waitForURL('**/home');
    await page.goto('/compose');
    const content = 'Browser qualification post #phasebrowser';
    await page.getByLabel('Compose a new post').fill(content);
    const [created] = await Promise.all([
      page.waitForResponse(r => r.url().startsWith(origin + '/tweet-service/tweets/') && r.request().method() === 'POST'),
      page.getByRole('main').getByRole('button', { name: 'Post', exact: true }).click()
    ]);
    if (created.status() !== 200 || created.fromServiceWorker()) throw new Error(`Create tweet HTTP ${created.status()}`);
    const { id } = await created.json();
    if (!/^[\da-f-]{36}$/i.test(id)) throw new Error('Created tweet has no identifier');
    const owner = new URL(created.url()).pathname.split('/').pop();
    await page.waitForURL('**/home');
    await page.goto('/tweet/' + id);
    await page.getByRole('heading', { name: 'Post', exact: true }).waitFor();
    await page.locator('article').filter({ hasText: content }).first().waitFor();
    console.log(JSON.stringify({ playwright: require('./package/package.json').version, chromium: browser.version(),
      registration: signUp.status(), creation: created.status(), owner, tweet: id, reloaded: true }));
  } finally {
    await browser.close();
  }
}

journey().catch(error => { console.error(error.message); process.exitCode = 1; });
