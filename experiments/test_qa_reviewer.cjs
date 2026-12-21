// No deployment imports. Synthetic browser login only, inside a loopback sandbox.
const assert = require('node:assert/strict');
const http = require('node:http');
const {run} = require('./qa_page.cjs');
if (process.env.MARS_TEST_LOOPBACK !== '1') throw Error('requires isolated loopback');
let mode, entered=0, logouts=0, visits=0;
const pages=[];
const server=http.createServer((req,res)=>{
  const signed = req.headers.cookie === 'demo=synthetic';
  if(req.url==='/login'){
    res.setHeader('Content-Type','text/html');
    return res.end('<form action="/test-login" method="post"><button>Test login</button></form>');
  }
  if(req.url==='/test-login' && req.method==='POST'){
    entered++;
    res.setHeader('Set-Cookie','demo=synthetic; HttpOnly; SameSite=Strict; Path=/');
    return res.end('ok');
  }
  if(req.url==='/coforge/session'){
    if(!signed) return res.writeHead(401).end();
    return res.end(JSON.stringify({user:{sub:mode==='wrong'?'other':'qa',
      workspace_id:mode==='workspace'?'other':'lab'}}));
  }
  if(req.url==='/coforge/logout' && req.method==='POST'){
    logouts++;
    if(mode==='logout') return res.writeHead(503).end();
    res.setHeader('Set-Cookie','demo=; Max-Age=0; Path=/');
    return res.end('{"ok":true}');
  }
  if(req.url.startsWith('/coforge/qa/results?batch=') && signed){
    visits++;
    res.setHeader('Content-Type','text/html');
    return res.end('<article data-entry="id" data-space="s" data-revision="2" data-source="mars-publication"><h2>Test</h2><pre>Thursday</pre>'+
      (mode==='editable'?'<button>edit</button>':'')+'</article>');
  }
  res.writeHead(404).end();
});
exports.loginDedicatedReviewer=async(page,origin)=>{
  pages.push(page);
  assert.equal((await page.context().cookies()).length,0);
  if(mode==='missing') return;
  await page.goto(origin+'/login');
  await Promise.all([page.waitForURL(origin+'/test-login'),page.locator('button').click()]);
  if(mode==='throws') throw Error('login interrupted');
};
server.listen(0,'127.0.0.1',async()=>{
  try {
    const origin='http://127.0.0.1:'+server.address().port;
    const spec={role:'reviewer',test_browser:__filename,playwright:require.resolve('playwright'),
      origin,workspace:'lab',identity:'qa',url:origin+'/coforge/qa/results?batch=demo'};
    for(mode of ['preflight','ok','missing','wrong','workspace','throws','editable','logout','again']){
      const before=visits;
      const p=run({...spec,url:mode==='preflight'?null:spec.url});
      if(['preflight','ok','again'].includes(mode)){
        const v=await p;
        assert(v.normal_login && v.browser_closed && v.status===200);
        if(mode!=='preflight') assert(v.readonly && v.refreshed && v.rows[0].body==='Thursday');
      } else await assert.rejects(p);
      if(['missing','wrong','workspace','throws','preflight'].includes(mode)) assert.equal(visits,before);
      const page=pages.at(-1);
      assert(page.isClosed() && !page.context().browser().isConnected());
      assert.equal(logouts,pages.length);
      console.log(mode, 'fresh context, logout attempted, browser disconnected');
    }
    assert.equal(entered,8);
    assert.equal(pages.length,9);
  } finally { server.close(); }
});
