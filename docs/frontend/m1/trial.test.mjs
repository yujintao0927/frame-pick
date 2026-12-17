import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync,readdirSync} from 'node:fs'
import {join} from 'node:path'
import fixture from './caption-trial.json' with {type:'json'}
import {acceptTrial,trialFiles,verifyTrial} from './trial.ts'

const [original,corrected,undo]=fixture.runs
if(process.env.FP_TRIAL_INPUT)test('核对真实底片、请求、计划和媒体报告，不接受同摘要串版或篡改绑定',async()=>{
  const input=[process.env.FP_TRIAL_INPUT,process.env.FP_TRIAL_OUTPUT].flatMap(dir=>
    readdirSync(dir).filter(name=>/\.(mp4|json)$/.test(name)).map(name=>new File([readFileSync(join(dir,name))],name)))
  const pack=await trialFiles(input)
  assert.equal(pack.kind,'report')
  for(const row of fixture.runs){
    const clip=await verifyTrial(pack,row.revision)
    assert.equal(clip.row.jobId,row.jobId+'-'+pack.source)
    assert.equal(clip.row.displayText,row.displayText)
    assert.equal(clip.row.result,undefined)
  }
  for(const [name,change] of [
    ['report.json',x=>x.runs.find(r=>r.revision==='r4').jobId=x.runs.find(r=>r.revision==='r2').jobId],
    ['report.json',x=>x.runs.find(r=>r.revision==='r3').binding.project.revision='r4'],
    ['report.json',x=>x.checks.audioMatchesBase=false],
    ['report.json',x=>x.runs.find(r=>r.revision==='r3').oldChangedPixelsMatch=1],
    ['report.json',x=>x.runs.find(r=>r.revision==='r4').changedPixelsMatch='1'],
    ['report.json',x=>x.checks.undo.restoredText='文件'],
    ['r3.json',x=>x.project.caption.displayText='文牛'],
    ['r4.json',x=>x.sourceArtifactId='export-'+'0'.repeat(32)]
  ]){
    const data=JSON.parse(await input.find(f=>f.name===name).text())
    change(data)
    await assert.rejects(trialFiles(input.map(f=>f.name===name?new File([JSON.stringify(data)],name):f)))
  }
  await assert.rejects(trialFiles(input.map(f=>f.name==='base.mp4'?new File(['bad'],f.name):f)))
})
test('同字节不能互换回执、计划或下载版本，纠字只属于 r3',()=>{
  assert.equal(original.result.sha256,undo.result.sha256)
  assert.notEqual(original.planId,undo.planId)
  assert.match(corrected.displayText,/ PDF 文件/)
  for(const key of ['result','download','planId','jobId','revision'])
    assert.equal(acceptTrial(fixture.view,{...undo,[key]:original[key]}),false)
  for(const key of ['ETag','sha256','X-Revision','artifactId'])
    assert.equal(acceptTrial(fixture.view,{...undo,download:{...undo.download,[key]:'bad'}}),false)
})
test('r4 只接受一次本任务终态，拒绝高序号旧任务和重复事件',()=>{
  const cursor={...fixture.view}
  const accepted=[]
  fixture.arrivals.forEach((i,n)=>{
    const row=fixture.runs[i]
    if(acceptTrial(cursor,row)){accepted.push(n);cursor.seq=row.result.seq}
  })
  assert.deepEqual(accepted,[1])
})
const files=fixture.runs.map(r=>new File(['bad'],r.jobId+'-export.mp4'))
const manifest=data=>new File([JSON.stringify(data)],'caption-trial.json')
test('只读试渲染拒绝错版清单、缺失和重复文件、损坏媒体',async()=>{
  const changed=structuredClone(fixture)
  changed.runs[2].download=original.download
  for(const input of [[manifest(changed),...files],[manifest(fixture),...files.slice(1)],[manifest(fixture),...files,files[0]]])
    await assert.rejects(trialFiles(input))
  const pack=await trialFiles([manifest(fixture),...files])
  await assert.rejects(verifyTrial(pack,'r4'),/摘要/)
})
if(process.env.FP_TRIAL_DIR)test('对照共享契约与三份实编码样片，拒绝漏字版本',async()=>{
  const read=(dir,name)=>new File([readFileSync(join(dir,name))],name)
  const json=read(process.env.FP_TRIAL_CONTRACTS,'caption-trial.json')
  const videos=files.map(f=>read(process.env.FP_TRIAL_DIR,f.name))
  const pack=await trialFiles([json,...videos])
  for(const row of fixture.runs)assert.equal((await verifyTrial(pack,row.revision)).row.jobId,row.jobId)
  videos[1]=new File([read(process.env.FP_TRIAL_DIR,'fault-no-stop-export.mp4')],videos[1].name)
  await assert.rejects(verifyTrial(await trialFiles([json,...videos]),'r3'),/摘要/)
})
