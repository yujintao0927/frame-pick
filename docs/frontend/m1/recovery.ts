import {sha256} from './e01.ts'
import {canRender} from './history.ts'

export type Intent = {
  projectId:string,revision:string,key:string,body:{kind:'export',baseRevision:string},jobId?:string,previousJobId?:string
}
export function intentFor(revision:string):Intent {
  if(!canRender(revision))throw Error('此字幕快照没有可导出的成片')
  return {projectId:'synthetic-E01',revision,key:'export-'+revision,body:{kind:'export',baseRevision:revision}}
}
export function retryIntent(revision:string,previousJobId?:string):Intent{
  const next=intentFor(revision)
  next.key+='-'+crypto.randomUUID()
  if(previousJobId)next.previousJobId=previousJobId
  return next
}
export function restoreIntent(raw:string|null,revision:string):Intent|null {
  if(!raw||!canRender(revision))return null
  let saved
  try{saved=JSON.parse(raw)}catch{return null}
  const intent=intentFor(revision)
  if(saved?.projectId!==intent.projectId||saved.revision!==revision||typeof saved.key!=='string'||
    JSON.stringify(saved.body)!==JSON.stringify(intent.body))return null
  if(saved.key!==intent.key){
    if(!saved.key.startsWith(intent.key+'-')||
      !/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(saved.key.slice(intent.key.length+1)))return null
    intent.key=saved.key
    if(saved.previousJobId!==undefined){
      if(typeof saved.previousJobId!=='string'||!/^export-[a-f0-9]{32}$/.test(saved.previousJobId)||
        saved.previousJobId===saved.jobId)return null
      intent.previousJobId=saved.previousJobId
    }
  }else if(saved.previousJobId!==undefined)return null
  if(saved.jobId!==undefined){
    if(typeof saved.jobId!=='string'||!saved.jobId.trim())return null
    intent.jobId=saved.jobId
  }
  return intent
}
export async function resolveJob(intent:Intent,submit:(request:Intent)=>Promise<{jobId:string}>) {
  if(intent.jobId)return intent.jobId
  const {jobId}=await submit(intent)
  if(typeof jobId!=='string'||!jobId)throw Error('导出任务编号缺失')
  return jobId
}
export async function verifiedBlob(response:Response,revision:string,digest:string){
  if(response.status!==200||response.headers.get('X-Revision')!==revision||
    response.headers.get('ETag')!=='"'+digest+'"')throw Error('下载回执不属于当前版本')
  const blob=await response.blob()
  if(await sha256(blob)!==digest)throw Error('实际下载内容摘要不符')
  return blob
}
