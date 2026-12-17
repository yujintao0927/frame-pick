import fixture from './caption-trial.json' with {type:'json'}
import {newer,sha256} from './e01.ts'

type Row=typeof fixture.runs[number]
type Clip=Pick<Row,'revision'|'jobId'|'displayText'|'planId'>
export type TrialPack={kind:'fixture'|'report',source:string,rows:Clip[],videos:Map<string,File>}

// Compare the fixed E01 evidence without depending on JSON object key order.
function canonical(value:unknown){
  return JSON.stringify(value,(_,v)=>v&&typeof v==='object'&&!Array.isArray(v)?
    Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])):v)
}
export function acceptTrial(cursor:typeof fixture.view,row:Row){
  const expected=fixture.runs.find(item=>item.revision===cursor.revision)
  return !!expected&&canonical(row)===canonical(expected)&&newer(cursor,row.result)
}

export async function trialFiles(files:File[]):Promise<TrialPack>{
  const byName=new Map(files.map(file=>[file.name,file]))
  if(byName.has('report.json'))return mediaReport(byName,files.length)
  const manifest=byName.get('caption-trial.json')
  if(!manifest||manifest.size>100000||files.length!==4||byName.size!==4||
    fixture.runs.some(row=>!byName.has(row.jobId+'-export.mp4')))
    throw Error('请同时选择 caption-trial.json 和三个对应版本的试渲染 MP4')
  const data=JSON.parse(await manifest.text())
  if(canonical(data)!==canonical(fixture))throw Error('试渲染清单与固定版本契约不符')
  return {kind:'fixture',source:fixture.base.artifactId,rows:data.runs,videos:byName}
}

function requireMatch(ok:unknown):asserts ok{
  if(!ok)throw Error('试渲染请求、底片或媒体报告与目标版本不符')
}
function score(value:unknown):value is number{
  return typeof value==='number'&&value>=0&&value<=1
}
async function mediaReport(videos:Map<string,File>,count:number):Promise<TrialPack>{
  const json=async(name:string)=>{
    const file=videos.get(name)
    requireMatch(file&&file.size<1000000)
    return JSON.parse(await file.text())
  }
  const base=videos.get('base.mp4')
  requireMatch(count===8&&videos.size===8&&base&&base.size<16000000&&await sha256(base)===fixture.base.sha256)
  const report=await json('report.json')
  const source=report.sourceArtifactId
  const scope={projectId:fixture.projectId,reviewOnly:true,simulated:true,sourceArtifactId:source}
  const {sha256:digest,frames,samples,pcmSHA256}=fixture.base
  requireMatch(typeof source==='string'&&/^export-[a-f0-9]{32}$/.test(source)&&
    Object.entries(scope).every(([k,v])=>report[k]===v)&&
    canonical(report.base)===canonical(fixture.base)&&canonical(report.profile)===canonical(fixture.profile)&&
    canonical(report.baseFile)===canonical({sha256:digest,frames,samples,pcmSHA256})&&
    Array.isArray(report.runs)&&report.runs.length===3&&
    ['framesMatchPlan','audioMatchesBase','basePreserved','planIdsDistinct'].every(k=>report.checks?.[k]===true)&&
    report.checks.undo?.matchesR2Sha256===true&&
    report.checks.undo.restoredText===fixture.runs[2].displayText&&
    report.checks.correction?.oldText===fixture.runs[0].displayText&&
    report.checks.correction.newText===fixture.runs[1].displayText)
  const rows:Clip[]=[]
  for(const expected of fixture.runs){
    const {result,download,...fields}=expected
    const {revision,planId,displayText}=fields
    const jobId=fields.jobId+'-'+source
    const request=await json(revision+'.json')
    const measured=report.runs.find((item:Clip)=>item.revision===revision)
    const binding=Object.fromEntries(['project','base','profile','words','references','visible'].map(k=>[k,request[k]]))
    const shared={...fields,jobId,sourceArtifactId:source}
    requireMatch(await sha256(new Blob([canonical(binding)]))===planId&&
      canonical(request)===canonical({...scope,...shared,...binding,schemaVersion:1,baseVideo:'base.mp4'})&&
      measured&&canonical(measured.binding)===canonical(binding)&&
      Object.entries(shared).every(([k,v])=>canonical(measured[k])===canonical(v))&&
      measured.frames===frames&&measured.samples===samples&&measured.sha256===result.sha256&&
      measured.file===jobId+'-export.mp4'&&videos.has(measured.file)&&
      canonical(measured.expectedFrames)===canonical(fields.observedFrames)&&
      score(measured.minGlyphCoverage)&&measured.minGlyphCoverage>=0.90)
    const old=measured.oldChangedPixelsMatch,corrected=measured.newChangedPixelsMatch
    const isCorrection=revision==='r3'
    requireMatch(score(old)&&score(corrected)&&measured.changedPixelsMatch===(isCorrection?corrected:old)&&
      measured.changedPixelsMatch>=0.90&&(isCorrection?old:corrected)<0.90)
    if(isCorrection)requireMatch(report.checks.correction.newMatch===corrected&&report.checks.correction.oldMatch===old)
    // A measurement report has no server result or download receipt.
    rows.push({revision,jobId,planId,displayText})
  }
  return {kind:'report',source,rows,videos}
}

export async function verifyTrial(pack:TrialPack,revision:string){
  const row=pack.rows.find(item=>item.revision===revision)
  const expected=fixture.runs.find(item=>item.revision===revision)
  const file=row&&pack.videos.get(row.jobId+'-export.mp4')
  if(!expected||!row||!file||row.planId!==expected.planId||
    (pack.kind==='fixture'?!acceptTrial({revision,jobId:expected.jobId,seq:0},row as Row):
      row.jobId!==expected.jobId+'-'+pack.source))
    throw Error('试渲染回执不属于所选版本')
  if(file.size>16000000||await sha256(file)!==expected.result.sha256)throw Error('试渲染文件摘要不符')
  return {row,file}
}
