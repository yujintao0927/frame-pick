import {newer,type Render} from './e01.ts'

type Requests={render:(id:string)=>Promise<Render>,cancel:(id:string)=>Promise<Render>}
export type ExportView={job:Render,phase:'active'|'cancelling'|'checking'|'finished'}

// One observer per explicit intent. The GET and cancel request may finish in either order.
export function watchExport(revision:string,jobId:string,requests:Requests,
  onChange:(view:ExportView)=>void,{interval=350,timeout=130000}={}){
  const cursor={revision,jobId,seq:-1}
  let last:Render|undefined
  let closed=false
  let cancelling=false
  let timer:ReturnType<typeof setTimeout>|undefined
  let resolve:(job?:Render)=>void
  const done=new Promise<Render|undefined>(finish=>{resolve=finish})
  const deadline=setTimeout(()=>finish(),timeout)

  function finish(job?:Render){
    if(closed)return
    closed=true
    clearTimeout(timer)
    clearTimeout(deadline)
    resolve(job)
  }
  function accept(job:Render){
    if(closed||!newer(cursor,{...job,revision:job.revision??job.baseRevision??''}))return false
    const terminal=['succeeded','failed','cancelled'].includes(job.state)
    if(!terminal&&job.state!=='running'&&job.state!=='queued')return false
    cursor.seq=job.seq
    last=job
    onChange({job,phase:terminal?'finished':cancelling?'cancelling':'active'})
    if(terminal)finish(job)
    return true
  }
  let errors=0
  async function poll(){
    if(closed)return
    try{
      accept(await requests.render(jobId))
      errors=0
    }catch{
      if(closed)return
      if(last)onChange({job:last,phase:'checking'})
      if(++errors>=3&&!cancelling)finish()
    }
    if(!closed)timer=setTimeout(poll,interval)
  }
  async function cancel(){
    if(closed||!last||cancelling)return
    cancelling=true
    onChange({job:last,phase:'cancelling'})
    try{
      accept(await requests.cancel(jobId))
    }catch{
      // A lost acknowledgement says nothing about the outcome. Query the same job.
    }
    if(closed)return
    onChange({job:last,phase:'checking'})
    try{accept(await requests.render(jobId))}catch{
      // The original poll remains active, including its timeout.
    }
    cancelling=false
    if(!closed)onChange({job:last,phase:'active'})
  }
  void poll()
  return {done,cancel}
}
