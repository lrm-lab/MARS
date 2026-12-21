import {BookMarked} from 'lucide-react'
import {useNavigate} from 'react-router'
import {useReturnPosition} from './ReturnPosition'
import type {Translate} from './api'

// This is a one-use hint. Reloads and other accounts start at the library list.
export const citationKey='documents:memory'
export function ReferenceLink({id,version,t}:{id:string;version:number;t:Translate}) {
  const positions=useReturnPosition()
  const navigate=useNavigate()
  return <button className="doc-link" onClick={()=>{
    positions.set(citationKey,{id,version})
    navigate('../documents',{relative:'path'})
  }}><BookMarked size={17}/>{t('查看资料引用','View document references')}</button>
}
