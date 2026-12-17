import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import fixture from './caption-history.json' with {type:'json'}
import {api,validateProject} from './e01.ts'
import {intentFor,restoreIntent} from './recovery.ts'
import {captionPlan} from './captions.ts'
import {captionChange,checkReceipt,canInstall,canRender,conflictReason} from './history.ts'

const {r3,r4}=fixture
const r2={...r3,revision:'r2'}
delete r2.caption
test('同一实例追加 r3 与 r4，只改 PDF 显示，历史互不回写',()=>{
  for(const [base,next,key] of [[r2,r3,'save'],[r3,r4,'undo']]){
    assert.deepEqual(captionChange(base.revision),fixture[key])
    assert.equal(checkReceipt(fixture[key+'Receipt'],base.revision),next.revision)
    assert.equal(validateProject(next),next)
    assert.deepEqual(next.clips,r2.clips)
    assert.equal(captionPlan(next,false).visible.find(c=>c.id==='pdf').displayText,next.caption.displayText)
    assert.deepEqual(captionPlan(next,false).orphanIds,['why','sent'])
    assert.equal(canInstall(base.revision,next.revision),true)
    assert.equal(canInstall(next.revision,base.revision),false)
  }
  assert.throws(()=>captionChange('r4'))
  assert.throws(()=>captionChange('r1'))
  assert.equal(canInstall('r4','r3'),false)
  assert.equal(canInstall('r4','r4'),true)
  assert.equal(canInstall('r2','r5'),false)
})
test('快照拒绝错版、错实例、乱序词、旧转录、原话篡改和夹带的媒体修改',()=>{
  for(const patch of [{clipId:'h-copy'},{id:'end'},{transcriptRef:'mock-a'},
    {wordIds:r3.caption.wordIds.toReversed()},{displayText:r4.caption.displayText},
    {styleRef:'other'},{displayText:r3.caption.displayText.replace(' PDF ','PDF')},{muted:true}]){
    assert.throws(()=>validateProject({...r3,caption:{...r3.caption,...patch}}))
  }
  for(const patch of [{caption:null},{revision:'r4'},{revision:'r2'},{timeUnit:'ms'},
    {overlays:[{}]},{muted:true},{clips:[{...r3.clips[0],muted:true},...r3.clips.slice(1)]}])
    assert.throws(()=>validateProject({...r3,...patch}))
  const wrong=structuredClone(r3)
  Object.assign(wrong.clips[4],{id:'hi',assetId:'hi'})
  Object.assign(wrong.clips[5],{id:'',assetId:''})
  assert.throws(()=>validateProject(wrong))
  for(const patch of [{revision:'r4'},{groupId:'wrong'},{projectId:'other'},{parentId:'r1'},
    {preview:{revision:'r2',state:'pending'}},{orphanIds:['sent']},{clipMap:{}},{invalidated:{oldUs:[]}}])
    assert.throws(()=>checkReceipt({...fixture.saveReceipt,...patch},'r2'))
})
test('仅 r1/r2 导出。伪造意图不触发写入，历史回执不使 head 回退',()=>{
  for(const rev of ['r1','r2'])assert.equal(canRender(rev),true)
  for(const rev of ['r3','r4','r5']){
    assert.equal(canRender(rev),false)
    assert.equal(restoreIntent(JSON.stringify(intentFor('r2')),rev),null)
    assert.equal(restoreIntent(JSON.stringify({projectId:'synthetic-E01',key:'export-'+rev,
      body:{kind:'export',baseRevision:rev},revision:rev}),rev),null)
    assert.throws(()=>intentFor(rev))
  }
  const late=fixture.edits.find(row=>row.head==='r4'&&row.receipt==='saveReceipt')
  assert.equal(canInstall(late.head,checkReceipt(fixture[late.receipt],'r2')),false)
})
test('服务端命令组与请求幂等键分离，409 携带当前版本',async t=>{
  assert.throws(()=>conflictReason({code:'REVISION_CONFLICT',currentRevision:'r4'},'r3'))
  assert.match(conflictReason({code:'REVISION_CONFLICT',currentRevision:'r3'},'r4'),/版本冲突/)
  assert.match(conflictReason({code:'STALE_CAPTION'},'r2'),/STALE_CAPTION/)
  const requests=[]
  t.mock.method(globalThis,'fetch',async(path,init)=>{
    requests.push({path,key:init.headers['Idempotency-Key'],body:JSON.parse(init.body)})
    return Response.json({code:'REVISION_CONFLICT',currentRevision:'r3'},{status:409})
  })
  await assert.rejects(api.edit(captionChange('r2'),'tab-b'),{status:409,currentRevision:'r3'})
  assert.deepEqual(requests,[{path:'/api/v1/projects/synthetic-E01/edits',key:'tab-b',body:fixture.save}])
})
if(process.env.FP_HISTORY_CONTRACT)test('完整历史样例与架构共享契约逐字段一致',()=>{
  assert.deepEqual(fixture,JSON.parse(readFileSync(process.env.FP_HISTORY_CONTRACT,'utf8')))
})
