import test from 'node:test'
import assert from 'node:assert/strict'
import {api} from './e01.ts'
import {intentFor,retryIntent,restoreIntent,resolveJob} from './recovery.ts'
import {watchExport} from './monitor.ts'

const jobId='export-'+'a'.repeat(32)
const running={jobId,revision:'r2',baseRevision:'r2',state:'running',stage:'render',seq:2}
const stopped={...running,seq:3,state:'cancelled'}
const success={...running,seq:4,state:'succeeded',artifactId:jobId,sha256:'0'.repeat(64)}
const tick=()=>new Promise(resolve=>setImmediate(resolve))
const deferred=()=>Promise.withResolvers()
function observe(render,cancel,timeout=1000){
  const events=[]
  const monitor=watchExport('r2',jobId,{render,cancel},view=>events.push(view),{interval:5,timeout})
  return {...monitor,events}
}
test('取消请求按原任务发送空正文，不提交新任务或编辑',async t=>{
  const mock=t.mock.method(globalThis,'fetch',async()=>Response.json(stopped))
  assert.deepEqual(await api.cancel(jobId),stopped)
  const [path,init]=mock.mock.calls[0].arguments
  assert.equal(path,'/api/v1/projects/synthetic-E01/jobs/'+jobId+'/cancel')
  assert.equal(init.method,'POST')
  assert.equal(init.body,undefined)
})
test('重试保存独立键与上份成片，丢 202 复用原键，取得任务号后刷新只查原任务',async()=>{
  const next=retryIntent('r2',jobId)
  assert.notEqual(next.key,intentFor('r2').key)
  assert.notEqual(next.key,retryIntent('r2').key)
  assert.equal(next.previousJobId,jobId)
  const restored=restoreIntent(JSON.stringify(next),'r2')
  assert.deepEqual(restored,next)
  assert.equal(restoreIntent(JSON.stringify(next),'r1'),null)
  for(const key of ['export-r2-junk',next.key+'0',next.key.replace('r2','r1')])
    assert.equal(restoreIntent(JSON.stringify({...next,key}),'r2'),null)
  const id=await resolveJob(restored,async request=>{
    assert.deepEqual(request,next)
    return {jobId:'another'}
  })
  const known=restoreIntent(JSON.stringify({...next,jobId:id}),'r2')
  assert.equal(await resolveJob(known,()=>assert.fail()),id)
  assert.throws(()=>retryIntent('r3'))
})
test('取消独立于挂起的 GET，终态封闭，重复点击与晚到成功均不改结果',async()=>{
  const late=deferred()
  let polls=0,posts=0
  const m=observe(()=>++polls===1?Promise.resolve(running):late.promise,async()=>{posts++;return stopped})
  await new Promise(resolve=>setTimeout(resolve,15))
  assert.equal(polls,2)
  await Promise.all([m.cancel(),m.cancel()])
  assert.deepEqual(await m.done,stopped)
  late.resolve(success)
  await tick()
  assert.equal(posts,1)
  assert.deepEqual(m.events.at(-1).job,stopped)
})
test('取消丢回执后继续查原任务，登记先完成则保留成功',async()=>{
  for(const terminal of [stopped,success]){
    let cancelled=false
    const m=observe(async()=>cancelled?terminal:running,async()=>{
      cancelled=true
      throw Error('response lost')
    })
    await tick()
    await m.cancel()
    assert.deepEqual(await m.done,terminal)
    assert.ok(m.events.some(x=>x.phase==='checking'))
  }
  const m=observe(async()=>running,async()=>success)
  await tick()
  await m.cancel()
  assert.deepEqual(await m.done,success)
})
test('旧请求或矛盾版本不得误报取消，接管后的更高序号仍生效',async()=>{
  const list=[{...running,stage:'verify'},running,{...stopped,jobId:'old'},
    {...stopped,baseRevision:'r1'},{...running,seq:4},{...success,seq:5}]
  const m=observe(async()=>list.shift(),async()=>({...stopped,revision:'r1'}))
  await tick()
  await m.cancel()
  assert.equal((await m.done).state,'succeeded')
  assert.ok(m.events.some(x=>x.job.seq===4&&x.job.stage==='render'))
  assert.ok(m.events.every(x=>x.job.state!=='cancelled'))
})
test('失败和确认超时均不重开，未确认任务不允许取消',async()=>{
  const failed={...running,state:'failed',seq:3,error:{message:'RECOVERY_EXHAUSTED'}}
  assert.deepEqual(await observe(async()=>failed,()=>assert.fail()).done,failed)
  const m=observe(()=>new Promise(()=>{}),()=>assert.fail(),25)
  await m.cancel()
  assert.equal(await m.done,undefined)
})
