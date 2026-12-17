import {sha256} from './e01.ts'
import {canRender} from './history.ts'

export type Intent = {
  projectId:string,revision:string,key:string,body:{kind:'export',baseRevision:string},jobId?:string
}
export function intentFor(revision:string):Intent {
  if(!canRender(revision))throw Error('此字幕快照没有可导出的成片')
  return {projectId:'synthetic-E01',revision,key:'export-'+revision,body:{kind:'export',baseRevision:revision}}
}
export function restoreIntent(raw:string|null,revision:string):Intent|null {
  if(!raw||!canRender(revision))return null
  let saved
  try{saved=JSON.parse(raw)}catch{return null}
  const intent=intentFor(revision)
  if(saved?.projectId!==intent.projectId||saved.revision!==revision||saved.key!==intent.key||
    JSON.stringify(saved.body)!==JSON.stringify(intent.body))return null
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
