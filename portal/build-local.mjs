import {readFile,writeFile} from 'node:fs/promises'
import {build} from 'vite'

// Reuse the working document, forms and original page renderers. Bundle only
// into the local service's asset directory, separate from the hosted portal.
export async function buildLocal() {
  const template = await readFile('../web/index.html','utf8')
  await writeFile('local.html',template
    .replace('href="/style.css"', 'href="../web/style.css"')
    .replace('src="/app.js"', 'src="./src/local.tsx"></script><script type="module" src="../web/app.js"')
    .replace('<title>Memory Ledger','<title>MARS · 本地工作台')
    .replace('<strong>Memory Ledger</strong>', '<strong>MARS · 本地</strong>')
    .replace('</nav>', '<a href="/" id="classic">返回原版</a></nav>'))
  await build({configFile:false,base:'/app/',build:{outDir:'dist-local',rolldownOptions:{input:'local.html'}}})
}
