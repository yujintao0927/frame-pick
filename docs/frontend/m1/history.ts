import sample from './captions.json' with {type:'json'}
import type {Project} from './e01.ts'

export type Caption=typeof sample.references[number]
export type CaptionEdit=typeof sample.correction
export type Receipt={
  projectId:string,revision:string,parentId:string,groupId:string,clipMap:Record<string,string[]>,
  orphanIds:string[],invalidated:{oldUs:number[][],newUs:number[][]},preview:{revision:string,state:string}
}
const revisions=['r1','r2','r3','r4']
const original=sample.references.find(ref=>ref.id==='pdf')!
export function canRender(revision:string){return revision==='r1'||revision==='r2'}
export function canInstall(current:string,next:string){
  return revisions.includes(next)&&(!current||revisions.includes(current)&&revisions.indexOf(next)>=revisions.indexOf(current))
}
export function conflictReason(error:{code:string,currentRevision?:string},head:string){
  if(error.currentRevision!==undefined&&!canInstall(error.currentRevision,head))
    throw Error('重新读取的工程早于冲突回执，请刷新核对')
  if(error.code==='KEY_CONFLICT')return '提交编号已用于其他修改，本次修改未保存'
  if(error.code==='REVISION_CONFLICT')return '版本冲突，本次修改未保存'
  return '本次修改被拒绝（'+error.code+'）'
}

export function captionChange(base:string):CaptionEdit{
  if(base==='r2')return sample.correction
  if(base==='r3')return {baseRevision:base,groupId:'undo-mock-pdf',
    commands:[{...sample.correction.commands[0],displayText:original.displayText}]}
  throw Error('当前版本不可提交此字幕操作')
}

// The isolated service returns JSONB. Object key order may differ, word order must not.
function matches(actual:unknown,expected:unknown):boolean{
  if(actual===expected)return true
  if(!actual||!expected||typeof actual!=='object'||typeof expected!=='object'||
    Array.isArray(actual)!==Array.isArray(expected))return false
  return Object.keys(actual).length===Object.keys(expected).length&&
    Object.entries(expected).every(([key,value])=>Object.hasOwn(actual,key)&&matches(Reflect.get(actual,key),value))
}
export function checkSnapshot(p:Project){
  if(canRender(p.revision)){
    if('caption' in p)throw Error('底片版本夹带了字幕快照')
    return
  }
  if(!['r3','r4'].includes(p.revision)||!matches(p,{
    projectId:sample.projectId,revision:p.revision,schemaVersion:1,timeUnit:'us',overlays:[],
    clips:p.clips.map(({id,assetId,inUs,outUs,startUs})=>({id,assetId,inUs,outUs,startUs})),
    caption:p.revision==='r3'?sample.corrected.reference:original
  }))throw Error('保存的字幕与版本或原始片段不符')
}

export function checkReceipt(receipt:Receipt,base:string){
  const {groupId}=captionChange(base)
  const revision=base==='r2'?'r3':'r4'
  const identity=Object.fromEntries([...'ajgdhi'].map(id=>[id,[id]]))
  const range=[sample.plans['r2-regular'].visible.find(cue=>cue.id==='pdf')!.projectUs]
  if(!matches(receipt,{projectId:sample.projectId,revision,parentId:base,groupId,
    clipMap:identity,orphanIds:[],invalidated:{oldUs:range,newUs:range},preview:{revision,state:'pending'}}))
    throw Error('字幕回执的版本、命令组或变更范围不符')
  return revision
}
