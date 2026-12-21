import {useEffect,useRef,useState} from 'react'
import {ApiError, type PanelProps} from './api'
import {root} from './documents-data'

export type Preview={body:string; pdf_proof?:string; pages?:number; empty?:number}
type Props=Omit<PanelProps,'user'> & {
  disabled:boolean; change:(busy:boolean)=>void; load:(name:string,preview:Preview)=>void
  fail:(error:unknown)=>void
}

export default function DocumentFile({space,request,t,disabled,change,load,fail}:Props) {
  const [error,setError]=useState('')
  const current=useRef<AbortController>(null)
  useEffect(()=>()=>current.current?.abort(),[])

  async function select(file:File) {
    const pdf=/\.pdf$/i.test(file.name)
    if(!pdf && !/\.(md|txt|csv)$/i.test(file.name)){
      setError(t('请选择 PDF、TXT、MD 或 CSV。','Choose PDF, TXT, MD or CSV.'));return
    }
    if(!file.size || file.size>(pdf?2097152:262144)){
      setError(t('文件为空或超出大小限制。','Empty or oversized file.'));return
    }
    const controller=current.current=new AbortController()
    const {signal}=controller
    setError('');change(true)
    try {
      const bytes=new Uint8Array(await file.arrayBuffer())
      signal.throwIfAborted()
      if(!pdf){
        const body=new TextDecoder('utf-8',{fatal:true}).decode(bytes).replace(/\r\n?/g,'\n')
        if(!body.trim() || body.includes('\0'))throw Error()
        load(file.name,{body})
        return
      }
      let raw=''
      for(let i=0;i<bytes.length;i+=8192)raw+=String.fromCharCode(...bytes.subarray(i,i+8192))
      const out=await request<Preview & {status:string}>(root(space.space)+'/documents?extract_pdf',{
        method:'POST',body:JSON.stringify({action:'extract_pdf',data:btoa(raw)}),
        signal:AbortSignal.any([signal,AbortSignal.timeout(15000)])})
      signal.throwIfAborted()
      if(out.status==='no_text')setError(t('未找到文字层。扫描件请先做文字识别。','No text layer. Run OCR on scans first.'))
      else if(out.status==='reader_missing')setError(t('服务未安装 PDF 解析器。','The PDF reader is not installed.'))
      else if(out.status==='limit')setError(t('PDF 页数或提取文本超限。','PDF page or text limit exceeded.'))
      else if(out.status==='busy')setError(t('解析服务繁忙，请稍后重试。','Reader busy. Try again later.'))
      else if(out.status==='ready' && out.pdf_proof && out.pages===out.body.split('\n').length)load(file.name,out)
      else throw Error()
    }catch(e){
      if(signal.aborted)return
      if(e instanceof ApiError && [401,403,404,409,412].includes(e.status))fail(e)
      else setError(pdf?t('无法读取 PDF，请检查是否损坏、加密或超限。','Check the PDF for damage, encryption or size limits.'):
        t('请选择含有正文的 UTF-8 文本。','Choose a nonempty UTF-8 text file.'))
    }finally{
      if(!signal.aborted)change(false)
    }
  }

  return <>
    <p className="doc-meta">{t('可选 UTF-8 文本（256 KiB）或 PDF（2 MiB、80 页）。选择 PDF 即发送到本空间服务提取文字。仅确认保存后入库，不保留 PDF 原件。',
      'Choose UTF-8 text (256 KiB) or a PDF (2 MiB, 80 pages). Selecting a PDF sends it to this service for extraction. Only confirmed text is saved. The original PDF is discarded.')}</p>
    <label>{t('从文件导入','Import a file')}
      <input type="file" accept=".txt,.md,.csv,.pdf" disabled={disabled} onChange={e=>{
        const file=e.target.files?.[0];e.target.value=''
        if(file)void select(file)
      }}/></label>
    {error && <p role="alert">{error}</p>}
  </>
}
