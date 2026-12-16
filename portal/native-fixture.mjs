import {spawn} from 'node:child_process'
import {createRequire} from 'node:module'
import {mkdtemp,rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join,resolve} from 'node:path'
import {createInterface} from 'node:readline'
import {once} from 'node:events'
import assert from 'node:assert/strict'

export async function nativeTest(test) {
  const {chromium} = createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT || 'playwright')
  const data = await mkdtemp(join(tmpdir(),'mars-local-web-'))
  const installed = process.env.MARS_TEST_BIN
  const app = spawn(installed || 'python3',[...(installed ? ['serve'] : ['-m','ledger.server']),
    '--port','0','--data',data],{
    cwd:installed ? data : resolve(import.meta.dirname,'..'),stdio:['ignore','pipe','inherit'],
    env:{...process.env, LEDGER_AUTO_CRYSTAL:'0', LEDGER_AUTO_KNOWLEDGE:'0', LEDGER_AUTO_DISTILL:'0',
      LEDGER_CHAT_MODEL:'', LEDGER_EMBED_MODEL:''}
  })
  let browser
  try {
    const [line] = await once(createInterface({input:app.stdout}),'line')
    const origin = line.split(' ').at(-1)
    browser = await chromium.launch({executablePath:process.env.LEDGER_CHROMIUM})
    const base = await browser.newPage({locale:'zh-CN'})
    await base.goto(origin)
    const api = (path,data,method=data?'POST':'GET')=>base.evaluate(async ({path,method,data})=>{
      const response = await fetch('/api/'+path,{method,headers:{'Content-Type':'application/json',
        'X-Ledger-Session':document.querySelector('meta[name=ledger-session]').content},body:JSON.stringify(data)})
      if (!response.ok) throw Error(path+' '+response.status)
      return response.json()
    },{path,method,data})
    async function view(width,theme='light',locale='zh-CN') {
      const page=await browser.newPage({viewport:{width,height:900},locale,colorScheme:theme,hasTouch:width<=768})
      page.setDefaultTimeout(6000)
      const errors=[]
      page.on('pageerror',error=>errors.push(error.message))
      return {page,check:async()=>{
        assert.deepEqual(errors,[])
        assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
      }}
    }
    await test({base,origin,api,view})
  } finally {
    await browser?.close()
    const stopped=once(app,'exit')
    if (app.kill()) await stopped
    await rm(data,{force:true,recursive:true})
  }
}
