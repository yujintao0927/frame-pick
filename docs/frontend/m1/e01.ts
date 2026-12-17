import type {Job, Verification, UploadState} from './upload.ts'
import {checkSnapshot,type Caption,type CaptionEdit,type Receipt} from './history.ts'
export type Sources = Record<string,{digestRef:string,ref:string,text:string}>
export type Clip = {id:string,assetId:string,startUs:number,inUs:number,outUs:number}
export type Project = {projectId:string,revision:string,clips:Clip[],caption?:Caption}
type Part = {n:number,bytes:number,sha256:string}
export type Upload = {
  uploadId:string,sourceId:string,state:UploadState,sha256:string,partSize:number,
  parts:Part[],jobId?:string,assetId?:string
}
export type EventRef = {revision:string,jobId:string,seq:number,baseRevision?:string}
export type Render = {jobId:string,state:string,stage:string,seq:number,
  baseRevision?:string,revision?:string,artifactId?:string,sha256?:string,error?:Job['error']}

export async function sha256(blob:Blob) {
  const bytes=await crypto.subtle.digest('SHA-256',await blob.arrayBuffer())
  return Array.from(new Uint8Array(bytes),b=>b.toString(16).padStart(2,'0')).join('')
}

export async function identify(file:File, sources:Sources) {
  if (!file.size || file.size>1024*1024) throw Error('仅接受 E01 小型合成片')
  const hash=await sha256(file)
  const keys=Object.keys(sources).filter(k=>sources[k].digestRef===hash)
  if(keys.length!==1) throw Error('文件与本轮 E01 清单不符，请重新选择')
  return keys[0]
}

export async function transfer(file:File,size:number,parts:Part[],
  send:(n:number,data:Blob,hash:string)=>Promise<Part>) {
  if(!Number.isSafeInteger(size)||size<=0) throw Error('无效分块大小')
  const existing=new Map(parts.map(p=>[p.n,p]))
  const count=Math.ceil(file.size/size)
  if(existing.size!==parts.length || parts.some(p=>!Number.isInteger(p.n)||p.n<1||p.n>count))
    throw Error('服务端分块清单异常')
  const manifest=[]
  for(let n=1;n<=count;n++) {
    const data=file.slice((n-1)*size,n*size)
    const hash=await sha256(data)
    const p=existing.get(n) ?? await send(n,data,hash)
    if(p.n!==n || p.bytes!==data.size || p.sha256!==hash) throw Error('分块校验不符，请重选原文件')
    manifest.push({n,sha256:hash})
  }
  return manifest
}

export function validateProject(p:Project) {
  checkSnapshot(p)
  const edited=p.revision!=='r1'
  if(p.projectId!=='synthetic-E01'||
    p.clips.length!==6||p.clips.some((c,i)=>c.id!=='ajgdhi'[i]))
    throw Error('E01 工程或选段顺序不符')
  let start=0
  for(const clip of p.clips){
    if(clip.assetId!==clip.id||clip.startUs!==start||clip.outUs!==2000000||
      clip.inUs!==(edited&&clip.id==='a'?1000000:0)) throw Error('E01 片段映射不符')
    start+=clip.outUs-clip.inUs
  }
  return p
}
export function cut(p:Project){
  if(validateProject(p).revision!=='r1') throw Error('请先核对当前版本')
  return {baseRevision:p.revision,groupId:'e01-cut',
    commands:[{op:'rippleDelete',clipId:'a',fromSourceUs:0,toSourceUs:1000000}]}
}
export function acceptArtifact(current:string,requested:string,actual:string){
  return current===requested && requested===actual
}
export function newer(current:EventRef, incoming:EventRef){
  return current.revision===incoming.revision && current.jobId===incoming.jobId &&
    (incoming.baseRevision===undefined||incoming.baseRevision===current.revision) &&
    Number.isSafeInteger(incoming.seq) && incoming.seq>current.seq
}

export async function checkMedia(response:Response,revision:string,digest:string){
  if(response.status!==206 || response.headers.get('X-Revision')!==revision ||
    !/^[a-f0-9]{64}$/.test(digest) || response.headers.get('ETag')!=='"'+digest+'"' ||
    !/^bytes 0-0\/[1-9]\d*$/.test(response.headers.get('Content-Range')||'') ||
    (await response.arrayBuffer()).byteLength!==1)throw Error('成片版本、摘要或字节范围不符')
}

const root='/api/v1/projects/synthetic-E01'
const id=encodeURIComponent
export class ApiError extends Error {
  status:number
  code:string
  currentRevision?:string
  constructor(status:number,code:string,currentRevision?:string){
    super(code)
    this.status=status
    this.code=code
    this.currentRevision=currentRevision
  }
}
async function request<T>(path:string, init:RequestInit={}):Promise<T>{
  const response=await fetch(root+path,{...init,cache:'no-store',redirect:'error'})
  if(!response.ok){
    const error=await response.json().catch(()=>({code:'HTTP '+response.status}))
    throw new ApiError(response.status,error?.code || 'HTTP '+response.status,error?.currentRevision)
  }
  return response.json()
}
function post<T>(path:string,body:unknown,key:string){
  return request<T>(path,{method:'POST',body:JSON.stringify(body),headers:{
    'Content-Type':'application/json','Idempotency-Key':key
  }})
}
export const api={
  list:()=>request<{items:Upload[]}>('/uploads'),
  open:(sourceId:string,file:File,source:Sources[string])=>post<Upload>('/uploads',
    {sourceId,name:source.ref,bytes:file.size,sha256:source.digestRef},'open-'+source.digestRef),
  snapshot:(u:string)=>request<Upload>('/uploads/'+id(u)),
  put:(u:string,n:number,data:Blob,hash:string)=>request<Part>('/uploads/'+id(u)+'/parts/'+n,
    {method:'PUT',body:data,headers:{'X-Part-SHA256':hash,'Idempotency-Key':u+'-'+n}}),
  complete:(u:string,sha256:string,parts:Pick<Part,'n'|'sha256'>[])=>post<Upload>(
    '/uploads/'+id(u)+'/complete',{sha256,parts},'complete-'+u),
  job:(j:string)=>request<Job>('/jobs/'+id(j)),
  verify:(a:string)=>request<Verification>('/assets/'+id(a)+'/verification'),
  generate:()=>post<Project>('/generate',{},'generate-e01'),
  head:()=>request<Project>(''),
  revision:(r:string)=>request<Project>('/revisions/'+id(r)),
  edit:(body:ReturnType<typeof cut>|CaptionEdit,key=body.groupId)=>post<Receipt>('/edits',body,key),
  export:({body,key}:{body:unknown,key:string})=>post<{jobId:string}>('/jobs',body,key),
  render:(j:string)=>request<Render>('/jobs/'+id(j)),
  cancel:(j:string)=>request<Render>('/jobs/'+id(j)+'/cancel',{method:'POST'}),
  artifact:(a:string)=>root+'/artifacts/'+id(a)
}
