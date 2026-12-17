import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {execFileSync} from 'node:child_process'
import {createHash} from 'node:crypto'
import {fileURLToPath} from 'node:url'
import samples from './manual.bceb966.json' with {type:'json'}
import heads from './heads.4ddcd72.json' with {type:'json'}
import {optionsFor,readDraft,sourceFor,previewOrder} from './manual.ts'

const [numbers,ordering]=samples
const hash=text=>createHash('sha256').update(text).digest('hex')
const lines=readFileSync(new URL('../../../eval/inputs.jsonl',import.meta.url),'utf8').trim().split(/\r?\n/)
test('三组引用逐句回查公开行和片段摘要，拒绝错组和被替换的原话',()=>{
  for(const sample of samples){
    const line=lines.find(line=>JSON.parse(line).id===sample.id)
    assert.equal(hash(line),sample.inputDigest)
    const input=JSON.parse(line)
    assert.equal(input.brief,sample.brief)
    for(const item of sample.cases){
      assert.equal(item.refs.length,2)
      for(const [i,ref] of item.refs.entries()){
        const pair=input.segments.find(([id])=>id===ref.segmentId)
        assert.equal(hash(JSON.stringify(pair)),ref.segmentDigest)
        assert.equal(sourceFor(sample,item,i).text,pair[1])
      }
    }
  }
  const broken=structuredClone(numbers)
  broken.sources.a.text='改写'
  assert.throws(()=>sourceFor(broken,broken.cases[0],0))
  assert.throws(()=>sourceFor(ordering,numbers.cases[0],0))
})
test('复核只提供原例允许的回答，排序项不选边，暂缓未确认',()=>{
  assert.deepEqual(optionsFor(numbers,numbers.cases[0]).map(x=>x.choice),['keepAll','select','select','defer'])
  for(const sample of samples)for(const item of sample.cases){
    const choices=optionsFor(sample,item)
    if(sample===ordering)assert.deepEqual(choices.map(x=>x.choice),['keepAll','reorder','defer'])
    assert.deepEqual(choices[0].keepRefs,item.refs)
    assert.deepEqual(choices.at(-1).keepRefs,[])
    assert.equal(choices.at(-1).confirmed,false)
    assert.ok(choices.every(x=>x.simulated&&x.afterRef===null))
  }
})
test('草稿只属于当前本地工程轮次和复核组，篡改或过期均不可恢复',()=>{
  const item=numbers.cases[0]
  const draft={head:heads.E03,generation:1,answer:optionsFor(numbers,item)[1]}
  assert.deepEqual(readDraft(numbers,item,1,draft),draft.answer)
  assert.equal(readDraft(numbers,item,2,draft),undefined)
  assert.equal(readDraft(numbers,item,1,{...draft,head:heads.E02}),undefined)
  for(const patch of [{method:'other'},{inputDigest:'old'},{groupDigest:'old'},{afterRef:item.refs[0]},
    {keepRefs:item.refs},{confirmed:false},{simulated:false},{choice:'defer'}])
    assert.equal(readDraft(numbers,item,1,{...draft,answer:{...draft.answer,...patch}}),undefined)
  const order={head:heads.E02,generation:1,answer:optionsFor(ordering,ordering.cases[0])[0]}
  assert.equal(readDraft(ordering,ordering.cases[1],1,order),undefined)
})
test('同文剪辑、重转录、换资产及换实例拒绝旧答案',()=>{
  const item=ordering.cases[0]
  const draft={head:heads.E02,generation:1,answer:optionsFor(ordering,item)[1]}
  for(const field of ['revision','transcriptRef','assetId','clipId']){
    const next=structuredClone(heads.E02)
    if(field==='revision')next.revision='rev-9'
    else next.bindings.d[field]='changed'
    assert.equal(readDraft(ordering,item,1,draft,next),undefined)
  }
})
test('共享 d 不同时换序，不推翻另一组已确认的关系，暂缓不锁顺序',()=>{
  const [[keepAD,swapAD],[keepBD,swapBD,deferBD]]=ordering.cases.map(c=>optionsFor(ordering,c))
  assert.deepEqual(previewOrder(ordering,[swapAD,deferBD]),['d','b','a'])
  assert.deepEqual(previewOrder(ordering,[keepAD,swapBD]),['a','d','b'])
  assert.equal(previewOrder(ordering,[swapAD,keepBD]),undefined)
  assert.equal(previewOrder(ordering,[swapAD,swapBD]),undefined)
})
if(process.env.FP_REVIEW_PYTHON)test('与 AI 组 manual.py 的公开状态和备选回答逐字段对照',()=>{
  const cwd=fileURLToPath(new URL('../../../../ai-director/',import.meta.url))
  const report=JSON.parse(execFileSync(process.env.FP_REVIEW_PYTHON,['-B','experiments/ai-director/editor_probe.py'],{cwd}))
  assert.equal(report.written,false)
  assert.deepEqual(report.rejections,['staleRevision','staleTranscript'])
  for(const {proposal,after,clipOrder} of report.examples){
    const sample=samples.find(s=>s.id===proposal.inputId)
    const {projectId,baseRevision:revision,bindings,answer}=proposal
    assert.deepEqual(heads[sample.id],{projectId,revision,bindings})
    const item=sample.cases.find(c=>c.groupDigest===answer.groupDigest)
    assert.deepEqual(readDraft(sample,item,1,{head:heads[sample.id],generation:1,answer}),answer)
    const order=previewOrder(sample,[answer])
    assert.deepEqual(order,after.order)
    const ids=order.map(id=>bindings[id].clipId)
    assert.deepEqual(ids.includes(null)?null:ids,clipOrder)
  }
  for(const sample of samples){
    const {examples,...state}=JSON.parse(execFileSync(process.env.FP_REVIEW_PYTHON,
      ['-B','experiments/ai-director/manual.py','--inputs','eval/inputs.jsonl','--case',sample.id,'--demo'],{cwd}))
    assert.deepEqual(sample,state)
    assert.deepEqual(sample.cases.flatMap(item=>optionsFor(sample,item)),
      examples.map(x=>x.answer))
  }
})
