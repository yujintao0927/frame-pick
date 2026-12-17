import {api,identify,transfer,sha256,type Sources,type Upload} from './e01.ts'
import {canProcess,canUse,receive,session,type CheckedAsset} from './upload.ts'

export type Row = {label:string, progress?:string, checked?:CheckedAsset, polling?:boolean}
type Update=(id:string,row:Row)=>void
export const delay=(ms:number)=>new Promise(resolve=>setTimeout(resolve,ms))

export async function selectFiles(files:File[], sources:Sources, update:Update, pause:boolean){
  const selection=await Promise.all(files.map(async file=>({file,id:await identify(file,sources)})))
  if(new Set(selection.map(s=>s.id)).size!==selection.length) throw Error('请选择不同的 E01 片段')
  for(const {id,file} of selection){
    const source=sources[id]
    const opened=await api.open(id,file,source)
    const u=await api.snapshot(opened.uploadId)
    if(u.state!=='open') continue
    const count=Math.ceil(file.size/u.partSize)
    if(pause && !u.parts.length && count>1){
      const data=file.slice(0,u.partSize)
      const hash=await sha256(data)
      const p=await api.put(u.uploadId,1,data,hash)
      if(p.sha256!==hash || p.bytes!==data.size || p.n!==1) throw Error('首块摘要不符')
      update(id,{label:'已暂停，刷新后重选原文件',progress:'1 / '+count+' 块'})
      return
    }
    let received=u.parts.length
    const parts=await transfer(file,u.partSize,u.parts,async(n,data,hash)=>{
      const p=await api.put(u.uploadId,n,data,hash)
      update(id,{label:'上传中',progress:++received+' / '+count+' 块'})
      return p
    })
    const result=await api.complete(u.uploadId,source.digestRef,parts)
    if(result.uploadId!==u.uploadId||result.state!=='uploaded'||!result.jobId)
      throw Error('上传回执不匹配')
    update(id,{label:'合并中',progress:'复用 '+u.parts.length+' 块'})
  }
}

async function inspect(u:Upload):Promise<Row>{
  let view=session(u)
  if(u.state==='open'){
    const {parts}=await api.snapshot(u.uploadId)
    return {label:'待重选原文件',progress:'已收 '+parts.length+' 块'}
  }
  if(u.jobId){
    const job=await api.job(u.jobId)
    if(job.uploadId!==u.uploadId||job.jobId!==u.jobId) throw Error('任务与上传会话不符')
    view=receive(view,job,true)
  }
  if(view.error) return {label:view.error.message}
  if(!canUse(view)){
    if(view.file!=='probing'&&view.file!=='uploaded')throw Error('探测未返回有效素材')
    return {label:view.file==='probing'?'探测中':'合并中',polling:true}
  }
  if(u.assetId && u.assetId!==view.assetId) throw Error('任务和会话素材不符')
  const verification=await api.verify(view.assetId!)
  const checked={view,verification,request:0}
  if(verification.assetId!==view.assetId)throw Error('验证回执素材不符')
  if(canProcess(view,verification))return {label:'验证通过',checked}
  if(verification.state==='failed')return {label:'解码失败，请换原件',checked}
  if(!['running','pending'].includes(verification.state))throw Error('验证状态异常')
  return {label:verification.state==='running'?'完整解码中':'等待完整验证',checked,polling:true}
}

export async function refresh(sources:Sources,update:Update){
  const {items}=await api.list()
  const rows:Record<string,Row>={}
  for(const u of items){
    if(!sources[u.sourceId]||sources[u.sourceId].digestRef!==u.sha256||rows[u.sourceId])
      throw Error('服务端素材清单不匹配')
    rows[u.sourceId]=await inspect(u)
    update(u.sourceId,rows[u.sourceId])
  }
  return rows
}
