// The deployment supplies the normal test sign-in step only. Never import a profile.
const {observe} = require('./ten_browser.cjs');

async function review(spec, chromium, login) {
  const origin = new URL(spec.origin);
  if (origin.origin !== spec.origin ||
      (origin.protocol !== 'https:' && !(origin.hostname === '127.0.0.1' &&
          process.env.MARS_TEST_LOOPBACK === '1' && origin.protocol === 'http:')))
    throw Error('invalid reviewer origin');
  if (spec.url && !spec.url.startsWith(spec.origin + '/coforge/qa/results?batch='))
    throw Error('invalid results page');
  const browser = await chromium.launch({headless:true, executablePath:spec.chromium, timeout:6000});
  try {
    const context = await browser.newContext({serviceWorkers:'block', acceptDownloads:false});
    try {
      context.setDefaultTimeout(4000);
      const page = await context.newPage();
      let timer;
      try {
        await Promise.race([
          login(page, spec.origin),
          new Promise((_, reject) => {
            timer = setTimeout(() => reject(Error('login timed out')), 10000);
          }),
        ]);
        // A completed login callback alone is not proof of the active subject.
        const response = await context.request.get(spec.origin + '/coforge/session',
          {maxRedirects:0, timeout:3000});
        if (response.status() !== 200) throw Error('reviewer login missing');
        const {user} = await response.json();
        if (!user?.sub || user.sub !== spec.identity ||
            !user.workspace_id || user.workspace_id !== spec.workspace)
          throw Error('incorrect test identity');
        const result = spec.url ? await observe(page, spec.url) : {status:200};
        if (spec.url && (result.url !== spec.url || !result.readonly))
          throw Error('unexpected reviewer page');
        return {...result, normal_login:true};
      } finally {
        clearTimeout(timer);
        // Close the server session even if identity or page verification failed.
        const end = await context.request.post(spec.origin + '/coforge/logout',
          {headers:{Origin:spec.origin}, maxRedirects:0, timeout:3000});
        if (end.status() !== 200 || (await end.json()).ok !== true)
          throw Error('reviewer logout unconfirmed');
      }
    } finally {
      await context.close();
    }
  } finally {
    await browser.close();
  }
}
module.exports = {review};
