import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import sample from './captions.json' with {type:'json'}
import {captionPlan,captionAt,projectWord} from './captions.ts'

const read=file=>JSON.parse(readFileSync(file,'utf8'))
const shared=process.env.FP_CAPTIONS_CONTRACT
const report=process.env.FP_CAPTIONS_REPORT
const project=revision=>({projectId:sample.projectId,revision,clips:[...'ajgdhi'].map((id,i)=>({
  id,assetId:id,inUs:revision==='r2'&&!i?1000000:0,outUs:2000000,
  startUs:i*2000000-(revision==='r2'&&i?1000000:0)
}))})
const r1=project('r1'),r2=project('r2')
const at=(plan,frame)=>captionAt(plan,frame)?.id

test('左闭右开，删首秒后只显示保留词，非整帧边界向上取整',()=>{
  const first=captionPlan(r1,false),next=captionPlan(r2,false)
  assert.deepEqual([1,2,12,13,15,24,25,37,38,50].map(f=>at(first,f)),
    [undefined,'why','why',undefined,'sent','sent','cv',undefined,'reply','job'])
  assert.deepEqual([0,9,10,12,13,24,25,178,179,222,223,274,275].map(f=>at(next,f)),
    ['cv','cv',undefined,undefined,'reply','reply','job',undefined,'pdf','pdf',undefined,'end',undefined])
  assert.deepEqual(next.orphanIds,['why','sent'])
  assert.deepEqual(next.cutWords,[])
  assert.deepEqual(next.wordProjections.find(w=>w.wordId==='file').projectUs,[7930000,8200000])
})
test('跨切点不显示残词，保留断词提示与其余五段',()=>{
  const first=captionPlan(r1,true),next=captionPlan(r2,true)
  assert.deepEqual([25,27,28].map(f=>at(first,f)),['sent','sent','cv'])
  assert.deepEqual([0,1,2,3,9,10,25,179].map(f=>at(next,f)),[undefined,undefined,undefined,'cv','cv',undefined,'job','pdf'])
  assert.deepEqual(next.cutWords,['sent'])
  assert.deepEqual(next.orphanIds,['why','sent'])
  assert.equal(next.wordProjections.find(w=>w.wordId==='sent').projectUs,null)
  const clip=r2.clips[0]
  assert.deepEqual(projectWord(clip,{...sample.words[3],end:2100000}),
    {clipId:'a',transcriptRef:'mock-a',wordId:'reply',projectUs:[501000,1000000],cut:true})
  assert.equal(projectWord(clip,{...sample.words[3],begin:2000000,end:2100000}).projectUs,null)
})
test('更正只改引用的显示文本，原词、词时、素材和其他实例不动',()=>{
  const snapshot=structuredClone({sample,r2})
  const original=captionPlan(r2,false)
  for(const cross of [false,true]){
    const fixed=captionPlan(r2,cross,sample.correction)
    assert.deepEqual(captionAt(fixed,179).lines,['第三步，复查 PDF 文件','是否能打开。'])
    assert.deepEqual(fixed.references.find(ref=>ref.id==='pdf'),sample.corrected.reference)
    assert.deepEqual(fixed.wordProjections,captionPlan(r2,cross).wordProjections)
  }
  assert.deepEqual({sample,r2},snapshot)
  assert.deepEqual(captionAt(original,179).lines,['第三步，复查 PDF 文牛','是否能打开。'])
  assert.deepEqual(captionPlan(r2,false),original)
  assert.throws(()=>captionPlan(r1,false,sample.correction))
  const change=sample.correction.commands[0]
  for(const patch of [{clipId:sample.otherInstance.clipId},{captionId:'work'},{transcriptRef:'mock-a'},
    {wordIds:change.wordIds.toReversed()},{wordIds:['file']},{op:'mute'},{inUs:0},{muted:true},{displayText:' '}])
    assert.throws(()=>captionPlan(r2,false,{...sample.correction,commands:[{...change,...patch}]}))
  assert.throws(()=>captionPlan(r2,false,{...sample.correction,commands:[change,change]}))
})
if(shared)test('直接比对架构组模拟词时、引用和各工程投影',()=>{
  const source=read(shared)
  assert.deepEqual(sample,source)
  for(const [key,expected] of Object.entries(source.plans)){
    const [revision,variant]=key.split('-')
    const actual=captionPlan(project(revision),variant==='cross')
    const visible=actual.visible.filter(ref=>variant!=='cross'||ref.clipId==='a')
    assert.deepEqual(visible.map(({id,frames,projectUs})=>({id,frames,projectUs})),expected.visible)
    for(const field of ['orphanIds','cutWords'])assert.deepEqual(actual[field],expected[field])
    for(const word of expected.wordProjections)
      assert.deepEqual(actual.wordProjections.find(w=>w.wordId===word.wordId),word)
  }
})
if(report)test('媒体五组回执的引用、词时、分行及预览与导出像素区间一致',()=>{
  const {cases}=read(report)
  for(const name of ['r1-regular','r1-cross','r2-regular','r2-cross','r2-corrected']){
    const [revision,variant]=name.split('-')
    const actual=captionPlan(project(revision),variant==='cross',variant==='corrected'?sample.correction:undefined)
    const {plan,preview,export:output}=cases[name]
    assert.deepEqual(actual,plan)
    const frames=Object.fromEntries(actual.visible.map(ref=>[ref.id,ref.frames]))
    assert.deepEqual(frames,preview.observedFrames)
    assert.deepEqual(frames,output.observedFrames)
  }
  for(const type of ['preview','export'])
    assert.equal(cases['r2-regular'][type].pcmSHA256,cases['r2-corrected'][type].pcmSHA256)
})
