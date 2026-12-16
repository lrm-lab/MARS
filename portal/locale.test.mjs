import assert from 'node:assert/strict'
import {nativeTest} from './native-fixture.mjs'

await nativeTest(async ({view,origin,api})=>{
  // Text that happens to match UI labels must still round-trip verbatim.
  const text='保存 · 编辑 · 来源 · View source'
  const {id}=await api('entries',{title:'标题',body:text,kind:'decision'})
  for(const [locale,english] of [['en-US',true],['zh-CN',false]]) {
    for (const theme of ['light','dark']) {
      const {page,check}=await view(english?390:1440,theme,locale)
      const label=(cn,en)=>english?en:cn
      await page.goto(origin+'/app/local.html?space=default#/memories/'+id)
      const detail=page.locator('.lm-detail')
      await detail.getByText(text,{exact:true}).waitFor()
      await detail.getByRole("button",{name:label("置顶","Pin"),exact:true}).waitFor()
      assert.equal(await page.locator('html').getAttribute('lang'),label('zh-CN','en'))
      await page.getByRole('link',{name:label('知识图谱','Knowledge graph'),exact:true}).waitFor()
      await detail.getByRole('button',{name:label('编辑','Edit'),exact:true}).click()
      const dialog=page.getByRole('dialog')
      assert.equal(await dialog.getByLabel(label('正文','Body')).inputValue(),text)
      assert.equal(await dialog.getByLabel(label('标题','Title'),{exact:true}).inputValue(),'标题')
      for(const surface of [page.locator('body'),detail,dialog]) {
        assert.equal(await surface.evaluate(el=>getComputedStyle(el).colorScheme),theme)
      }
      await dialog.getByRole('button',{name:label('取消','Cancel'),exact:true}).click()
      await check()
      if(theme==='dark') {
        await page.goto(origin+'/app/local.html?space=default#/memories')
        const input=page.locator('.lm-list input')
        assert.equal(await input.evaluate(el=>getComputedStyle(el,'::placeholder').color),'rgb(177, 194, 210)')
        await page.goto(origin+'/app/local.html?space=default#/memories/'+id)
        await detail.getByText(text,{exact:true}).waitFor()
      }
      await page.locator('#classic').click()
      await page.locator('#detail').getByText(text,{exact:true}).waitFor()
      assert.equal(await page.locator('html').getAttribute('lang'),'zh-CN')
      await page.close()
    }
  }
})
